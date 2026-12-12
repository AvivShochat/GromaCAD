"""Build a GromaCAD release from the working copy.

    python scripts/packaging/make_package.py <out_dir> [--runtime <built freecad dir>] [--repo owner/name]

Writes to <out_dir>:
    GromaCAD-app-<build>.zip        program files only (a few MB): what an update downloads
    GromaCAD-runtime-<rt>.zip       the trimmed FreeCAD (scripts/packaging/build_runtime.py)
    GromaCAD-<build>-windows.zip    everything in one GromaCAD folder, to copy to another PC and install
    install.ps1                     installer (also inside the full zip)
    release.json                    build id, runtime id, content hash, file names
The program files are the git-tracked files plus untracked, non-ignored ones (so uncommitted work is
included), minus tests and the documents folder. Documents are never part of a release.
"""
import argparse, hashlib, json, os, subprocess, sys, time, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_TOP = {"tests", "documents", "_to_delete", "exports", "sim-results", "freecad"}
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
            h.update(("%s:%d\n" % (os.path.relpath(p, fc_dir).replace("\\", "/"), os.path.getsize(p))).encode())
    return "fc-%s" % h.hexdigest()[:10]


def zip_dir(zf, src, arc_prefix):
    for r, _, fs in os.walk(src):
        for f in fs:
            if "__pycache__" in r:
                continue
            p = os.path.join(r, f)
            zf.write(p, os.path.join(arc_prefix, os.path.relpath(p, src)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--runtime", help="a folder built by build_runtime.py")
    ap.add_argument("--repo", default="AvivShochat/GromaCAD")
    ap.add_argument("--build", help="build id (default: last tag + date)")
    a = ap.parse_args()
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
    commit = git("rev-parse", "--short", "HEAD").strip()
    dirty = bool(git("status", "--porcelain").strip())
    version = {"build": build, "runtime": rt, "content": content, "commit": commit + ("+local" if dirty else ""),
               "date": time.strftime("%Y-%m-%d %H:%M")}
    meta = {"version.json": json.dumps(version, indent=1), "update.json": json.dumps({"repo": a.repo}, indent=1)}

    app_zip = os.path.join(out, "GromaCAD-app-%s.zip" % build)
    with zipfile.ZipFile(app_zip, "w", zipfile.ZIP_DEFLATED) as z:
        for n in files:
            z.write(os.path.join(ROOT, n), n)
        for k, v in meta.items():
            z.writestr(k, v)
    res = {"build": build, "runtime": rt, "content": content, "app_zip": os.path.basename(app_zip), "files": len(files)}

    if a.runtime:
        rt_zip = os.path.join(out, "GromaCAD-runtime-%s.zip" % rt)
        if not os.path.exists(rt_zip):
            with zipfile.ZipFile(rt_zip, "w", zipfile.ZIP_DEFLATED) as z:
                zip_dir(z, a.runtime, "freecad")
        full = os.path.join(out, "GromaCAD-%s-windows.zip" % build)
        with zipfile.ZipFile(full, "w", zipfile.ZIP_DEFLATED) as z:
            for n in files:
                z.write(os.path.join(ROOT, n), "GromaCAD/" + n)
            for k, v in meta.items():
                z.writestr("GromaCAD/" + k, v)
            z.write(os.path.join(HERE, "install.ps1"), "GromaCAD/install.ps1")
            z.write(os.path.join(HERE, "Install GromaCAD.cmd"), "GromaCAD/Install GromaCAD.cmd")
            zip_dir(z, a.runtime, "GromaCAD/freecad")
        res.update(runtime_zip=os.path.basename(rt_zip), full_zip=os.path.basename(full))
    with open(os.path.join(out, "install.ps1"), "wb") as f:
        f.write(open(os.path.join(HERE, "install.ps1"), "rb").read())
    json.dump(res, open(os.path.join(out, "release.json"), "w"), indent=1)
    print(json.dumps(res))


if __name__ == "__main__":
    main()
