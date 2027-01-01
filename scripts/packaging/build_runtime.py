"""Build the trimmed FreeCAD runtime that ships inside a GromaCAD package for Windows (build_runtime_mac.py and
build_runtime_posix.py do macOS and Linux).

Copies what the engine loads: the files in runtime-files.txt, plus, with --trace, every file a traced run of the
engine and the tests loaded (scripts/trace_runtime.py on the full FreeCAD; .github/workflows/windows-build.yml makes
the traces). Also kept: Python's standard library (bin/Lib without test/, idlelib/, tkinter/, turtledemo/, ensurepip/,
lib2to3/, site-packages), scipy, whole Mod/<name> folders of every FreeCAD module that was loaded (they hold data
files a trace doesn't see), and every DLL that a kept .pyd, .dll or .exe imports. No FreeCAD GUI, no Qt GUI.

    python scripts/packaging/build_runtime.py <out_dir> [--freecad "C:\\Program Files\\FreeCAD 1.1"]
        [--trace trace.json ...] [--list runtime-files.txt]

--list writes the final file list (the same format as runtime-files.txt), so it can replace that file.
"""
import argparse, json, os, shutil, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peimports import closure

HERE = os.path.dirname(os.path.abspath(__file__))
EXTRA_PACKAGES = ["scipy", "scipy.libs"]          # site-packages trees copied whole (minus tests)
STDLIB_SKIP = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "__pycache__", "site-packages"}
BINARY = (".pyd", ".dll", ".exe")


def norm(rel):
    return rel.replace("\\", "/").strip("/")


def traced_files(traces, fc):
    """Paths (relative to fc) of the files the traces loaded from inside the FreeCAD folder."""
    base = os.path.normcase(os.path.realpath(fc)) + os.sep
    out = set()
    for t in traces:
        data = json.load(open(t, encoding="utf-8"))
        for p in data.get("modules", []) + data.get("libraries", []):
            rp = os.path.normcase(os.path.realpath(p))
            if rp.startswith(base):
                rel = os.path.relpath(os.path.realpath(p), os.path.realpath(fc))
                if "__pycache__" not in rel:
                    out.add(norm(rel))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--freecad", default=os.environ.get("FREECAD_DIR") or r"C:\Program Files\FreeCAD 1.1")
    ap.add_argument("--trace", nargs="*", default=[], help="scripts/trace_runtime.py output of the engine and tests")
    ap.add_argument("--list", help="write the final file list here")
    a = ap.parse_args()
    fc, out = os.path.abspath(a.freecad), os.path.abspath(a.out)
    if not os.path.exists(os.path.join(fc, "bin", "python.exe")):
        raise SystemExit("FreeCAD not found at %s" % fc)
    if os.path.exists(out):
        shutil.rmtree(out)

    rels = {norm(l.strip()) for l in open(os.path.join(HERE, "runtime-files.txt"), encoding="utf-8") if l.strip()}
    traced = traced_files(a.trace, fc)
    rels |= traced
    # the whole standard library: a module the traced runs didn't import may still be imported later
    lib = os.path.join(fc, "bin", "Lib")
    for r, ds, fs in os.walk(lib):
        if os.path.normcase(r) == os.path.normcase(lib):
            ds[:] = [d for d in ds if d not in STDLIB_SKIP]
        ds[:] = [d for d in ds if d != "__pycache__"]
        for f in fs:
            rels.add(norm(os.path.relpath(os.path.join(r, f), fc)))
    # whole Mod/<name> folders of the FreeCAD modules in use (lib/<name>.pyd or a file under Mod/<name>)
    mods = {r.split("/")[1] for r in rels if r.startswith("Mod/") and r.count("/") >= 2}
    mods |= {os.path.splitext(r.split("/")[1])[0] for r in rels if r.startswith("lib/") and r.lower().endswith(".pyd")}
    for m in sorted(mods):
        md = os.path.join(fc, "Mod", m)
        if m == "Materials":
            md = os.path.join(fc, "Mod", "Material")
        for r, ds, fs in os.walk(md):
            ds[:] = [d for d in ds if d not in ("__pycache__", "Gui", "icons", "translations", "ui", "Templates")
                     and not d.lower().endswith("tests")]
            for f in fs:
                rels.add(norm(os.path.relpath(os.path.join(r, f), fc)))
    # FreeCAD's material cards: data files no trace shows. Without them a coloured STEP file comes in grey
    # ("Material not found"). FreeCAD reads them from its data folder, not from Mod/.
    cards = "data/Mod/Material/Resources"
    for sub in ("Materials", "Models"):
        if not os.path.isdir(os.path.join(fc, cards, sub)):
            raise SystemExit("No material cards in %s/%s" % (fc, cards))
        for r, _, fs in os.walk(os.path.join(fc, cards, sub)):
            for f in fs:
                rels.add(norm(os.path.relpath(os.path.join(r, f), fc)))

    missing = []
    for rel in sorted(rels):
        src = os.path.join(fc, rel)
        if not os.path.isfile(src):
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
    # every DLL a kept binary imports, from FreeCAD's folders
    bins = [os.path.join(r, f) for r, _, fs in os.walk(out) for f in fs if f.lower().endswith(BINARY)]
    dirs = [os.path.join(fc, "bin"), os.path.join(fc, "lib"), os.path.join(fc, sp, "scipy.libs"),
            os.path.join(fc, "bin", "Library", "bin")]
    seen, _ = closure(bins, [d for d in dirs if os.path.isdir(d)])
    added = 0
    for f in seen.values():
        if not os.path.normcase(f).startswith(os.path.normcase(fc)):
            continue
        dst = os.path.join(out, os.path.relpath(f, fc))
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(f, dst)
            added += 1
    files = sorted(norm(os.path.relpath(os.path.join(r, f), out)) for r, _, fs in os.walk(out) for f in fs)
    if a.list:
        with open(a.list, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("".join(f + "\n" for f in files if not f.startswith("bin/Lib/site-packages/scipy")))
    tot = sum(os.path.getsize(os.path.join(out, f)) for f in files)
    print(json.dumps({"size_mb": round(tot / 2**20), "files": len(files), "traced": len(traced), "modules": sorted(mods),
                      "dlls_added": added, "missing": missing[:20], "missing_count": len(missing)}))
    # a file the list names but this FreeCAD doesn't have is a warning when traces were given (the list may be
    # from another FreeCAD build), an error otherwise
    if missing and not a.trace:
        sys.exit(1)


if __name__ == "__main__":
    main()
