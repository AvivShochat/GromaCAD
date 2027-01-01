"""GromaCAD updater: finds a newer release and installs it. Standard library only.

Release feed (update.json in the package root):
    {"repo": "owner/name"}   GitHub releases. The newest release counts, pre-releases included while
                             PRERELEASES is True (every release is a GitHub pre-release for now); drafts and
                             develop builds ("experimental" versions, tag ending -dev, e.g. v0.30-dev) never.
                             scripts/update.ps1 and the installers follow the same rule.
    {"folder": "<path>"}     a folder holding release.json and the files make_package.py writes.
version.json (package root) says what is installed: {"build", "runtime" | "runtimes": {platform: id}, ...}.
Releases live in the public GromaCAD repo (AvivShochat/GromaCAD), so no key is needed. Optional: a read-only GitHub
token in <config dir>/update-token.txt (hostos.config_dir()) for a private release repo.

Release files:
    GromaCAD-app-<build>.zip                 program files, the same for every platform
    GromaCAD-runtime-<id>.zip                trimmed FreeCAD for Windows (the original name)
    GromaCAD-runtime-<platform>-<id>.zip|.tar.gz   trimmed FreeCAD for another platform
    GromaCAD-<build>-<platform>.zip|.tar.gz  everything in one GromaCAD folder (fresh installs; used here only
                                             when a release has no app zip)
  platform: windows-x64, linux-x64, macos-arm64, macos-x64.

The FreeCAD runtime is downloaded only when its id changed. Program folders are replaced as a whole and the
old ones kept until the new ones are in place, so a failed update puts everything back. A new runtime is
unpacked next to the old one (freecad.new) and swapped in; on Windows, when this Python itself runs from that
runtime, the swap is left to scripts/update.ps1, which runs after this process has exited.
A development checkout (has .git) is never updated. Nothing is installed without asking: the launchers only finish
an update the user already accepted (finish), and the window asks before it calls apply (ui/js/updates.js).
A release is offered only when it is newer than what is installed (version numbers compared, see newer()).

    python engine/updater.py [--root R] check            print what is installed and what is available
    python engine/updater.py [--root R] finish           swap in a FreeCAD runtime staged by an accepted update
    python engine/updater.py [--root R] apply [--force]  install the newest release
        [--wait-port P]   first wait until the engine on port P has stopped
        [--restart]       then start the engine again (on the same port)
"""
import argparse
import json
import os
import platform as _platform
import re
import shutil
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import hostos  # noqa: E402

# The one switch for automatic updates. On: releases are public, no key needed. False means no update checks at
# launch or while running, no update button, nothing sent over the network. scripts/update.ps1 (Windows) reads this line too.
# GROMA_UPDATES=1 turns it on for one run (the updater tests do).
UPDATES_ENABLED = True
# Every GromaCAD release is a pre-release (early software) for now, so the updater takes pre-releases too.
# False: only the latest full release counts. scripts/update.ps1 reads this line too.
PRERELEASES = True
API = os.environ.get("GROMA_UPDATE_API", "https://api.github.com")   # tests point this at a local fake
PROGRAM_DIRS = ("engine", "ui", "plugins", "mcp", "scripts", "docs", "licenses")   # plugins: the bundled (official) ones
KEEP_FILES = {"version.json", "update.json"}


class UpdateError(Exception):
    pass


_VER = re.compile(r"^v?(\d+(?:\.\d+)*)(-dev(?:\.?(\d+))?)?$")


def is_dev(tag):
    """A develop build (v0.30-dev, shown as "0.30 Experimental"; before that v0.29-dev.1): downloadable from the release page, never offered as an update."""
    return bool(re.search(r"-dev(\.?\d+)?$", tag or ""))


def version_key(tag):
    """v0.28 -> ((0, 28), 1, 0); v0.30-dev -> ((0, 30), 0, 0); v0.29-dev.2 -> ((0, 29), 0, 2) (a
    dev build comes before a release of the same number).
    None for tags in another form."""
    m = _VER.match(tag or "")
    if not m:
        return None
    nums = tuple(int(x) for x in m.group(1).split("."))
    while len(nums) > 1 and nums[-1] == 0:
        nums = nums[:-1]
    return (nums, 0, int(m.group(3) or 0)) if m.group(2) else (nums, 1, 0)


