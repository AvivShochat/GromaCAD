"""Starts the Microsoft Store copy of GromaCAD: what Groma.vbs does for the normal one, without scripts that Windows
in S mode blocks. GromaCAD.exe in the package (scripts/packaging/store/Start.cs) runs this with the bundled Python.

    storeapp.py [FILE.groma]      start the engine when it isn't running, then open the window
    storeapp.py --server          server mode for other computers (docs/REMOTE.md), in this console

On its first start it offers to copy the designs of a normal GromaCAD on the same computer. They are copied, never
moved or shared: two engines writing the same files would undo each other's work.
GROMA_COPY_DESIGNS=1 / 0 answers that question (tests).
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

ENGINE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ENGINE)
import hostos  # noqa: E402

ROOT = os.path.dirname(ENGINE)
HOME = hostos.writable_root(ROOT)
PORT = int(os.environ.get("GROMA_PORT") or hostos.DEFAULT_PORT)
URL = "http://127.0.0.1:%d/" % PORT
NORMAL_SETUP = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{B206924F-442E-4025-8A8D-A02F2C4CB829}_is1"


def box(text, flags):
    import ctypes
    return ctypes.windll.user32.MessageBoxW(None, text, "GromaCAD", flags | 0x10000)     # MB_SETFOREGROUND


def fail(text):
    box(text, 0x30)
    sys.exit(1)


def call(path, body=None, timeout=2):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")


def engine_up():
    try:
        call("api/status")
        return True
    except Exception:
        return False


def designs_in(folder):
    try:
        return [n for n in os.listdir(folder) if n.lower().endswith((".json", ".groma")) and not n.startswith("_")]
    except OSError:
        return []


def normal_copy_documents():
    """The documents folder of a normally installed GromaCAD, or None."""
    roots = [os.path.join(os.environ.get("LOCALAPPDATA") or "", "GromaCAD")]
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, NORMAL_SETUP) as k:
            roots.insert(0, winreg.QueryValueEx(k, "InstallLocation")[0])
    except (ImportError, OSError):
        pass
    return next((d for d in (os.path.join(r, "documents") for r in roots) if designs_in(d)), None)


def offer_designs():
    """Once: copy the designs of the normal GromaCAD. Files this copy already has are left alone."""
    done = os.path.join(hostos.config_dir(), "designs-copied.json")
    docs = os.path.join(HOME, "documents")
    if os.path.exists(done) or designs_in(docs):
        return
    src = normal_copy_documents()
    if not src:
        return                     # asked when there is something to copy
    n = len(designs_in(src))
    answer = os.environ.get("GROMA_COPY_DESIGNS")
    if answer is None:
        answer = "1" if box("You have %d design%s in the GromaCAD that is already on this computer.\n\n"
                            "Copy %s into this one? The originals stay where they are. After this, changes in one GromaCAD "
                            "don't show in the other." % (n, "" if n == 1 else "s", "it" if n == 1 else "them"), 0x24) == 6 else "0"
    if answer == "1":
        # not _links.json: both would save into the same .groma files
        shutil.copytree(src, docs, dirs_exist_ok=True, ignore=shutil.ignore_patterns("_links.json"))
    os.makedirs(os.path.dirname(done), exist_ok=True)
    with open(done, "w", encoding="utf-8") as fh:
        json.dump({"copied": answer == "1", "from": src}, fh)


def tidy_temp():
    for base, dirs, files in os.walk(os.path.join(HOME, "temp"), topdown=False):
        for n in files:
            p = os.path.join(base, n)
            try:
                if time.time() - os.path.getmtime(p) > 7 * 86400:
                    os.remove(p)
            except OSError:
                pass
        for n in dirs:
            try:
                os.rmdir(os.path.join(base, n))     # only when empty
            except OSError:
                pass


def environment():
    return dict(os.environ, GROMA_ROOT=ROOT, GROMA_PORT=str(PORT), FREECAD_DIR=os.path.join(ROOT, "freecad"))


def start_engine():
    os.makedirs(HOME, exist_ok=True)
    offer_designs()
    tidy_temp()
    py = os.path.join(os.path.dirname(sys.executable), hostos.exe_name("python"))
    with open(os.path.join(HOME, "engine.log"), "ab") as log:
        p = subprocess.Popen([py, os.path.join(ENGINE, "server.py"), "--idle-exit"], cwd=HOME, env=environment(), stdout=log,
                             stderr=log, stdin=subprocess.DEVNULL, close_fds=True, **hostos.detached())
    for _ in range(360):           # the first start is slow (cold disk, virus scan): up to 90 seconds
        if engine_up():
            return
        if p.poll() is not None:
            break
        time.sleep(0.25)
    fail("The GromaCAD engine didn't start.\nDetails are in %s" % os.path.join(HOME, "engine.log"))


def open_window():
    browser = hostos.find_browser()
    if not browser:
        import webbrowser
        webbrowser.open(URL)
        return
    subprocess.Popen([browser, "--app=" + URL, "--window-size=1600,960", "--no-first-run", "--no-default-browser-check",
                      "--user-data-dir=" + hostos.window_profile_dir()], close_fds=True)


def main():
    args = sys.argv[1:]
    if args[:1] == ["--server"]:
        os.makedirs(HOME, exist_ok=True)
        sys.exit(subprocess.call([sys.executable, os.path.join(ENGINE, "server.py"), "--remote"] + args[1:], cwd=HOME, env=environment()))
    if not engine_up():
        start_engine()
    if args:
        try:
            if call("api/project/launch", {"path": os.path.abspath(args[0])}, 5).get("window_open"):
                return
        except Exception:
            pass                   # the window still opens
    open_window()


if __name__ == "__main__":
    main()
