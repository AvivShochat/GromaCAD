"""Only GromaCAD's own page and programs on this computer may use the engine: other web pages are refused. Server mode
still works with its access code. No FreeCAD needed.
    python tests/own_page_only_test.py"""
import atexit
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LOCAL, SERVER = 8793, 8794
CODE = "test-code-1234"
failed = []


def start(port, *args, **env):
    home = tempfile.mkdtemp()
    for d in ("engine", "ui", "docs", "mcp", "plugins"):      # its own documents, logs and settings
        if os.name == "nt":
            subprocess.check_call(["cmd", "/c", "mklink", "/J", os.path.join(home, d), os.path.join(ROOT, d)], stdout=subprocess.DEVNULL)
        else:
            os.symlink(os.path.join(ROOT, d), os.path.join(home, d))
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "server.py"), "--mock", *args],
                         env=dict(os.environ, GROMA_ROOT=home, GROMA_PORT=str(port), GROMA_DEV="1", **env),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    atexit.register(p.kill)
    for _ in range(100):
        try:
            if ask(port, "GET", "/api/ping")[0] == 200:
                return
        except OSError:
            pass
        time.sleep(0.1)
    raise SystemExit("the engine on port %d did not start" % port)


def ask(port, method, path, body=None, host=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    h = {k.replace("_", "-"): v for k, v in headers.items()}
    h["Host"] = host or "127.0.0.1:%d" % port
    c.request(method, path, json.dumps(body).encode() if body is not None else None, h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, data, r.headers


def check(what, got, want):
    print("%s %s" % ("ok  " if got == want else "FAIL", what) + ("" if got == want else ": %r, not %r" % (got, want)))
    if got != want:
        failed.append(what)


CALL = {"tool": "list_documents", "arguments": {}}
PING = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
OTHER = "https://other.example"


def both(port, label):
    """What holds for requests from this computer, with and without server mode."""
    own = "http://127.0.0.1:%d" % port
    post = lambda path, body, **h: ask(port, "POST", path, body, **h)[0]   # noqa: E731
    get = lambda path, **h: ask(port, "GET", path, **h)[0]                 # noqa: E731
    check(label + "a program without Origin", post("/api/agent/call", CALL), 200)
    check(label + "an AI app over MCP", post("/mcp", PING), 200)
    check(label + "the app's own window", post("/api/agent/call", CALL, Origin=own, Sec_Fetch_Site="same-origin"), 200)
    check(label + "the window opened as localhost", post("/api/agent/call", CALL, host="localhost:%d" % port,
                                                          Origin="http://localhost:%d" % port), 200)
    check(label + "the window reads", get("/api/docs", Sec_Fetch_Site="same-origin"), 200)
    check(label + "an address typed in the browser", get("/api/status", Sec_Fetch_Site="none"), 200)
    check(label + "a link that opens the app", get("/", Sec_Fetch_Site="cross-site"), 200)
    for origin in (OTHER, "null", "http://localhost:3000", "http://127.0.0.1:%d.other.example" % port):
        check(label + "refused: a command from " + origin, post("/api/agent/call", CALL, Origin=origin), 403)
    check(label + "refused: saving from another site", post("/api/doc?name=Made+elsewhere", {"tabs": []}, Origin=OTHER), 403)
    check(label + "refused: MCP from another site", post("/mcp", PING, Origin=OTHER), 403)
    check(label + "refused: a plugin from another site", post("/api/p/drawings/render", {}, Origin=OTHER), 403)
    check(label + "refused: reading the API from another site", get("/api/ui/poll?client=x", Sec_Fetch_Site="cross-site"), 403)
    check(label + "nothing was saved", b"Made elsewhere" in ask(port, "GET", "/api/docs")[1], False)
    check(label + "no other site can frame the app", ask(port, "GET", "/")[2]["Content-Security-Policy"], "frame-ancestors 'self'")


start(LOCAL)
both(LOCAL, "")
for host in ("other.example:%d" % LOCAL, "127.0.0.1.other.example"):
    check("refused: another name for this computer, " + host,
          [ask(LOCAL, "POST", "/api/agent/call", CALL, host=host, Origin="http://" + host)[0], ask(LOCAL, "GET", "/api/docs", host=host)[0]], [403, 403])

cfg = tempfile.mkdtemp()
start(SERVER, "--remote", "--http", GROMA_ACCESS_CODE=CODE, XDG_CONFIG_HOME=cfg, APPDATA=cfg)
both(SERVER, "server mode: ")
lan = "192.168.1.20:%d" % SERVER         # how another computer or a phone addresses it
mine = "http://" + lan
check("server mode: no code, no answer", ask(SERVER, "POST", "/api/agent/call", CALL, host=lan)[0], 401)
check("server mode: an AI app with the code", ask(SERVER, "POST", "/api/agent/call", CALL, host=lan, Authorization="Bearer " + CODE)[0], 200)
st, _, hd = ask(SERVER, "GET", "/login?code=" + CODE, host=lan)
cookie = (hd["Set-Cookie"] or "").split(";")[0]
check("server mode: signing in", [st, cookie.startswith("groma_session=")], [303, True])
check("server mode: the phone viewer opens", ask(SERVER, "GET", "/mobile.html", host=lan, Cookie=cookie)[0], 200)
check("server mode: a signed-in page reads", ask(SERVER, "GET", "/api/docs", host=lan, Cookie=cookie, Sec_Fetch_Site="same-origin")[0], 200)
check("server mode: a signed-in page saves", ask(SERVER, "POST", "/api/agent/call", CALL, host=lan, Cookie=cookie, Origin=mine)[0], 200)
check("server mode: refused from another site", ask(SERVER, "POST", "/api/agent/call", CALL, host=lan, Cookie=cookie, Origin=OTHER)[0], 401)

print("%d failed" % len(failed) if failed else "all passed")
sys.exit(1 if failed else 0)
