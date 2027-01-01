"""Engine logging: one timestamped, size-capped log per engine port, crash dumps, start/stop markers, slow-lock reports.

    logs/engine.log            the main engine (port 8765); test engines write logs/engine-<port>.log
    logs/engine.log.1, .2      older parts (each file stops at MAX_BYTES, so the folder stays under ~15 MB per port)
    logs/crash.log             native crashes (segfault, abort): Python stacks of every thread, from faulthandler
    logs/engine-<port>.running present while an engine runs; found at start = the previous engine died or was killed

Everything the engine prints (tracebacks included) also goes through here with a time stamp, so engine.log
from the launchers keeps working and logs/ holds the same lines with times.
"""
import atexit
import faulthandler
import json
import os
import platform
import sys
import threading
import time
import traceback

MAX_BYTES = 5 * 1024 * 1024
KEEP = 2
_lock = threading.Lock()
_state = {"fh": None, "path": None, "port": None, "dir": None, "marker": None, "stopped": False, "crash": None,
          "errors": 0, "last_error": None, "unclean": False}
_orig = {"out": sys.stdout, "err": sys.stderr}


def _stamp():
    t = time.time()
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) + ".%03d" % int((t % 1) * 1000)


def _rotate():
    p = _state["path"]
    try:
        if os.path.getsize(p) < MAX_BYTES:
            return
    except OSError:
        return
    try:
        _state["fh"].close()
    except Exception:
        pass
    for i in range(KEEP, 0, -1):
        src = p if i == 1 else "%s.%d" % (p, i - 1)
        dst = "%s.%d" % (p, i)
        try:
            if os.path.exists(src):
                os.replace(src, dst)
        except OSError:
            pass
    _state["fh"] = open(p, "a", encoding="utf-8", errors="replace")


def _write_file(text):
    fh = _state["fh"]
    if fh is None:
        return
    with _lock:
        try:
            fh.write(text)
            fh.flush()
            _rotate()
        except Exception:
            pass


def log(level, msg, *args):
    """log("info", "agent %s took %.1fs", name, dt). Levels: debug info warn error."""
    if args:
        try:
            msg = msg % args
        except Exception:
            msg = "%s %r" % (msg, args)
    line = "%s %-5s [%s] %s\n" % (_stamp(), level.upper(), threading.current_thread().name, msg)
    _write_file(line)
    if level == "error" and not str(msg).startswith("window "):   # the window reports its own errors itself
        _count_error(msg)
    if level in ("warn", "error") or _state["fh"] is None:
        try:
            _orig["err"].write(line)
            _orig["err"].flush()
        except Exception:
            pass


def _count_error(msg):
    """Engine errors the window offers to report (GET /api/ui/poll carries the count and the newest one)."""
    msg = str(msg).strip()
    now = time.time()
    # "POST /api/regen -> 500" right after the traceback that caused it: the same error, and the traceback says more
    if " -> " in msg.split("\n")[0] and now - _state.get("last_error_t", 0) < 2:
        return
    _state["errors"] += 1
    _state["last_error"] = msg.splitlines()[0][:300] if msg else "error"
    _state["last_error_t"] = now


def error_count():
    return _state["errors"]


def last_error():
    return _state["last_error"]


def previous_unclean():
    """True when the engine before this one on this port crashed, froze or was killed."""
    return _state["unclean"]


def info(msg, *a):
    log("info", msg, *a)


def warn(msg, *a):
    log("warn", msg, *a)


def error(msg, *a):
    log("error", msg, *a)


class _Tee:
    """sys.stdout / sys.stderr: passes text on unchanged and copies whole lines, time stamped, into the log."""
    def __init__(self, stream, tag):
        self.stream, self.tag, self.buf = stream, tag, ""
        self.local = threading.local()

    def write(self, s):
        try:
            self.stream.write(s)
        except Exception:
            pass
        if getattr(self.local, "busy", False):
            return len(s)
        self.local.busy = True
        try:
            with _lock:
                self.buf += s
                lines = self.buf.split("\n")
                self.buf = lines.pop()
            for l in lines:
                if self.tag == "ERR" and l.startswith("Traceback (most recent call last)"):
                    _count_error("traceback printed by the engine")
                elif self.tag == "ERR" and _state["last_error"] == "traceback printed by the engine" and l.strip() \
                        and not l.startswith((" ", "Traceback")):
                    _state["last_error"] = l.strip()[:300]          # the exception line that ends the traceback
                if l.strip():
                    _write_file("%s %-5s [%s] %s\n" % (_stamp(), self.tag, threading.current_thread().name, l))
        finally:
            self.local.busy = False
        return len(s)

    def flush(self):
        try:
            self.stream.flush()
        except Exception:
            pass

    def __getattr__(self, k):
        return getattr(self.stream, k)


