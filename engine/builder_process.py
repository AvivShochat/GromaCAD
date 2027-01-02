"""The process that builds models (builder.py, buildpool.py). Reads one JSON job per line on stdin:
    {"op": "regen", features, rollback, detail, grow}   the answer of /api/regen
    {"op": "run", features, rollback}                   a Studio's state in a file (shapestore.py)
    {"op": "warm", features, rollback}                  only build it, for the next edit
    {"op": "call", fn, args}                            a function of regen.py or geomjobs.py with a plain answer
    {"op": "stop"}                                      end the present job at its next report
and answers in frames: length of head and body (two 32-bit numbers), a JSON head, a body. While a job runs it says which
feature it is at ("step"), how far inside it ("at") and what the model looks like so far ("look")."""
import json
import os
import queue
import struct
import sys
import threading
import time
import traceback

_out = os.fdopen(os.dup(1), "wb")       # the kernel prints to stdout: that goes nowhere, the answers keep the real one
os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
_wl = threading.Lock()


def send(t, body=b"", **head):
    h = json.dumps(dict(head, t=t), separators=(",", ":")).encode()
    with _wl:
        _out.write(struct.pack(">II", len(h), len(body)) + h + body)
        _out.flush()


for p in json.loads(os.environ.get("GROMA_SYSPATH", "[]")):
    if p not in sys.path:
        sys.path.append(p)
    if hasattr(os, "add_dll_directory") and os.path.isdir(p) and os.path.isfile(os.path.join(p, "FreeCAD.pyd")):
        try:
            os.add_dll_directory(p)
        except OSError:
            pass

import hostos  # noqa: E402

hostos.end_with_parent()
if os.environ.get("GROMA_GIVE_WAY"):
    hostos.give_way()        # the window and the engine come first

import FreeCAD  # noqa: E402,F401
import plugins  # noqa: E402
import progress  # noqa: E402
import regen  # noqa: E402
import shapestore  # noqa: E402

TMP = os.environ["GROMA_WORKER_TMP"]
regen.DOC_DIR = os.environ["GROMA_WORKER_DOCS"]
plugins.load_all(os.environ["GROMA_WORKER_ROOT"])

jobs = queue.Queue()
stopped = [False]


def read():
    for line in sys.stdin.buffer:
        if not line.strip():
            continue
        job = json.loads(line)
        if job["op"] == "stop":
            stopped[0] = True
        else:
            jobs.put(job)
    jobs.put(None)


threading.Thread(target=read, daemon=True).start()
dumps = lambda o: json.dumps(o, separators=(",", ":")).encode()


class Looks:
    """What the model looks like so far, for a Part Design nobody has seen yet. Costs about a tenth of the time."""
    def __init__(self, grow):
        self.grow, self.on = grow, grow          # on: also when a file is imported into a model that is shown already
        self.at, self.cost, self.st = 0.0, 0.0, None

    def due(self, slow=False):
        """slow: what comes next may take long without a word, so what there is now is worth more"""
        return self.on and time.time() >= self.at + (max(0.05, 2 * self.cost) if slow else max(0.35, 10 * self.cost))

    def faces_due(self):
        """sending finished faces costs little: no need to wait as after a rough look at everything"""
        return self.on and time.time() >= self.at + 0.35

    def paid(self, t0):
        self.at = time.time()
        self.cost = self.at - t0

    def parts(self, st, old=None, new=None):
        """after a feature: every part, roughly. old, new: a part that is half way through a feature"""
        t0 = time.time()
        out = []
        self.st = st
        try:
            if sum(len(s.Faces) for s in dict.values(st.parts)) > MOST_FACES:      # would take seconds: the finished faces do
                return self.paid(t0)
            for pid in list.__iter__(st.part_order):
                shape = dict.__getitem__(st.parts, pid)
                d = regen.tessellate_part((new if old is not None and shape.isSame(old) else shape).copy(), "draft")
                out.append({"id": pid, "verts": d["verts"], "idx": d["idx"], "norms": d["norms"]})
        except Exception:
            out = []
        if out:
            send("look", dumps(out), fresh=True)
        self.paid(t0)

    def importing(self, path, f, scale):
        """a model file is about to be read: its edges come first (builder.py reads them, next to this process)"""
        self.on = True
        try:
            if path.lower().endswith((".step", ".stp", ".iges", ".igs")) and os.path.getsize(path) > 300e3:
                send("outline", path=path, place=[scale, f.get("placement") or "file", f.get("rotation"), f.get("position")])
        except OSError:
            pass

    def step(self, old, new):
        if self.grow and self.st is not None and self.due():
            self.parts(self.st, old, new)

    def instead(self, pid, file):
        """a feature that works through a list has done one more: the part as it is now, shown in place of the one before"""
        t0 = time.time()
        if t0 < self.at + 4 * self.cost:          # a big part: not after every one
            return
        try:
            shape = regen.Part.Shape()
            shape.importBrep(file)
            d = regen.tessellate_part(shape, "draft")
        except Exception:
            return
        lines = [x for e in d["edges"] for p in [e["p"]] for k in range(0, len(p) - 3, 3) for x in p[k:k + 6]]
        send("look", dumps([{"id": pid, "verts": d["verts"], "idx": d["idx"], "norms": d["norms"], "solid": True, "instead": pid},
                            {"id": pid + "/edges", "lines": lines, "instead": pid}]), fresh=True)
        self.paid(t0)

    def faces(self, name, verts, norms, idx, fresh):
        """while the final view is made: the faces that are ready"""
        t0 = time.time()
        send("look", dumps([{"id": name, "verts": verts, "idx": idx, "norms": norms, "solid": True}]), fresh=fresh)
        self.paid(t0)


