"""engine/caller.py on the computer it runs on: a program connects, and the engine finds which program it is.
No FreeCAD needed; Linux, Windows and macOS. Run: python tests/caller_test.py"""
import os
import socket
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
import caller  # noqa: E402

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
      ("a port nobody uses: unknown, no error", caller.find(1, port) == {"pid": None, "program": None})]
for name, good in ok:
    print(("ok   " if good else "FAIL ") + name)
sys.exit(0 if all(g for _, g in ok) else 1)
