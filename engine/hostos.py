"""Operating-system differences in one place: app folders, opening a folder, processes on a port,
starting detached or windowless child processes, and finding FreeCAD and a Chrome-family browser.

Windows behaviour is what the app always did there; Linux and macOS get their native equivalents.
(Named hostos, not platform, so it doesn't shadow Python's own platform module: engine/ is on sys.path.)
"""
import glob
import os
import shutil
import signal
import subprocess
import sys

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
LINUX = not WINDOWS and not MAC

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


# ---------------------------------------------------------------- the Microsoft Store copy
# scripts/packaging/store/make_msix.ps1 puts store.json in the package. Windows then starts GromaCAD from a folder that
# can't be written, and redirects new files in AppData to a private folder that uninstalling deletes and that other
# programs don't see. So that copy keeps everything it writes, designs first, in <user>\\GromaCAD, and uses its own
# port: a normal copy on the same computer and this one never answer for each other.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.path.isfile(os.path.join(_ROOT, "store.json"))
STORE_PORT = 8775
DEFAULT_PORT = STORE_PORT if STORE else 8765
COMMAND = "gromacad.exe"                 # the command (app execution alias) that AI apps start, with "mcp"


def writable_root(root):
    """The folder with documents, exports, sim-results and logs: the program folder, except in the Store copy."""
    if not STORE:
        return root
    return os.environ.get("GROMA_STORE_HOME") or os.path.join(os.path.expanduser("~"), "GromaCAD")


def agent_command():
    """Full path of the command AI apps start in the Store copy. It stays the same when the Store updates the app;
    the program folder's own path has the version in it."""
    return os.path.join(os.environ.get("LOCALAPPDATA") or "", "Microsoft", "WindowsApps", COMMAND)


def _store_temp():
    """Temporary files go where the programs GromaCAD starts (WSL with OpenFOAM, slicers) can see them too."""
    d = os.path.join(writable_root(_ROOT), "temp")
    try:
        os.makedirs(d, exist_ok=True)
        os.environ["TEMP"] = os.environ["TMP"] = d
    except OSError:
        pass


if STORE:
    _store_temp()


def no_window():
    """Popen/run keyword arguments for a console tool that must not flash a window (Windows only)."""
    return {"creationflags": CREATE_NO_WINDOW} if WINDOWS else {}


def no_window_low_priority():
    """no_window() for a helper that gives way to other programs. Elsewhere it lowers itself (give_way)."""
    return {"creationflags": CREATE_NO_WINDOW | 0x00004000} if WINDOWS else {}      # BELOW_NORMAL_PRIORITY_CLASS


def give_way():
    """Called by a helper process on Linux and macOS: run after other programs when the processor is busy."""
    try:
        if not WINDOWS:
            os.nice(10)
    except OSError:
        pass


def end_with_parent():
    """Called by a helper process: end when the engine ends, also in the middle of a long kernel operation."""
    if LINUX:
        try:
            import ctypes
            ctypes.CDLL(None).prctl(1, 9)        # PR_SET_PDEATHSIG, SIGKILL
        except Exception:
            pass


_job = [None]


def end_with_me(p):
    """The same on Windows, where the engine says it: the helper belongs to a job that ends with this process."""
    if not WINDOWS:
        return
    try:
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = ctypes.c_void_p
        if _job[0] is None:
            _job[0] = k.CreateJobObjectW(None, None)
            info = (ctypes.c_byte * (144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112))()     # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            ctypes.c_uint32.from_buffer(info, 16).value = 0x2000                                 # ...KILL_ON_JOB_CLOSE
            k.SetInformationJobObject(ctypes.c_void_p(_job[0]), 9, ctypes.byref(info), len(info))
        k.AssignProcessToJobObject(ctypes.c_void_p(_job[0]), ctypes.c_void_p(int(p._handle)))
    except Exception:
        pass


def cores():
    """Processor cores this process may use."""
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 2


