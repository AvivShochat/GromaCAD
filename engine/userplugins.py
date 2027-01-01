"""Plugins other people made: the user's OK, installing from a file, turning on and off, and updates.

A plugin that did not come from the official source has the same powers as an official one, so nothing of it runs before
the user said yes to a warning in the window. The yes is stored for exactly these files: {"allowed": {id: [{"hash",
"version", "at"}]}} in <config dir>/plugins.json, where "hash" covers every file of the plugin. Changed files ask again.

Every way in ends at the same warning:
    a file        upload() unpacks and checks it, review() describes it, accept() after the user's click
    the folder    a plugin put into <config dir>/plugins by hand: review(), accept()
    an update     start_update() downloads what the "updates" address in the manifest offers, then as with a file
Changes to files take effect when the engine restarts (apply_pending(), before plugins load): a running plugin's files
can't be replaced on Windows.

On disk, in <config dir>/plugin-installs:
    incoming/<id>/    unpacked and checked, waiting for the user's answer; incoming/<id>.json says where it came from
    ready/<id>/       accepted, swapped in at the next start; ready/<id>.json = {"action": install | rollback | remove}
    previous/<id>/    the version before the last change
    removed/          plugins that were removed, and folders made or edited by hand that an install replaced (never deleted)
    installed.json    {id: hash} what this module installed, to tell it from a folder someone works in

The update file ("updates" in plugin.json, an https address; scripts/pack_plugin.py makes one):
    {"id", "version", "api", "file": "<zip, relative to this file>", "sha256", "changelog"}
Only the plugin's author vouches for it, which is why every update shows the warning again.
"""
import hashlib
import json
import os
import re
import shutil
import ssl
import stat
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import plugins  # noqa: E402
from usererror import UserError  # noqa: E402

MAX_ZIP = 300 << 20            # bytes, packed
MAX_UNPACKED = 1 << 30
MAX_FILES = 20000
KEEP_ALLOWED = 5               # accepted versions remembered per plugin, so going back does not ask again
LOCK = threading.RLock()
FAILED = []                    # accepted changes this start could not carry out, for the Plugins window


class PluginProblem(UserError):
    """Something the user can act on: a file that is not a plugin, an update server that does not answer."""


# ---------------------------------------------------------------- what the user chose (<config dir>/plugins.json)
def _choices_file():
    return os.path.join(plugins._user_base(), "plugins.json")


def choices():
    try:
        with open(_choices_file(), encoding="utf-8") as fh:
            c = json.load(fh)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(path + ".tmp", path)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _set_enabled(pid, on):
    with LOCK:
        c = choices()
        off = [x for x in c.get("disabled") or [] if x != pid]
        if not on:
            off.append(pid)
        c["disabled"] = off
        if isinstance(c.get("stopped"), dict):
            c["stopped"].pop(pid, None)
        _write_json(_choices_file(), c)


def stop_plugin(pid, why):
    """GromaCAD turns a plugin off by itself, and says why in the Plugins list. Turning it on again tries it again."""
    with LOCK:
        _set_enabled(pid, False)
        c = choices()
        c["stopped"] = dict(c.get("stopped") or {}, **{pid: why})
        _write_json(_choices_file(), c)


def _allow(pid, digest, version):
    with LOCK:
        c = choices()
        al = c["allowed"] = c.get("allowed") if isinstance(c.get("allowed"), dict) else {}
        mine = [a for a in al.get(pid) or [] if a.get("hash") != digest]
        al[pid] = (mine + [{"hash": digest, "version": version, "at": time.strftime("%Y-%m-%d %H:%M:%S")}])[-KEEP_ALLOWED:]
        _write_json(_choices_file(), c)


def _forget(pid):
    with LOCK:
        c = choices()
        c["disabled"] = [x for x in c.get("disabled") or [] if x != pid]
        if isinstance(c.get("allowed"), dict):
            c["allowed"].pop(pid, None)
        _write_json(_choices_file(), c)


def _allowed(pid):
    al = choices().get("allowed")
    return [a for a in (al.get(pid) if isinstance(al, dict) else None) or [] if isinstance(a, dict)]


