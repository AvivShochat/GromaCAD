"""Real progress of anything that takes a moment, and a way to stop it.

Code that works through a list says how far it is:

    for i, pair in enumerate(pairs):
        progress.report(i, len(pairs), "pair")

Nothing listens most of the time; then a report costs next to nothing. A request that wants to be followed runs inside
listen(sink), and every report made by that thread goes to sink(done, total, text). A report is also the moment where
work that the user stopped ends: it raises Stopped. Only report what was really done: never a guess or a timer."""
import threading
import time

_tls = threading.local()
EVERY = 0.1          # seconds between two reports that are passed on


class Stopped(BaseException):
    """The user pressed Stop, or newer work replaced this. Not an Exception, so no feature takes it for a failure."""


class listen:
    """with listen(sink, stop): reports of this thread go to sink(done, total, text); stop() true ends the work"""
    def __init__(self, sink=None, stop=None):
        self.now = (sink, stop)

    def __enter__(self):
        self.before, self.last = getattr(_tls, "now", None), getattr(_tls, "last", 0)
        _tls.now, _tls.last = self.now, 0
        return self

    def __exit__(self, *a):
        _tls.now, _tls.last = self.before, self.last


def report(done, total, text=""):
    now = getattr(_tls, "now", None)
    if now is None:
        return
    sink, stop = now
    if stop is not None and stop():
        raise Stopped()
    t = time.time()
    if sink is not None and t - _tls.last >= EVERY:
        _tls.last = t
        sink(done, total, text)


def each(items, text=""):
    """for x in each(list, "hole"): the same loop, with a report for every item"""
    items = list(items)
    for i, x in enumerate(items):
        report(i, len(items), text)
        yield x


# ---- requests the window follows (/api/progress?id=, /api/stop?id=)
_lock = threading.Lock()
JOBS = {}


class Job:
    """One request the window follows: what it is at, and whether it was stopped."""
    def __init__(self, jid, gone=lambda: False):
        """gone: () -> True when nobody waits for it any more"""
        self.gone = gone
        self.id, self.t0, self.stopped = jid, time.time(), False
        self.done = self.total = 0
        self.text, self.on_stop = "", None

    def sink(self, done, total, text=""):
        self.done, self.total, self.text = done, total, text

    def __enter__(self):
        with _lock:
            JOBS[self.id] = self
        self._l = listen(self.sink, lambda: self.stopped or self.gone())
        self._l.__enter__()
        return self

    def __exit__(self, *a):
        self._l.__exit__()
        with _lock:
            if JOBS.get(self.id) is self:
                del JOBS[self.id]

    def stop(self):
        self.stopped = True
        if self.on_stop:
            self.on_stop()


def current_sink():
    """(sink, stop) of this thread, for code that passes the work on to another process"""
    return getattr(_tls, "now", None) or (None, None)