def free_memory_mb():
    """Memory programs can still take without swapping, in MB; None when the system doesn't tell."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail", "virt_total", "virt_avail", "virt_ext")]

            st = Status()
            st.length = ctypes.sizeof(Status)
            return st.avail // 1048576 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)) else None
        if sys.platform == "darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
            page = int(out.split("page size of ")[1].split()[0])
            pages = {k.strip(): int(v.strip(" .")) for k, v in (ln.split(":") for ln in out.splitlines()[1:] if ":" in ln)}
            return sum(pages.get("Pages " + k, 0) for k in ("free", "inactive", "speculative", "purgeable")) * page // 1048576
        with open("/proc/meminfo") as fh:
            return next(int(ln.split()[1]) for ln in fh if ln.startswith("MemAvailable")) // 1024
    except Exception:
        return None


def detached():
    """Popen keyword arguments for a child that outlives this process: detached, own group, no window on
    Windows; its own session elsewhere, so it isn't stopped with this process's terminal or group."""
    if WINDOWS:
        return {"creationflags": DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


def _use_bundled_certificates():
    """FreeCAD's Linux / macOS Python looks for HTTPS root certificates where it was built, not where it is: point
    it at the copy it carries (<prefix>/ssl/cacert.pem) so downloads and update checks can verify servers."""
    if WINDOWS or os.environ.get("SSL_CERT_FILE"):
        return
    try:
        import ssl
        if os.path.exists(ssl.get_default_verify_paths().openssl_cafile or ""):
            return
    except ImportError:
        return
    for name in ("cacert.pem", "cert.pem"):
        p = os.path.join(sys.prefix, "ssl", name)
        if os.path.isfile(p):
            os.environ["SSL_CERT_FILE"] = p
            return


_use_bundled_certificates()


# ---------------------------------------------------------------- app folders
def _home():
    return os.path.expanduser("~")


def config_dir():
    """Settings (publish.json, update.json …): %APPDATA%\\GromaCAD, ~/.config/gromacad,
    ~/Library/Application Support/GromaCAD."""
    if STORE:
        return os.path.join(writable_root(_ROOT), "settings")
    if WINDOWS:
        return os.path.join(os.environ.get("APPDATA") or os.path.join(_home(), "AppData", "Roaming"), "GromaCAD")
    if MAC:
        return os.path.join(_home(), "Library", "Application Support", "GromaCAD")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config"), "gromacad")


def data_dir():
    """Machine-local data (OpenFOAM choice, caches): %LOCALAPPDATA%\\GromaCAD (or ~\\GromaCAD when that
    variable is missing, as before), ~/.local/share/gromacad, ~/Library/Application Support/GromaCAD."""
    if STORE:
        return os.path.join(writable_root(_ROOT), "settings")
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA") or _home(), "GromaCAD")
    if MAC:
        return os.path.join(_home(), "Library", "Application Support", "GromaCAD")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(_home(), ".local", "share"), "gromacad")


def window_profile_dir():
    """Browser profile of the app window, kept apart from the user's own browser profile.
    Windows: %LOCALAPPDATA%\\Groma\\window, the folder Groma.vbs has always used."""
    if STORE:        # the browser's own files: private to the app, gone when it is uninstalled
        return os.path.join(os.environ.get("LOCALAPPDATA") or _home(), "GromaCAD-Store", "window")
    if WINDOWS:
        return os.path.join(os.environ.get("LOCALAPPDATA") or _home(), "Groma", "window")
    return os.path.join(data_dir(), "window")


# ---------------------------------------------------------------- folders and processes
def open_folder(path):
    """Show a folder in the system file manager. Returns False when nothing could open it."""
    try:
        if WINDOWS:
            os.startfile(path)
        elif MAC:
            subprocess.Popen(["open", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True)
        else:
            opener = shutil.which("xdg-open") or shutil.which("gio")
            if not opener:
                return False
            args = [opener, "open", path] if opener.endswith("gio") else [opener, path]
            subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        return True
    except OSError:
        return False


def listening_pids(port):
    """PIDs (as strings) of processes listening on a local TCP port."""
    pids = set()
    if WINDOWS:
        r = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, creationflags=CREATE_NO_WINDOW)
        for line in r.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[1].endswith(":%d" % port) and parts[3] == "LISTENING":
                pids.add(parts[4])
        return pids
    if shutil.which("lsof"):
        r = subprocess.run(["lsof", "-nP", "-t", "-iTCP:%d" % port, "-sTCP:LISTEN"], capture_output=True, text=True)
        pids.update(p.strip() for p in r.stdout.split() if p.strip().isdigit())
        if pids:
            return pids
    if shutil.which("ss"):
        import re
        r = subprocess.run(["ss", "-ltnpH", "sport = :%d" % port], capture_output=True, text=True)
        pids.update(re.findall(r"pid=(\d+)", r.stdout))
    return pids


def kill_pid(pid):
    """Stop a process at once (taskkill /F on Windows, SIGKILL elsewhere)."""
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=CREATE_NO_WINDOW)
        return
    try:
        os.kill(int(pid), signal.SIGKILL)
    except (OSError, ValueError):
        pass


def kill_image(name):
    """Stop every process with this program name; returns the tool's output."""
    if WINDOWS:
        r = subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True, creationflags=CREATE_NO_WINDOW)
    else:
        r = subprocess.run(["pkill", "-KILL", "-x", name], capture_output=True)
    return (r.stdout + r.stderr).decode("utf-8", "ignore")


