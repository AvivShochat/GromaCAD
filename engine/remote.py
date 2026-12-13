"""Server mode: other computers on the network use this engine and app from a browser.

Off by default: the engine listens on 127.0.0.1 only and nothing changes. Server mode starts with

    server.py --remote                  listen on every network address of this computer (0.0.0.0)
    server.py --host 192.168.1.20       listen on one address (any address that isn't 127.x / ::1 is server mode)
    GROMA_REMOTE=1 / GROMA_HOST=…       the same, for launchers

In server mode every request needs the access code, except requests from this computer itself to
127.0.0.1 / localhost (the local window and local AI agents work as before):

  * a browser signs in once at /login (or opens the link the engine prints, …/login?code=…) and gets a
    cookie (HttpOnly, SameSite=Strict) that stays for 30 days;
  * scripts and AI agents send  Authorization: Bearer <code>.

The code is made once and kept in <config dir>/remote.json (owner-only file); GROMA_ACCESS_CODE sets your own
(at least 8 characters) and --new-code makes a new one, which signs every browser out. After 10 wrong codes
from one address in 5 minutes that address is refused for 5 minutes.

Plain HTTP is fine on a home network you trust; the code and the designs cross the network unencrypted.
--tls-cert / --tls-key (GROMA_TLS_CERT / GROMA_TLS_KEY) serve HTTPS with your own certificate instead.
"""
import hashlib
import hmac
import html
import ipaddress
import json
import os
import secrets
import socket
import sys
import threading
import time
from urllib.parse import parse_qs, quote, urlparse

import hostos

COOKIE = "groma_session"
COOKIE_DAYS = 30
MAX_FAILS = 10
FAIL_WINDOW = 300
LOCAL_NAMES = ("127.0.0.1", "localhost", "::1")


def _arg(name):
    """The value after --name on the command line, or None."""
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def is_loopback(host):
    host = (host or "").strip("[]")
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ---------------------------------------------------------------- settings
HOST = _arg("--host") or os.environ.get("GROMA_HOST") or ""
if not HOST:
    HOST = "0.0.0.0" if ("--remote" in sys.argv or os.environ.get("GROMA_REMOTE") == "1") else "127.0.0.1"
ENABLED = not is_loopback(HOST)
TLS_CERT = _arg("--tls-cert") or os.environ.get("GROMA_TLS_CERT") or ""
TLS_KEY = _arg("--tls-key") or os.environ.get("GROMA_TLS_KEY") or ""
SCHEME = "https" if TLS_CERT else "http"

if ENABLED:
    # a restarted engine (update, dev restart) is started from this environment: keep the same mode
    os.environ["GROMA_HOST"] = HOST
    if TLS_CERT:
        os.environ["GROMA_TLS_CERT"] = TLS_CERT
        os.environ["GROMA_TLS_KEY"] = TLS_KEY


def _code_file():
    return os.path.join(hostos.config_dir(), "remote.json")


