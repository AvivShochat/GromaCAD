"""Takes fillets off in a FreeCAD Python of its own, for engine/unfillet.py, which stops it when the kernel gets stuck.
Reads JSON lines, one step each: {"at": key of the shape, "in": its brep file, "out": file for the new one, "kind": "quick",
"together" or "slow", "points": [[surface type, [x, y, z]]], "everything": bool, "tried": the quick ways
failed on this very shape, "known": {unfillet.nearby(): way or ""}}.
Answers "@@" + JSON: {"ok": ...} with what came of it, then {"done": true}. Before that maybe {"near": ...} (slow),
{"spare": true, ...} for a result that is good enough, and {"limit": seconds} before something that often gets stuck."""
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
unfillet.may_hang = lambda seconds: answer(limit=seconds)


def answer(**obj):
    sys.stdout.write("@@" + json.dumps(obj) + "\n")
    sys.stdout.flush()


now = {"at": None, "fl": None}        # the shape after the last step, with what is known about it


def work(job):
    if now["at"] != job["at"]:
        shape = Part.Shape()
        shape.importBrep(job["in"])
        now.update(at=job["at"], fl=unfillet.Fillets(shape))
    fl, everything, kind = now["fl"], job.get("everything"), job["kind"]
    marks = [(t, FreeCAD.Vector(*p)) for t, p in job["points"]]
    info = {"r": 0, "faces": 0, "lost": 0, "flat": False}
    ids = unfillet._again(fl, marks)
    unfillet.FIRST[:] = [None, None]
    if kind == "slow" and ids:
        near = unfillet.nearby(fl, fl.chain(ids[0], everything)) + str(bool(everything))
        way = job["known"].get(near)
        if way == "":
            return answer(ok=False, why="corner", file=None, **info)
        unfillet.FIRST[0] = way
        answer(near=near)
    if kind == "together" and not unfillet.meet(fl, ids):
        return answer(ok=False, why="corner", file=None, **info)

    def keep(new, info):
        new.exportBrep(job["out"] + ".spare")
        answer(spare=True, ok=True, why="", file=job["out"] + ".spare", **info)
    new, why = None, "corner"
    try:
        new, info = unfillet.remove_one(fl.shape, marks, everything, fl, kind != "slow", keep, job["tried"])
    except Exception as e:
        why = str(e)
    if new is None:
        now["at"] = None if kind == "slow" else now["at"]         # those ways can spoil the part: the next step reads it again
        return answer(ok=False, why=why, file=None, **info)
    file = None
    if info["faces"]:
        file = job["out"]
        new.exportBrep(file)
        now.update(at=os.path.basename(file)[:-5], fl=unfillet.Fillets(new, fl))
    answer(ok=True, why="", file=file, way=unfillet.FIRST[1], **info)


for line in sys.stdin:
    if line.strip():
        try:
            work(json.loads(line))
        finally:
            answer(done=True)
