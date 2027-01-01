"""The process that does the geometry, seen from the engine.

One OpenCASCADE operation can take a minute, and Python answers nobody while it runs: the window could not even ask how
far it was. So the models are built in a process of their own (builder_process.py). The engine only passes the work on
and stays free to answer: how far it is, saving, Stop. The parts of a large assembly still go to buildpool.py.

    regen.py asks here first (regen.ELSEWHERE): Studio.run(), regenerate() and the other functions in CALLS run there,
    so nothing that uses them has to know. Shapes come back through shapestore.py when the engine itself needs them.

One process does one job at a time. Work on another model doesn't wait for it: it goes to a spare one (Lane), so an AI
agent's long step in one project holds up neither the user nor another agent in theirs. Work on the same model does wait,
because what is built already is there. Spares start when they are needed and end when they have had nothing to do.

Stop: first the process is asked to end the work at its next report (progress.py). If it is inside one long operation
it is ended, and a new one goes on from the last checkpoint. A feature that was stopped, or that crashed the kernel, is
marked failed until it or something above it changes (HALTS).

No process: with too little free memory, or with GROMA_BUILDER=0. Then everything runs in the engine, as it used to."""
import contextlib
import glob
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import hostos
import logs
import progress

CALLS = ("max_edge_size", "flat_pattern", "face_outline")      # functions of regen.py that answer with plain data
ENABLED = os.environ.get("GROMA_BUILDER", "1") != "0"
MIN_FREE_MB = 200         # what the process itself needs; the model takes its memory wherever it is built
SUPERSEDED_AFTER = 3.0       # a replaced build that reports nothing for so long is ended
STOP_AFTER = 0.8             # the same after the user pressed Stop

_ROOT = _DOCS = None
SPARES = 2                   # at most; fewer on computers with few cores, none without memory (_may_spare)
SPARE_FREE_MB = 1000
SPARE_IDLE = 300.0
LET_GO = None                # server.py: -> context manager that gives the engine lock away while an agent's model is built
_failed = [0]                # starts that went wrong in a row
HALTS = {}                   # hash of the features up to and including one -> why it is not built


# Linux ends a helper when the thread that started it ends (hostos.end_with_parent), so one thread starts them all
_spawner = ThreadPoolExecutor(1, "builder-start")


class Lane:
    """One builder process and the work that waits for it."""
    def __init__(self, n):
        self.n, self.lock = n, threading.RLock()     # one job at a time
        self.proc = self.busy = self.tmp = None      # busy: (what, since)
        self.jobs, self.used = 0, 0.0                # that it has or that wait for it, and when the last one ended
        self.models = []                             # feature ids of the last models it built

    def get(self):
        if self.proc is None or self.proc.dead:
            self.tmp = self.tmp or tempfile.mkdtemp(prefix="groma-builder-")
            self.proc = Proc(self.tmp)
        return self.proc


_lanes = [Lane(0)]
_pick_lock = threading.Lock()
_sweeper = [None]


def _ids(job):
    f = job.get("features") or next((a for a in job.get("args") or [] if isinstance(a, list)), [])
    return {x["id"] for x in f if isinstance(x, dict) and x.get("id")}


def _may_spare():
    if os.environ.get("GROMA_BUILDER_SPARES"):
        return len(_lanes) <= int(os.environ["GROMA_BUILDER_SPARES"])
    mb = hostos.free_memory_mb()
    return len(_lanes) <= min(SPARES, hostos.cores() - 1) and (mb is None or mb >= SPARE_FREE_MB)


def _pick(job):
    """The lane for a job, which then counts as taken: where its model is being built or was built last, else a free one."""
    ids = _ids(job)
    with _pick_lock:
        mine = [l for l in _lanes if any(ids & m for m in l.models)]
        lane = next((l for l in mine if l.jobs and any(ids & m for m in l.models[-l.jobs:])), None) or next((l for l in mine if not l.jobs), None) \
            or next((l for l in _lanes if not l.jobs), None)
        if lane is None and job["op"] != "warm" and _may_spare():
            lane = Lane(max(l.n for l in _lanes) + 1)
            _lanes.append(lane)
            if _sweeper[0] is None:
                _sweeper[0] = threading.Thread(target=_sweep, name="builder-spares", daemon=True)
                _sweeper[0].start()
        lane = lane or min(_lanes, key=lambda l: l.jobs)
        lane.jobs += 1
        lane.models = [m for m in lane.models if not ids & m][-7:] + [ids]
        return lane


