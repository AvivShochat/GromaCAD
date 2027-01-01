"""scripts/gromacad when another copy of GromaCAD is already running: it asks, closes that one, brings its designs along and
opens this one. With the mock engine and a stand-in browser. Linux and macOS, no FreeCAD needed.
    python tests/launcher_test.py"""
import atexit
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(REPO, "engine"))
import othercopy  # noqa: E402

s = socket.create_server(("127.0.0.1", 0))
PORT = s.getsockname()[1]
s.close()
top = os.path.realpath(tempfile.mkdtemp(prefix="groma launcher "))          # a space in every path, as on a Mac
opened = os.path.join(top, "opened.txt")
fails = []
MAC = sys.platform == "darwin"          # there the computer's own Chrome opens


def check(name, ok, more=""):
    print("%s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  " + str(more)), flush=True)
    if not ok:
        fails.append(name)


def script(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write("#!/bin/sh\n" + text)
    os.chmod(path, 0o755)


def copy(name, build, docs=()):
    """An installed copy of GromaCAD"""
    root = os.path.join(top, name)
    for d in ("engine", "ui", "docs", "mcp", "plugins", "scripts"):
        shutil.copytree(os.path.join(REPO, d), os.path.join(root, d), ignore=shutil.ignore_patterns("__pycache__"))
    with open(os.path.join(root, "version.json"), "w") as fh:
        json.dump({"build": build}, fh)
    os.makedirs(os.path.join(root, "documents", "_files"))
    for d in docs:
        with open(os.path.join(root, "documents", d), "w") as fh:
            fh.write("{\"from\": \"%s\"}" % name)
    script(os.path.join(root, "freecad", "bin", "python3"), 'exec "%s" "$@"\n' % sys.executable)
    return root


def launch(root, answer=None, *args, **env):
    """Start GromaCAD there as the user does -> exit code, what it said"""
    e = dict(os.environ, GROMA_PORT=str(PORT), GROMA_MOCK="1", HOME=os.path.join(top, "home"), XDG_DATA_HOME=os.path.join(top, "data"),
             PATH=os.path.join(top, "bin") + os.pathsep + os.environ["PATH"], CHROME=os.path.join(top, "bin", "google-chrome"))
    for k in ("GROMA_ROOT", "GROMA_SWITCH", "DISPLAY", "WAYLAND_DISPLAY", "GROMA_DEV", "FREECAD_DIR"):
        e.pop(k, None)
    if answer is not None:
        e["GROMA_SWITCH"] = answer
    e.update(env)
    with tempfile.TemporaryFile("w+") as out:          # no pipe: the window it opens may hold on to one
        r = subprocess.run(["/bin/sh", os.path.join(root, "scripts", "gromacad"), *args], env=e, stdout=out, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=90, start_new_session=True)          # (no terminal to ask in)
        out.seek(0)
        return r.returncode, out.read()


def now():
    """The folder of the engine that runs, and the version it says it is"""
    return othercopy.running(PORT)[1], (othercopy.status(PORT) or {}).get("app")


def quit_all():
    for _ in range(3):
        pid = othercopy.running(PORT)[0]
        if pid:
            os.kill(pid, signal.SIGKILL)
            time.sleep(0.5)


atexit.register(shutil.rmtree, top, True)
atexit.register(quit_all)
script(os.path.join(top, "bin", "google-chrome"), 'echo "$*" >> "%s"\n' % opened)
script(os.path.join(top, "bin", "osascript"), "exit 1\n")
old = copy("old copy", "v0.20", ["Bracket.json", "Lamp.json"])
with open(os.path.join(old, "documents", "_files", "photo.png"), "w") as fh:
    fh.write("x")
new = copy("new copy", "v0.38-dev")

code, said = launch(old)
check("the old copy starts", code == 0 and now() == (old, "v0.20"), (code, said, now()))
pid = othercopy.running(PORT)[0]
code, said = launch(old)
check("starting it again leaves it alone", code == 0 and othercopy.running(PORT)[0] == pid, said)

code, said = launch(new, "0")
check("No: the old copy goes on", code == 0 and othercopy.running(PORT)[0] == pid, said)
code, said = launch(new) if not MAC else (0, old)          # (a Mac would show the real question)
check("nowhere to ask: it is never closed, and says which one runs", code == 0 and othercopy.running(PORT)[0] == pid and old in said, said)

code, said = launch(new, "1")
check("Yes: the new copy runs", code == 0 and now() == (new, "v0.38-dev"), (code, said, now()))
have = sorted(n for n in os.listdir(os.path.join(new, "documents")) if n.endswith(".json") and n[0] != "_")
check("  with the designs of the old one", have == ["Bracket.json", "Lamp.json"] and os.path.exists(os.path.join(new, "documents", "_files", "photo.png")), have)
check("  which still has them", {"Bracket.json", "Lamp.json"} <= set(os.listdir(os.path.join(old, "documents"))))

third = copy("third copy", "v0.39-dev", ["Bracket.json"])
code, said = launch(third, "1")
with open(os.path.join(third, "documents", "Bracket.json")) as fh:
    mine = json.load(fh)["from"]
check("a copy with its own designs keeps them as they are", code == 0 and now()[0] == third and mine == "third copy"
      and not os.path.exists(os.path.join(third, "documents", "Lamp.json")), (code, said, now(), mine))

with open(os.path.join(third, "version.json"), "w") as fh:
    json.dump({"build": "v0.40-dev"}, fh)
pid = othercopy.running(PORT)[0]
code, said = launch(third, "0")
check("updated while it runs, No: the old version goes on", code == 0 and othercopy.running(PORT)[0] == pid, said)
code, said = launch(third, "1")
check("updated while it runs, Yes: the new version", code == 0 and now() == (third, "v0.40-dev"), (code, said, now()))

linked = os.path.join(top, "linked")
os.symlink(third, linked)
pid = othercopy.running(PORT)[0]
code, said = launch(linked, "1")
check("the same folder by another name is no other copy", code == 0 and othercopy.running(PORT)[0] == pid, said)

quit_all()
web = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1"], cwd=os.path.join(top, "bin"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)
ok = othercopy.main(new, PORT) == 0 and web.poll() is None
web.kill()
web.wait()
check("another program on the port is left alone", ok)

line = "/a b/Application Support/GromaCAD/freecad/bin/python3 %s/engine/server.py --idle-exit" % old
check("the folder in a command line with spaces (macOS)", othercopy.folder_of(line) == old, othercopy.folder_of(line))
windows = []
if os.path.exists(opened):
    with open(opened) as fh:
        windows = fh.read().splitlines()
check("every start opened one window", MAC or len(windows) == 9 and all("--app=http://127.0.0.1:%d/" % PORT in w for w in windows), len(windows))
print("\n%d failed: %s" % (len(fails), fails) if fails else "\nlauncher test: ok")
sys.exit(bool(fails))
