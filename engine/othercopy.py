"""Another GromaCAD that is already running when this one is started (Linux and macOS; Groma.vbs does the same on Windows).
scripts/gromacad runs it with any Python:

    python othercopy.py <this copy's folder> <port> [terminal]

A copy in another folder, or this copy from before an update, can hold the port: an AI app keeps its engine alive without a
window. A window opened then would show that old version. So: ask, stop it, and bring its designs along when this copy has
none. Nothing is removed from the other folder. Ends with 0 to go on (with this copy when the port is free now, else with the
one that runs), or with 1 and prints what went wrong. GROMA_SWITCH=1 answers yes, GROMA_SWITCH=0 no (tests)."""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request

TAIL = "/engine/server.py"


def say(text):
    print("GromaCAD: " + text, file=sys.stderr, flush=True)


def status(port):
    """What the engine on the port says about itself, None when none answers"""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))          # never through a proxy
        d = json.load(opener.open("http://127.0.0.1:%d/api/status" % port, timeout=2))
        return d if isinstance(d, dict) and "engine" in d else None
    except (OSError, ValueError):
        return None


def folder_of(words, cwd=None):
    """The GromaCAD folder in an engine's command line, a list of words or one line (macOS), "" when it isn't clear"""
    if isinstance(words, str):
        line = words.partition(TAIL)
        starts = [m.start() for m in re.finditer(r"(?:(?<= )|^)/", line[0])] if line[1] else []
        found = [line[0][i:] for i in reversed(starts)]          # the folder itself can have spaces in its name
    else:
        found = [os.path.join(cwd or "/", w)[:-len(TAIL)] for w in words[1:] if ("/" + w).endswith(TAIL)]
    return next((os.path.normpath(f) for f in found if os.path.isfile(f + TAIL)), "")


