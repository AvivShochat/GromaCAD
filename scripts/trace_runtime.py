"""Record which files a GromaCAD engine process actually loads, to decide what a trimmed FreeCAD runtime needs.

Run with FreeCAD's Python:

    python scripts/trace_runtime.py <out.json> [--script <file.py>] -- <script args>

It runs <file.py> (default: engine/server.py) in this process with runpy, then, when the process stops
(SIGTERM, SIGINT, normal exit or SystemExit), writes <out.json>:

    {"platform", "python", "executable", "freecad_version",
     "modules": [real paths of every sys.modules __file__],
     "libraries": [real paths of every loaded dynamic library]}

Libraries: macOS via dyld (_dyld_image_count / _dyld_get_image_name), Linux from /proc/self/maps, Windows via
K32EnumProcessModules. TRACE_EVERY=<seconds> also writes the file that often while running (Windows: a test
harness can only kill the process, which skips the final write). Standard library only.
"""
import atexit
import ctypes
import json
import os
import runpy
import signal
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_done = [False]
_lock = threading.Lock()     # the periodic write and the final one share a file: one at a time


def _real(p):
    try:
        return os.path.realpath(p)
    except (OSError, ValueError):
        return p


def module_files():
    out = set()
    for m in list(sys.modules.values()):
        f = getattr(m, "__file__", None)
        if isinstance(f, str) and f:
            out.add(_real(f))
    return sorted(out)


def library_files():
    out = set()
    if sys.platform == "darwin":
        try:
            dyld = ctypes.CDLL(None)
            dyld._dyld_image_count.restype = ctypes.c_uint32
            dyld._dyld_get_image_name.restype = ctypes.c_char_p
            dyld._dyld_get_image_name.argtypes = [ctypes.c_uint32]
            for i in range(dyld._dyld_image_count()):
                n = dyld._dyld_get_image_name(i)
                if n:
                    out.add(_real(n.decode("utf-8", "replace")))
        except Exception as e:  # noqa: BLE001
            out.add("<dyld error: %s>" % e)
    elif sys.platform == "win32":
        try:
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.GetCurrentProcess.restype = wintypes.HANDLE
            k32.K32EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.HMODULE), wintypes.DWORD,
                                                  ctypes.POINTER(wintypes.DWORD)]
            k32.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
            proc, need = k32.GetCurrentProcess(), wintypes.DWORD()
            mods = (wintypes.HMODULE * 4096)()
            if k32.K32EnumProcessModules(proc, mods, ctypes.sizeof(mods), ctypes.byref(need)):
                buf = ctypes.create_unicode_buffer(32768)
                for i in range(min(need.value // ctypes.sizeof(wintypes.HMODULE), 4096)):
                    if mods[i] and k32.GetModuleFileNameW(mods[i], buf, 32768):
                        out.add(_real(buf.value))
        except Exception as e:  # noqa: BLE001
            out.add("<psapi error: %s>" % e)
    elif sys.platform.startswith("linux"):
        try:
            with open("/proc/self/maps") as f:
                for line in f:
                    parts = line.split(None, 5)
                    if len(parts) == 6:
                        p = parts[5].strip()
                        if p.startswith("/") and (".so" in os.path.basename(p)):
                            out.add(_real(p))
        except OSError as e:
            out.add("<maps error: %s>" % e)
    return sorted(out)


def freecad_version():
    fc = sys.modules.get("FreeCAD")
    try:
        return fc.Version() if fc else None
    except Exception as e:  # noqa: BLE001
        return "<error: %s>" % e


def dump(path, final=True):
    with _lock:
        if _done[0]:
            return
        _done[0] = final
        data = {"platform": sys.platform, "python": sys.version, "executable": _real(sys.executable),
                "freecad_version": freecad_version(), "modules": module_files(), "libraries": library_files()}
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
        if final:
            print("trace_runtime: %d modules, %d libraries -> %s" % (len(data["modules"]), len(data["libraries"]), path),
                  file=sys.stderr, flush=True)


def main():
    argv = sys.argv[1:]
    rest = []
    if "--" in argv:
        i = argv.index("--")
        argv, rest = argv[:i], argv[i + 1:]
    if not argv:
        raise SystemExit(__doc__)
    out = os.path.abspath(argv[0])
    script = os.path.join(ROOT, "engine", "server.py")
    if "--script" in argv:
        script = os.path.abspath(argv[argv.index("--script") + 1])

    def on_signal(signum, frame):
        # SystemExit unwinds the script's main loop (and its server shutdown) back to the finally below
        sys.exit(128 + signum)

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    atexit.register(dump, out)
    every = float(os.environ.get("TRACE_EVERY", "0") or 0)
    if every > 0:
        def loop():
            while not _done[0]:
                time.sleep(every)
                try:
                    dump(out, final=False)
                except Exception:  # noqa: BLE001
                    pass
        threading.Thread(target=loop, daemon=True).start()
    sys.argv = [script] + rest
    sys.path.insert(0, os.path.dirname(script))
    try:
        runpy.run_path(script, run_name="__main__")
    finally:
        dump(out)


if __name__ == "__main__":
    main()
