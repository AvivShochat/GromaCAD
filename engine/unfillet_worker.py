"""Takes fillets off in a FreeCAD Python of its own, for engine/unfillet.py, which stops it when the kernel gets stuck.
Reads JSON lines: {"in": brep path, "out": brep path, "points": [[surface type, [x, y, z]]], "everything": bool}.
Answers "@@" + JSON: one line per point, then {"done": true}."""
import json
import os
import sys

for p in json.loads(os.environ.get("GROMA_SYSPATH", "[]")):
    if p not in sys.path:
        sys.path.append(p)
    if hasattr(os, "add_dll_directory") and os.path.isdir(p) and os.path.isfile(os.path.join(p, "FreeCAD.pyd")):
        try:
            os.add_dll_directory(p)
        except OSError:
            pass

import FreeCAD  # noqa: E402
import Part  # noqa: E402
import regen  # noqa: E402,F401  (advanced.py needs it first)
import hostos  # noqa: E402
import unfillet  # noqa: E402

hostos.end_with_parent()


def answer(**obj):
    sys.stdout.write("@@" + json.dumps(obj) + "\n")
    sys.stdout.flush()


def work(job):
    shape = Part.Shape()
    shape.importBrep(job["in"])
    todo = [(k, t, FreeCAD.Vector(*p)) for k, (t, p) in enumerate(job["points"])]
    fl = unfillet.Fillets(shape)
    for k, t, p in todo:
        file = None
        try:
            new, info = unfillet.remove_one(shape, [(t, p)], job.get("everything"), fl)
            if new is not None and info["faces"]:
                shape, fl = new, None
                file = "%s.%d" % (job["out"], k)
                shape.exportBrep(file)
            answer(ok=new is not None, why="" if new is not None else "corner", file=file, **info)
        except Exception as e:
            answer(ok=False, r=0, faces=0, lost=0, why=str(e))


for line in sys.stdin:
    if line.strip():
        try:
            work(json.loads(line))
        finally:
            answer(done=True)
