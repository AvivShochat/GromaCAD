"""Converts the meshes of Import features before a rebuild needs them, in a helper process (mesh_worker.py): some take
minutes, and the engine must go on answering. A rebuild with such a feature waits here, without the engine's lock; other
Part Designs are built meanwhile, and the window asks how far it is (live) and shows it (ui/js/meshlive.js).

The result is handed over on disk (documents/_built/faces), so whichever process rebuilds the Part Design finds it. A
conversion nobody waits for any more (the dialog was cancelled, or triangles are wanted after all) is stopped."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import hostos
import incontext
import logs

IDLE = 60.0          # seconds a helper without work stays, for the next mesh
GRACE = 3.0          # seconds a conversion goes on when nobody waits: a dialog asks again for the same one on every change
_ROOT = _DOCS = None
_cv = threading.Condition()
_jobs = {}           # what mesh_import says -> _Job
_idle = []           # helpers without work: (helper, since)
_serial = [0]


def setup(root, doc_dir):
    global _ROOT, _DOCS
    _ROOT, _DOCS = root, doc_dir


def most():
    return 2 if hostos.cores() > 3 else 1


class _Helper:
    def __init__(self):
        env = dict(os.environ, GROMA_SYSPATH=json.dumps([p for p in sys.path if p]), GROMA_WORKER_DOCS=_DOCS)
        self.p = subprocess.Popen([sys.executable, "-u", os.path.join(os.path.dirname(os.path.abspath(__file__)), "mesh_worker.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                  text=True, encoding="utf-8", bufsize=1, **hostos.no_window_low_priority())

    def kill(self):
        try:
            self.p.kill()
            self.p.wait(5)
        except Exception:
            pass


class _Job:
    def __init__(self, what, path):
        _serial[0] += 1
        self.id, self.what, self.path = _serial[0], what, path
        self.waiting = {}            # waiter -> (key of its request, feature id)
        self.left = time.time()      # since when nobody waits
        self.since = time.time()
        self.state = {"stage": "wait"}
        self.rev = self.mesh = self.kinds = 0
        self.helper = None
        self.stopped = self.over = False
        self.dir = tempfile.mkdtemp(prefix="groma-mesh-")

    def stop(self):
        """(holding _cv)"""
        self.stopped = True
        if self.helper:
            self.helper.kill()
        _cv.notify_all()


def _take():
    """(holding _cv) a helper that runs, or None when a new one is needed"""
    while _idle:
        h, _ = _idle.pop()
        if h.p.poll() is None:
            return h
    return None


def _tell(job, ans):
    with _cv:
        job.rev += 1
        if ans.get("mesh"):
            job.mesh, job.kinds = ans["mesh"], 0
            job.state = {"stage": "find" if job.what[4] else "write", "tris": ans["tris"]}
            return
        job.kinds = ans.pop("kinds", job.kinds)
        job.state = dict(ans, tris=job.state.get("tris"))


def _ask(job, broken):
    """Runs the job in a helper; False when the helper stopped by itself."""
    with _cv:
        if job.stopped:
            return True
        h = _take()
        if h is None:
            h = _Helper()
        job.helper = h
        job.state = {"stage": "start"}
        job.rev += 1
    name, scale, tol, tris, find = job.what
    ok = False
    try:
        h.p.stdin.write(json.dumps({"path": job.path, "scale": scale, "tol": tol, "most": tris, "find": find, "dir": job.dir, "broken": broken}) + "\n")
        h.p.stdin.flush()
        for line in h.p.stdout:
            if not line.startswith("@@"):
                continue
            ans = json.loads(line[2:])
            if "ready" in ans:
                continue
            if "done" in ans or "error" in ans:
                ok = "done" in ans or bool(ans.get("user"))      # (a user's problem: the rebuild meets it again and says so)
                if not ok:
                    logs.warn("converting a mesh failed: %s", ans["error"])
                break
            _tell(job, ans)
    except (OSError, ValueError):
        pass
    with _cv:
        job.helper = None
        if ok and not job.stopped:
            _idle.append((h, time.time()))
        else:
            h.kill()
        return ok or job.stopped


def _run(job):
    try:
        with _cv:
            while not job.stopped and sum(1 for j in _jobs.values() if j.helper) >= most():
                _cv.wait(1)
        broken = 0
        while not _ask(job, broken) and broken < 2:
            broken += 1
            logs.warn("a mesh could not be converted%s", " at all" if broken > 1 else ": keeping its triangles")
    except Exception as e:
        logs.warn("converting a mesh outside the engine failed: %s", e)
    finally:
        with _cv:
            job.over = True
            if _jobs.get(job.what) is job:
                del _jobs[job.what]
            _cv.notify_all()
        shutil.rmtree(job.dir, ignore_errors=True)


def _tidy():
    """Stops conversions nobody waits for, and helpers that had nothing to do for a while."""
    while True:
        time.sleep(0.5)
        with _cv:
            now = time.time()
            queue = any(j.waiting and not j.helper for j in _jobs.values())
            for j in list(_jobs.values()):
                if not j.waiting and not j.stopped and now - j.left > (0.6 if queue else GRACE):
                    del _jobs[j.what]
                    j.stop()
            for x in [x for x in _idle if now - x[1] > IDLE]:
                _idle.remove(x)
                x[0].kill()
            if not _jobs and not _idle:
                _tidier[0] = None
                return


_tidier = [None]


def _start_tidier():
    """(holding _cv)"""
    if _tidier[0] is None:
        _tidier[0] = threading.Thread(target=_tidy, name="mesh-jobs", daemon=True)
        _tidier[0].start()


def warm_up():
    """A mesh was uploaded: have a helper ready, it takes a second or two to start."""
    with _cv:
        if _ROOT is None or _idle or any(j.helper for j in _jobs.values()):
            return
        _idle.append((_Helper(), time.time()))
        _start_tidier()


def needed(engine, features, rollback=None):
    """[(what, path, feature id)] of the meshes this Part Design imports that were not converted yet"""
    out, d = [], engine.import_files_dir()
    if not d or _ROOT is None:
        return out
    for f in incontext.all_features(features if rollback is None else features[:max(0, int(rollback))]):
        if f.get("suppressed") or f.get("type") != "import":
            continue
        what = engine.mesh_import(f)
        path = what and os.path.join(d, what[0])
        if not what or not os.path.exists(path):
            continue
        key = engine.mesh_import_key(path, *what[1:])
        kept = engine._mesh_faces_file(key)
        if kept and key not in engine._import_cache and not os.path.exists(kept):
            out.append((what, path, f.get("id")))
    return out


def ready(engine, features, rollback=None, stale=None, key=None):
    """Waits until the meshes of a Part Design are converted. False when the request was replaced meanwhile (stale)."""
    for what, path, fid in needed(engine, features, rollback):
        me = object()
        with _cv:
            job = _jobs.get(what)
            if job is None or job.stopped:
                job = _jobs[what] = _Job(what, path)
                threading.Thread(target=_run, args=(job,), name="mesh-job", daemon=True).start()
                _start_tidier()
            job.waiting[me] = (key, fid)
            try:
                while not job.over and not job.stopped:
                    if stale is not None and stale():
                        return False
                    _cv.wait(0.2)
            finally:
                job.waiting.pop(me, None)
                job.left = time.time()
            if job.stopped:
                return False
    return True


def live(key):
    """What is converted now for the window's Part Design (or its preview)"""
    with _cv:
        out = []
        for j in _jobs.values():
            fid = next((f for k, f in j.waiting.values() if k and (k == key or k == key + ":p")), None)
            if fid is not None:
                out.append(dict(j.state, job=j.id, feature=fid, rev=j.rev, mesh=j.mesh, kinds=j.kinds, find=j.what[4],
                                seconds=round(time.time() - j.since, 1)))
        return out


def data(job_id, name):
    """mesh<n>.bin or kinds.bin of a running conversion, or None"""
    with _cv:
        job = next((j for j in _jobs.values() if j.id == job_id), None)
    if job is None or not (name == "kinds" or name.startswith("mesh") and name[4:].isdigit()):
        return None
    try:
        with open(os.path.join(job.dir, name + ".bin"), "rb") as fh:
            return fh.read()
    except OSError:
        return None


def stop():
    with _cv:
        for j in list(_jobs.values()):
            j.stop()
        for h, _ in _idle:
            h.kill()
        _idle.clear()
