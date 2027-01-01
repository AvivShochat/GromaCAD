"""Which program on this computer sent a request: the process at the other end of the connection, and for the small
helpers AI apps start (the bridge in mcp/, curl, a shell) the app that started them. Used to ask the user about the
program that is really there, not only about the name it gives itself.

It shows and separates apps. It is no wall against a program that runs as the same user and wants to hide."""
import os
import re
import subprocess
import sys
import threading
import time

HELPERS = re.compile(r"^(python[\d.]*w?|curl|wget|sh|bash|dash|zsh|fish|env|cmd|powershell|pwsh|conhost|uvx?|timeout)$")
# what starts programs for the user: going further up than these says nothing
STARTERS = re.compile(r"^(explorer|systemd|init|launchd|services|svchost|sihost|wininit|winlogon|userinit|login|sshd.*|tmux.*|screen|"
                      r"gnome-shell|gnome-session.*|plasmashell|kwin.*|windowsterminal|openconsole|gnome-terminal.*|konsole|xterm|"
                      r"kitty|alacritty|terminal|iterm2?|wt|docker-init|tini|containerd-shim.*)$", re.I)
INTERPRETERS = re.compile(r"^(python[\d.]*w?|node|deno|bun|java|ruby|curl|wget|bash|sh|zsh|powershell|pwsh|cmd)$")
BROWSERS = re.compile(r"chrom|edge|firefox|safari|webkit|brave|opera|vivaldi|librewolf|waterfox|floorp|epiphany|headless[-_]shell|"
                      r"^(arc|zen|zen-bin|dia|comet|orion|thorium|duckduckgo)$", re.I)
_CHAINS, _LOCK = {}, threading.Lock()      # pid -> (time, [(pid, program path)])


def base(path):
    """'C:\\\\x\\\\Claude.exe' -> 'Claude', '/Applications/Claude.app' -> 'Claude'"""
    return re.sub(r"\.(exe|app)$", "", re.split(r"[\\/]", path or "")[-1], flags=re.I)


def whole(path):
    """A Mac app's helper programs count as the app itself."""
    m = re.match(r"(.+?\.app)/", path or "")
    return m.group(1) if m else path


# ---------------------------------------------------------------- Linux
def _linux_pid(port, server_port):
    want = None
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(f) as fh:
                for line in fh.readlines()[1:]:
                    c = line.split()
                    if int(c[1].rsplit(":", 1)[1], 16) == port and int(c[2].rsplit(":", 1)[1], 16) == server_port and c[9] != "0":
                        want = "socket:[%s]" % c[9]
        except (OSError, ValueError, IndexError):
            continue
    if not want:
        return None
    for pid in filter(str.isdigit, os.listdir("/proc")):
        d = "/proc/%s/fd" % pid
        try:
            names = os.listdir(d)
        except OSError:            # another user's program, or one that just ended
            continue
        for n in names:
            try:
                if os.readlink(os.path.join(d, n)) == want:
                    return int(pid)
            except OSError:        # a file it closed since the list was made: the others still count
                continue
    return None


def _linux_info(pid):
    with open("/proc/%d/stat" % pid) as fh:
        ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
    try:
        path = re.sub(r" \(deleted\)$", "", os.readlink("/proc/%d/exe" % pid))
    except OSError:
        with open("/proc/%d/comm" % pid) as fh:       # another user's process (systemd)
            path = fh.read().strip()
    return ppid, path


# ---------------------------------------------------------------- macOS
def _mac_pid(port, server_port):
    out = subprocess.run(["/usr/sbin/lsof", "-nP", "-iTCP:%d" % port, "-sTCP:ESTABLISHED", "-Fpn"],
                         capture_output=True, text=True, timeout=5).stdout
    pid = None
    for line in out.splitlines():
        if line[:1] == "p":
            pid = int(line[1:])
        elif line[:1] == "n" and re.search(r":%d->.*:%d$" % (port, server_port), line):
            return pid
    return None


