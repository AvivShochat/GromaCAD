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

HTTPS by default: the server makes its own small certificate authority once (<config dir>/tls/, kept for 10 years,
limited by name constraints to private network addresses and local names, so it can't vouch for any web site) and
a certificate for this computer's addresses, renewed when they change. Other computers trust it by installing
/groma-ca.crt once (docs/REMOTE.md). The same port also answers plain HTTP: from this computer as before, from
other computers only with a redirect to HTTPS. --tls-cert / --tls-key (GROMA_TLS_CERT / GROMA_TLS_KEY) use your own
certificate; --http (GROMA_HTTP=1) serves plain HTTP only, as before.
"""
import hashlib
import hmac
import html
import ipaddress
import json
import os
import secrets
import shutil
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
PLAIN = "--http" in sys.argv or os.environ.get("GROMA_HTTP") == "1"
AUTO_TLS = ENABLED and not TLS_CERT and not PLAIN       # make our own certificates (make_server)
SCHEME = "https" if ENABLED and not PLAIN else "http"
CA_FILE = ""          # the certificate other computers install (auto TLS only)
CA_SHA256 = ""

if ENABLED:
    # a restarted engine (update, dev restart) is started from this environment: keep the same mode
    os.environ["GROMA_HOST"] = HOST
    if TLS_CERT:
        os.environ["GROMA_TLS_CERT"] = TLS_CERT
        os.environ["GROMA_TLS_KEY"] = TLS_KEY
    if PLAIN:
        os.environ["GROMA_HTTP"] = "1"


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


# ---------------------------------------------------------------- per-agent keys
# The access code above is shared and opens the browser sign-in. On top of it the user can give each AI agent its
# own key, so one agent can be named and removed on its own without signing the others (or the browser) out. Agent
# keys are kept in the same owner-only remote.json next to the access code and are read fresh on each request, so
# adding or removing one takes effect at once, with no restart. A removed key stops working immediately.
def _store():
    """remote.json as a dict: {"code": <access code>, "keys": [{id, name, key, added}]}."""
    try:
        with open(_code_file()) as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_store(d):
    path = _code_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(d, fh)
    os.replace(path + ".tmp", path)


def _keys():
    return [k for k in _store().get("keys", []) if isinstance(k, dict) and k.get("key")]


def agent_keys():
    """The agent keys without the secret itself, for the window to list: [{id, name, added}]."""
    return [{"id": k.get("id"), "name": k.get("name"), "added": k.get("added")} for k in _keys()]


def add_agent_key(name):
    """Make a new named agent key, save it, and return {id, name, key}. The key is shown once."""
    d = _store()
    d.setdefault("code", CODE)
    key = _new_code()
    entry = {"id": secrets.token_hex(4), "name": (str(name or "").strip() or "AI agent")[:60], "key": key,
             "added": time.strftime("%Y-%m-%d")}
    d.setdefault("keys", []).append(entry)
    _save_store(d)
    return {"id": entry["id"], "name": entry["name"], "key": key}


def remove_agent_key(kid):
    """Remove the agent key with this id. Returns True if one was removed."""
    d = _store()
    keys = d.get("keys", [])
    kept = [k for k in keys if k.get("id") != kid]
    d["keys"] = kept
    _save_store(d)
    return len(kept) != len(keys)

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


def over_tls(handler):
    import ssl
    return isinstance(handler.connection, ssl.SSLSocket)


def _same(a, b):
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def check_code(given):
    """The access code or any per-agent key. Codes are also compared without spaces and dashes, in lower case:
    'ABCD EFGH …' typed by hand works."""
    norm = lambda s: "".join((s or "").replace("-", " ").split()).lower()   # noqa: E731
    ng = norm(given)
    if _same(ng, norm(CODE)) or _same(given, CODE):
        return True
    return any(_same(ng, norm(k["key"])) or _same(given, k["key"]) for k in _keys())


# ---------------------------------------------------------------- per request
def key_of(handler):
    """{"id", "name"} of the agent key, or the access code, a request from another computer signed in with; else None."""
    if not ENABLED or is_local(handler):
        return None
    auth = handler.headers.get("Authorization") or ""
    given = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    norm = lambda s: "".join((s or "").replace("-", " ").split()).lower()   # noqa: E731
    k = next((k for k in _keys() if given and _same(norm(given), norm(k["key"]))), None)
    return {"id": k["id"], "name": k["name"]} if k else {"id": "code", "name": "An app with the access code"}


def own_page(handler):
    """The request comes from a page this server sent: GromaCAD's own window. (A program could pretend to be one.)"""
    o = handler.headers.get("Origin")
    return bool(o) and urlparse(o).netloc == (handler.headers.get("Host") or "") and not handler.headers.get("Authorization") \
        and (handler.headers.get("Sec-Fetch-Site") or "same-origin") == "same-origin"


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


def foreign(handler):
    """Why a request is refused because another web site made it, or None. Call after gate().
    Programs (AI apps, scripts, the bridge) send neither Origin nor Sec-Fetch-Site and pass. Requests from other
    computers are not looked at here: authorized() asked those for the access code and checked their Origin."""
    if ENABLED and not is_local(handler):
        return None
    name = _host_name(handler)
    if name and not is_loopback(name):       # a site whose own name was pointed at this computer
        return "GromaCAD on this computer answers at 127.0.0.1 and localhost only."
    origin = handler.headers.get("Origin")
    path = urlparse(handler.path).path
    if handler.command == "GET" and not path.startswith("/api/"):
        return None                          # the app's own files: a link to GromaCAD may open it
    if origin and urlparse(origin).netloc != (handler.headers.get("Host") or ""):
        return "Only GromaCAD's own window can do this, not another web page."
    if (handler.headers.get("Sec-Fetch-Site") or "none") not in ("same-origin", "none"):
        return "Only GromaCAD's own window can do this, not another web page."     # a GET carries no Origin
    return None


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
CA_HINT = ('<br><br><span style="font-size:12px">Browser warns that the connection isn\'t private? Install '
           '<a href="/groma-ca.crt" style="color:#8fb4ff">this server\'s certificate</a> once (see the GromaCAD guide '
           '"Use GromaCAD from another computer").</span>')


def _login_page(handler, nxt, msg=HINT, code=200):
    body = (LOGIN_PAGE % (msg + (CA_HINT if CA_FILE else ""), html.escape(_safe_next(nxt), quote=True))).encode()
    _send(handler, code, body)


def gate(handler):
    """Call first in do_GET / do_POST. Returns True when the request was answered here (sign-in page, refusal)."""
    if not ENABLED:
        return False
    u = urlparse(handler.path)
    if u.path == "/groma-ca.crt" and CA_FILE:     # public: the certificate other computers install to trust this server
        with open(CA_FILE, "rb") as fh:
            _send(handler, 200, fh.read(), "application/x-x509-ca-cert",
                  headers=(("Content-Disposition", 'attachment; filename="GromaCAD-%s.crt"' % socket.gethostname()),))
        return True
    if SCHEME == "https" and not over_tls(handler) and not is_local(handler):
        # plain HTTP from another computer: never take the code over it, send the browser to HTTPS
        host = handler.headers.get("Host") or ""
        _send(handler, 308, b"", headers=(("Location", "https://%s%s" % (host, handler.path)),))
        return True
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


def _openssl(*args):
    import subprocess
    exe = shutil.which("openssl")
    if not exe and os.name == "nt":      # Git for Windows carries one
        for c in (r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files\Git\mingw64\bin\openssl.exe"):
            if os.path.exists(c):
                exe = c
    if not exe:
        raise RuntimeError("openssl was not found")
    r = subprocess.run([exe] + list(args), capture_output=True, text=True, **hostos.no_window())
    if r.returncode:
        raise RuntimeError("openssl %s failed: %s" % (args[0], (r.stderr or r.stdout).strip()[-400:]))
    return r.stdout


def _private(path):
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_certs():
    """Our own CA (made once) and a certificate for this computer's names and addresses (made again when they
    change). Returns (cert, key, ca)."""
    d = os.path.join(hostos.config_dir(), "tls")
    os.makedirs(d, exist_ok=True)
    ca, ca_key = os.path.join(d, "ca.pem"), os.path.join(d, "ca.key")
    cert, key, names_file = os.path.join(d, "server.pem"), os.path.join(d, "server.key"), os.path.join(d, "server-names.txt")
    host = socket.gethostname()
    if not (os.path.exists(ca) and os.path.exists(ca_key)):
        # name constraints: this CA can only vouch for private addresses and local names, never a web site
        ips = ["10.0.0.0/255.0.0.0", "172.16.0.0/255.240.0.0", "192.168.0.0/255.255.0.0", "127.0.0.0/255.0.0.0",
               "169.254.0.0/255.255.0.0", "100.64.0.0/255.192.0.0"]
        dns = ["localhost", host, ".local", ".lan", ".home.arpa", ".internal"]
        nc = ",".join(["permitted;IP:" + i for i in ips] + ["permitted;DNS:" + n for n in dns])
        _openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                 "-keyout", ca_key, "-out", ca, "-days", "3650", "-subj", "/CN=GromaCAD on %s (local CA)" % host,
                 "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                 "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                 "-addext", "nameConstraints=critical," + nc)
        _private(ca_key)
        for f in (cert, names_file):
            if os.path.exists(f):
                os.remove(f)
    want = ["IP:127.0.0.1", "DNS:localhost", "DNS:" + host, "DNS:%s.local" % host]
    want += ["IP:" + a for a in lan_addresses()]
    if HOST not in ("0.0.0.0", "::") and not is_loopback(HOST):
        want.append(("IP:" if HOST.replace(".", "").isdigit() else "DNS:") + HOST)
    want = sorted(set(want))
    try:
        have = open(names_file).read().split()
    except OSError:
        have = []
    if not (os.path.exists(cert) and os.path.exists(key)) or not set(want) <= set(have):
        csr, ext = os.path.join(d, "server.csr"), os.path.join(d, "server.ext")
        with open(ext, "w") as fh:
            fh.write("basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
                     "subjectAltName=%s\n" % ",".join(want))
        _openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", key,
                 "-out", csr, "-subj", "/CN=GromaCAD on %s" % host)
        _private(key)
        _openssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial", "-out", cert,
                 "-days", "825", "-sha256", "-extfile", ext)
        for f in (csr, ext):
            os.remove(f)
        with open(names_file, "w") as fh:
            fh.write("\n".join(want))
    return cert, key, ca


