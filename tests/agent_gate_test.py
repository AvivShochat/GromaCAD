"""The gate in front of every agent tool (engine/server.py _gate_agent / _ask_window_approve, engine/permissions.py).

Checks that the user's settings hold for every kind of change and per app, that a new agent, and a rare action that reaches outside a design, are only let through on a real click on
Allow; that no answer, no window or a broken prompt never silently allow or get remembered; and that a broken prompt
refuses. No FreeCAD needed (the engine runs in mock mode, which never starts the server because of the __main__ guard).

Run: GROMA_MOCK=1 python tests/agent_gate_test.py
"""
import json
import os
import sys
import tempfile
import time

os.environ["GROMA_MOCK"] = "1"
sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))

import server          # noqa: E402  (imports without starting the engine: main() is under __main__)
import windows         # noqa: E402
import caller          # noqa: E402
import permissions as P  # noqa: E402
from agent import AgentError   # noqa: E402

TMP = tempfile.mkdtemp()
server.hostos.config_dir = lambda: TMP          # never the real settings
server.HOST.active_document = lambda: "Bracket"
APP = P.app_of("/opt/Claude/claude", "claude-ai")
OTHER = P.app_of("/opt/Cursor/cursor")

fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


class FakeWindows:
    """Stand in for the real window channel: listing() says whether a window is there, ask() is the user's answer."""
    NoWindow = windows.NoWindow

    def __init__(self, has_window, answer):
        self._has = has_window
        self._answer = answer      # dict -> the click, windows.NoWindow -> went away / no answer, Exception -> broken
        self.asked = []

    def listing(self):
        return [{"id": "w1"}] if self._has else []

    def ask(self, op, args, timeout=120):
        self.asked.append(args)
        if isinstance(self._answer, BaseException):
            raise self._answer
        return self._answer


YES, NO, HOUR = {"ok": True}, {"ok": False}, {"ok": True, "hour": True}
NO_ANSWER, BROKEN = windows.NoWindow("timeout"), RuntimeError("boom")


def settings(**d):
    P.GRANTS.clear()
    with open(os.path.join(TMP, "agents.json"), "w") as fh:
        json.dump(d, fh)


def call(tool, answer=None, args=None, who=APP, window=True, server_mode=False, ci=False):
    """(did it pass, how many questions, the last question)"""
    real, on, opt = server.windows, server.remote.ENABLED, server._ALLOW_RISKY_WITHOUT_WINDOW
    w = server.windows = FakeWindows(window, answer)
    server.remote.ENABLED, server._ALLOW_RISKY_WITHOUT_WINDOW = server_mode, ci
    try:
        server._gate_agent(tool, args or {}, who)
        ok = True
    except AgentError:
        ok = False
    finally:
        server.windows, server.remote.ENABLED, server._ALLOW_RISKY_WITHOUT_WINDOW = real, on, opt
    return ok, len(w.asked), w.asked[-1] if w.asked else {}


def rules(*ask):
    return {k: "ask" if k in ask else "allow" for k in P.KINDS}


known = {APP["id"]: {"name": "Claude"}}

# --- a new app is asked about once; only a real Allow is remembered ---
for label, answer, window, passes, remembered in (
        ("Allow", YES, True, True, True), ("Don't allow", NO, True, False, False), ("no answer", NO_ANSWER, True, False, False),
        ("broken question", BROKEN, True, False, False), ("no window", None, False, True, False)):
    settings()
    ok, _, _ = call("get_view", answer, window=window)
    check("new app, %s: %s" % (label, "passes" if passes else "blocked"), ok is passes)
    check("new app, %s: %s" % (label, "remembered" if remembered else "not remembered"), P.known(APP["id"]) is remembered)
settings(apps=known)
check("a known app is not asked about again", call("get_view")[:2] == (True, 0))
ok, n, q = call("get_view", NO, who=OTHER)
check("another app is asked about by itself, with its program", not ok and n == 1 and "Cursor" in q["title"] and q["program"] == "/opt/Cursor/cursor")
settings(allowed=True)
check("0.35's one yes for all programs doesn't cover a new app", call("get_view", NO)[:2] == (False, 1))
settings(ask_new=False)
check("asking about new apps turned off: let in and listed", call("get_view")[:2] == (True, 0) and P.known(APP["id"]))