def _new_code():
    """16 letters and digits in groups of four (80 bits): easy to type on another computer."""
    abc = "abcdefghjkmnpqrstuvwxyz23456789"
    raw = "".join(secrets.choice(abc) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def load_code():
    """The access code: GROMA_ACCESS_CODE, else the saved one, else a new one (saved, owner-only)."""
    env = os.environ.get("GROMA_ACCESS_CODE")
    if env:
        if len(env) < 8:
            raise SystemExit("GROMA_ACCESS_CODE must be at least 8 characters.")
        return env
    path = _code_file()
    if "--new-code" not in sys.argv:
        try:
            with open(path) as fh:
                code = json.load(fh).get("code") or ""
            if len(code) >= 8:
                return code
        except (OSError, ValueError):
            pass
    code = _new_code()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump({"code": code}, fh)
    os.replace(path + ".tmp", path)
    return code


CODE = load_code() if ENABLED else ""
# the cookie holds a value derived from the code, never the code itself; a new code signs every browser out
SESSION = hmac.new(CODE.encode(), b"groma-session", hashlib.sha256).hexdigest() if ENABLED else ""

_fails = {}
_fails_lock = threading.Lock()


def _blocked(ip):
    with _fails_lock:
        now = time.time()
        t = [x for x in _fails.get(ip, []) if now - x < FAIL_WINDOW]
        _fails[ip] = t
        return len(t) >= MAX_FAILS


def _fail(ip):
    with _fails_lock:
        _fails.setdefault(ip, []).append(time.time())


def _same(a, b):
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def check_code(given):
    """Codes are also compared without spaces and dashes, in lower case: 'ABCD EFGH …' typed by hand works."""
    norm = lambda s: "".join((s or "").replace("-", " ").split()).lower()   # noqa: E731
    return _same(norm(given), norm(CODE)) or _same(given, CODE)


# ---------------------------------------------------------------- per request
def _host_name(handler):
    h = (handler.headers.get("Host") or "").strip()
    if h.startswith("["):
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def is_local(handler):
    """A request from this computer to 127.0.0.1 / localhost. The Host check keeps a web page that rebinds its
    own name to 127.0.0.1 from counting as local."""
    return is_loopback(handler.client_address[0]) and is_loopback(_host_name(handler))


def _cookie(handler):
    for part in (handler.headers.get("Cookie") or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            return v
    return ""


def _origin_ok(handler):
    """Cross-site requests never carry the SameSite=Strict cookie; this is a second guard for state changes."""
    origin = handler.headers.get("Origin")
    if not origin or origin == "null" and handler.command == "GET":
        return True
    o = urlparse(origin)
    return o.netloc == (handler.headers.get("Host") or "")


def authorized(handler):
    """True when the request may go on. Always true when server mode is off."""
    if not ENABLED or is_local(handler):
        return True
    ip = handler.client_address[0]
    auth = handler.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        if _blocked(ip):
            return False
        if check_code(auth[7:].strip()):
            return True
        _fail(ip)
        return False
    return _same(_cookie(handler), SESSION) and _origin_ok(handler)


def origin_allowed(handler, origin):
    """For the MCP endpoint's Origin guard: in server mode a signed-in page on this server is allowed too."""
    if not ENABLED or not origin:
        return False
    return urlparse(origin).netloc == (handler.headers.get("Host") or "") and authorized(handler)


def _safe_next(nxt):
    nxt = nxt or "/"
    return nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else "/"


def _send(handler, code, body=b"", ctype="text/html; charset=utf-8", headers=()):
    handler.send_response(code)
    for k, v in headers:
        handler.send_header(k, v)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Frame-Options", "DENY")
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def _signed_in(handler, nxt):
    cookie = "%s=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s" % (
        COOKIE, SESSION, COOKIE_DAYS * 86400, "; Secure" if SCHEME == "https" else "")
    _send(handler, 303, headers=(("Location", _safe_next(nxt)), ("Set-Cookie", cookie)))


LOGIN_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>GromaCAD</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font:15px system-ui,sans-serif;background:#16181d;color:#e6e8ec;display:flex;align-items:center;
justify-content:center;height:100vh;margin:0}form{background:#1f2229;padding:28px 32px;border-radius:10px;width:320px}
h1{font-size:18px;margin:0 0 6px}p{color:#9aa1ad;font-size:13px;margin:0 0 18px}input{width:100%%;box-sizing:border-box;
padding:9px 10px;border-radius:6px;border:1px solid #3a3f4a;background:#14161a;color:inherit;font:inherit;margin-bottom:12px}
button{width:100%%;padding:9px;border:0;border-radius:6px;background:#3d7bfd;color:#fff;font:inherit;cursor:pointer}
.err{color:#ff7a7a}</style></head><body><form method="post" action="/login">
<h1>GromaCAD</h1><p>%s</p><input type="hidden" name="next" value="%s">
<input name="code" type="password" autocomplete="current-password" placeholder="Access code" autofocus required>
<button type="submit">Open GromaCAD</button></form></body></html>"""

HINT = "This GromaCAD runs on another computer. Enter the access code it shows when it starts."


def _login_page(handler, nxt, msg=HINT, code=200):
    body = (LOGIN_PAGE % (msg, html.escape(_safe_next(nxt), quote=True))).encode()
    _send(handler, code, body)


def gate(handler):
    """Call first in do_GET / do_POST. Returns True when the request was answered here (sign-in page, refusal)."""
    if not ENABLED:
        return False
    u = urlparse(handler.path)
    if u.path == "/login":
        return _login(handler, u)
    if authorized(handler):
        return False
    ip = handler.client_address[0]
    if _blocked(ip):
        _send(handler, 429, b'{"error":"Too many wrong access codes. Try again in a few minutes."}', "application/json")
        return True
    wants_page = handler.command == "GET" and "text/html" in (handler.headers.get("Accept") or "")
    if wants_page:
        _send(handler, 303, headers=(("Location", "/login?next=" + quote(handler.path, safe="")),))
    else:
        _send(handler, 401, b'{"error":"Sign in first: this GromaCAD needs its access code."}', "application/json",
              headers=(("WWW-Authenticate", 'Bearer realm="GromaCAD"'),))
    return True


def _login(handler, u):
    ip = handler.client_address[0]
    q = parse_qs(u.query)
    if handler.command == "POST":
        n = min(int(handler.headers.get("Content-Length") or 0), 4096)
        q = parse_qs(handler.rfile.read(n).decode("utf-8", "replace"))
        if not _origin_ok(handler):
            _send(handler, 403, b"Forbidden", "text/plain")
            return True
    nxt = (q.get("next") or ["/"])[0]
    given = (q.get("code") or [None])[0]
    if given is None:
        if is_local(handler) or _same(_cookie(handler), SESSION):
            _send(handler, 303, headers=(("Location", _safe_next(nxt)),))
        else:
            _login_page(handler, nxt)
        return True
    if _blocked(ip):
        _login_page(handler, nxt, '<span class="err">Too many wrong codes. Try again in a few minutes.</span>', 429)
        return True
    if check_code(given):
        _signed_in(handler, nxt)
        return True
    _fail(ip)
    _login_page(handler, nxt, '<span class="err">That code is not right.</span> ' + HINT, 401)
    return True


# ---------------------------------------------------------------- start-up
def lan_addresses():
    """This computer's IPv4 addresses that other computers could reach (best effort, no extra packages)."""
    found = []
    try:   # the address used for the default route; no packet is sent
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        found.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        if a not in out and not is_loopback(a):
            out.append(a)
    return out


def make_server(server_cls, handler_cls, port):
    """The HTTP server for HOST:port (IPv6 when HOST is one), wrapped in TLS when a certificate is set."""
    family = socket.AF_INET6 if ":" in HOST else socket.AF_INET
    cls = type("GromaServer", (server_cls,), {"address_family": family})
    srv = cls((HOST, port), handler_cls)
    if TLS_CERT:
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(TLS_CERT, TLS_KEY or None)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    return srv


def banner(port):
    """What the engine prints at start in server mode: where to connect and the access code."""
    if not ENABLED:
        return ""
    if HOST in ("0.0.0.0", "::"):
        addrs = lan_addresses() or [socket.gethostname()]
    else:
        addrs = [HOST]
    lines = ["", "=" * 66, " GromaCAD server mode: other computers can open GromaCAD in a browser.", ""]
    for a in addrs:
        host = "[%s]" % a if ":" in a else a
        lines.append("   %s://%s:%d/" % (SCHEME, host, port))
    lines += ["", "   Access code:  %s" % CODE, "",
              " On this computer, http://127.0.0.1:%d/ needs no code." % port,
              " AI agents on other computers send  Authorization: Bearer <code>.",
              " A new code: start again with --new-code (signs every browser out)."]
    if SCHEME == "http":
        lines.append(" Plain HTTP: use it on a network you trust (see docs/REMOTE.md).")
    lines.append("=" * 66)
    return "\n".join(lines)


def info():
    """For /api/remote (local requests only): whether server mode is on, its addresses and code."""
    return {"enabled": ENABLED, "host": HOST, "scheme": SCHEME, "addresses": lan_addresses() if ENABLED else [],
            "code": CODE if ENABLED else None}
