"""The window-approval gate in front of every agent tool (engine/server.py _gate_agent / _ask_window_approve).

Checks that a new agent, and a rare action that reaches outside a design, are only let through on a real click on
Allow; that no answer, no window or a broken prompt never silently allow or get remembered; and that a broken prompt
refuses. No FreeCAD needed (the engine runs in mock mode, which never starts the server because of the __main__ guard).

Run: GROMA_MOCK=1 python tests/agent_gate_test.py
"""
import os
import sys

os.environ["GROMA_MOCK"] = "1"
sys.argv = [sys.argv[0]]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))

import server          # noqa: E402  (imports without starting the engine: main() is under __main__)
import windows         # noqa: E402
from agent import AgentError   # noqa: E402

fails = []


def check(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


class FakeWindows:
    """Stand in for the real window channel: listing() says whether a window is there, ask() is the user's answer."""
    def __init__(self, has_window, answer):
        self._has = has_window
        self._answer = answer      # dict -> the click, windows.NoWindow -> went away / no answer, Exception -> broken

    def listing(self):
        return [{"id": "w1"}] if self._has else []

    def ask(self, op, args, timeout=120):
        if isinstance(self._answer, BaseException):
            raise self._answer
        return self._answer


def with_windows(has_window, answer, fn):
    real, saved_allowed = server.windows, server._AGENTS_ALLOWED[0]
    server.windows = FakeWindows(has_window, answer)
    server.windows.NoWindow = windows.NoWindow      # _ask_window_approve catches windows.NoWindow from the real module
    try:
        return fn()
    finally:
        server.windows = real
        server._AGENTS_ALLOWED[0] = saved_allowed


def approve(has_window, answer):
    return with_windows(has_window, answer, lambda: server._ask_window_approve("t", "d"))


# --- _ask_window_approve: the five answers it can give ---
check("Allow click -> allow", approve(True, {"ok": True}) == "allow")
check("Don't-allow click -> deny", approve(True, {"ok": False}) == "deny")
check("window present, no answer -> deny", approve(True, windows.NoWindow("timeout")) == "deny")
check("window prompt errors -> deny", approve(True, RuntimeError("boom")) == "deny")
check("no window at all -> nowindow", approve(False, {"ok": True}) == "nowindow")


# --- connect gate (local mode, agents not yet allowed): only a real Allow is remembered ---
def connect_case(has_window, answer):
    def run():
        server.remote.ENABLED = False
        server._AGENTS_ALLOWED[0] = False      # not yet decided
        raised = None
        try:
            server._gate_agent("get_view", {})     # a harmless, non-risky tool
        except AgentError as e:
            raised = e
        return raised, server._AGENTS_ALLOWED[0]
    real_enabled, real_set = server.remote.ENABLED, server._set_agents_allowed
    server._set_agents_allowed = lambda v: server._AGENTS_ALLOWED.__setitem__(0, bool(v))   # don't write the real config file
    try:
        return with_windows(has_window, answer, run)
    finally:
        server.remote.ENABLED = real_enabled
        server._set_agents_allowed = real_set


raised, remembered = connect_case(True, {"ok": True})
check("connect Allow: passes", raised is None)
check("connect Allow: remembered", remembered is True)

raised, remembered = connect_case(True, {"ok": False})
check("connect Don't-allow: blocked", isinstance(raised, AgentError))
check("connect Don't-allow: NOT remembered", remembered is False)

raised, remembered = connect_case(True, windows.NoWindow("no answer"))
check("connect no-answer: blocked", isinstance(raised, AgentError))
check("connect no-answer: NOT remembered", remembered is False)

raised, remembered = connect_case(True, RuntimeError("broken"))
check("connect broken prompt: blocked", isinstance(raised, AgentError))
check("connect broken prompt: NOT remembered", remembered is False)

raised, remembered = connect_case(False, {"ok": True})
check("connect no-window: this call passes", raised is None)
check("connect no-window: NOT remembered (would re-ask next time)", remembered is False)


# --- risky-action gate: a rare outside-the-design action needs a real Allow each time ---
def risky_case(has_window, answer, server_mode=False, ci_optin=False):
    def run():
        server.remote.ENABLED = server_mode
        server._AGENTS_ALLOWED[0] = True       # agents already allowed; test the per-action prompt alone
        server._ALLOW_RISKY_WITHOUT_WINDOW = ci_optin
        try:
            server._gate_agent("save_project_file", {"path": "/tmp/x.groma"})
            return None
        except AgentError as e:
            return e
    real_enabled, real_optin = server.remote.ENABLED, server._ALLOW_RISKY_WITHOUT_WINDOW
    try:
        return with_windows(has_window, answer, run)
    finally:
        server.remote.ENABLED = real_enabled
        server._ALLOW_RISKY_WITHOUT_WINDOW = real_optin


check("risky Allow: passes", risky_case(True, {"ok": True}) is None)
check("risky Don't-allow: blocked", isinstance(risky_case(True, {"ok": False}), AgentError))
check("risky no-answer: blocked", isinstance(risky_case(True, windows.NoWindow("x")), AgentError))
check("risky broken prompt: blocked", isinstance(risky_case(True, RuntimeError("x")), AgentError))
# No window to ask: a rare outside-the-design action is REFUSED by default. The engine can still be running after the
# window was closed (the desktop app keeps it alive), so this is a real user case, not only CI.
check("risky no-window: blocked by default", isinstance(risky_case(False, {"ok": True}), AgentError))
# ...unless the CI-only startup opt-in is set. That is what keeps the release exerciser (engine_exercise.py, which
# runs with no window and calls import_model with a path) green, and it can only be set from the engine's environment.
check("risky no-window + CI opt-in: passes", risky_case(False, {"ok": True}, ci_optin=True) is None)
# Server mode: the agent authenticated with a per-agent key the user made and can revoke; that key is the approval,
# and there is no window to ask, so risky actions run without a window prompt.
check("risky server mode (per-agent key): passes", risky_case(False, {"ok": True}, server_mode=True) is None)


print("\n%d failed" % len(fails))
sys.exit(1 if fails else 0)