# --- until the user chooses: building is free, files and programs ask ---
SAVE = {"path": "/tmp/x.groma"}
settings(apps=known)
for t in ("extrude", "create_document", "edit_tab", "export_part"):
    check("default: %s goes ahead" % t, call(t, args={"action": "delete"})[:2] == (True, 0))
check("default: no window, building goes ahead", call("extrude", window=False)[0])
for label, answer, passes in (("Allow", YES, True), ("Don't allow", NO, False), ("no answer", NO_ANSWER, False), ("broken question", BROKEN, False)):
    check("default: save a file, %s" % label, call("save_project_file", answer, SAVE)[:2] == (passes, 1))
check("default: a file without a window is refused", not call("save_project_file", args=SAVE, window=False)[0])
check("default: ... except in CI, which opts in", call("save_project_file", args=SAVE, window=False, ci=True)[0])
for t in ("import_model", "add_photo", "import_dxf", "trace_picture", "open_project_file"):
    check("default: %s from a file here asks" % t, call(t, NO, {"path": "/home/me/a.x"})[:2] == (False, 1))
check("default: a download asks, with its address", "evil.example" in call("import_model", NO, {"url": "https://evil.example/a.stl"})[2].get("detail", ""))
check("through call_tool it asks too", call("call_tool", NO, {"name": "save_project_file", "arguments": SAVE})[:2] == (False, 1))

# --- the levels ---
settings(apps=known, rules=rules(*P.KINDS))
for t, a in (("extrude", {}), ("create_document", {"name": "X"}), ("versions", {"action": "restore"}), ("save_project_file", SAVE), ("some_plugin_tool", {}),
             ("run_window_command", {"command": "accept"}), ("call_tool", {"name": "extrude", "arguments": {}})):
    check("ask before every change: %s" % t, call(t, NO, a)[:2] == (False, 1))
for t, a in (("get_document", {}), ("screenshot", {}), ("set_view", {}), ("versions", {"action": "list"}), ("run_window_command", {"command": "view.top"})):
    check("ask before every change: looking is free (%s)" % t, call(t, args=a)[:2] == (True, 0))
check("ask before every change: no window, no change", not call("extrude", window=False, ci=True)[0])
check("the question says what and where", "distance 10" in call("extrude", NO, {"distance": 10})[2]["detail"] and call("extrude", NO)[2]["project"] == "Bracket")
settings(apps=known, rules=rules("new", "remove", "files"))
check("big steps: building goes ahead", call("extrude")[:2] == (True, 0))
check("big steps: a new project asks", call("create_document", NO, {"name": "X"})[:2] == (False, 1))
check("big steps: deleting a tab asks", call("edit_tab", NO, {"action": "delete", "tab": "A"})[:2] == (False, 1))
check("big steps: renaming a tab doesn't", call("edit_tab", args={"action": "rename"})[:2] == (True, 0))
settings(apps=known, rules=rules())
check("allow everything: no questions, also without a window", call("save_project_file", args=SAVE, window=False)[:2] == (True, 0))

# --- allow for an hour ---
settings(apps=dict(known, **{OTHER["id"]: {}}), rules=rules(*P.KINDS))
check("for an hour: passes", call("extrude", HOUR)[:2] == (True, 1))
check("for an hour: the next change doesn't ask", call("fillet")[:2] == (True, 0))
check("for an hour: another kind still asks", call("create_document", NO)[:2] == (False, 1))
check("for an hour: another app still asks", call("extrude", NO, who=OTHER)[:2] == (False, 1))
check("for an hour: not offered for files", not call("save_project_file", NO, SAVE)[2].get("hour"))
check("for an hour: never for files, whatever comes back", call("save_project_file", HOUR, SAVE)[0] and call("save_project_file", NO, SAVE)[:2] == (False, 1))
P.GRANTS[(APP["id"], "edit")] = time.time() - 1
check("for an hour: then it asks again", call("extrude", NO)[:2] == (False, 1))
P.grant(APP["id"], "edit")
P.change({"rules": rules(*P.KINDS)})
check("for an hour: ends when the settings change", call("extrude", NO)[:2] == (False, 1))

