"""Build the trimmed FreeCAD runtime for Linux (and, with the macOS hooks filled in, macOS) from a full FreeCAD.

What goes in:
  * every file the engine loaded in a traced run (runtime-files-<os>.txt, made from scripts/trace_runtime.py
    output with --from-trace): FreeCAD's modules and shared libraries, the Python modules it imported
  * FreeCAD's Python with its whole standard library (no tests / GUI toolkits) and its compiled modules,
    the whole site-packages packages the engine uses (numpy, scipy ...), certificates for HTTPS downloads
  * FreeCAD's material cards (DATA)
  * gmsh and CalculiX (ccx) for strength simulations
  * every shared library those need from the FreeCAD folder (ldd closure); system libraries (glibc) are not copied
Symlinks are kept as symlinks.

    python build_runtime_posix.py <out_dir> --freecad <FreeCAD usr folder>     build
    python build_runtime_posix.py --from-trace trace.json [trace2.json ...] --freecad <dir>   (re)write the file list
For a Linux AppImage: <AppImage> --appimage-extract, then --freecad squashfs-root/usr.
"""
import argparse, json, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
OS = "macos" if sys.platform == "darwin" else "linux"
LIST = os.path.join(HERE, "runtime-files-%s.txt" % OS)
EXTRA_PACKAGES = ["numpy", "numpy.libs", "scipy", "scipy.libs"]   # copied whole: generative parts use scipy
PROGRAMS = ["bin/gmsh", "bin/ccx"]                                 # simulation tools the engine starts
# FreeCAD's material cards, copied whole: data files no trace of loaded code shows. Without them a document can't hold a
# shape ("Material not found"), and a coloured STEP file came in grey. FreeCAD reads them from its share folder.
DATA = ["share/Mod/Material/Resources", "Mod/Material/Resources"]
STDLIB_SKIP = {"site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3",
               "__pycache__", "unittest/test"}
SKIP_SUFFIX = (".a", ".pyc", ".pyo")


def rel_of(path, fc):
    p = os.path.realpath(path)
    r = os.path.realpath(fc)
    return os.path.relpath(p, r) if p.startswith(r + os.sep) else None


def from_trace(traces, fc):
    rels = set()
    for t in traces:
        d = json.load(open(t, encoding="utf-8"))
        for p in d["modules"] + d["libraries"] + [d["executable"]]:
            r = rel_of(p, fc)
            if r and "/site-packages/" not in "/" + r and not r.startswith("lib/python3"):
                rels.add(r)                     # the stdlib and site-packages are taken whole below
            elif r and "/site-packages/" in r:
                top = r.split("/site-packages/", 1)
                pkg = top[1].split("/")[0]
                rels.add("%s/site-packages/%s" % (top[0], pkg))     # a whole package (or one .py module)
    with open(LIST, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(rels)) + "\n")
    print("wrote %s: %d entries" % (LIST, len(rels)))


