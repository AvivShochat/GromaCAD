"""Takes fillets off in a FreeCAD Python of its own, for engine/unfillet.py, which stops it when the kernel gets stuck.
Reads JSON lines: {"in": brep path, "out": brep path, "points": [[number, surface type, [x, y, z]]], "everything": bool}.
Answers "@@" + JSON: {"at": number} when it starts on a point, {"k": number, "ok": ...} when that one is settled,
{"limit": seconds} before a step that often gets stuck, {"done": true}."""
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


def work(job):
    shape = Part.Shape()
    shape.importBrep(job["in"])
    todo = [(k, (t, FreeCAD.Vector(*p))) for k, t, p in job["points"]]
    fl = unfillet.Fillets(shape)
    last = job["in"]
    everything = job.get("everything")

    def save(new, name):
        file = "%s.%s" % (job["out"], name)
        new.exportBrep(file)
        return file
    if len(todo) > 1:             # all in one go is a lot quicker, when it works
        answer(at=todo[0][0])
        try:
            new, info = unfillet.remove_one(shape, [m for _, m in todo], everything, fl, quick=True)
        except Exception:
            new = None
        if new is not None and info["faces"]:
            file = save(new, "all")
            for n, (k, _) in enumerate(todo):
                answer(k=k, ok=True, why="", file=file, **(info if n == 0 else dict(info, lost=0)))
            return
    # The quick ways for every fillet first, then the slow ones for what is left: a hard fillet may come off once the ones
    # next to it are gone, and the slow ways can spoil the part for those after it.
    changed = {}                  # fillet -> how many were off when it was tried
    off = 0
    for quick in (True, False):
        for k, mark in list(todo):
            answer(at=k)

            def keep(new, info):
                answer(k=k, spare=True, ok=True, why="", file=save(new, "%d.spare" % k), **info)
            new = None
            try:
                new, info = unfillet.remove_one(shape, [mark], everything, fl, quick, keep, changed.get(k) == off)
                why = "corner"
            except Exception as e:
                info, why = {"r": 0, "faces": 0, "lost": 0, "flat": False}, str(e)
            if new is not None:
                file = None
                if info["faces"]:
                    fl = unfillet.Fillets(new, fl)
                    shape = fl.shape
                    file = last = save(shape, k)
                    off += 1
                answer(k=k, ok=True, why="", file=file, **info)
                todo.remove((k, mark))
            elif quick:
                changed[k] = off
            else:
                answer(k=k, ok=False, why=why, file=None, **info)
                todo.remove((k, mark))
                if todo:          # start the next one from a clean copy
                    shape = Part.Shape()
                    shape.importBrep(last)
                    fl = unfillet.Fillets(shape)


for line in sys.stdin:
    if line.strip():
        try:
            work(json.loads(line))
        finally:
            answer(done=True)