def _run(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _linux_listener(port):
    want = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(f) as fh:
                rows = [x.split() for x in fh.readlines()[1:]]
        except OSError:
            continue
        want |= {"socket:[%s]" % c[9] for c in rows if c[3] == "0A" and int(c[1].rsplit(":", 1)[1], 16) == port}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        d = "/proc/%s/fd" % pid
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            try:
                if os.readlink(os.path.join(d, n)) in want:
                    return int(pid)
            except OSError:
                continue
    return None


def running(port):
    """(pid, folder) of the engine on the port; (None, "") when it can't be told"""
    try:
        if sys.platform != "darwin":
            pid = _linux_listener(port)
            if not pid:
                return None, ""
            with open("/proc/%d/cmdline" % pid, "rb") as fh:
                words = [os.fsdecode(w) for w in fh.read().split(b"\0")]
            return pid, folder_of(words, os.readlink("/proc/%d/cwd" % pid))
        pids = _run("/usr/sbin/lsof", "-nP", "-t", "-iTCP:%d" % port, "-sTCP:LISTEN").split()
        if not pids:
            return None, ""
        return int(pids[0]), folder_of(_run("/bin/ps", "-ww", "-o", "command=", "-p", pids[0]).strip())
    except (OSError, ValueError):
        return None, ""


def has_designs(folder):
    try:
        return any(n.lower().endswith((".json", ".groma")) and n[:1] not in "_." for n in os.listdir(folder))
    except OSError:
        return False


def bring(src, dst):
    """Copy what dst doesn't have. Each file gets its name only when it is complete."""
    for base, sub, files in os.walk(src):
        sub[:] = [s for s in sub if s != "_built"]          # models that are built again by themselves
        to = os.path.join(dst, os.path.relpath(base, src))
        os.makedirs(to, exist_ok=True)
        for n in files:
            end = os.path.join(to, n)
            if n.endswith(".tmp") or os.path.exists(end):
                continue
            shutil.copy2(os.path.join(base, n), end + ".tmp")
            os.replace(end + ".tmp", end)


def _dialog(text):
    """True or False from a window with two buttons, None when none can be shown"""
    yes, no = "Close it", "Keep it"
    if sys.platform == "darwin":
        script = ('on run a\nreturn button returned of (display dialog (item 1 of a) with title "GromaCAD" '
                  'buttons {"%s", "%s"} default button 2)\nend run' % (no, yes))
        r = subprocess.run(["/usr/bin/osascript", "-e", script, text], capture_output=True, text=True)
        return (r.stdout.strip() == yes) if r.returncode == 0 else None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    for cmd in (["zenity", "--question", "--no-markup", "--width=460", "--title=GromaCAD", "--ok-label=" + yes, "--cancel-label=" + no, "--text=" + text],
                ["kdialog", "--title", "GromaCAD", "--yes-label", yes, "--no-label", no, "--yesno", text]):
        if shutil.which(cmd[0]):
            code = subprocess.run(cmd, stderr=subprocess.DEVNULL).returncode
            if code in (0, 1):
                return code == 0
    return None


def _typed(text):
    try:
        with open("/dev/tty", "r+b", buffering=0) as tty:
            tty.write(("\n%s\nClose it? [y/N] " % text).encode())
            return tty.readline().strip().lower() in (b"y", b"yes")
    except OSError:
        return None


def ask(text, terminal):
    if os.environ.get("GROMA_SWITCH") in ("0", "1"):
        return os.environ["GROMA_SWITCH"] == "1"
    for way in (_typed, _dialog) if terminal else (_dialog, _typed):
        got = way(text)
        if got is not None:
            return got
    say(text + "\nIt was kept, because there was no way to ask here. Close it, then start GromaCAD again.")
    if shutil.which("notify-send"):
        _run("notify-send", "GromaCAD", text)
    return False


def stop(pid, port):
    """Ask the engine to end, then make it end. True when the port is free."""
    for sig, seconds in ((signal.SIGTERM, 12), (signal.SIGKILL, 5)):
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass
        except OSError:
            return False
        end = time.time() + seconds
        while time.time() < end:
            if running(port)[0] != pid:
                return status(port) is None
            time.sleep(0.25)
    return False


def build_of(root):
    try:
        with open(os.path.join(root, "version.json"), encoding="utf-8-sig") as fh:
            return json.load(fh).get("build")
    except (OSError, ValueError, AttributeError):
        return None


def main(root, port, terminal=False):
    st = status(port)
    pid, other = running(port) if st else (None, "")
    if not other:
        return 0
    docs, theirs = os.path.join(root, "documents"), os.path.join(other, "documents")
    bring_them = False
    if os.path.samefile(root, other):
        # this folder: fine, unless its files were replaced by a newer version while the engine ran
        if os.path.exists(os.path.join(root, ".git")) or not build_of(root) or st.get("app") == build_of(root):
            return 0
        text = ("The version of GromaCAD from before the update is still running (%s).\n\nClose it and open %s instead?\n\n"
                "Your designs stay as they are." % (st.get("app") or "an older one", build_of(root)))
    else:
        bring_them = has_designs(theirs) and not has_designs(docs)
        text = "Another copy of GromaCAD is already running, from this folder:\n%s\n\nClose it and open this one instead?\n\n%s" % (
            other, "Your designs are copied from there into this one. The originals stay where they are." if bring_them
            else "The designs in that folder stay there.")
    if st.get("simulations"):
        text += " A simulation that is running there stops."
    if st.get("remote"):
        text += " Other computers that use it are disconnected."
    if not ask(text, terminal):
        return 0
    if not stop(pid, port):
        print("The other copy could not be closed. Restart the computer, then open GromaCAD again.")
        return 1
    if bring_them:
        try:
            bring(theirs, docs)
        except OSError as e:
            print("Not all of your designs could be copied (%s). Nothing is lost: they are all still in %s. Start GromaCAD again to go on "
                  "without the rest." % (e.strerror or e, theirs))
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(os.path.abspath(sys.argv[1]), int(sys.argv[2]), "terminal" in sys.argv[3:]))