def _ca_fingerprint(path):
    import ssl
    with open(path) as fh:
        der = ssl.PEM_cert_to_DER_cert(fh.read())
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def make_server(server_cls, handler_cls, port):
    """The HTTP server for HOST:port (IPv6 when HOST is one). With TLS one port answers both: each connection
    whose first byte starts a TLS handshake is wrapped (in its own thread, so a slow client blocks nobody), the rest
    stay plain HTTP, which gate() allows from this computer only."""
    global SCHEME, CA_FILE, CA_SHA256, TLS_CERT, TLS_KEY
    family = socket.AF_INET6 if ":" in HOST else socket.AF_INET
    ctx = None
    if SCHEME == "https":
        import ssl
        cert, key = TLS_CERT, TLS_KEY
        if AUTO_TLS:
            try:
                cert, key, CA_FILE = ensure_certs()
                CA_SHA256 = _ca_fingerprint(CA_FILE)
            except Exception as e:      # no openssl: still serve, but say so
                print("GromaCAD: could not make an HTTPS certificate (%s). Serving plain HTTP; give one with "
                      "--tls-cert/--tls-key, or install openssl." % e, flush=True)
                SCHEME = "http"
        if SCHEME == "https":
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key or None)

    def finish_request(self, request, client_address):
        if ctx is not None:
            try:
                request.settimeout(10)
                first = request.recv(1, socket.MSG_PEEK)
                if first == b"\x16":
                    request = ctx.wrap_socket(request, server_side=True)
                request.settimeout(None)
            except (OSError, ValueError):
                return
        self.RequestHandlerClass(request, client_address, self)

    cls = type("GromaServer", (server_cls,), {"address_family": family, "finish_request": finish_request})
    return cls((HOST, port), handler_cls)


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
    elif CA_FILE:
        lines += ["", " HTTPS with this server's own certificate. On each other computer, install it once:",
                  "   %s://%s:%d/groma-ca.crt   (steps: docs/REMOTE.md)" % (SCHEME, addrs[0] if addrs else "<address>", port),
                  "   its SHA-256 fingerprint: %s" % CA_SHA256]
    lines.append("=" * 66)
    return "\n".join(lines)


def info():
    """For /api/remote (local requests only): whether server mode is on, its addresses and code."""
    return {"enabled": ENABLED, "host": HOST, "scheme": SCHEME, "addresses": lan_addresses() if ENABLED else [],
            "code": CODE if ENABLED else None, "ca": "/groma-ca.crt" if CA_FILE else None, "ca_sha256": CA_SHA256 or None,
            "agents": agent_keys() if ENABLED else []}
