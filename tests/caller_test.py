"""engine/caller.py on the computer it runs on: a program connects, and the engine finds which program it is.
No FreeCAD needed; Linux, Windows and macOS. Run: python tests/caller_test.py"""
import http.server
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
import caller  # noqa: E402
import hostos  # noqa: E402

srv = socket.create_server(("127.0.0.1", 0))
port = srv.getsockname()[1]
code = "import socket, sys; s = socket.create_connection(('127.0.0.1', %d)); s.recv(1)" % port
child = subprocess.Popen([sys.executable, "-c", code])
conn, addr = srv.accept()
got = caller.find(addr[1], port)
chain = caller._CHAINS.get(got["pid"], (0, []))[1]
conn.close()
child.wait(20)
print(got)
print("\n".join("  %s %s" % x for x in chain))
exe = [caller.base(p).lower() for _, p in chain[:2]]
ok = [("the program is found", bool(got["program"])),
      ("its process", got["pid"] == child.pid or os.getpid() in [p for p, _ in chain[1:3]]),       # (a Windows venv starts python twice)
      ("its path is a python", bool(exe) and exe[0].startswith("python")),
      ("the process that started it", os.getpid() in [p for p, _ in chain]),
      ("a port nobody uses: unknown, no error", caller.find(1, port) == {"pid": None, "program": None, "app_pid": None})]

# Linux: a program that closes files during the check is still found (an allowed app was asked about again)
if sys.platform.startswith("linux"):
    real, skipped = os.readlink, []

    def closing(path, *a, **k):
        if "/proc/%d/fd/" % os.getpid() in str(path) and not skipped:
            skipped.append(path)
            raise FileNotFoundError(path)
        return real(path, *a, **k)
    here = socket.create_connection(("127.0.0.1", port))
    there, _ = srv.accept()
    os.readlink = closing
    try:
        pid = caller._linux_pid(here.getsockname()[1], port)
    finally:
        os.readlink = real
    here.close()
    there.close()
    ok.append(("a file closed during the check: the program is still found", bool(skipped) and pid == os.getpid()))

# the GromaCAD window: a real browser sends a request from a page, and is recognized (engine/server.py _user_only needs it)
browser = hostos.find_browser()
if browser:
    seen = []

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<script>fetch('/x', {method: 'POST'})</script>")

        def do_POST(self):
            seen.append(caller.find(self.client_address[1], self.server.server_address[1]))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *a):
            pass

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    args = [browser, "--headless=new", "--no-first-run", "--disable-gpu", "--user-data-dir=" + tempfile.mkdtemp(), "http://127.0.0.1:%d/" % web.server_address[1]]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        args.insert(1, "--no-sandbox")
    b = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.time() + 40
    while not seen and time.time() < end:
        time.sleep(0.2)
    b.terminate()
    print("browser %s: %s" % (browser, seen[:1]))
    ok.append(("the window's browser is recognized", bool(seen and seen[0]["program"] and caller.BROWSERS.search(caller.base(seen[0]["program"])))))
else:
    print("no browser here: not tested with one")
for name, good in ok:
    print(("ok   " if good else "FAIL ") + name)
sys.exit(0 if all(g for _, g in ok) else 1)
