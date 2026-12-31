"""Builds Part Designs for engine/buildpool.py, one at a time, in a separate FreeCAD Python so several run at once.
Reads JSON lines on stdin: {"features", "rollback", "out": path}; writes the gzipped result to out and answers "@@" + JSON."""
import gzip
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

import hostos  # noqa: E402

hostos.give_way()        # the window and the engine come first

import FreeCAD  # noqa: E402,F401
import plugins  # noqa: E402
import regen  # noqa: E402

regen.DOC_DIR = os.environ["GROMA_WORKER_DOCS"]
plugins.load_all(os.environ["GROMA_WORKER_ROOT"])


def answer(obj):
    sys.stdout.write("@@" + json.dumps(obj) + "\n")
    sys.stdout.flush()


for line in sys.stdin:
    if not line.strip():
        continue
    if os.environ.get("GROMA_BUILD_WORKER_BREAK"):      # tests/saved_models_engine.py: a kernel crash
        os._exit(3)
    try:
        job = json.loads(line)
        res = regen.regenerate(job["features"], job.get("rollback"), "fine")
        res.update(engine="freecad", saved=True)
        with open(job["out"], "wb") as fh:
            fh.write(gzip.compress(json.dumps(res, separators=(",", ":")).encode(), 1))
        regen._MESH.clear()      # big, and no part is asked for twice; the shapes stay for Part Designs that start alike
        answer({"errors": bool(res["errors"])})
    except Exception as e:
        answer({"error": "%s: %s" % (type(e).__name__, e)})
