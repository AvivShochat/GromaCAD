"""Build the trimmed FreeCAD runtime that ships inside a GromaCAD package for macOS (build_runtime.py does Windows).

Runs on macOS (it needs otool and codesign). Standard library only.

    python3 scripts/packaging/build_runtime_mac.py <out_dir> --freecad <FreeCAD.app/Contents/Resources>
            --trace <trace.json> [<trace.json> ...] [--sim-tools] [--strict] [--list runtime-files-mac-<arch>.txt]

The traces come from scripts/trace_runtime.py runs of the engine and the tests on the full FreeCAD. Kept:
  - bin/python
  - the Python standard library (lib/python3.X) without test/, idlelib/, tkinter/, turtledemo/, ensurepip/,
    lib2to3/, __pycache__ and site-packages
  - from site-packages: numpy and freecad whole, scipy whole when a trace loaded it, and any other traced file
  - every traced file under the FreeCAD folder (Python modules, FreeCAD's lib/*.so modules, dylibs)
  - whole Mod/<name> folders for the FreeCAD modules the engine uses (Part, Material, Mesh, MeshPart, Import:
    they hold data files, e.g. Material cards, that a trace of loaded code doesn't see); for other loaded modules
    (Fem) only the traced files and their Init.py; Ext/ and ssl/
  - with --sim-tools: bin/ccx and bin/gmsh (structural simulation); otherwise a TODO note
  - the closure of every kept Mach-O file through `otool -L` (@rpath, @loader_path, @executable_path),
    repeated until nothing new turns up
Symlinks stay symlinks (their targets are kept too). Nothing is re-signed: after copying, every kept Mach-O file
is checked with `codesign -v` and failures are listed (with --strict the script then exits 1).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

STDLIB_SKIP = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "__pycache__", "site-packages"}
WHOLE_PACKAGES = ["numpy", "freecad"]
# FreeCAD modules the engine uses (the same set the Windows runtime keeps); traced ones are added to these
BASE_MODS = ["Part", "Material", "Mesh", "MeshPart", "Import"]
MACHO_MAGIC = {b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"}


def is_macho(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) in MACHO_MAGIC
    except OSError:
        return False


class Runtime:
    def __init__(self, src, out):
        self.src = os.path.realpath(src)
        self.out = out
        self.kept = set()          # paths relative to src (files and symlinks)
        self.macho = set()

    def rel(self, path):
        """Path relative to the FreeCAD folder, or None when it lies outside."""
        p = os.path.realpath(path) if not os.path.islink(path) else os.path.abspath(path)
        if p == self.src or not p.startswith(self.src + os.sep):
            return None
        return os.path.relpath(p, self.src)

    def keep(self, rel):
        """Copy one file or symlink (and a symlink's target) into out."""
        if rel is None or rel in self.kept:
            return
        s = os.path.join(self.src, rel)
        if not os.path.lexists(s) or (os.path.isdir(s) and not os.path.islink(s)):
            return                       # a real folder is not an entry of its own: its files are
        self.kept.add(rel)
        d = os.path.join(self.out, rel)
        os.makedirs(os.path.dirname(d), exist_ok=True)
        if os.path.islink(s):
            target = os.readlink(s)
            if not os.path.lexists(d):
                os.symlink(target, d)
            t = os.path.normpath(target if os.path.isabs(target) else os.path.join(os.path.dirname(s), target))
            if t.startswith(self.src + os.sep):
                self.keep(os.path.relpath(t, self.src))     # the target may itself be a link: followed in turn
            return
        shutil.copy2(s, d)
        if is_macho(s):
            self.macho.add(rel)

    def keep_tree(self, rel, skip=()):
        top = os.path.join(self.src, rel)
        if not os.path.isdir(top):
            return
        for r, dirs, files in os.walk(top):
            dirs[:] = [x for x in dirs if x not in skip and x != "__pycache__"]
            for name in dirs + files:          # symlinked dirs show up in dirs; keep them as links
                p = os.path.join(r, name)
                if name in files or os.path.islink(p):
                    self.keep(os.path.relpath(p, self.src))

    # ---------------------------------------------------------------- Mach-O closure
    def deps(self, rel):
        path = os.path.join(self.src, rel)
        try:
            lo = subprocess.run(["otool", "-L", path], capture_output=True, text=True).stdout.splitlines()[1:]
            ll = subprocess.run(["otool", "-l", path], capture_output=True, text=True).stdout
        except OSError as e:
            raise SystemExit("otool is needed (run this on macOS): %s" % e)
        loader = os.path.dirname(path)
        rpaths = [m.replace("@loader_path", loader).replace("@executable_path", os.path.join(self.src, "bin"))
                  for m in re.findall(r"cmd LC_RPATH\s+cmdsize \d+\s+path (.+?) \(offset", ll)]
        out = []
        for line in lo:
            name = line.strip().split(" (compatibility")[0].strip()
            if not name:
                continue
            if name.startswith("@rpath/"):
                tail = name[len("@rpath/"):]
                cands = [os.path.join(r, tail) for r in rpaths] + [os.path.join(self.src, "lib", tail)]
            elif name.startswith("@loader_path/"):
                cands = [os.path.join(loader, name[len("@loader_path/"):])]
            elif name.startswith("@executable_path/"):
                cands = [os.path.join(self.src, "bin", name[len("@executable_path/"):])]
            else:
                cands = [name]               # absolute: /usr/lib, /System (skipped by rel()) or inside src
            for c in cands:
                c = os.path.normpath(c)
                if os.path.lexists(c):
                    r = os.path.relpath(c, self.src) if os.path.abspath(c).startswith(self.src + os.sep) else self.rel(c)
                    if r:
                        out.append(r)
                    break
        return out

    def close(self):
        done = set()
        while True:
            todo = sorted(self.macho - done)
            if not todo:
                return
            for rel in todo:
                done.add(rel)
                for d in self.deps(rel):
                    self.keep(d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--freecad", required=True, help="FreeCAD.app/Contents/Resources")
    ap.add_argument("--trace", nargs="+", action="extend", required=True, help="one or more trace JSON files")
    ap.add_argument("--strict", action="store_true", help="exit 1 when a kept Mach-O file fails codesign -v")
    ap.add_argument("--sim-tools", action="store_true", help="keep bin/ccx and bin/gmsh (structural simulation)")
    ap.add_argument("--list", help="write the kept files here (relative paths)")
    a = ap.parse_args()
    src, out = os.path.realpath(a.freecad), os.path.abspath(a.out)
    if not os.path.isfile(os.path.join(src, "bin", "python")):
        raise SystemExit("no bin/python in %s" % src)
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    rt = Runtime(src, out)

    traced = set()
    for t in a.trace:
        d = json.load(open(t))
        traced |= set(d.get("modules", [])) | set(d.get("libraries", []))
    # a trace made from another copy of the same FreeCAD (e.g. the dmg vs a copied folder): map by the part
    # after ".../Resources/"
    rels = set()
    for p in traced:
        r = rt.rel(p)
        if r is None and "/Resources/" in p:
            cand = p.split("/Resources/", 1)[1]
            if os.path.lexists(os.path.join(src, cand)):
                r = cand
        if r:
            rels.add(r)

    rt.keep("bin/python")
    for n in os.listdir(os.path.join(src, "bin")):         # python3 / python3.X links to it, if any
        if n.startswith("python") and os.path.islink(os.path.join(src, "bin", n)):
            rt.keep("bin/" + n)
    # the Python library folder: the real lib/python3.X folder; other names for it (FreeCAD.app has a
    # lib/python3.1 symlink to lib/python3.11) are kept as links only, never copied twice
    libdir = os.path.join(src, "lib")
    names = [n for n in os.listdir(libdir) if re.fullmatch(r"python3\.\d+", n)]
    pylib = sorted(n for n in names if not os.path.islink(os.path.join(libdir, n)))
    for n in sorted(set(names) - set(pylib)):
        rt.keep("lib/" + n)
    for v in pylib:
        rt.keep_tree("lib/" + v, skip=STDLIB_SKIP)
        sp = "lib/%s/site-packages" % v
        wanted = list(WHOLE_PACKAGES)
        if any(r.startswith(sp + "/scipy/") for r in rels):
            wanted.append("scipy")
        for pkg in wanted:
            rt.keep_tree("%s/%s" % (sp, pkg))
            for extra in os.listdir(os.path.join(src, sp)) if os.path.isdir(os.path.join(src, sp)) else []:
                if extra.startswith(pkg + ".libs") or (extra.startswith(pkg + "-") and extra.endswith(".dist-info")):
                    rt.keep_tree("%s/%s" % (sp, extra))
    # FreeCAD modules the engine uses are kept whole (data files such as Material cards); other modules that
    # were loaded (Fem, through femtools) keep only their traced files plus the Init.py FreeCAD runs at start
    traced_mods = {r.split("/")[1] for r in rels if r.startswith("Mod/") and r.count("/") >= 2}
    for m in BASE_MODS:
        rt.keep_tree("Mod/" + m)
    # FreeCAD's material cards: it reads them from its share folder. Without them a coloured STEP file comes in grey
    # ("Material not found").
    cards = "share/Mod/Material/Resources"
    if not os.path.isdir(os.path.join(src, cards, "Materials")):
        raise SystemExit("No material cards in %s/%s" % (src, cards))
    rt.keep_tree(cards)
    for m in sorted(traced_mods - set(BASE_MODS)):
        for init in ("Init.py", "__init__.py"):
            rt.keep("Mod/%s/%s" % (m, init))
    mods = sorted(set(BASE_MODS) | traced_mods)
    rt.keep_tree("Ext")
    rt.keep_tree("ssl")              # CA certificates for HTTPS (updates, importing a model from a link)
    for r in sorted(rels):
        rt.keep(r)
    notes = []
    if a.sim_tools:
        for tool in ("ccx", "gmsh"):
            rt.keep("bin/" + tool)
    else:
        notes.append("TODO: bin/ccx and bin/gmsh are left out (no simulation ran in the traces); "
                     "structural simulation needs them (--sim-tools).")
    rt.close()

    # codesign: verify, never re-sign
    bad = []
    for rel in sorted(rt.macho):
        p = os.path.join(out, rel)
        r = subprocess.run(["codesign", "-v", p], capture_output=True, text=True)
        if r.returncode != 0:
            bad.append("%s: %s" % (rel, (r.stderr or r.stdout).strip().splitlines()[-1:] or ""))
    files = sorted(rt.kept)
    size = sum(os.path.getsize(os.path.join(out, f)) for f in files if not os.path.islink(os.path.join(out, f)))
    if a.list:
        with open(a.list, "w") as f:
            f.write("\n".join(files) + "\n")
    print(json.dumps({"files": len(files), "macho": len(rt.macho), "mods": mods,
                      "scipy": any(f.startswith("lib/python") and "/site-packages/scipy/" in f for f in files),
                      "size_mb": round(size / 2 ** 20, 1), "codesign_failures": bad[:50], "notes": notes}, indent=1))
    if bad and a.strict:
        sys.exit(1)


if __name__ == "__main__":
    main()