# --- per app, and what the window changes ---
P.change({"app": APP["id"], "rules": rules()})
check("an app's own rules win", call("save_project_file", args=SAVE)[:2] == (True, 0) and call("extrude", NO, who=OTHER)[:2] == (False, 1))
P.change({"app": APP["id"], "rules": None})
check("back to the same as all", call("extrude", NO)[:2] == (False, 1))
P.change({"app": APP["id"], "remove": True})
check("a removed app is asked about again", call("get_view", NO)[:2] == (False, 1))
P.change({"rules": {"edit": "allow", "new": "maybe"}})
check("an unclear rule asks", P.view()["rules"] == rules("new", "remove", "files"))

# --- server mode: the key is the approval until the user chooses ---
settings()
check("server mode: nothing asked", call("save_project_file", args=SAVE, server_mode=True, window=False)[:2] == (True, 0))
settings(rules=rules("files"))
check("server mode: what the user chose holds", not call("save_project_file", args=SAVE, server_mode=True, window=False)[0])

# --- only the user's own window may change the settings or answer ---
def user_only(program, own_page=True, asking=None):
    real = server._who, server.remote.own_page
    server._who, server.remote.own_page = (lambda h: P.app_of(program)), (lambda h: own_page)
    try:
        return server._user_only(None, asking) is None
    finally:
        server._who, server.remote.own_page = real


settings()
CHROME = "/opt/google/chrome/chrome"
for p in (CHROME, r"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe", "/Applications/Google Chrome.app", "/usr/lib/firefox/firefox",
          "/System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/com.apple.WebKit.Networking.xpc/Contents/MacOS/com.apple.WebKit.Networking"):
    check("the window in %s may" % P.caller.base(p), user_only(p))
for p in ("/usr/bin/curl", "/usr/bin/python3.11", "/tmp/evil", "/usr/bin/node", "/opt/Claude/claude"):
    check("%s posing as the window may not" % P.caller.base(p), not user_only(p))
check("a program nobody can tell may not", not user_only(None))
check("a browser without the page's headers may not", not user_only(CHROME, own_page=False))
check("the program that asks may not answer", not user_only(CHROME, asking=P.app_of(CHROME)["id"]))
check("the question about a new app says who asks", call("get_view", NO)[2].get("asker") == APP["id"])

# --- which app it is ---
same = lambda *a: P.app_of(*a[0])["id"] == P.app_of(*a[1])["id"]      # noqa: E731
check("an update keeps the app", same((r"C:\Users\a\AppData\Local\AnthropicClaude\app-1.2.3\claude.exe",), (r"C:\Users\a\AppData\Local\AnthropicClaude\app-1.10.0\claude.exe",)))
check("the same name from another folder is another app", not same(("/opt/claude", "Claude"), ("/tmp/claude", "Claude")))
check("a name alone doesn't make it another app", same(("/opt/claude", "Claude"), ("/opt/claude", "Other")))
check("behind node, the name tells apps apart", not same(("/usr/bin/node", "gemini"), ("/usr/bin/node", "x")))
c = lambda *paths: caller.choose(list(enumerate(paths, 10)))      # noqa: E731
check("past the bridge to the app", c("/usr/bin/python3.11", "/opt/Claude/claude", "/usr/lib/systemd/systemd") == "/opt/Claude/claude")
check("past curl and a shell to the app", c("/usr/bin/curl", "/bin/bash", "/opt/claude") == "/opt/claude")
check("a script in a terminal is itself", c("/usr/bin/python3", "/bin/bash", "/usr/libexec/gnome-terminal-server") == "/usr/bin/python3")
check("a script started from the Windows desktop is itself", c(r"C:\Py\python.exe", r"C:\Windows\explorer.exe") == r"C:\Py\python.exe")
check("a Mac helper counts as its app", caller.whole("/Applications/Claude.app/Contents/Frameworks/Claude Helper.app/Contents/MacOS/Claude Helper") == "/Applications/Claude.app")

print("\n%d failed" % len(fails))
sys.exit(1 if fails else 0)
