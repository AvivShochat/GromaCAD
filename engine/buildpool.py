"""Builds several Part Designs at the same time when a document opens.

OpenCASCADE and Python only use one processor core per engine process, so a document's Part Designs used to be built one
after another. Here they are handed to a few helper processes (builder_process.py), which answer with the finished
full-detail result as gzipped JSON, the same bytes savedmodels keeps. The shapes stay in the helper: the engine builds
its own when a Part Design is opened for editing (/api/regen/warm), as it does for a model that came from disk.

The helpers stop after IDLE seconds. GROMA_BUILD_WORKERS sets how many (0 turns this off)."""
import gzip
import os
import shutil
import tempfile
import threading
import time

import builder
import hostos

WORKERS = 0        # how many now; decided each time a document needs them (how_many)
IDLE = 45.0
WORKER_MB = 350    # what one helper may need (about 160 MB with simple parts)
SPARE_MB = 1500    # left for the engine, the window and everything else


def how_many(cores=None, free_mb=None):
    """One core stays free for the window. A computer with two cores or little free memory gets no helpers."""
    if os.environ.get("GROMA_BUILD_WORKERS"):
        return int(os.environ["GROMA_BUILD_WORKERS"])
    n = min(6, (cores or hostos.cores()) - 1)
    free_mb = hostos.free_memory_mb() if free_mb is None else free_mb
    if free_mb is not None:
        n = min(n, int((free_mb - SPARE_MB) // WORKER_MB))
    return n if n > 1 else 0


def slots(cores=None, free_mb=None):
    """How many helpers the window may ask for at once (/api/status): "front" for the parts of the open assembly, which
    the engine builds along with them, "back" for tabs nobody looks at. One helper is worth it on two cores as well: it
    runs at low priority. 0: not enough memory for one; the engine then builds everything, one after another, and the
    other tabs while the user pauses."""
    cores = cores or hostos.cores()
    free_mb = hostos.free_memory_mb() if free_mb is None else free_mb
    n = how_many(cores, free_mb)
    forced = os.environ.get("GROMA_BUILD_WORKERS")
    if forced:
        return {"front": min(3, n), "back": min(n, max(1, min(3, cores // 4)))}
    front = 2 if free_mb is None or free_mb >= SPARE_MB + 2 * WORKER_MB else 1      # they give way, so two on two cores too
    room = cores > 1 and (free_mb is None or free_mb >= SPARE_MB + WORKER_MB)
    return {"front": max(front, min(3, n)), "back": min(max(n, 1), max(1, min(3, cores // 4)))} if room else {"front": 0, "back": 0}


_ROOT = _DOCS = None
_free, _all = [], set()
_cv = threading.Condition()
_last = [0.0]
_least = [1]         # helpers allowed where how_many says none (slots)
_reaper = [None]


class _Worker:
    def __init__(self):
        self.tmp = tempfile.mkdtemp(prefix="groma-build-")
        self.p = builder.Proc(self.tmp, give_way=True)

    def ask(self, job, follow=None):
        """-> (gzipped JSON answer, whether it has errors)"""
        self.p.send(dict(job, op="regen", detail="fine", once=True))
        while True:
            head, body = self.p.frame()
            if head["t"] == "done":
                return gzip.compress(body[:-1] + b',"saved":true}', 1), bool(head["errors"])
            if head["t"] == "error":
                raise RuntimeError(head["error"])
            if follow is not None and head["t"] == "step":
                follow.step(head["i"], head["n"], head["feature"])

    def kill(self):
        self.p.kill()
        shutil.rmtree(self.tmp, ignore_errors=True)


def setup(root, doc_dir):
    global _ROOT, _DOCS
    _ROOT, _DOCS = root, doc_dir


def available(one=False):
    """one: the window asked for a helper (slots), a single one is enough"""
    global WORKERS
    if _ROOT is None:
        return False
    with _cv:
        if not _all:          # helpers that already run keep their number
            WORKERS = how_many()
            if one and not WORKERS and _ROOT is not None and slots()["back"]:
                _least[0] = slots()["front"]
                return True
        return WORKERS > 0 or (one and bool(_all))


def build(features, rollback, stale=None, follow=None):
    """The full-detail result of a Part Design from a helper process: (gzipped JSON, has errors), or None when the
    request was replaced by a newer one while it waited (stale() is true). Raises when the helper failed: the caller
    then builds it in the engine itself."""
    with _cv:
        while not _free and len(_all) >= max(WORKERS, _least[0]):
            _cv.wait()
        w = _free.pop() if _free else None
        if w is None:
            w = _Worker()
            _all.add(w)
    ok = False
    try:
        if stale is not None and stale():
            ok = True
            return None
        r = w.ask({"features": features, "rollback": rollback}, follow)
        ok = True
        return r
    finally:
        if not ok:
            w.kill()
        with _cv:
            _last[0] = time.time()
            if ok:
                _free.append(w)
            else:
                _all.discard(w)
            if _reaper[0] is None:
                _reaper[0] = threading.Thread(target=_reap, name="build-pool", daemon=True)
                _reaper[0].start()
            _cv.notify()


def _reap():
    while True:
        time.sleep(5)
        with _cv:
            if time.time() - _last[0] < IDLE or len(_free) < len(_all):
                continue
            gone = list(_free)
            _free.clear()
            _all.clear()
            _reaper[0] = None
        for w in gone:
            w.kill()
        return


def stop():
    with _cv:
        gone = list(_all)
        _free.clear()
        _all.clear()
    for w in gone:
        w.kill()