class Copier:
    def __init__(self, fc, out):
        self.fc, self.out, self.done = os.path.realpath(fc), out, set()

    def file(self, rel):
        """Copy one path (file, symlink chain, or a whole folder) from the FreeCAD folder."""
        rel = os.path.normpath(rel)
        if rel in self.done:
            return
        self.done.add(rel)
        src, dst = os.path.join(self.fc, rel), os.path.join(self.out, rel)
        if not os.path.lexists(src):
            raise FileNotFoundError(rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.islink(src):
            target = os.readlink(src)
            if os.path.lexists(dst):
                os.remove(dst)
            os.symlink(target, dst)
            tgt = os.path.normpath(os.path.join(os.path.dirname(rel), target)) if not os.path.isabs(target) else rel_of(target, self.fc)
            if tgt and not tgt.startswith(".."):
                self.file(tgt)
        elif os.path.isdir(src):
            self.tree(rel)
        elif not rel.endswith(SKIP_SUFFIX):
            shutil.copy2(src, dst)

    def tree(self, rel, skip=()):
        base = os.path.join(self.fc, rel)
        for r, ds, fs in os.walk(base):
            sub = os.path.relpath(r, base)
            ds[:] = [d for d in ds if d not in ("__pycache__", "tests", "test") and
                     os.path.normpath(os.path.join(sub, d)) not in skip and d not in skip]
            for n in fs + [d for d in ds if os.path.islink(os.path.join(r, d))]:
                self.file(os.path.relpath(os.path.join(r, n), self.fc))


def elf_deps(path, fc):
    """Shared libraries a binary needs that live in the FreeCAD folder (as rel paths), via ldd."""
    env = dict(os.environ, LD_LIBRARY_PATH=os.path.join(fc, "lib"))
    try:
        out = subprocess.run(["ldd", path], capture_output=True, text=True, env=env, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    deps = []
    for line in out.splitlines():
        m = re.search(r"=>\s+(\S+)", line)
        if m and m.group(1).startswith("/"):
            r = rel_of(m.group(1), fc)
            if r:
                # keep the name the binary asks for (often a symlink to the versioned file)
                asked = line.split("=>")[0].strip()
                link = os.path.join(os.path.dirname(r), asked)
                deps.append(link if os.path.lexists(os.path.join(fc, link)) else r)
    return deps


def is_elf(p):
    try:
        with open(p, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def build(fc, out):
    if OS != "linux":
        raise SystemExit("MAC: the macOS runtime build lives in the macOS work (otool instead of ldd)")
    if not os.path.exists(LIST):
        raise SystemExit("no %s: run with --from-trace first" % LIST)
    if os.path.exists(out):
        shutil.rmtree(out)
    c = Copier(fc, out)
    py = "bin/python"
    # the real folder: FreeCAD also has a lib/python3.1 link to it, and the folder order differs between computers
    pyver = next(d for d in os.listdir(os.path.join(fc, "lib")) if re.match(r"python3\.\d+$", d)
                 and not os.path.islink(os.path.join(fc, "lib", d)))
    rels = [l.strip() for l in open(LIST, encoding="utf-8") if l.strip()]
    missing = []
    extra = ["lib/%s/site-packages/%s" % (pyver, p) for p in EXTRA_PACKAGES]
    extra = [r for r in extra if os.path.lexists(os.path.join(fc, r))]     # pip-style .libs folders are optional
    for r in [py] + PROGRAMS + rels + ["ssl/cacert.pem", "ssl/cert.pem"] + extra:
        try:
            c.file(r)
        except FileNotFoundError:
            missing.append(r)
    data = [r for r in DATA if os.path.isdir(os.path.join(fc, r))]
    if not data:
        missing.append(DATA[0])
    for r in data:
        c.tree(r)
    c.tree("lib/" + pyver, skip=STDLIB_SKIP)       # the standard library, lib-dynload included
    # FreeCAD runs each loaded workbench's Init.py from Mod/<name>
    for r in list(c.done):
        if r.startswith("Mod/"):
            name = r.split("/")[1]
            for init in ("Init.py",):
                if os.path.exists(os.path.join(fc, "Mod", name, init)):
                    c.file("Mod/%s/%s" % (name, init))
    # shared-library closure of everything copied so far
    todo = [p for p in c.done if is_elf(os.path.join(fc, p))]
    seen = set()
    while todo:
        r = todo.pop()
        if r in seen:
            continue
        seen.add(r)
        for d in elf_deps(os.path.join(fc, r), fc):
            if d not in c.done:
                c.file(d)
                todo.append(d)
    tot = sum(os.lstat(os.path.join(r, f)).st_size for r, _, fs in os.walk(out) for f in fs)
    print("runtime: %.0f MB, %d paths, %d libraries checked, %d listed paths missing%s" % (
        tot / 2**20, len(c.done), len(seen), len(missing), (": " + ", ".join(missing[:10])) if missing else ""))
    if missing:
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?")
    ap.add_argument("--freecad", required=True, help="FreeCAD folder (an AppImage's squashfs-root/usr)")
    ap.add_argument("--from-trace", nargs="+", metavar="TRACE")
    a = ap.parse_args()
    if a.from_trace:
        from_trace(a.from_trace, a.freecad)
    if a.out:
        build(a.freecad, os.path.abspath(a.out))


if __name__ == "__main__":
    main()