def _git_commit(root):
    try:
        head = open(os.path.join(root, ".git", "HEAD")).read().strip()
        if head.startswith("ref: "):
            ref = head[5:]
            p = os.path.join(root, ".git", ref)
            if os.path.exists(p):
                return ref.split("/")[-1] + " " + open(p).read().strip()[:10]
            return ref.split("/")[-1]
        return head[:10]
    except Exception:
        return None


def setup(root, port, extra=None):
    """Open logs/, write the START marker and say whether the previous engine on this port ended cleanly."""
    d = os.path.join(root, "logs")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = None
    _state.update(port=port, dir=d)
    if d:
        name = "engine.log" if port == 8765 else "engine-%d.log" % port
        _state["path"] = os.path.join(d, name)
        try:
            _state["fh"] = open(_state["path"], "a", encoding="utf-8", errors="replace")
            _rotate()
        except OSError:
            _state["fh"] = None
        try:   # native crashes: faulthandler writes the stack of every thread straight to this file
            _state["crash"] = open(os.path.join(d, "crash.log"), "a")
            _state["crash"].write("\n==== %s engine pid %d port %d started (a dump below this line is a crash)\n"
                                  % (_stamp(), os.getpid(), port))
            _state["crash"].flush()
            faulthandler.enable(file=_state["crash"], all_threads=True)
        except Exception:
            pass
    sys.stdout = _Tee(_orig["out"], "OUT")
    sys.stderr = _Tee(_orig["err"], "ERR")
    info("==== START engine pid %d port %d | %s | python %s | %s | %s", os.getpid(), port,
         _git_commit(root) or "no git", platform.python_version(), platform.platform(), " ".join(sys.argv[1:]))
    if extra:
        info("     %s", extra)
    if d:
        m = os.path.join(d, "engine-%d.running" % port)
        try:
            if os.path.exists(m):
                prev = json.load(open(m))
                alive = _pid_alive(prev.get("pid"))
                if alive:
                    warn("another engine (pid %s, started %s) is still running on port %d", prev.get("pid"), prev.get("started"), port)
                else:
                    _state["unclean"] = True
                    _state["prev_pid"] = prev.get("pid")
                    warn("the previous engine (pid %s, started %s) did not stop cleanly: it crashed, froze and was killed, "
                         "or the computer shut down. Native crash stacks, if any, are in logs/crash.log",
                         prev.get("pid"), prev.get("started"))
            with open(m, "w") as fh:
                json.dump({"pid": os.getpid(), "started": _stamp()}, fh)
            _state["marker"] = m
        except Exception:
            pass
    atexit.register(lambda: stopped("process exit"))
    threading.excepthook = _thread_hook


