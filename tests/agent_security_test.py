"""What an agent (or a shared project) may reach: the url guard and the expert-OpenFOAM guard.

No FreeCAD needed. Run: python tests/agent_security_test.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))

import safeurl                      # noqa: E402
import sim                          # noqa: E402
from safeurl import UrlNotAllowed   # noqa: E402
from usererror import UserError     # noqa: E402

fails = []


def blocks(url):
    try:
        safeurl.check_url(url)
        return False
    except UrlNotAllowed:
        return True


# --- url guard: only the public internet, only http/https, no credentials ---
for url in ["http://127.0.0.1:8765/mcp", "http://localhost/x", "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.26:8765/", "http://192.168.1.5/", "http://172.16.9.9/", "http://[::1]/",
            "file:///etc/passwd", "ftp://host/f", "https://user:pw@host/x", "http://0.0.0.0/"]:
    if not blocks(url):
        fails.append("url guard should block %r" % url)

for url in ["http://93.184.216.34/model.stl", "https://8.8.8.8/x"]:      # public literal IPs
    if blocks(url):
        fails.append("url guard should allow public %r" % url)


# --- expert OpenFOAM guard: plain dictionary text only, no code/library/include/shell entries ---
def append(custom):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "system"), exist_ok=True)
    files = {"controlDict": "system/controlDict", "fvSolution": "system/fvSolution"}
    for v in files.values():
        open(os.path.join(d, v), "w").close()
    try:
        sim.append_expert(d, files, custom)
        return True
    except UserError:
        return False


if not append({"fvSolution": "relaxationFactors { fields { p 0.8; } }"}):
    fails.append("a plain relaxation-factors entry should be allowed")

for name, custom in {
    "codeStream": {"controlDict": "x #codeStream { code #{ os << 1; #}; };"},
    "calc": {"controlDict": 'a #calc "1 + 1";'},
    "include": {"controlDict": '#include "/somewhere/else"'},
    "libs": {"controlDict": 'libs ("somelib.so");'},
    "coded": {"controlDict": "functions { f { type coded; redirectType r; } }"},
}.items():
    if append(custom):
        fails.append("expert guard should block %s" % name)

# --- a download follows the address it was checked at, and a redirect off the public internet is refused ---
import threading                                                    # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer          # noqa: E402


def _redirect_server(location):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", location)
            self.end_headers()

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


srv = _redirect_server("http://127.0.0.1:1/x")      # a redirect that leaves the public internet
try:
    # the front host is a local test server; pin it so the request reaches it, and let the redirect target
    # (a loopback address) go through the real guard, which must refuse the hop
    import ipaddress
    safeurl._resolve_public = lambda host: [ipaddress.ip_address("127.0.0.1")] if host == "front.test" \
        else (_ for _ in ()).throw(UrlNotAllowed("not public"))
    real_connect = safeurl._connect
    safeurl._connect = lambda u, ip, t: real_connect(u._replace(netloc="127.0.0.1:%d" % srv.server_address[1]),
                                                      ipaddress.ip_address("127.0.0.1"), t)
    try:
        safeurl.open_url("http://front.test/file.stl", timeout=3)
        fails.append("open_url should refuse a redirect that leaves the public internet")
    except UrlNotAllowed:
        pass
finally:
    srv.shutdown()


# --- the DXF and picture tools read a named file through the host guard, not directly ---
import agentsketch                    # noqa: E402


class _Host:
    def read_agent_file(self, path, limit=None):
        raise agentsketch.AgentError("went through read_agent_file")

    def fetch_url(self, url, timeout=60, limit=None):
        raise agentsketch.AgentError("went through fetch_url")


for a, where in ({"path": "/somewhere/file.dxf"}, "read_agent_file"), ({"url": "http://host/x"}, "fetch_url"):
    try:
        agentsketch.file_data(_Host(), a, 10, "drawing")
        fails.append("file_data should read %s through the host guard" % list(a)[0])
    except agentsketch.AgentError as e:
        if where not in str(e):
            fails.append("file_data %s did not go through %s" % (list(a)[0], where))


if fails:
    print("FAIL:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
print("agent_security_test: all checks passed")
