"""Error reports: the text the window's "Report a problem" dialog copies and puts in a GitHub issue.

GET /api/report?why=...  ->  {"text": report, "errors": n}

The report is the version and platform, why it was made, the warnings and errors from this engine's log and the
last lines around them, and the newest native crash dump when the previous engine did not stop cleanly.
Everything passes through scrub() first, because the user may post it publicly:

  * the server-mode access code (with and without dashes), its session cookie value, Bearer tokens, ?code=...
  * the user's home folder, the GromaCAD folder, the user name and the computer's name
  * network addresses other than 127.0.0.1 / localhost, and e-mail addresses
"""
import getpass
import os
import platform
import re
import socket
import time

import logs

ISSUES_URL = "https://github.com/AvivShochat/GromaCAD/issues/new"

_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6 = re.compile(r"(?<![\w:.])(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}(?![\w:])")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_HOME_PATHS = [
    re.compile(r"(?i)\b([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)[^\\/\s\"':]+"),   # C:\Users\name
    re.compile(r"(/home/|/Users/|/var/home/)[^/\s\"':]+"),                                        # /home/name
]
_SECRETS = [
    re.compile(r"(?i)(bearer\s+)[^\s\"',;]+"),
    re.compile(r"(?i)([?&](?:code|token|key|access_code)=)[^&\s\"']+"),
    re.compile(r"(?i)(access code:?\s+)(?!<)\S+"),
    re.compile(r"(?i)(groma_session=)[^;\s\"']+"),
    re.compile(r"(?i)(GROMA_ACCESS_CODE=)\S+"),
]
_CODE_SHAPE = re.compile(r"(?i)\b[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}\b")   # a generated access code


def _secret_values():
    vals = []
    try:
        import remote
        if remote.CODE:
            vals += [remote.CODE, remote.CODE.replace("-", ""), remote.CODE.replace("-", " ")]
        if remote.SESSION:
            vals.append(remote.SESSION)
    except Exception:
        pass
    try:   # the saved code, even when server mode is off now: an older log may hold it from an earlier run
        import json
        import remote
        with open(remote._code_file(), "r", encoding="utf-8") as fh:
            c = json.load(fh).get("code") or ""
        vals += [c, c.replace("-", "")]
    except Exception:
        pass
    env = os.environ.get("GROMA_ACCESS_CODE")
    if env:
        vals.append(env)
    return [v for v in vals if v and len(v) >= 6]


def _ip(m):
    a = m.group(0)
    if a.startswith("127.") or a == "0.0.0.0":
        return a
    parts = a.split(".")
    if len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts):
        return "<address>"
    return a   # a version number like 1.1.4.2


def _ip6(m):
    a = m.group(0)
    if a in ("::1", "::", ":::") or not ("::" in a or a.count(":") >= 5) or not any(c.isdigit() for c in a):
        # 08:47:05 is a time and Base::Exception a name, not addresses
        return a
    return "<address>"


def scrub(text, root=None):
    """Remove what identifies the user or their computer, and every secret, from text meant to be posted."""
    if not text:
        return text
    s = str(text)
    for v in sorted(_secret_values(), key=len, reverse=True):
        s = re.sub(re.escape(v), "<access code>", s, flags=re.I)
    for rx in _SECRETS:
        s = rx.sub(lambda m: m.group(1) + "<hidden>", s)
    s = _CODE_SHAPE.sub("<access code>", s)
    s = _EMAIL.sub("<email>", s)
    # known folders first (longest first), so a path keeps its useful tail: <GromaCAD>/engine/server.py
    folders = []
    if root:
        folders.append((os.path.abspath(root), "<GromaCAD>"))
    home = os.path.expanduser("~")
    if home and home not in ("/", "~"):
        folders.append((home, "~"))
    for path, label in sorted(folders, key=lambda f: len(f[0]), reverse=True):
        for form in {path, path.replace("\\", "/"), path.replace("/", "\\")}:
            s = re.sub(re.escape(form), label, s, flags=re.I if os.name == "nt" else 0)
    for rx in _HOME_PATHS:
        s = rx.sub(lambda m: m.group(1) + "<user>", s)
    names = set()
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    for k in ("USER", "USERNAME", "LOGNAME"):
        if os.environ.get(k):
            names.add(os.environ[k])
    for n in sorted((n for n in names if n and len(n) >= 3), key=len, reverse=True):
        s = re.sub(r"(?<![\w.-])%s(?![\w-])" % re.escape(n), "<user>", s, flags=re.I)
    hosts = set()
    try:
        hosts.add(socket.gethostname())
        hosts.add(socket.gethostname().split(".")[0])
    except Exception:
        pass
    for h in sorted((h for h in hosts if h and len(h) >= 3 and h.lower() != "localhost"), key=len, reverse=True):
        s = re.sub(r"(?<![\w.-])%s(?![\w-])" % re.escape(h), "<computer>", s, flags=re.I)
    s = _IPV4.sub(_ip, s)
    s = _IPV6.sub(_ip6, s)
    return s