def exe_name(name):
    """A program's file name on this system: blockMesh -> blockMesh.exe on Windows."""
    return name + ".exe" if WINDOWS and not name.lower().endswith(".exe") else name


# ---------------------------------------------------------------- FreeCAD and the browser
def freecad_python_in(folder):
    """The Python of a FreeCAD install folder (Windows bin\\python.exe, a Linux AppImage's usr/bin/python),
    or None."""
    names = [os.path.join("bin", "python.exe")] if WINDOWS else [os.path.join("bin", "python3"), os.path.join("bin", "python")]
    for n in names:
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            return p
    return None


def freecad_dirs():
    """Candidate FreeCAD install folders, best first: the trimmed copy a GromaCAD package carries (<root>/freecad,
    as Groma.vbs prefers it too), FREECAD_DIR, then standard places."""
    root = os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = [os.path.join(root, "freecad")]
    if os.environ.get("FREECAD_DIR"):
        out.append(os.environ["FREECAD_DIR"])
    if WINDOWS:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
            for v in ("FreeCAD 26.3", "FreeCAD 1.1", "FreeCAD 1.0"):
                out.append(os.path.join(base, v))
    elif MAC:
        # MAC: the macOS thread owns these paths (FreeCAD.app layout, trimmed runtime)
        out += ["/Applications/FreeCAD.app/Contents/Resources", os.path.join(_home(), "Applications", "FreeCAD.app", "Contents", "Resources")]
    else:
        # an AppImage unpacked with --appimage-extract into ~/Applications/freecad-<version>/squashfs-root
        apps = os.path.join(_home(), "Applications")
        out += sorted(glob.glob(os.path.join(apps, "freecad*", "squashfs-root", "usr")), reverse=True)
        out += sorted(glob.glob(os.path.join(apps, "freecad*", "usr")), reverse=True)
        out += ["/usr/lib/freecad", "/usr/lib/freecad-python3", "/usr/local/lib/freecad"]
    return out


def find_freecad():
    """(folder, python) of the first FreeCAD install found, or (None, None)."""
    for d in freecad_dirs():
        py = freecad_python_in(d)
        if py:
            return d, py
    return None, None


def find_browser():
    """A Chrome-family browser that supports --app windows, or None."""
    if WINDOWS:
        e = os.environ.get
        cands = [os.path.join(e("ProgramFiles", r"C:\Program Files"), r"Google\Chrome\Application\chrome.exe"),
                 os.path.join(e("ProgramFiles(x86)", r"C:\Program Files (x86)"), r"Google\Chrome\Application\chrome.exe"),
                 os.path.join(e("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
                 os.path.join(e("ProgramFiles(x86)", r"C:\Program Files (x86)"), r"Microsoft\Edge\Application\msedge.exe"),
                 os.path.join(e("ProgramFiles", r"C:\Program Files"), r"Microsoft\Edge\Application\msedge.exe")]
        return next((c for c in cands if os.path.isfile(c)), None)
    if MAC:
        apps = ["Google Chrome.app/Contents/MacOS/Google Chrome", "Chromium.app/Contents/MacOS/Chromium",
                "Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "Brave Browser.app/Contents/MacOS/Brave Browser"]
        cands = [os.path.join(base, a) for base in ("/Applications", os.path.join(_home(), "Applications")) for a in apps]
        return next((c for c in cands if os.path.isfile(c)), None)
    for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge",
              "microsoft-edge-stable", "brave-browser"):
        p = shutil.which(n)
        if p:
            return p
    return None