CHECK_EVERY = 1.0      # seconds of building that are worth keeping when the process has to be ended
CHECKS_KEPT = 8


MOST_FACES = 1500
SLOW = {"fillet", "chamfer", "shell", "draft", "boolean", "linearPattern", "circularPattern", "curvePattern", "mirror",
        "loft", "sweep", "thread", "wrap", "import"}


class Steps:
    """on_step of Studio.run: says where it is, keeps checkpoints, shows the model growing"""
    def __init__(self, looks):
        self.looks, self.t = looks, time.time()

    def __call__(self, st, i, n):
        if stopped[0]:
            raise progress.Stopped()
        send("step", i=i, n=n, feature=st.features[i].get("id") if i < n else None)
        if i and time.time() - self.t > CHECK_EVERY:
            save_state(st, st.keys[i - 1])
            self.t = time.time()
        if self.looks.grow and self.looks.due(i == n or st.features[i].get("type") in SLOW) and list.__len__(st.part_order):
            self.looks.parts(st)


def state(st):
    snap = st.snapshot()
    return snap, [(pid, regen.face_colours(s)) for pid, s in snap[0].items() if regen.face_colours(s)]


def save_state(st, key):
    if not key:
        return
    p = os.path.join(TMP, "at-" + key)
    if os.path.exists(p):
        return
    try:
        shapestore.save(p, state(st))
    except Exception:
        shapestore.remove(p)
        return
    old = sorted((f for f in os.listdir(TMP) if f.startswith("at-") and "." not in f), key=lambda f: os.path.getmtime(os.path.join(TMP, f)))
    for f in old[:-CHECKS_KEPT]:
        shapestore.remove(os.path.join(TMP, f))


def load_state(st, keys):
    """Studio.run looks here after its own memory: a checkpoint of a process that was ended"""
    for i in range(len(keys) - 1, -1, -1):
        p = keys[i] and os.path.join(TMP, "at-" + keys[i])
        if p and os.path.exists(p):
            try:
                snap, colours = shapestore.load(p)
            except Exception:
                shapestore.remove(p)
                continue
            st.restore(snap)
            st.taken_over(colours)
            return i
    return None


regen.CHECKPOINTS = load_state


def answer(job):
    op = job["op"]
    if os.environ.get("GROMA_BUILD_WORKER_BREAK"):      # tests: a kernel crash
        os._exit(3)
    if op == "call":
        fn = getattr(regen, job["fn"], None)
        if fn is None:
            import geomjobs
            fn = getattr(geomjobs, job["fn"])
        return send("done", dumps(fn(*job["args"])))
    looks = Looks(bool(job.get("grow")))
    steps = Steps(looks)
    if op == "regen":
        regen.ON_FACES, regen.ON_IMPORT = looks, looks.importing
        try:
            res = regen.regenerate(job["features"], job.get("rollback"), job.get("detail") or "fine", steps)
        finally:
            regen.ON_FACES = regen.ON_IMPORT = None
        res["engine"] = "freecad"
        if job.get("once"):          # a helper: nobody asks for these meshes again, and they are big
            regen._MESH.clear()
        return send("done", dumps(res), errors=bool(res["errors"]))
    st = regen.Studio(job["features"], job.get("rollback")).run(steps)
    path = None
    if op == "run":
        path = os.path.join(TMP, "run-%d" % time.time_ns())
        try:
            shapestore.save(path, state(st))
        except Exception as e:
            shapestore.remove(path)
            return send("done", file=None, why=str(e))
    send("done", file=path, timings=st.timings, reused=st.reused, skipped=st.skipped)


send("ready")
while True:
    job = jobs.get()
    if job is None:
        break
    stopped[0] = False
    try:
        with progress.listen(lambda *a: send("at", at=a), lambda: stopped[0]):
            answer(job)
    except progress.Stopped:
        send("stopped")
    except Exception as e:
        kind = next((k.__name__ for k in type(e).__mro__ if k.__name__ in ("AgentError", "FeatureError", "DrawingError", "UserError")), None)
        send("error", error=str(e) if kind else "%s: %s" % (type(e).__name__, e), kind=kind, trace=None if kind else traceback.format_exc())
os._exit(0)
