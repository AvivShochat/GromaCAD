"""Closing or reloading the window while the engine is answering is not an engine error: the next window must not offer an
error report for it. A real failure still counts. No FreeCAD needed.
    python tests/closed_window_test.py"""
import atexit
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PORT = 8792
home = tempfile.mkdtemp()
for d in ("engine", "ui", "docs", "mcp", "plugins"):      # its own documents and logs
    if os.name == "nt":
        subprocess.check_call(["cmd", "/c", "mklink", "/J", os.path.join(home, d), os.path.abspath(os.path.join(ROOT, d))], stdout=subprocess.DEVNULL)
    else:
        os.symlink(os.path.abspath(os.path.join(ROOT, d)), os.path.join(home, d))
engine = subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "server.py"), "--mock"],
                          env=dict(os.environ, GROMA_ROOT=home, GROMA_PORT=str(PORT), GROMA_DEV="1"),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
atexit.register(engine.kill)


def get(path, data=None):
    return json.load(urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), data, timeout=20))


def errors():
    r = get("/api/ui/poll")
    return r["errors"], r["last_error"]


def hang_up(request, wait=0.0):
    """Send this and reset the connection without reading the answer, like a window that closes."""
    s = socket.create_connection(("127.0.0.1", PORT))
    s.sendall(request)
    time.sleep(wait)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh" if os.name == "nt" else "ii", 1, 0))
    s.close()


for _ in range(80):
    try:
        get("/api/status")
        break
    except OSError:
        time.sleep(0.25)

head = "%s HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: %d\r\n\r\n"
regen = b'{"features": []}'
for name, request, wait in (
        ("a poll", (head % ("GET /api/ui/poll?client=w1", 0)).encode(), 0),
        ("the app's files", (head % ("GET /js/viewport.js", 0)).encode(), 0),
        ("a rebuild", (head % ("POST /api/regen", len(regen))).encode() + regen, 0),
        ("a plugin's page", (head % ("GET /api/plugins", 0)).encode(), 0),
        ("half a request body", (head % ("POST /api/regen", 5000)).encode() + regen, 0.02),
        ("half an upload", (head % ("POST /api/import/upload?name=a.stl", 5000)).encode() + b"solid", 0.02),
        ("half a request line", b"GET /api/ui", 0.02),
        ("no request", b"", 0.02)):
    before = errors()[0]
    for _ in range(40 if not wait else 5):
        hang_up(request, wait)
    time.sleep(0.5)
    n, last = errors()
    assert n == before, "closing the window during %s counted as %d engine errors: %s" % (name, n - before, last)
    print("ok  ", name)
log = "\n".join(get("/api/log?n=1000")["lines"])
assert "client closed the connection" in log, "no request was cut short, so nothing was tested"
assert not os.path.isdir(os.path.join(home, "imports")) or not os.listdir(os.path.join(home, "imports")), "half an upload was kept"

before = errors()[0]
try:
    get("/api/regen", b"{ not json")
    raise AssertionError("bad JSON was accepted")
except urllib.error.HTTPError as e:
    assert e.code == 500, e.code
assert errors()[0] == before + 1, "a real failure was not counted"
print("closed window test: ok")
