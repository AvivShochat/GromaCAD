"""Build a GromaCAD release from the working copy.

    python scripts/packaging/make_package.py <out_dir> [--platform P] [--runtime <built freecad dir>]
        [--known-runtime P=<id> ...] [--repo owner/name] [--build <id>]

Platforms: windows-x64 (default on Windows), linux-x64, macos-arm64, macos-x64 (default: this computer).
Writes to <out_dir>:
    GromaCAD-app-<build>.zip                  program files only (a few MB), the same for every platform:
                                              what an update downloads (engine/updater.py, scripts/update.ps1)
    GromaCAD-runtime-<rt>.zip                 Windows: the trimmed FreeCAD (scripts/packaging/build_runtime.py)
    GromaCAD-runtime-<platform>-<rt>.tar.gz   Linux / macOS: the same for that platform
    GromaCAD-<build>-<platform>.zip|.tar.gz   everything in one GromaCAD folder, to install on another computer
    install.ps1 / install.sh                  installer (also inside the full package)
    release.json                              build id, runtime ids, content hash, file names
version.json (inside the app zip) lists the runtime id of every platform the release has ("runtimes"), plus
"runtime" for Windows as before. One release can carry several platforms: build the app zip once, passing the
runtime ids built elsewhere with --known-runtime.
The program files are the git-tracked files plus untracked, non-ignored ones (so uncommitted work is
included), minus tests and the documents folder. Documents are never part of a release.
"""
import argparse, hashlib, io, json, os, subprocess, sys, tarfile, time, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_TOP = {"tests", "documents", "_to_delete", "exports", "sim-results", "freecad", ".github", "site"}   # .github: CI only; site: the web page
SKIP_FILES = {".gitignore", ".gitattributes", "Strata.vbs"}


def git(*a):
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def app_files():
    names = set(git("ls-files", "-z").split("\0")) | set(git("ls-files", "-z", "-o", "--exclude-standard").split("\0"))
    out = []
    for n in sorted(x for x in names if x):
        top = n.split("/")[0]
        if top in SKIP_TOP or n in SKIP_FILES or "__pycache__" in n or not os.path.isfile(os.path.join(ROOT, n)):
            continue
        out.append(n)
    return out


def runtime_id(fc_dir):
    """Names the runtime by its file list and sizes, so updates download it again only when it changed."""
    h = hashlib.sha256()
    for r, _, fs in sorted(os.walk(fc_dir)):
        if "__pycache__" in r:
            continue
        for f in sorted(fs):
            p = os.path.join(r, f)
            h.update(("%s:%d\n" % (os.path.relpath(p, fc_dir).replace("\\", "/"), os.lstat(p).st_size)).encode())
    return "fc-%s" % h.hexdigest()[:10]


def zip_dir(zf, src, arc_prefix):
    for r, ds, fs in os.walk(src):
        if "__pycache__" in r:
            continue
        # a symlinked folder is listed with the folders and not walked into: a tar keeps it as a link
        links = [d for d in ds if os.path.islink(os.path.join(r, d))] if isinstance(zf, Tar) else []
        for f in fs + links:
            p = os.path.join(r, f)
            zf.write(p, os.path.join(arc_prefix, os.path.relpath(p, src)))


def this_platform():
    import platform
    m = platform.machine().lower()
    arch = "arm64" if m in ("arm64", "aarch64") else "x64"
    return ("windows" if os.name == "nt" else "macos" if sys.platform == "darwin" else "linux") + "-" + arch


class Tar:
    """A .tar.gz writer with the zipfile calls used here; keeps symlinks and permissions (the Linux and macOS
    FreeCAD runtimes need both)."""

    def __init__(self, path):
        self.t = tarfile.open(path, "w:gz")

    def write(self, src, arc):
        self.t.add(src, arc, recursive=False)

    def writestr(self, arc, text):
        data = text.encode() if isinstance(text, str) else text
        ti = tarfile.TarInfo(arc)
        ti.size, ti.mode, ti.mtime = len(data), 0o644, int(time.time())
        self.t.addfile(ti, io.BytesIO(data))

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.t.close()


