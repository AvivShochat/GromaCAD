"""Groma MCP bridge for clients that only speak stdio (Claude Desktop, some Gemini/Grok setups).

It forwards every JSON-RPC message to the Groma engine's HTTP MCP endpoint
(http://127.0.0.1:8765/mcp) and starts the engine in the background if it isn't running.
Standard library only, so FreeCAD's bundled python.exe can run it:

    "C:\\Program Files\\FreeCAD 1.1\\bin\\python.exe" C:\\path\\to\\groma\\mcp\\groma_mcp.py

Environment: GROMA_PORT (default 8765), FREECAD_DIR (if FreeCAD is installed somewhere unusual).
"""
import json
import os
import hashlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

# Renamed from Strata: launchers, Claude extensions and MCP configs made before the rename still set STRATA_*.
for _k, _v in list(os.environ.items()):
    if _k.startswith("STRATA_"):
        os.environ.setdefault("GROMA_" + _k[7:], _v)

PORT = int(os.environ.get("GROMA_PORT", "8765"))
URL = "http://127.0.0.1:%d" % PORT
ROOT = os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # set when run from a Claude extension


def log(*a):
    sys.stderr.write("[groma-mcp] " + " ".join(str(x) for x in a) + "\n")
    sys.stderr.flush()


def engine_up():
    try:
        urllib.request.urlopen(URL + "/api/status", timeout=1.5).read()
        return True
    except Exception:
        return False


def freecad_python():
    """A python that can import FreeCAD: this one, $FREECAD_DIR, or a standard install."""
    here = os.path.dirname(sys.executable)
    if os.path.exists(os.path.join(here, "FreeCAD.pyd")) or os.path.exists(os.path.join(here, "FreeCAD.so")):
        return sys.executable
    cands = []
    if os.environ.get("FREECAD_DIR"):
        cands.append(os.environ["FREECAD_DIR"])
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        for v in ("FreeCAD 26.3", "FreeCAD 1.1", "FreeCAD 1.0"):
            cands.append(os.path.join(base, v))
    for c in cands:
        exe = os.path.join(c, "bin", "python.exe")
        if os.path.exists(exe):
            return exe
    return None


def start_engine():
    py = freecad_python()
    args = [py or sys.executable, os.path.join(ROOT, "engine", "server.py"), "--idle-exit"]
    if py is None:
        log("FreeCAD not found; starting the approximate mock engine. Install FreeCAD 1.1 for real geometry.")
        args.append("--mock")
    flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
    logf = open(os.path.join(ROOT, "engine.log"), "ab")
    subprocess.Popen(args, cwd=os.path.join(ROOT, "engine"), stdout=logf, stderr=logf, stdin=subprocess.DEVNULL,
                     creationflags=flags, close_fds=True)
    for _ in range(60):
        if engine_up():
            log("engine started")
            return True
        time.sleep(0.5)
    return False


def forward(msg):
    data = json.dumps(msg).encode()
    for attempt in range(2):
        try:
            req = urllib.request.Request(URL + "/mcp", data, {"Content-Type": "application/json",
                                                              "Accept": "application/json, text/event-stream"})
            with urllib.request.urlopen(req, timeout=300) as r:
                body = r.read()
                return json.loads(body) if body.strip() else None
        except urllib.error.HTTPError as e:
            body = e.read()
            try:
                return json.loads(body)
            except ValueError:
                raise
        except (urllib.error.URLError, ConnectionError, OSError):
            if attempt == 0 and not engine_up():
                start_engine()
                continue
            raise


OUT_LOCK = threading.Lock()


def send(obj):
    with OUT_LOCK:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def watch_tools():
    """Tell the app when Groma's tool list changes (after a Groma update), so it can reload it."""
    last = None
    while True:
        time.sleep(30)
        try:
            body = urllib.request.urlopen(URL + "/api/agent/tools", timeout=5).read()
        except Exception:
            continue
        h = hashlib.sha1(body).hexdigest()
        if last is not None and h != last:
            log("tool list changed; notifying the client")
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        last = h


def main():
    # MCP messages are UTF-8. On Windows Python reads stdin as cp1252 by default, which turned "·" into "Â·"
    for stream in (sys.stdin, sys.stdout):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    if not engine_up():
        start_engine()
    threading.Thread(target=watch_tools, daemon=True).start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        try:
            out = forward(msg)
        except Exception as e:
            mid = msg.get("id") if isinstance(msg, dict) else None
            if mid is None:
                continue
            out = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "Groma engine unreachable: %s" % e}}
        if out is not None:
            send(out)


if __name__ == "__main__":
    main()