def _sweep():
    """Spare processes end when they have had nothing to do for a while."""
    while True:
        time.sleep(15)
        with _pick_lock:
            old = [l for l in _lanes[1:] if not l.jobs and time.time() - l.used > SPARE_IDLE]
            for l in old:
                _lanes.remove(l)
            last = len(_lanes) == 1
            if last:
                _sweeper[0] = None
        for l in old:
            _end(l)
        if last:
            return


def _end(lane):
    if lane.proc is not None:
        lane.proc.kill()
    if lane.tmp:
        shutil.rmtree(lane.tmp, ignore_errors=True)


class Gone(Exception):
    """The process ended in the middle of the work."""


class Follow:
    """How far one rebuild is (/api/regen/progress). looks: pieces of the model as it is so far, as JSON."""
    def __init__(self, grow=False, stale=None):
        self.i, self.n, self.feature, self.at, self.since = 0, 0, None, None, time.time()
        self.grow, self.stale, self.stopped = grow, stale, False
        self.lane = None            # the Lane it waits for
        self.asked = False          # stale() is the user's Stop (a request with X-Progress)
        self.looks, self.rev, self.first, self.waiting = [], 0, 0, True
        self.heard = time.time()
        self.also = None            # a request with a line of its own follows the rebuild too: also(done, total, text)

    def step(self, i, n, feature):
        if (i, feature) != (self.i, self.feature) or self.n != n:
            self.since = time.time()
        self.i, self.n, self.feature, self.at, self.heard = i, n, feature, None, time.time()
        if self.also:
            self.also(i, n, "feature")

    def sink(self, done, total, text=""):
        self.at, self.heard = (done, total, text), time.time()

    def look(self, body, fresh):
        """body: JSON list of pieces. fresh: they replace the ones before"""
        if fresh:
            self.looks, self.first = [], self.rev
        self.looks.append(body)
        self.rev += 1

    def json(self, have=0):
        d = {"i": self.i, "n": self.n, "feature": self.feature, "at": self.at, "t": round(time.time() - self.since, 1),
             "rev": self.rev}
        b = self.waiting and (self.lane.busy if self.lane else busy())
        if b:
            d["waiting"] = b[0]
        looks = self.looks[max(0, have - self.first):] if self.rev > have else []
        if looks:
            d["fresh"] = have <= self.first
        head = json.dumps(d, separators=(",", ":")).encode()
        if not looks:
            return head
        return head[:-1] + b',"parts":[' + b",".join(x[1:-1] for x in looks if len(x) > 2) + b"]}"


class Proc:
    def __init__(self, tmp, give_way=False):
        env = dict(os.environ, GROMA_SYSPATH=json.dumps([p for p in sys.path if p]), GROMA_WORKER_ROOT=_ROOT,
                   GROMA_WORKER_DOCS=_DOCS, GROMA_WORKER_TMP=tmp)
        if give_way:
            env["GROMA_GIVE_WAY"] = "1"
        kw = hostos.no_window_low_priority() if give_way else hostos.no_window()
        self.p = _spawner.submit(subprocess.Popen, [sys.executable, "-u", os.path.join(os.path.dirname(os.path.abspath(__file__)), "builder_process.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, **kw).result()
        hostos.end_with_me(self.p)
        self.ready = self.dead = self.killed = False
        self._w = threading.Lock()

    def send(self, obj):
        with self._w:
            try:
                self.p.stdin.write(json.dumps(obj).encode() + b"\n")
                self.p.stdin.flush()
            except (OSError, ValueError):
                raise Gone("it does not answer") from None

    def _read(self, n):
        b = self.p.stdout.read(n) if n else b""
        if len(b) < n:
            self.dead = True
            raise Gone("it ended")
        return b

    def frame(self):
        """(head, body) of the next message"""
        h, b = struct.unpack(">II", self._read(8))
        return json.loads(self._read(h)), self._read(b)

    def kill(self):
        self.killed = self.dead = True
        try:
            self.p.kill()
            self.p.wait(5)
        except Exception:
            pass


class Outline:
    """The edges of a STEP or IGES file, from its text, while the kernel reads the real model (modeloutline.py)"""
    def __init__(self, path, place, follow):
        self.p = None
        threading.Thread(target=self._run, args=(path, place, follow), name="outline", daemon=True).start()
        self.ended = False

    def _run(self, path, place, follow):
        try:
            self.p = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "modeloutline.py"), path, json.dumps(place)],
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      env=dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p)), **hostos.no_window())
            for line in self.p.stdout:
                if self.ended:
                    break
                follow.look(line.strip(), False)
            self.p.stdout.close()
            self.p.wait()
        except (OSError, ValueError):
            pass

    def end(self):
        self.ended = True
        if self.p:
            try:
                self.p.kill()
            except OSError:
                pass