def crash_dump(root, n=80):
    """The previous engine's native crash dump from logs/crash.log: [] when it left none (it stopped cleanly, was
    killed, or the computer shut down). Each engine writes a "started" marker; faulthandler writes a dump below it."""
    p = os.path.join(logs._state.get("dir") or os.path.join(root, "logs"), "crash.log")
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()[-3000:]
    except OSError:
        return []
    blocks, cur = [], []
    for l in lines:
        if l.startswith("==== "):
            if cur:
                blocks.append(cur)
            cur = [l]
        else:
            cur.append(l)
    if cur:
        blocks.append(cur)
    # the previous engine's block: its "started" marker names its pid
    pid = logs._state.get("prev_pid")
    head = "engine pid %s port " % pid
    for b in reversed(blocks[:-1]):
        if head in b[0] and "started" in b[0]:
            return b[:n] if any(x.strip() for x in b[1:]) else []
    return []


_CRASHED = {}


def previous_crashed(root):
    """The previous engine on this port did not stop cleanly and left a native crash dump (checked once)."""
    if "v" not in _CRASHED:
        _CRASHED["v"] = bool(logs.previous_unclean() and crash_dump(root))
    return _CRASHED["v"]


def _version(root, version_info):
    if (version_info or {}).get("current"):
        return version_info["current"]
    try:   # a development checkout (worktrees too)
        import subprocess
        out = subprocess.run(["git", "-C", root, "log", "-1", "--format=%h %cs", "HEAD"], capture_output=True, text=True,
                             timeout=5).stdout.strip()
        br = subprocess.run(["git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True,
                            timeout=5).stdout.strip()
        if out:
            return "development copy, %s %s" % (br, out)
    except Exception:
        pass
    return logs._git_commit(root) or "development copy"


def build(root, engine, version, why="", window=None, version_info=None):
    """The scrubbed report. `window` is a list of the window's own recent log lines (sent by the window)."""
    lines = logs.tail(2000)
    # this engine's run starts at its START marker; what came before belongs to earlier engines
    start = max([i for i, l in enumerate(lines) if "==== START engine pid %d " % os.getpid() in l] or [0])
    before, lines = lines[:start], lines[start:]
    important = [l for l in lines if len(l) > 24 and l[24:29].strip() in ("ERROR", "ERR", "WARN")]
    head = [
        "GromaCAD error report (%s)" % time.strftime("%Y-%m-%d %H:%M"),
        "",
        "What happened: %s" % (why or "not given"),
        "GromaCAD: %s" % _version(root, version_info),
        "Engine: %s %s" % (engine, version),
        "System: %s, Python %s" % (platform.platform(terse=True), platform.python_version()),
        "Errors logged since the engine started: %d" % logs.error_count(),
    ]
    if logs.previous_unclean():
        head.append("The engine before this one did not stop cleanly (crash, freeze or forced stop).")
    out = head + ["", "--- Warnings and errors (newest last) ---"] + important[-80:]
    if window:
        out += ["", "--- Window ---"] + [str(l)[:1500] for l in window[-60:]]
    if logs.previous_unclean() and before:
        out += ["", "--- The previous engine's last log lines ---"] + before[-40:]
    crash = crash_dump(root) if logs.previous_unclean() else []
    if crash:
        out += ["", "--- Native crash dump (logs/crash.log) ---"] + crash
    out += ["", "--- Last %d engine log lines ---" % min(len(lines), 150)] + lines[-150:]
    return scrub("\n".join(out), root)