def newer(latest, current):
    """Is the release `latest` worth offering over the installed `current`? By version number when both have
    one (so a develop build is not offered an older release), otherwise when they differ."""
    if not latest or latest == current:
        return False
    a, b = version_key(latest), version_key(current)
    if a is None or b is None:
        return True
    return a > b


def platform_id():
    m = _platform.machine().lower()
    arch = "arm64" if m in ("arm64", "aarch64") else "x64"
    return ("windows" if hostos.WINDOWS else "macos" if hostos.MAC else "linux") + "-" + arch


def default_root():
    return os.environ.get("GROMA_ROOT") or os.path.dirname(HERE)


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def runtime_of(version, plat):
    """The FreeCAD runtime id a version.json asks for on this platform."""
    if not version:
        return None
    rts = version.get("runtimes") or {}
    if plat in rts:
        return rts[plat]
    return version.get("runtime") if plat.startswith("windows") else None


def runtime_names(rid, plat):
    names = ["GromaCAD-runtime-%s-%s.zip" % (plat, rid), "GromaCAD-runtime-%s-%s.tar.gz" % (plat, rid)]
    if plat.startswith("windows"):
        names.append("GromaCAD-runtime-%s.zip" % rid)
    return names


def log_to(root):
    path = os.path.join(root, "update.log")

    def log(msg):
        try:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime()), msg))
        except OSError:
            pass
    return log