def setup(root, docs):
    global _ROOT, _DOCS
    _ROOT, _DOCS = root, docs
    for old in glob.glob(os.path.join(tempfile.gettempdir(), "groma-build*-*")):      # of an engine that was ended the hard way
        try:
            if time.time() - os.path.getmtime(old) > 2 * 86400:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass
    start()


def start():
    """Have it ready before it is needed (loading the kernel takes about a second)."""
    main = _lanes[0]
    if available() and main.lock.acquire(blocking=False):
        try:
            main.get()
        finally:
            main.lock.release()


def available():
    if not ENABLED or _ROOT is None or _failed[0] >= 2:
        return False
    if any(l.proc is not None and not l.proc.dead for l in _lanes):
        return True
    mb = hostos.free_memory_mb()
    return mb is None or mb >= MIN_FREE_MB


def busy():
    """(what, since) of the work that runs longest, or None"""
    return min((l.busy for l in list(_lanes) if l.busy), key=lambda b: b[1], default=None)


def stop():
    for l in list(_lanes):
        _end(l)


def restart():
    """After its code or the plugins changed: the next work starts a new one."""
    for l in list(_lanes):
        with l.lock:
            if l.proc is not None:
                l.proc.kill()
                l.proc = None


def _ask(job, follow, what):
    """One job, start to end. -> (head, body); None when it was stopped. Raises Gone or RuntimeError."""
    follow.waiting = True
    lane = follow.lane = _pick(job)
    try:
        with LET_GO() if LET_GO else contextlib.nullcontext():
            return _ask_lane(lane, job, follow, what)
    finally:
        with _pick_lock:
            lane.jobs -= 1
            lane.used = time.time()


def _ask_lane(lane, job, follow, what):
    with lane.lock:
        follow.waiting = False
        if follow.stopped or (follow.stale and follow.stale()):
            return None
        p = lane.get()
        follow.heard = time.time()
        lane.busy = (what, time.time())
        over = threading.Event()
        outline = None
        try:
            p.send(job)
            threading.Thread(target=_guard, args=(p, follow, over), name="builder-stop", daemon=True).start()
            while True:
                head, body = p.frame()
                t = head.pop("t")
                if t == "ready":
                    p.ready = True
                    _failed[0] = 0 if _failed[0] < 2 else 2
                elif t == "step":
                    follow.step(head["i"], head["n"], head["feature"])
                    outline = outline and outline.end()
                elif t == "at":
                    follow.sink(*head["at"])
                elif t == "look":
                    follow.look(body, head["fresh"])
                elif t == "outline":
                    outline = Outline(head["path"], head["place"], follow)
                elif t == "done":
                    return head, body
                elif t == "stopped":
                    return None
                elif t == "error":
                    raise _error(head)
        except Gone:
            if not p.ready and not p.killed:
                _failed[0] += 1
            if follow.stopped or p.killed:
                return None
            raise
        finally:
            over.set()
            if outline:
                outline.end()
            lane.busy = None
            if p.dead and p.ready:
                p.kill()
                lane.proc = Proc(lane.tmp)        # loads while nobody waits yet


def _error(head):
    kind = head.get("kind")
    if kind == "AgentError":
        import agent
        return agent.AgentError(head["error"])
    if kind in ("FeatureError", "DrawingError"):
        import plugins
        return plugins.FeatureError(head["error"])
    if kind == "UserError":
        from usererror import UserError
        return UserError(head["error"])
    logs.error("builder: %s\n%s", head["error"], head.get("trace") or "")
    return RuntimeError(head["error"])


def _guard(p, follow, over):
    """Ends work nobody wants any more: asks first, then ends the process if it stays inside one long operation."""
    asked = None
    while not over.wait(0.1):
        if not (follow.stopped or (follow.stale and follow.stale())):
            continue
        if asked is None:
            asked = time.time()
            try:
                p.send({"op": "stop"})
            except Gone:
                return
        quiet = time.time() - max(asked, follow.heard)
        if quiet > (STOP_AFTER if follow.stopped or follow.asked else SUPERSEDED_AFTER) and not over.is_set():
            logs.info("builder: ended in the middle of feature %s (%s)", follow.feature, "stopped" if follow.stopped else "replaced by a newer rebuild")
            p.kill()
            return


# ---- features that are not built again until something changes
def _upto(features, i):
    return hashlib.sha1(json.dumps(features[:i + 1], sort_keys=True, default=str).encode()).hexdigest()


def halt(features, i, why):
    if 0 <= i < len(features):
        HALTS[_upto(features, i)] = why
        while len(HALTS) > 50:
            HALTS.pop(next(iter(HALTS)))
        return True
    return False