def archive(path):
    return zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) if path.endswith(".zip") else Tar(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--runtime", help="a folder built by build_runtime.py")
    ap.add_argument("--repo", default="AvivShochat/GromaCAD", help="public GitHub repo that holds the releases")
    ap.add_argument("--build", help="build id (default: last tag + date)")
    ap.add_argument("--platform", default=this_platform(), choices=["windows-x64", "linux-x64", "macos-arm64", "macos-x64"])
    ap.add_argument("--known-runtime", action="append", default=[], metavar="PLATFORM=ID",
                    help="runtime id of another platform in this release (built elsewhere)")
    a = ap.parse_args()
    plat = a.platform
    win = plat.startswith("windows")
    out = os.path.abspath(a.out)
    os.makedirs(out, exist_ok=True)

    files = app_files()
    h = hashlib.sha256()
    for n in files:
        h.update(n.encode() + b"\0" + open(os.path.join(ROOT, n), "rb").read())
    content = h.hexdigest()[:16]
    tag = git("describe", "--tags", "--abbrev=0").strip() or "v0"
    build = a.build or "%s-%s" % (tag, time.strftime("%Y%m%d-%H%M"))
    rt = runtime_id(a.runtime) if a.runtime else None
    runtimes = dict(kv.split("=", 1) for kv in a.known_runtime)
    if rt:
        runtimes[plat] = rt
    commit = git("rev-parse", "--short", "HEAD").strip()
    dirty = bool(git("status", "--porcelain").strip())
    version = {"build": build, "runtime": runtimes.get("windows-x64"), "runtimes": runtimes, "content": content,
               "commit": commit + ("+local" if dirty else ""), "date": time.strftime("%Y-%m-%d %H:%M")}
    meta = {"version.json": json.dumps(version, indent=1), "update.json": json.dumps({"repo": a.repo}, indent=1)}

    # the plugins once more inside engine/: copies from before plugins update themselves without the plugins folder
    # (engine/plugins.py restore_bundled puts it in place at the next start)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in files:
            if n.startswith("plugins/"):
                z.write(os.path.join(ROOT, n), n[len("plugins/"):])
    meta["engine/bundled-plugins.zip"] = buf.getvalue()

    app_zip = os.path.join(out, "GromaCAD-app-%s.zip" % build)
    with zipfile.ZipFile(app_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for n in files:
            z.write(os.path.join(ROOT, n), n)
        for k, v in meta.items():
            z.writestr(k, v)
    res = {"build": build, "platform": plat, "runtime": rt, "runtimes": runtimes, "content": content,
           "app_zip": os.path.basename(app_zip), "files": len(files)}

    installers = ["install.ps1", "Install GromaCAD.cmd"] if win else ["install.sh"]
    if a.runtime:
        ext = ".zip" if win else ".tar.gz"
        # the Windows runtime keeps its first name: installed copies' update.ps1 looks for exactly that
        rt_zip = os.path.join(out, ("GromaCAD-runtime-%s.zip" % rt) if win else ("GromaCAD-runtime-%s-%s%s" % (plat, rt, ext)))
        if not os.path.exists(rt_zip):
            with archive(rt_zip) as z:
                zip_dir(z, a.runtime, "freecad")
        full = os.path.join(out, "GromaCAD-%s-%s%s" % (build, plat, ext))
        with archive(full) as z:
            for n in files:
                z.write(os.path.join(ROOT, n), "GromaCAD/" + n)
            for k, v in meta.items():
                z.writestr("GromaCAD/" + k, v)
            for n in installers:
                z.write(os.path.join(HERE, n), "GromaCAD/" + n)
            zip_dir(z, a.runtime, "GromaCAD/freecad")
        res.update(runtime_zip=os.path.basename(rt_zip), full_zip=os.path.basename(full),
                   runtime_zips={plat: os.path.basename(rt_zip)}, full_zips={plat: os.path.basename(full)})
    for n in installers[:1]:
        with open(os.path.join(out, n), "wb") as f:
            f.write(open(os.path.join(HERE, n), "rb").read())
    json.dump(res, open(os.path.join(out, "release.json"), "w"), indent=1)
    print(json.dumps(res))


if __name__ == "__main__":
    main()
