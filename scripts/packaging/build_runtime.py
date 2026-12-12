"""Build the trimmed FreeCAD runtime that ships inside a GromaCAD package.

Copies only what the engine loads (runtime-files.txt: FreeCAD's geometry core, its Python, numpy, gmsh and
CalculiX for simulations), plus scipy and every DLL that scipy's modules import. No FreeCAD GUI, no Qt GUI.

    python scripts/packaging/build_runtime.py <out_dir> [--freecad "C:\\Program Files\\FreeCAD 1.1"]
"""
import argparse, os, shutil, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peimports import closure

HERE = os.path.dirname(os.path.abspath(__file__))
EXTRA_PACKAGES = ["scipy", "scipy.libs"]          # site-packages trees copied whole (minus tests)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--freecad", default=os.environ.get("FREECAD_DIR") or r"C:\Program Files\FreeCAD 1.1")
    a = ap.parse_args()
    fc, out = a.freecad, os.path.abspath(a.out)
    if not os.path.exists(os.path.join(fc, "bin", "python.exe")):
        raise SystemExit("FreeCAD not found at %s" % fc)
    if os.path.exists(out):
        shutil.rmtree(out)
    rels = [l.strip() for l in open(os.path.join(HERE, "runtime-files.txt"), encoding="utf-8") if l.strip()]
    missing = []
    for rel in rels:
        src = os.path.join(fc, rel)
        if not os.path.exists(src):
            missing.append(rel)
            continue
        dst = os.path.join(out, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
    sp = os.path.join("bin", "Lib", "site-packages")
    for pkg in EXTRA_PACKAGES:
        s = os.path.join(fc, sp, pkg)
        if os.path.isdir(s):
            shutil.copytree(s, os.path.join(out, sp, pkg), dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("tests", "__pycache__"))
    # DLLs the extra packages' compiled modules need, from FreeCAD's bin/lib
    pyds = [os.path.join(r, f) for pkg in EXTRA_PACKAGES for r, _, fs in os.walk(os.path.join(out, sp, pkg))
            for f in fs if f.lower().endswith((".pyd", ".dll"))]
    dirs = [os.path.join(fc, "bin"), os.path.join(fc, "lib"), os.path.join(fc, sp, "scipy.libs"),
            os.path.join(fc, "bin", "Library", "bin")]
    seen, _ = closure(pyds, [d for d in dirs if os.path.isdir(d)])
    added = 0
    for f in seen.values():
        if not f.lower().startswith(fc.lower()):
            continue
        dst = os.path.join(out, os.path.relpath(f, fc))
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(f, dst)
            added += 1
    tot = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(out) for f in fs)
    print("runtime: %.0f MB, %d DLLs added for scipy, %d listed files missing%s" % (
        tot / 2**20, added, len(missing), (": " + ", ".join(missing[:10])) if missing else ""))
    if missing:
        sys.exit(1)


if __name__ == "__main__":
    main()