def unhalt(features):
    """Build again: forget why these features were not built."""
    for i in range(len(features)):
        HALTS.pop(_upto(features, i), None)


def _with_halts(features):
    if not HALTS:
        return features
    out = list(features)
    for i in range(len(features)):
        why = HALTS.get(_upto(features, i))
        if why:
            out[i] = dict(features[i], __halt=why)
    return out


STOPPED = "Stopped while it was being built. Change it, or right-click it and choose Build again."
CRASHED = "The geometry kernel crashed while building this. Try other values."


def _model_job(job, features, rollback, follow, what):
    """A job that builds features. A feature that is stopped or crashes is marked, and the rest is built without it."""
    for _ in range(4):
        f = _with_halts(features)
        try:
            got = _ask(dict(job, features=f, rollback=rollback), follow, what)
        except Gone:
            if not available():
                raise
            at = follow.i
            logs.error("the builder crashed at feature %s of %s (%s)", at + 1, follow.n, follow.feature)
            if follow.n and at < follow.n and halt(features, at, CRASHED):
                continue
            if not follow.n:             # it does not even begin: the engine builds models itself from now on
                _failed[0] = 2
                raise
            raise RuntimeError("The geometry kernel crashed while the view was made") from None
        if got is None and follow.stopped and not (follow.stale and follow.stale()):
            if follow.n and follow.i < follow.n and halt(features, follow.i, STOPPED):
                follow.stopped = False
                continue
        return got
    raise RuntimeError("The geometry kernel crashed")


def regen(features, rollback, detail, follow=None, what="a rebuild"):
    """regen.regenerate there -> (JSON bytes, has errors); None when it was stopped or replaced"""
    follow = follow or _here()
    _hurry(features)
    got = _model_job({"op": "regen", "detail": detail, "grow": follow.grow}, features, rollback, follow, what)
    return None if got is None else (got[1], bool(got[0]["errors"]))


_warming = [None]


def warm(features, rollback, stale=None):
    follow = Follow(stale=stale)
    me = _warming[0] = (features, follow)
    try:
        _model_job({"op": "warm"}, features, rollback, follow, "the model to be ready for editing")
    finally:
        if _warming[0] is me:
            _warming[0] = None


def _hurry(features):
    """Someone waits for these features: a model that is only made ready stops, unless it is at something they need."""
    w = _warming[0]
    if w:
        same = next((i for i, (a, b) in enumerate(zip(w[0], features)) if a != b), min(len(w[0]), len(features)))
        if w[1].i >= same or w[1].n == 0:
            old = w[1].stale
            w[1].stale = lambda: True
            w[1].asked = old is None or w[1].i >= same


# ---- what regen.py asks (regen.ELSEWHERE = this module)
def _here():
    """A Follow that passes reports on to whoever follows the present thread."""
    sink, stop = progress.current_sink()
    f = Follow(stale=stop)
    f.asked = True
    if sink:
        def step(i, n, feature, _s=Follow.step):
            _s(f, i, n, feature)
            if n > 1:
                sink(i, n, "feature")

        def at(done, total, text=""):
            f.at, f.heard = (done, total, text), time.time()
            if f.n <= 1 and total:
                sink(done, total, text)
        f.step, f.sink = step, at
    return f


def regenerate(features, rollback, detail):
    """None: build it here after all"""
    try:
        got = regen(features, rollback, detail)
    except Gone:
        return None
    if got is None:
        raise progress.Stopped()
    return json.loads(got[0])


def run(studio):
    """Studio.run there; the finished state is loaded into studio. False: build it here after all."""
    import shapestore
    try:
        got = _model_job({"op": "run"}, studio.asked, studio.rollback, _here(), "a model")
    except Gone:
        return False
    if got is None:
        raise progress.Stopped()
    head, _ = got
    if not head.get("file"):
        return False
    try:
        snap, colours = shapestore.load(head["file"])
    except Exception as e:
        logs.warn("builder: the model could not be taken over (%s); building it in the engine", e)
        return False
    finally:
        shapestore.remove(head["file"])
    studio.restore(snap)
    studio.taken_over(colours)
    studio.timings, studio.reused, studio.skipped = head["timings"], head["reused"], head["skipped"]
    return True


def call(name, args):
    try:
        got = _ask({"op": "call", "fn": name, "args": args}, _here(), name.replace("_", " "))
    except Gone:
        raise RuntimeError("The geometry kernel crashed (%s)" % name.replace("_", " ")) from None
    if got is None:
        raise progress.Stopped()
    return json.loads(got[1])
