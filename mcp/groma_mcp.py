"""Groma MCP bridge for clients that only speak stdio (Claude Desktop, some Gemini/Grok setups).

It forwards every JSON-RPC message to the Groma engine's HTTP MCP endpoint
(http://127.0.0.1:8765/mcp) and starts the engine in the background if it isn't running.
Standard library only, so FreeCAD's bundled python.exe can run it:

    "C:\\Program Files\\FreeCAD 1.1\\bin\\python.exe" C:\\path\\to\\groma\\mcp\\groma_mcp.py

Environment: GROMA_PORT (default 8765), FREECAD_DIR (if FreeCAD is installed somewhere unusual).

GromaCAD on another computer (server mode, docs/REMOTE.md): set GROMA_URL to its address and GROMA_ACCESS_CODE to
its access code, and GROMA_CA to the server's certificate (groma-ca.crt, for its HTTPS address) unless this
computer already trusts it. The bridge then needs only Python 3 (no GromaCAD or FreeCAD on this computer) and never starts an
engine here. Download it from the server's window: menu > Connect an AI agent.
"""
import json
import os
import hashlib
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid

# Renamed from Strata: launchers, Claude extensions and MCP configs made before the rename still set STRATA_*.
for _k, _v in list(os.environ.items()):
    if _k.startswith("STRATA_"):
        os.environ.setdefault("GROMA_" + _k[7:], _v)

PORT = int(os.environ.get("GROMA_PORT", "8765"))
REMOTE_URL = (os.environ.get("GROMA_URL") or "").strip().rstrip("/")
if REMOTE_URL.endswith("/mcp"):
    REMOTE_URL = REMOTE_URL[:-4]
URL = REMOTE_URL or "http://127.0.0.1:%d" % PORT
CODE = (os.environ.get("GROMA_ACCESS_CODE") or "").strip()
HEADERS = {"Authorization": "Bearer " + CODE} if CODE else {}
HEADERS["X-Groma-Session"] = uuid.uuid4().hex      # keeps the agents apart that work at the same time (engine/agentdesk.py)
CTX = None
if URL.startswith("https:"):
    import ssl
    CTX = ssl.create_default_context(cafile=os.path.expanduser(os.environ["GROMA_CA"]) if os.environ.get("GROMA_CA") else None)
ROOT = os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # set when run from a Claude extension
sys.path.insert(0, os.path.join(ROOT, "engine"))
try:
    import hostos  # noqa: E402  (engine/hostos.py: OS differences, standard library only)
except ImportError:    # the bridge alone, for GromaCAD on another computer
    hostos = None


def get(path, timeout):
    return urllib.request.urlopen(urllib.request.Request(URL + path, headers=HEADERS), timeout=timeout, context=CTX).read()


def log(*a):
    """Time stamped, to stderr (the AI app's own MCP log) and to logs/mcp.log next to the engine's log."""
    line = "%s [groma-mcp %d] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), " ".join(str(x) for x in a))
    sys.stderr.write(line)
    sys.stderr.flush()
    if REMOTE_URL:     # the bridge alone on another computer: the AI app's MCP log is enough
        return
    try:
        d = os.path.join(ROOT, "logs")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "mcp.log")
        if os.path.exists(p) and os.path.getsize(p) > 1024 * 1024:
            os.replace(p, p + ".1")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def engine_up():
    try:
        get("/api/status", 1.5)
        return True
    except urllib.error.HTTPError:    # it answered (a wrong access code is reported per call)
        return True
    except Exception:
        return False


def freecad_python():
    """A python that can import FreeCAD: this one, $FREECAD_DIR, or a standard install."""
    here = os.path.dirname(sys.executable)
    if os.path.exists(os.path.join(here, "FreeCAD.pyd")) or os.path.exists(os.path.join(here, "FreeCAD.so")):
        return sys.executable
    return hostos.find_freecad()[1]


def start_engine():
    if REMOTE_URL or hostos is None:
        log("GromaCAD at %s is not answering. Start it there (gromacad --server) and check GROMA_URL." % URL)
        return False
    py = freecad_python()
    args = [py or sys.executable, os.path.join(ROOT, "engine", "server.py"), "--idle-exit"]
    if py is None:
        log("FreeCAD not found; starting the approximate mock engine. Install FreeCAD 1.1 for real geometry.")
        args.append("--mock")
    logf = open(os.path.join(ROOT, "engine.log"), "ab")
    subprocess.Popen(args, cwd=os.path.join(ROOT, "engine"), stdout=logf, stderr=logf, stdin=subprocess.DEVNULL,
                     close_fds=True, **hostos.no_window())
    for _ in range(60):
        if engine_up():
            log("engine started")
            return True
        time.sleep(0.5)
    return False


def forward(msg):
    data = json.dumps(msg).encode()
    info = (msg.get("params") or {}).get("clientInfo") if isinstance(msg, dict) and msg.get("method") == "initialize" else None
    if isinstance(info, dict):       # the app's own name goes with every call, for the question in the GromaCAD window
        HEADERS["X-Groma-Client"] = re.sub(r"[^\x20-\x7e]", "", str(info.get("title") or info.get("name") or ""))[:60]
    for attempt in range(2):
        try:
            req = urllib.request.Request(URL + "/mcp", data, dict(HEADERS, **{"Content-Type": "application/json",
                                                                             "Accept": "application/json, text/event-stream"}))
            with urllib.request.urlopen(req, timeout=300, context=CTX) as r:
                body = r.read()
                return json.loads(body) if body.strip() else None
        except urllib.error.HTTPError as e:
            if e.code in (401, 429):
                raise RuntimeError("GromaCAD at %s refused the access code (GROMA_ACCESS_CODE): %s" % (URL, e.read().decode("utf-8", "replace")))
            body = e.read()
            try:
                return json.loads(body)
            except ValueError:
                raise
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            if "CERTIFICATE_VERIFY_FAILED" in str(e):
                raise RuntimeError("this computer doesn't trust the HTTPS certificate of GromaCAD at %s: set GROMA_CA to "
                                   "the downloaded groma-ca.crt (from Connect an AI agent in its window)" % URL)
            what = msg.get("params", {}).get("name") or msg.get("method") if isinstance(msg, dict) else "?"
            if attempt == 0 and not engine_up():
                log("engine not answering (%s: %s); starting it" % (what, e))
                start_engine()
                continue
            log("engine call %s failed: %s (the engine answers /api/status, so it is running but this call did not finish)" % (what, e))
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
            body = get("/api/agent/tools", 5)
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