def _mac_info(pid):
    out = subprocess.run(["/bin/ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.strip()
    ppid, path = out.split(None, 1)
    return int(ppid), path


# ---------------------------------------------------------------- Windows
def _win_pid(port, server_port):
    import ctypes
    import socket
    from ctypes import wintypes
    size = wintypes.DWORD(0)
    table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    table(None, ctypes.byref(size), False, 2, 5, 0)                 # AF_INET, TCP_TABLE_OWNER_PID_ALL
    for _ in range(4):
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buf))
        if table(buf, ctypes.byref(size), False, 2, 5, 0) == 0:
            break
    else:
        return None
    n = ctypes.cast(buf, ctypes.POINTER(wintypes.DWORD))[0]
    row = ctypes.cast(ctypes.byref(buf, 4), ctypes.POINTER(wintypes.DWORD * 6))     # state, local ip, port, remote ip, port, pid
    for i in range(n):
        if socket.ntohs(row[i][2] & 0xffff) == port and socket.ntohs(row[i][4] & 0xffff) == server_port:
            return int(row[i][5]) or None
    return None


def _win_proc(pid):
    """(program path, time it started) of a process"""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x1000, False, pid)                           # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        raise OSError("no access to process %d" % pid)
    try:
        n, buf = wintypes.DWORD(32768), ctypes.create_unicode_buffer(32768)
        path = buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
        t = [wintypes.FILETIME() for _ in range(4)]
        k.GetProcessTimes(h, *[ctypes.byref(x) for x in t])
        return path, (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
    finally:
        k.CloseHandle(h)


def _win_parent(pid):
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                    ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("ppid", wintypes.DWORD), ("pri", ctypes.c_long),
                    ("flags", wintypes.DWORD), ("exe", ctypes.c_wchar * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for f in (k.Process32FirstW, k.Process32NextW):
        f.argtypes = (wintypes.HANDLE, ctypes.POINTER(Entry))
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    snap = k.CreateToolhelp32Snapshot(2, 0)
    try:
        e = Entry(dwSize=ctypes.sizeof(Entry))
        more = k.Process32FirstW(snap, ctypes.byref(e))
        while more:
            if e.pid == pid:
                return int(e.ppid)
            more = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return 0


def _win_info(pid):
    path, born = _win_proc(pid)
    ppid = _win_parent(pid)
    try:
        if ppid and _win_proc(ppid)[1] > born:                      # the parent ended and its number was given out again
            ppid = 0
    except OSError:
        ppid = 0
    return ppid, path


if os.name == "nt":
    _pid, _info = _win_pid, _win_info
elif sys.platform == "darwin":
    _pid, _info = _mac_pid, _mac_info
else:
    _pid, _info = _linux_pid, _linux_info


def choose(chain):
    """The program to name, from [(pid, path)] with the sender first: past helpers up to the app that started them.
    When only a starter (the desktop, a terminal) is above them, it is the helper itself."""
    for _, path in chain:
        b = base(path)
        if STARTERS.match(b):
            break
        if not HELPERS.match(b.lower()):
            return path
    return chain[0][1] if chain else None


def find(port, server_port):
    """{"pid", "program", "app_pid"} of the process that connected from this local port; all None when it can't be told.
    app_pid: the running app itself (program), None for a helper that only lives for one call (curl in a terminal)."""
    try:
        pid = _pid(port, server_port)
        if not pid:
            return {"pid": None, "program": None, "app_pid": None}
        with _LOCK:
            t, chain = _CHAINS.get(pid, (0, None))
        if not chain or time.time() - t > 20:
            chain, p = [], pid
            while p and p > 1 and len(chain) < 12:
                try:
                    up, path = _info(p)
                except (OSError, ValueError, IndexError):
                    break
                chain.append((p, whole(path)))
                p = up
            with _LOCK:
                if len(_CHAINS) > 200:
                    _CHAINS.clear()
                _CHAINS[pid] = (time.time(), chain)
        program = choose(chain)
        app_pid = next((p for p, path in chain if path == program), None)
        if HELPERS.match(base(program).lower()) and not base(program).lower().startswith("python"):
            app_pid = None
        return {"pid": pid, "program": program, "app_pid": app_pid}
    except Exception:            # never let this stop a call: the user is then asked about an unknown program
        return {"pid": None, "program": None, "app_pid": None}