# ---------------------------------------------------------------- the files a yes covers
def content_hash(path):
    """One hash over every file of a plugin folder: names and contents. Python's own __pycache__ is left out (accept()
    empties it, so nothing can hide there). Links to folders are refused: what is behind them could change unseen."""
    h = hashlib.sha256()
    files = []
    for d, dirs, names in os.walk(path):
        for x in dirs:
            if os.path.islink(os.path.join(d, x)):
                raise PluginProblem("it holds a link to another folder (%s), which can't be checked" % x)
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        files += [os.path.join(d, n) for n in names]
    for full in sorted(files, key=lambda f: os.path.relpath(f, path).replace(os.sep, "/")):
        if not stat.S_ISREG(os.stat(full).st_mode):
            raise PluginProblem("it holds something that is not a file (%s)" % os.path.basename(full))
        rel = os.path.relpath(full, path).replace(os.sep, "/").encode("utf-8", "surrogateescape")
        one = hashlib.sha256()
        with open(full, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                one.update(chunk)
        h.update(b"%d:%s:" % (len(rel), rel) + one.digest())
    return h.hexdigest()


def _drop_pycache(path):
    for d, dirs, _ in os.walk(path):
        for x in [x for x in dirs if x == "__pycache__"]:
            shutil.rmtree(os.path.join(d, x), ignore_errors=True)
            dirs.remove(x)


def refusal(info):
    """Why this plugin (not official, otherwise fine) may not run, or None. Sets info.needs_ok to "new" or "changed"."""
    try:
        digest = content_hash(info.path)
    except (OSError, PluginProblem) as e:
        return "can't be checked: %s" % e
    ok = _allowed(info.id)
    if any(a.get("hash") == digest for a in ok):
        return None
    info.needs_ok = "changed" if ok else "new"
    return "its files changed since you allowed it, so it needs your OK again" if ok else \
        "needs your OK to run (it did not come from GromaCAD)"


# ---------------------------------------------------------------- folders
def home():
    return os.path.join(plugins._user_base(), "plugin-installs")


def _p(*parts):
    return os.path.join(home(), *parts)


def _clear(stage, pid):
    shutil.rmtree(_p(stage, pid), ignore_errors=True)
    try:
        os.remove(_p(stage, pid + ".json"))
    except OSError:
        pass


def _stage_list(stage):
    try:
        names = sorted(os.listdir(_p(stage)))
    except OSError:
        return {}
    return {n[:-5]: _read_json(_p(stage, n)) for n in names if n.endswith(".json") and plugins.ID_RE.match(n[:-5])}


def pending():
    """{id: {"action", "version"}} accepted changes waiting for the engine to restart."""
    return _stage_list("ready")


def _read_plugin(path):
    """The manifest of a plugin folder whose name may not be its id yet (an unpacked file). -> PluginInfo."""
    m = _read_json(os.path.join(path, "plugin.json"))
    info = plugins.PluginInfo(path, False)
    pid = m.get("id")
    if isinstance(pid, str) and plugins.ID_RE.match(pid) and os.path.basename(path) != pid:
        dest = os.path.join(os.path.dirname(path), pid)
        os.rename(path, dest)
        info = plugins.PluginInfo(dest, False)
    try:
        plugins.read_manifest(info)
    except (plugins.PluginError, OSError) as e:
        raise PluginProblem("The plugin.json in it is not right: %s" % e)
    return info


def _installed_info(pid):
    path = os.path.join(plugins.user_dir(), pid)
    if not plugins.ID_RE.match(str(pid)) or not os.path.isfile(os.path.join(path, "plugin.json")):
        return None
    info = plugins.PluginInfo(path, False)
    try:
        plugins.read_manifest(info)
    except (plugins.PluginError, OSError):
        return None
    return info


def _official(pid):
    return pid in plugins.OFFICIAL_CATALOG or any(i.official and i.id == pid for i in plugins.PLUGINS.values())


# ---------------------------------------------------------------- a plugin file -> incoming
def _unpack(zpath, dest, step=None, stopped=lambda: False):
    """Unpack a plugin zip. Its plugin.json is at the top, or in the one folder at the top (as in a zip of a folder, or
    GitHub's Download ZIP). -> the folder that holds plugin.json."""
    try:
        with zipfile.ZipFile(zpath) as z:
            items = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")
                     and "__pycache__" not in i.filename.split("/") and not i.filename.endswith("/.DS_Store")]
            if len(items) > MAX_FILES or sum(i.file_size for i in items) > MAX_UNPACKED:
                raise PluginProblem("This file is too big for a plugin.")
            names = [i.filename for i in items]
            tops = {n.split("/", 1)[0] for n in names}
            top = "" if "plugin.json" in names else next((t + "/" for t in tops if len(tops) == 1 and t + "/plugin.json" in names), None)
            if top is None:
                raise PluginProblem("This is not a GromaCAD plugin: there is no plugin.json in it.")
            base = os.path.realpath(dest)
            os.makedirs(dest, exist_ok=True)
            total, done = sum(i.file_size for i in items) or 1, 0
            for i in items:
                parts = i.filename.split("/")
                if "\\" in i.filename or ":" in i.filename or ".." in parts or i.filename.startswith("/") or \
                        not os.path.realpath(os.path.join(dest, *parts)).startswith(base + os.sep) or stat.S_ISLNK(i.external_attr >> 16):
                    raise PluginProblem("This file is not safe to open: it would write outside its own folder (%s)." % i.filename[:80])
                full = os.path.join(dest, *parts)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with z.open(i) as src, open(full, "wb") as out:
                    left = i.file_size                  # never more than the file says, whatever is packed in it
                    while left > 0:
                        chunk = src.read(min(1 << 20, left))
                        if not chunk:
                            break
                        out.write(chunk)
                        left -= len(chunk)
                        done += len(chunk)
                        if stopped():
                            raise PluginProblem("Stopped.")
                        if step:
                            step(done / total)
            return os.path.join(dest, top.rstrip("/")) if top else dest
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as e:
        if isinstance(e, PluginProblem):
            raise
        raise PluginProblem("This file can't be opened as a zip: %s" % e)


