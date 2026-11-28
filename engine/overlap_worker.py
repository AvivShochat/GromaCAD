"""Overlap tests for engine/analysis.py, one pair at a time, in a separate FreeCAD Python so several run at once.
Reads JSON lines on stdin: {"a": brep path, "b": brep path} or {"reset": true}; answers "@@" + JSON per line."""
import json
import os
import sys

for p in json.loads(os.environ.get("STRATA_SYSPATH", "[]")):
    if p not in sys.path:
        sys.path.append(p)
    if hasattr(os, "add_dll_directory") and os.path.isdir(p) and os.path.isfile(os.path.join(p, "FreeCAD.pyd")):
        try:
            os.add_dll_directory(p)
        except OSError:
            pass

import FreeCAD  # noqa: E402,F401
import Part  # noqa: E402
import analysis  # noqa: E402

shapes = {}


def load(path):
    if path not in shapes:
        s = Part.Shape()
        s.importBrep(path)
        shapes[path] = s
    return shapes[path]


def answer(obj):
    sys.stdout.write("@@" + json.dumps(obj) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        job = json.loads(line)
        if job.get("reset"):
            shapes.clear()
            answer({"ok": True})
            continue
        if job.get("op"):          # motion check: the two shapes at given poses
            answer(analysis.pose_job(job, load))
        else:
            answer(analysis.common_result(load(job["a"]), load(job["b"])))
    except Exception as e:
        answer({"error": str(e)})