def _pid_alive(pid):
    if not pid or pid == os.getpid():
        return False
    try:
        if os.name == "nt":
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            code = ctypes.c_ulong()
            ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
            ctypes.windll.kernel32.CloseHandle(h)
            return code.value == 259
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def _thread_hook(a):
    if a.exc_type is SystemExit:
        return
    error("uncaught exception in thread %s:\n%s", a.thread.name if a.thread else "?",
          "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)).rstrip())


def stopped(why):
    """STOP marker: call before every deliberate exit (os._exit skips atexit)."""
    if _state["stopped"]:
        return
    _state["stopped"] = True
    info("==== STOP engine pid %d: %s", os.getpid(), why)
    m = _state.get("marker")
    if m:
        try:
            os.remove(m)
        except OSError:
            pass
    try:
        faulthandler.disable()
        if _state["crash"]:
            _state["crash"].write("==== %s engine pid %d stopped cleanly (%s)\n" % (_stamp(), os.getpid(), why))
            _state["crash"].flush()
    except Exception:
        pass


def exit_now(why, code=0):
    stopped(why)
    os._exit(code)


def tail(n=200, level=None, contains=None):
    """Last n lines of this engine's log (for the window's log viewer and the agent's read_log tool)."""
    p = _state.get("path")
    if not p or not os.path.exists(p):
        return []
    with _lock:
        lines = []
        for path in ("%s.1" % p, p):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    lines += fh.read().splitlines()
            except OSError:
                pass
    if level:
        want = {"error": ("ERROR", "ERR"), "warn": ("ERROR", "ERR", "WARN")}.get(level)
        if want:
            lines = [l for l in lines if len(l) > 24 and l[24:29].strip() in want]
    if contains:
        lines = [l for l in lines if contains.lower() in l.lower()]
    return lines[-max(1, min(int(n), 2000)):]


def stacks():
    """Where every thread is right now (for slow-lock reports)."""
    names = {t.ident: t.name for t in threading.enumerate()}
    skip = ("threading.py", "socketserver.py", "selectors.py", "http/server.py", "http\\server.py", "logs.py")
    out = []
    for tid, fr in sys._current_frames().items():
        frames = [f for f in traceback.extract_stack(fr) if not f.filename.endswith(skip)]
        if not frames or names.get(tid) == "lock-watch":
            continue
        out.append("-- thread %s: %s" % (names.get(tid, tid), " <- ".join(
            "%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name) for f in reversed(frames[-6:]))))
    return "\n".join(out)


class WatchedLock:
    """ENGINE_LOCK with a memory: who holds it, doing what, since when. Waits over WAIT_WARN seconds are logged
    with the holder; a hold over HOLD_WARN seconds logs every thread's stack once (that is how a stuck
    "Rebuilding..." shows up in the log)."""
    WAIT_WARN = 5.0
    HOLD_WARN = float(os.environ.get("GROMA_LOCK_WARN", "60"))

    def __init__(self):
        self._l = threading.RLock()
        self.owner = None
        self.what = None
        self.since = None
        self.depth = 0
        self.reported = False
        self._tls = threading.local()

    def label(self, what):
        """Name the work about to take the lock in this thread ("regen", "agent extrude", ...)."""
        self._tls.what = what

    def acquire(self, blocking=True, timeout=-1):
        t0 = time.time()
        got = self._l.acquire(blocking, timeout)
        if got:
            if self.depth == 0:
                waited = time.time() - t0
                me = threading.current_thread().name
                what = getattr(self._tls, "what", None)
                if waited > self.WAIT_WARN:
                    warn("waited %.1fs for the engine lock (%s); it was busy with: %s", waited, what or me, self._last or "?")
                self.owner, self.what, self.since, self.reported = me, what, time.time(), False
            self.depth += 1
        return got

    _last = None

    def release(self):
        self.depth -= 1
        if self.depth == 0:
            held = time.time() - (self.since or time.time())
            self._last = "%s (%s, held %.1fs)" % (self.what or "?", self.owner, held)
            if held > 20:
                info("engine lock held %.1fs by %s", held, self.what or self.owner)
            self.owner = self.what = self.since = None
        self._l.release()

    def let_go(self):
        """Context manager: this thread gives the lock away, if it has it, and takes it back at the end."""
        return _LetGo(self)

    def mine(self):
        return self._l._is_owned()

    __enter__ = acquire

    def __exit__(self, *a):
        self.release()

    def watch(self):
        """Background check, every few seconds: report a lock that has been held too long, once per hold."""
        def run():
            while True:
                time.sleep(5)
                s = self.since
                if s and not self.reported and time.time() - s > self.HOLD_WARN:
                    self.reported = True
                    warn("engine lock held for %.0fs by %s (%s): rebuilds and agent edits are waiting. Thread stacks:\n%s",
                         time.time() - s, self.what or "?", self.owner, stacks())
        threading.Thread(target=run, name="lock-watch", daemon=True).start()


class _LetGo:
    def __init__(self, lock):
        self.lock, self.n = lock, 0

    def __enter__(self):
        if self.lock.mine():
            self.what, self.n = self.lock.what, self.lock.depth
            for _ in range(self.n):
                self.lock.release()

    def __exit__(self, *a):
        if self.n:
            self.lock.label(self.what)
            for _ in range(self.n):
                self.lock.acquire()


def rss_mb():
    """This process's memory in MB (None when it can't be read)."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + \
                           [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                                                           "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                                                           "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
            c = PMC()
            c.cb = ctypes.sizeof(c)
            ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb)
            return c.WorkingSetSize // (1024 * 1024)
        with open("/proc/self/status") as fh:
            for l in fh:
                if l.startswith("VmRSS"):
                    return int(l.split()[1]) // 1024
    except Exception:
        return None