def _take_in(zpath, source, want=None, changelog="", step=None, stopped=lambda: False):
    """Unpack and check a plugin file, and keep it in incoming/ until the user answers. want: what an update promised
    ({"id", "version"}). -> the plugin's id."""
    work = _p("incoming", ".work-%d-%d" % (os.getpid(), threading.get_ident()))
    shutil.rmtree(work, ignore_errors=True)
    try:
        info = _read_plugin(_unpack(zpath, os.path.join(work, "x", "unpacked"), step, stopped))
        pid = info.id
        if _official(pid):
            raise PluginProblem("“%s” is the id of a plugin that comes with GromaCAD. Ask its author to pick another id." % pid)
        if want and (pid != want["id"] or info.version != want["version"]):
            raise PluginProblem("The download holds %s %s, not the %s %s that was offered." % (pid, info.version, want["id"], want["version"]))
        if not plugins.satisfies(plugins.PLUGIN_API_VERSION, info.api):
            raise PluginProblem("%s %s was made for plugin API %s, and this GromaCAD has %s. Look for another version of it, or update GromaCAD."
                                % (clean(info.name), info.version, info.api, plugins.PLUGIN_API_VERSION))
        digest = content_hash(info.path)
        with LOCK:
            if stopped():
                raise PluginProblem("Stopped.")
            _clear("incoming", pid)
            os.rename(info.path, _p("incoming", pid))
            _write_json(_p("incoming", pid + ".json"), {"source": source, "hash": digest, "changelog": str(changelog or "")[:4000]})
        return pid
    except OSError as e:
        raise PluginProblem("The plugin could not be unpacked: %s" % e)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def add_file(path, source=None):
    """A plugin zip on this computer. -> review()."""
    try:
        if os.path.getsize(path) > MAX_ZIP:
            raise PluginProblem("This file is too big for a plugin.")
    except OSError as e:
        raise PluginProblem("This file can't be read: %s" % e)
    return review(_take_in(path, source or os.path.basename(path)))