# ---------------------------------------------------------------- the release feed
class _NoAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """GitHub sends asset downloads on to a storage host that refuses a second credential: drop the token
    whenever a redirect leaves the host it was meant for."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            new.headers.pop("Authorization", None)
            new.unredirected_hdrs.pop("Authorization", None)
        return new


class Feed:
    def __init__(self, cfg, timeout=8):
        self.ready = None          # a folder with files that are there already
        self.cfg, self.timeout = cfg, timeout
        self.folder = os.path.expandvars(cfg["folder"]) if cfg.get("folder") else None
        self.repo = cfg.get("repo")
        if not self.folder and not self.repo:
            raise UpdateError("update.json names no repo or folder")
        self.headers = {"User-Agent": "GromaCAD-updater", "Accept": "application/vnd.github+json"}
        tok = None
        try:
            with open(os.path.join(hostos.config_dir(), "update-token.txt"), encoding="utf-8-sig") as fh:
                tok = fh.read().strip()
        except OSError:
            pass
        if tok:
            self.headers["Authorization"] = "Bearer " + tok
        self.opener = urllib.request.build_opener(_NoAuthOnRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def _get(self, url, headers=None, timeout=None):
        req = urllib.request.Request(url, headers=dict(self.headers, **(headers or {})))
        return self.opener.open(req, timeout=timeout or self.timeout)

    def latest(self):
        """{'build', 'assets': [{'name', 'url'}]} of the newest release (see PRERELEASES)."""
        if self.folder:
            rj = read_json(os.path.join(self.folder, "release.json"))
            if not rj:
                raise UpdateError("no release.json in %s" % self.folder)
            names = [n for n in (rj.get("app_zip"), rj.get("runtime_zip"), rj.get("full_zip")) if n]
            names += list((rj.get("runtime_zips") or {}).values()) + list((rj.get("full_zips") or {}).values())
            return {"build": rj["build"], "assets": [{"name": n, "url": os.path.join(self.folder, n)} for n in names]}
        try:
            if PRERELEASES:
                with self._get("%s/repos/%s/releases?per_page=20" % (API, self.repo)) as r:
                    rel = next((x for x in json.load(r) if not x.get("draft") and not is_dev(x.get("tag_name"))), None)
                if rel is None:
                    raise UpdateError("no release found at %s yet" % self.repo)
            else:
                with self._get("%s/repos/%s/releases/latest" % (API, self.repo)) as r:
                    rel = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise UpdateError("no release found at %s yet" % self.repo)
            raise UpdateError("release check failed: HTTP %s" % e.code)
        except (urllib.error.URLError, OSError) as e:
            raise UpdateError("release check failed: %s" % getattr(e, "reason", e))
        return {"build": rel["tag_name"], "assets": [{"name": a["name"], "url": a["url"], "size": a.get("size")} for a in rel.get("assets", [])]}

    def find_older(self, names):
        """An asset uploaded with an earlier release (the runtime is only uploaded when it changes)."""
        if self.folder:
            return None
        with self._get("%s/repos/%s/releases?per_page=100" % (API, self.repo), timeout=30) as r:
            for rel in json.load(r):
                if rel.get("draft"):
                    continue
                for a in rel.get("assets", []):
                    if a["name"] in names:
                        return {"name": a["name"], "url": a["url"], "size": a.get("size")}
        return None

    def download(self, asset, dest_dir, tell=None):
        """tell(bytes so far, all of them): the window shows it (fetch)"""
        path = os.path.join(dest_dir, asset["name"])
        ready = os.path.join(self.ready, asset["name"]) if self.ready else None
        if ready and asset.get("size") and os.path.isfile(ready) and os.path.getsize(ready) == asset["size"]:
            if ready != path:
                shutil.copyfile(ready, path)        # fetch() got it while the engine still ran
            return path
        if self.folder:
            shutil.copyfile(asset["url"], path)
            return path
        with self._get(asset["url"], {"Accept": "application/octet-stream"}, timeout=900) as r, open(path, "wb") as fh:
            total, done = int(r.headers.get("Content-Length") or asset.get("size") or 0), 0
            while True:
                part = r.read(1 << 18)
                if not part:
                    break
                fh.write(part)
                done += len(part)
                if tell:
                    tell(done, total)
        return path


def unpack(archive, dest):
    """Unpack a .zip or .tar.gz, refusing paths that leave dest."""
    os.makedirs(dest, exist_ok=True)
    base = os.path.realpath(dest)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if not os.path.realpath(os.path.join(dest, n)).startswith(base + os.sep):
                    raise UpdateError("unsafe path in %s: %s" % (os.path.basename(archive), n))
            z.extractall(dest)
            if not hostos.WINDOWS:      # zip keeps Unix permissions in external_attr; extractall drops them
                for info in z.infolist():
                    mode = (info.external_attr >> 16) & 0o777
                    if mode:
                        os.chmod(os.path.join(dest, info.filename), mode)
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                if not os.path.realpath(os.path.join(dest, m.name)).startswith(base + os.sep) or m.isdev():
                    raise UpdateError("unsafe entry in %s: %s" % (os.path.basename(archive), m.name))
            t.extractall(dest)
    return dest


# ---------------------------------------------------------------- check and apply
def state(root):
    cfg = read_json(os.path.join(root, "update.json"))
    cur = read_json(os.path.join(root, "version.json"))
    return cfg, cur


def updatable(root):
    """None when this folder takes updates, else why not."""
    if not (UPDATES_ENABLED or os.environ.get("GROMA_UPDATES") == "1"):
        return "updates are off"
    if os.path.exists(os.path.join(root, ".git")):
        return "development checkout"
    if hostos.STORE:
        return "the Microsoft Store updates GromaCAD"
    if not os.path.exists(os.path.join(root, "update.json")):
        return "no update.json"
    return None


def check(root, timeout=8):
    """{'current', 'latest', 'available', 'error'?}."""
    why = updatable(root)
    cfg, cur = state(root)
    out = {"current": (cur or {}).get("build"), "platform": platform_id(), "latest": None, "available": False}
    if why:
        out["disabled"] = why
        return out
    try:
        rel = Feed(cfg, timeout).latest()
    except UpdateError as e:
        out["error"] = str(e)
        return out
    out["latest"] = rel["build"]
    out["available"] = newer(rel["build"], out["current"])
    if out["available"]:
        try:                       # plugins the new version would turn off: shown in the same prompt
            import pluginupdates
            api = pluginupdates.release_plugin_api(Feed(cfg, timeout), rel)
            if api:
                out["plugin_api"] = api
                out["breaks"] = pluginupdates.broken_by(api)
        except Exception as e:     # never stop the app update check over this
            out["plugins_error"] = str(e)
    return out


def _replace_dir(src, dst, backups):
    """Move dst aside (remembered in backups for rollback) and put src in its place."""
    if os.path.exists(dst):
        old = dst + ".old-update"
        if os.path.exists(old):
            shutil.rmtree(old, ignore_errors=True)
        os.rename(dst, old)
        backups.append((dst, old))
    else:
        backups.append((dst, None))
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))


def _rollback(backups, log):
    for dst, old in reversed(backups):
        try:
            if os.path.exists(dst):
                shutil.rmtree(dst) if os.path.isdir(dst) else os.remove(dst)
            if old:
                os.rename(old, dst)
        except OSError as e:
            log("rollback of %s failed: %s" % (dst, e))


def swap_runtime(root, log):
    """Put a complete freecad.new in place of freecad. False when the running Python blocks it (Windows)."""
    new, cur, old = (os.path.join(root, n) for n in ("freecad.new", "freecad", "freecad.old"))
    if not os.path.exists(os.path.join(new, ".complete")):
        return True
    if hostos.WINDOWS and os.path.realpath(sys.executable).lower().startswith(os.path.realpath(cur).lower() + os.sep):
        return False
    if os.path.exists(old):
        shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(cur):
        os.rename(cur, old)
    try:
        os.rename(new, cur)
    except OSError:
        if os.path.exists(old):
            os.rename(old, cur)
        raise
    os.remove(os.path.join(cur, ".complete"))
    shutil.rmtree(old, ignore_errors=True)
    log("FreeCAD runtime replaced")
    return True


READY = "update-files"        # in the program folder: what fetch() downloaded


def fetch(root, tell=None):
    """Download what apply() will need while the engine still runs, so the window can show how far it is and stop it.
    tell(name, bytes so far, all of them)."""
    cfg, cur = state(root)
    feed = Feed(cfg, 8)
    rel, plat = feed.latest(), platform_id()
    folder = feed.ready = os.path.join(root, READY)
    if feed.folder:
        return
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    say = lambda what: (lambda done, total: tell(what, done, total)) if tell else None
    try:
        by_name = {a["name"]: a for a in rel["assets"]}
        app = next((a for n, a in sorted(by_name.items()) if n.startswith("GromaCAD-app-") and n.endswith(".zip")), None)
        if not app:
            full = next((a for n, a in by_name.items() if n.startswith("GromaCAD-") and "-%s." % plat in n), None)
            if full:
                feed.download(full, folder, say("Downloading GromaCAD"))
            return
        with zipfile.ZipFile(feed.download(app, folder, say("Downloading GromaCAD"))) as z:
            name = min((n for n in z.namelist() if n.split("/")[-1] == "version.json"), key=len, default=None)
            new = json.loads(z.read(name)) if name else {}
        rid = runtime_of(new, plat)
        have = os.path.exists(hostos.freecad_python_in(os.path.join(root, "freecad")) or os.path.join(root, "-none-"))
        system = (read_json(os.path.join(root, "setup.json")) or {}).get("engine") == "system" and not have
        if rid and not system and (runtime_of(cur, plat) != rid or not have):
            names = runtime_names(rid, plat)
            a = next((by_name[n] for n in names if n in by_name), None) or feed.find_older(names)
            if a:
                feed.download(a, folder, say("Downloading the new FreeCAD part"))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def apply(root, force=False, timeout=8):
    """Install the newest release. Returns {'updated', 'build', ...}; raises UpdateError."""
    log = log_to(root)
    why = updatable(root)
    if why:
        return {"updated": False, "reason": why}
    cfg, cur = state(root)
    feed = Feed(cfg, timeout)
    feed.ready = os.path.join(root, READY)
    rel = feed.latest()
    build, plat = rel["build"], platform_id()
    if not force and cur and not newer(build, cur.get("build")):
        swap_runtime(root, log)          # a runtime left staged by an earlier run
        return {"updated": False, "build": build, "reason": "up to date"}
    log("updating %s -> %s (%s)" % ((cur or {}).get("build"), build, plat))
    by_name = {a["name"]: a for a in rel["assets"]}
    tmp = tempfile.mkdtemp(prefix="groma-update-")
    backups = []
    try:
        app = next((a for n, a in sorted(by_name.items()) if n.startswith("GromaCAD-app-") and n.endswith(".zip")), None)
        full = None
        if app:
            app_dir = unpack(feed.download(app, tmp), os.path.join(tmp, "app"))
        else:                            # a release with only whole packages: take the program files from it
            full = next((a for n, a in by_name.items() if n.startswith("GromaCAD-") and "-%s." % plat in n), None)
            if not full:
                raise UpdateError("release %s has nothing for %s" % (build, plat))
            app_dir = os.path.join(unpack(feed.download(full, tmp), os.path.join(tmp, "full")), "GromaCAD")
        new_ver = read_json(os.path.join(app_dir, "version.json")) or {}
        rid = runtime_of(new_ver, plat)
        have_rt = os.path.exists(hostos.freecad_python_in(os.path.join(root, "freecad")) or os.path.join(root, "-none-"))
        # Setup (GromaCAD.iss) with "use the FreeCAD already installed": no runtime of our own
        system_fc = (read_json(os.path.join(root, "setup.json")) or {}).get("engine") == "system" and not have_rt
        if rid and not system_fc and (runtime_of(cur, plat) != rid or not have_rt or force):
            if full:
                rt_dir = os.path.join(app_dir, "freecad")
            else:
                names = runtime_names(rid, plat)
                a = next((by_name[n] for n in names if n in by_name), None) or feed.find_older(names)
                if not a:
                    raise UpdateError("release %s needs runtime %s but has no %s" % (build, rid, " / ".join(names)))
                rt_dir = os.path.join(unpack(feed.download(a, tmp), os.path.join(tmp, "rt")), "freecad")
            staged = os.path.join(root, "freecad.new")
            shutil.rmtree(staged, ignore_errors=True)
            shutil.copytree(rt_dir, staged, symlinks=True)
            open(os.path.join(staged, ".complete"), "w").close()
        # program folders as a whole, top-level files copied over; update.json stays, version.json goes last
        for d in PROGRAM_DIRS:
            if os.path.isdir(os.path.join(app_dir, d)):
                _replace_dir(os.path.join(app_dir, d), os.path.join(root, d), backups)
        for n in os.listdir(app_dir):
            p = os.path.join(app_dir, n)
            if os.path.isfile(p) and n not in KEEP_FILES:
                dst = os.path.join(root, n)
                if os.path.exists(dst):
                    shutil.copy2(dst, dst + ".old-update")
                    backups.append((dst, dst + ".old-update"))
                else:
                    backups.append((dst, None))
                shutil.copy2(p, dst)
        swapped = swap_runtime(root, log)
        shutil.copy2(os.path.join(app_dir, "version.json"), os.path.join(root, "version.json"))
    except Exception as e:
        _rollback(backups, log)
        shutil.rmtree(os.path.join(root, "freecad.new"), ignore_errors=True)
        log("update failed, previous version kept: %s" % e)
        raise UpdateError(str(e)) from e
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(feed.ready, ignore_errors=True)
    for _, old in backups:
        if old:
            shutil.rmtree(old, ignore_errors=True) if os.path.isdir(old) else os.remove(old)
    log("updated to %s" % build + ("" if swapped else " (new FreeCAD runtime is put in place at the next start)"))
    return {"updated": True, "build": build, "runtime_pending": not swapped}


# ---------------------------------------------------------------- command line
def wait_port_free(port, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        if not hostos.listening_pids(port):
            return True
        time.sleep(0.5)
    return False


def start_engine(root, port):
    py = hostos.freecad_python_in(os.path.join(root, "freecad")) or sys.executable
    env = dict(os.environ, GROMA_PORT=str(port), GROMA_ROOT=root, GROMA_RESTARTED="1")
    env.pop("GROMA_DEV", None)
    log = open(os.path.join(root, "engine.log"), "a")
    subprocess.Popen([py, os.path.join(root, "engine", "server.py"), "--idle-exit"], env=env, cwd=root, stdout=log,
                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, close_fds=True, **hostos.detached())


def main(argv=None):
    ap = argparse.ArgumentParser(description="GromaCAD updater")
    ap.add_argument("--root", default=default_root())
    ap.add_argument("--timeout", type=int, default=8)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("finish")
    p = sub.add_parser("apply")
    p.add_argument("--force", action="store_true")
    p.add_argument("--wait-port", type=int)
    p.add_argument("--restart", action="store_true")
    a = ap.parse_args(argv)
    root = os.path.abspath(a.root)
    if a.cmd == "check":
        print(json.dumps(check(root, a.timeout)))
        return 0
    if a.cmd == "finish":
        try:
            print(json.dumps({"swapped": swap_runtime(root, log_to(root))}))
        except OSError as e:
            log_to(root)("runtime swap failed: %s" % e)
            return 1
        return 0
    if a.wait_port and not wait_port_free(a.wait_port):
        log_to(root)("engine on port %d did not stop; update skipped" % a.wait_port)
        return 1
    code = 0
    try:
        print(json.dumps(apply(root, a.force, a.timeout)))
    except UpdateError as e:
        print(json.dumps({"updated": False, "error": str(e)}))
        code = 1
    if a.restart:
        start_engine(root, a.wait_port or int(os.environ.get("GROMA_PORT", "8765")))
    return code


if __name__ == "__main__":
    sys.exit(main())
