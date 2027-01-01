"""Answers that are fetched later, so that slow work never holds on to a connection.

A browser opens at most six connections to the engine, shared by all of its windows. While six slow requests wait for
their answers (rebuilds, previews, checks, exports), everything else waits too: saving, menus that list documents, help,
even loading the page. So a request with an X-Later header that isn't done after a moment is answered with 202, its
work goes on here, and the window asks /api/later now and then whether the answer is ready (ui/js/later.js)."""
import copy
import io
import threading
import time

SOON = 0.5          # seconds a request may take before it is answered with "later"
KEEP = 180          # seconds an answer waits for a window that may be gone
_lock = threading.Lock()
_all = {}           # id -> _Later


class _Later:
    def __init__(self):
        self.out, self.ready, self.at, self.gone = io.BytesIO(), threading.Event(), None, False


def serve(handler, rid, work):
    """Run work(handler) for a request; its answer goes out now, or when the window comes back for it"""
    mine, twin = _Later(), copy.copy(handler)
    twin.rfile, twin.wfile = io.BytesIO(handler.read_body()), mine.out
    with _lock:
        for k in [k for k, v in _all.items() if v.at and time.time() - v.at > KEEP]:
            del _all[k]
        _all[rid] = mine

    def run():
        try:
            work(twin)
        finally:
            mine.at = time.time()
            mine.ready.set()
    threading.Thread(target=run, daemon=True).start()
    if mine.ready.wait(SOON):
        take(handler, rid)
    else:
        handler.send_json({"later": rid}, 202)


def state(ids):
    """-> (the ids that are ready, the ids nobody knows: the engine restarted)"""
    with _lock:
        return [i for i in ids if i in _all and _all[i].at], [i for i in ids if i not in _all]


def bye(window="", ids=()):
    """A window closed or was reloaded, or left a document (ids: what it asked for that one): nobody waits for these
    answers, so their builds don't keep what comes next waiting"""
    with _lock:
        for k, v in _all.items():
            if k in ids or window and k.startswith(window + "-"):
                v.gone = True


def gone(handler):
    """() -> True once the window that asked is gone"""
    with _lock:
        mine = _all.get((handler.headers.get("X-Later") or "")[:80])
    return lambda: mine is not None and mine.gone


def take(handler, rid):
    with _lock:
        mine = _all.pop(rid, None)
    if mine is None or not mine.at:
        return handler.send_json({"error": "This answer is gone. Try again."}, 410)
    handler._status = 200          # the answer has its own status line, and was logged when it was made
    handler.wfile.write(mine.out.getvalue())