def upload(name, data):
    """A plugin zip sent by the window. -> review()."""
    if len(data) > MAX_ZIP:
        raise PluginProblem("This file is too big for a plugin.")
    os.makedirs(_p("incoming"), exist_ok=True)
    tmp = _p("incoming", ".upload-%d.zip" % threading.get_ident())
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        return add_file(tmp, clean(os.path.basename(name or "")) or "a file")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


# ---------------------------------------------------------------- the warning, and the answer
def clean(s, n=80):
    """Text from a plugin for the warning: one line, no invisible or direction-changing characters, not too long."""
    s = "".join(c if c.isprintable() else " " for c in str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def _host(url):
    return urllib.parse.urlsplit(url or "").hostname or ""


def review(pid):
    """Everything the warning shows about a plugin that waits for an answer: what came in, else what is in the folder."""
    came = _stage_list("incoming").get(pid) if plugins.ID_RE.match(str(pid)) else None
    cur = _installed_info(pid)
    if came and os.path.isdir(_p("incoming", pid)):
        info = plugins.PluginInfo(_p("incoming", pid), False)
        try:
            plugins.read_manifest(info)
        except (plugins.PluginError, OSError) as e:
            raise PluginProblem("The plugin.json in it is not right: %s" % e)
    elif cur:
        info, came = cur, None
    else:
        raise PluginProblem("There is no plugin “%s” waiting for your answer." % clean(pid))
    try:
        digest = content_hash(info.path)
    except OSError as e:
        raise PluginProblem("The plugin's files can't be read: %s" % e)
    size = count = 0
    for d, dirs, names in os.walk(info.path):
        dirs[:] = [x for x in dirs if x != "__pycache__"]
        count += len(names)
        size += sum(os.path.getsize(os.path.join(d, n)) for n in names)
    missing = [d for d in info.requires if not any(i.id == d and not i.error for i in plugins.PLUGINS.values())]
    out = {"id": info.id, "name": clean(info.name), "version": clean(info.version, 40), "description": clean(info.description, 400),
           "author": clean(info.author), "homepage": info.homepage, "updates_from": _host(info.updates),
           "permissions": info.permissions, "hash": digest, "files": count, "bytes": size,
           "source": came["source"] if came else "the plugins folder", "incoming": bool(came), "missing": missing,
           "changelog": (came or {}).get("changelog") or "", "changed": bool(not came and _allowed(pid))}
    if came and cur:
        out["replaces"] = clean(cur.version, 40)
        out["older"] = plugins.parse_version(info.version) < plugins.parse_version(cur.version)
        out["new_permissions"] = [p for p in info.permissions if p not in cur.permissions]
        if _host(info.updates) != _host(cur.updates):
            out["updates_moved"] = True
    return out


def accept(pid, digest):
    """The user read the warning and said yes to exactly these files. They run after the next engine start."""
    with LOCK:
        r = review(pid)
        if not digest or r["hash"] != digest:
            raise PluginProblem("The plugin's files changed while you were reading. Look at it again.")
        if r["incoming"]:
            _clear("ready", pid)
            os.makedirs(_p("ready"), exist_ok=True)
            os.rename(_p("incoming", pid), _p("ready", pid))
            _clear("incoming", pid)
            _write_json(_p("ready", pid + ".json"), {"action": "install", "version": r["version"], "name": r["name"], "hash": digest})
        else:
            _drop_pycache(os.path.join(plugins.user_dir(), pid))
        _allow(pid, digest, r["version"])
        _set_enabled(pid, True)
    return {"ok": True, "id": pid, "name": r["name"], "version": r["version"], "restart": True}


def decline(pid):
    """Don't run: what came in is thrown away. A plugin in the folder stays where it is and does not run."""
    if plugins.ID_RE.match(str(pid)):
        with LOCK:
            _clear("incoming", pid)
    return {"ok": True}


# ---------------------------------------------------------------- on, off, back, remove
def _known(pid):
    i = plugins.PLUGINS.get(pid)
    if i is None and not _installed_info(pid) and pid not in pending():
        raise PluginProblem("There is no plugin “%s”." % clean(pid))
    return i


def set_enabled(pid, on):
    i = _known(pid)
    if on and not (i and i.official):
        info = _installed_info(pid)
        if info and pid not in pending() and refusal(info):
            return {"ok": False, "needs_ok": True, "id": pid}        # the window shows the warning
    _set_enabled(pid, on)
    return {"ok": True, "id": pid}


def rollback(pid):
    m = _read_json(_p("previous", pid, "plugin.json")) if plugins.ID_RE.match(str(pid)) else {}
    if not m.get("version"):
        raise PluginProblem("There is no earlier version to go back to.")
    with LOCK:
        _clear("ready", pid)
        _write_json(_p("ready", pid + ".json"), {"action": "rollback", "version": str(m["version"]), "name": clean(m.get("name") or pid)})
    return {"ok": True, "id": pid, "restart": True}


def remove(pid):
    """Take a plugin out at the next start. Its folder is kept in removed/: it may be the only copy of someone's work."""
    i = _known(pid)
    if i and i.official:
        raise PluginProblem("%s comes with GromaCAD. You can turn it off." % i.name)
    with LOCK:
        _clear("ready", pid)
        _clear("incoming", pid)
        info = _installed_info(pid)
        if info is None:                        # accepted but never started: nothing else to undo
            _forget(pid)
            return {"ok": True, "id": pid}
        _write_json(_p("ready", pid + ".json"), {"action": "remove", "version": info.version, "name": clean(info.name)})
    return {"ok": True, "id": pid, "restart": True, "kept_in": _p("removed")}


def cancel(pid):
    if plugins.ID_RE.match(str(pid)):
        with LOCK:
            _clear("ready", pid)
    return {"ok": True}


def _keep_in_removed(src, pid, copy=False):
    m = _read_json(os.path.join(src, "plugin.json"))
    name = "%s-%s-%s" % (pid, re.sub(r"[^\w.-]", "_", str(m.get("version") or "0"))[:30], time.strftime("%Y%m%d-%H%M%S"))
    dest, n = _p("removed", name), 1
    while os.path.exists(dest):
        n += 1
        dest = _p("removed", "%s-%d" % (name, n))
    os.makedirs(_p("removed"), exist_ok=True)
    if copy:
        shutil.copytree(src, dest, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
    else:
        shutil.move(src, dest)


def _swap(src, dst):
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)


def apply_pending():
    """At engine start, before plugins load. A change that fails leaves the plugin as it was. -> [(id, action, ok, text)]."""
    done = []
    for pid, job in pending().items():
        act = job.get("action")
        cur, prev, new = os.path.join(plugins.user_dir(), pid), _p("previous", pid), _p("ready", pid)
        marks = _read_json(_p("installed.json"))
        try:
            if act == "install":
                if content_hash(new) != job.get("hash"):
                    raise PluginProblem("the files changed after you allowed them")
                if os.path.isdir(cur):
                    if os.path.islink(cur):
                        raise PluginProblem("the plugin's folder is a link to somewhere else; take it out first")
                    if marks.get(pid) != content_hash(cur):      # made or edited by hand: keep a copy for good
                        _keep_in_removed(cur, pid, copy=True)
                    _swap(cur, prev)
                try:
                    _swap(new, cur)
                except OSError:
                    if os.path.isdir(prev) and not os.path.isdir(cur):
                        shutil.move(prev, cur)
                    raise
                marks[pid] = job.get("hash")
            elif act == "rollback":
                if not os.path.isdir(prev):
                    raise PluginProblem("no earlier version")
                tmp = _p("ready", pid + ".swap")
                shutil.rmtree(tmp, ignore_errors=True)
                if os.path.isdir(cur):
                    shutil.move(cur, tmp)
                _swap(prev, cur)
                if os.path.isdir(tmp):
                    shutil.move(tmp, prev)
                marks[pid] = content_hash(cur)
            elif act == "remove":
                if os.path.islink(cur):
                    os.remove(cur)
                elif os.path.isdir(cur):
                    _keep_in_removed(cur, pid)
                shutil.rmtree(prev, ignore_errors=True)
                marks.pop(pid, None)
                _forget(pid)
            else:
                raise PluginProblem("unknown action %r" % act)
            _write_json(_p("installed.json"), marks)
            done.append((pid, act, True, job.get("version") or ""))
        except (OSError, PluginProblem) as e:
            done.append((pid, act, False, str(e)))
            FAILED.append("%s was left as it was: %s" % (job.get("name") or pid, e))
        _clear("ready", pid)
    return done


# ---------------------------------------------------------------- the list for the window and for agents
def listing():
    """Every plugin with what will change at the next start: {"plugins": [...], "waiting": [...], "restart": bool, "failed": [...]}."""
    pend, came = pending(), _stage_list("incoming")
    off = plugins._disabled_ids()
    rows, restart, seen = [], bool(pend), set()
    for i in plugins.PLUGINS.values():
        r = i.as_json()
        seen.add(i.id)
        r["duplicate"] = i.duplicate
        r["pending"] = None if i.duplicate else pend.get(i.id)
        r["previous"] = None if i.official or i.duplicate else clean(_read_json(_p("previous", i.id, "plugin.json")).get("version"), 40) or None
        r["on"] = i.id not in off
        if i.needs_ok and not i.duplicate and not refusal(i):
            r["needs_ok"] = None
            r["accepted"] = True
            restart = True
        if not i.duplicate and r["on"] != i.enabled and not (r["on"] and i.needs_ok):
            restart = True
        for k in ("name", "author"):
            r[k] = clean(r[k])
        rows.append(r)
    for pid, job in pend.items():
        if pid not in seen:
            rows.append({"id": pid, "name": job.get("name") or pid, "version": job.get("version"), "official": False, "loaded": False,
                         "enabled": True, "on": pid not in off, "error": None, "pending": job, "description": "", "source": "user"})
    waiting = []
    for pid, c in came.items():
        m = _read_json(_p("incoming", pid, "plugin.json"))
        if m:
            waiting.append({"id": pid, "name": clean(m.get("name") or pid), "version": clean(m.get("version"), 40), "source": c.get("source")})
    return {"plugins": rows, "waiting": waiting, "restart": restart, "failed": FAILED}


# ---------------------------------------------------------------- updates from the address in the manifest
def _url_ok(url):
    u = urllib.parse.urlsplit(url)
    if u.scheme == "https" and u.hostname:
        return True
    return bool(os.environ.get("GROMA_DEV")) and u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")     # tests


class _OnlyHttps(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _url_ok(newurl):
            raise PluginProblem("The update address sends on to one that is not https.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, timeout):
    if not _url_ok(url):
        raise PluginProblem("The update address must start with https://")
    op = urllib.request.build_opener(_OnlyHttps(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    try:
        return op.open(urllib.request.Request(url, headers={"User-Agent": "GromaCAD"}), timeout=timeout)
    except urllib.error.HTTPError as e:
        raise PluginProblem("%s answered with an error (HTTP %s)." % (_host(url), e.code))
    except (OSError, ValueError) as e:
        raise PluginProblem("%s could not be reached: %s" % (_host(url), getattr(e, "reason", e)))


def _offer(info, timeout=8):
    """What the plugin's update file offers. -> {"version", "api", "url", "sha256", "changelog"}."""
    with _open(info.updates, timeout) as r:
        try:
            d = json.loads(r.read(1 << 20).decode("utf-8-sig"))
        except (ValueError, OSError) as e:
            raise PluginProblem("The update file at %s can't be read: %s" % (_host(info.updates), e))
    try:
        if d.get("id") != info.id:
            raise PluginProblem("The update file at %s is for another plugin (%s)." % (_host(info.updates), clean(d.get("id"))))
        ver, api = str(d["version"]), str(d.get("api") or "")
        plugins.parse_version(ver)
        if not api or not plugins.valid_range(api) or not re.fullmatch(r"[0-9a-fA-F]{64}", str(d["sha256"])):
            raise ValueError("api or sha256")
        url = urllib.parse.urljoin(info.updates, str(d["file"]))
        if not _url_ok(url):
            raise ValueError("the file address is not https")
    except PluginProblem:
        raise
    except (KeyError, ValueError, TypeError, AttributeError, plugins.PluginError) as e:
        raise PluginProblem("The update file at %s is not complete: %s" % (_host(info.updates), e))
    return {"version": ver, "api": api, "url": url, "sha256": str(d["sha256"]).lower(), "changelog": str(d.get("changelog") or "")[:4000]}


def _updatable(pid):
    info = _installed_info(pid)
    if not info:
        raise PluginProblem("There is no plugin “%s”." % clean(pid))
    if refusal(info):
        raise PluginProblem("%s needs your OK first." % clean(info.name))     # its address is not asked before that either
    if not info.updates:
        raise PluginProblem("%s does not say where its updates are. Add a newer file of it yourself." % clean(info.name))
    return info


def check_update(pid):
    """One plugin, so the Updates page can fill in row by row."""
    info = _updatable(pid)
    o = _offer(info)
    newer = plugins.parse_version(o["version"]) > plugins.parse_version(info.version)
    fits = plugins.satisfies(plugins.PLUGIN_API_VERSION, o["api"])
    return {"id": pid, "installed": info.version, "latest": clean(o["version"], 40), "available": newer and fits, "changelog": o["changelog"],
            "host": _host(info.updates),
            "reason": "%s %s needs plugin API %s; this GromaCAD has %s (update GromaCAD first)"
                      % (clean(info.name), clean(o["version"], 40), o["api"], plugins.PLUGIN_API_VERSION) if newer and not fits else None}


JOBS = {}        # job id -> {"state": running | done | error | stopped, "stage", "progress", "bytes", "total", ...}


def start_update(pid):
    """Download an update in the background; its result is the review() the user has to say yes to."""
    info = _updatable(pid)
    for k in [k for k, v in JOBS.items() if v["state"] != "running"][:-20]:
        JOBS.pop(k, None)
    jid = "pu%x" % time.time_ns()
    job = JOBS[jid] = {"id": jid, "plugin": pid, "state": "running", "stage": "Asking %s" % _host(info.updates), "progress": None}

    def stopped():
        return job["state"] != "running"

    def run():
        tmp = _p("incoming", ".download-%s.zip" % jid)
        try:
            o = _offer(info)
            if plugins.parse_version(o["version"]) <= plugins.parse_version(info.version):
                raise PluginProblem("%s is up to date." % clean(info.name))
            os.makedirs(_p("incoming"), exist_ok=True)
            h, got = hashlib.sha256(), 0
            with _open(o["url"], 20) as r, open(tmp, "wb") as fh:
                size = r.headers.get("Content-Length") or ""
                total = int(size) if size.isdigit() else None
                job.update(stage="Downloading", total=total, bytes=0)
                while not stopped():
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > MAX_ZIP:
                        raise PluginProblem("The download is too big for a plugin.")
                    h.update(chunk)
                    fh.write(chunk)
                    job.update(bytes=got, progress=min(1, got / total) if total else None)
            if stopped():
                return
            if h.hexdigest() != o["sha256"]:
                raise PluginProblem("The download is damaged or not the file the update describes. Nothing was changed.")
            job.update(stage="Unpacking", progress=0, bytes=None, total=None)
            _take_in(tmp, _host(o["url"]), {"id": pid, "version": o["version"]}, o["changelog"],
                     lambda p: job.update(progress=p), stopped)
            r = review(pid)
            with LOCK:
                if not stopped():
                    job.update(state="done", result=r)
                    return
            decline(pid)
        except Exception as e:  # noqa: BLE001   the job carries every failure to the window
            if not stopped():
                job.update(state="error", error=str(e) if isinstance(e, UserError) else "The download stopped: %s" % e)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    threading.Thread(target=run, daemon=True, name="plugin-update").start()
    return {"job": jid}


def job_status(jid):
    j = JOBS.get(jid)
    if not j:
        raise PluginProblem("There is no such download.")
    return dict(j)


def stop_job(jid):
    j = JOBS.get(jid)
    if j:
        with LOCK:
            if j["state"] == "running":
                j["state"] = "stopped"
    return {"ok": True}
