"""The open GromaCAD windows, and asking one of them to do something for an AI agent (show a view, select, play a
motion): the agent's call waits here, the window picks it up with its next poll (/api/ui/poll) and posts the answer
(/api/ui/answer). ui/js/agentview.js is the other end, engine/agentview.py has the tools.

Which window: the one that shows the document; of several, one that is on screen before one that is minimized or
covered, then the one the user touched last. An agent can also name a window (ids in get_view).

A window never leaves the document and tab the user has open unless the request may move it (move). When it would have to,
it answers with Elsewhere, and server.py Host.window uses the agent's background view instead: the app once more in a hidden
frame of the user's window (ui/js/background.js), which polls and answers like any window but never counts as one."""
import threading
import time
import uuid

LIVE = 10          # seconds without a poll until a window counts as gone
CLIENTS = {}       # window id -> {"doc", "seen", "used", "hidden", "can", "tab"}
LOCK = threading.Lock()
ASKED = {}         # request id -> {"window", "msg", "event", "taken", "answer"}


NONE_OPEN = "No GromaCAD window is open, so there is nothing to show it in. Ask the user to open GromaCAD"


class NoWindow(Exception):
    """Nobody can answer: the message says what to do."""


class Elsewhere(Exception):
    """The user's window shows something else and may not be moved."""


def seen(cid, doc, hidden=False, idle=None, can=False, tab=None, background=False, follows=None, projects=None):
    """a window polled. idle: seconds since the user last touched it. Returns what was known of it before."""
    now = time.time()
    old = CLIENTS.get(cid)
    used = now - idle if idle is not None else (old or {}).get("used", now)
    CLIENTS[cid] = {"doc": doc, "seen": now, "used": used, "hidden": hidden, "can": can, "tab": tab,
                    "background": background, "follows": follows, "projects": projects}
    return old


def closed(cid):
    """the window closes or reloads: don't wait for it (its next poll, if any, brings it back)"""
    if cid in CLIENTS:
        CLIENTS[cid] = dict(CLIENTS[cid], closed=True)


def alive(cid, within=LIVE):
    c = CLIENTS.get(cid)
    return bool(c) and time.time() - c["seen"] < within and not c.get("closed")


def live():
    """[(id, window)] of the user, best one first"""
    now = time.time()
    out = [(cid, c) for cid, c in list(CLIENTS.items()) if now - c["seen"] < LIVE and c.get("doc") and not c.get("closed") and not c.get("background")]
    return sorted(out, key=lambda x: (not x[1].get("hidden"), x[1].get("used", 0)), reverse=True)


def pick(doc=None, only_showing=False):
    """id of the window to talk to about a document: one that shows it, else the best one. None when there is none."""
    ws = [(cid, c) for cid, c in live() if c.get("can")]
    return next((cid for cid, c in ws if doc is None or c["doc"] == doc), None) or (ws[0][0] if ws and not only_showing else None)


def tab_of(doc, window=None):
    """id of the tab on screen in the window that shows this document, None when no window does"""
    cid = window or pick(doc, only_showing=True)
    c = CLIENTS.get(cid) or {}
    return c.get("tab") if c.get("doc") == doc else None


def listing():
    return [{"id": cid, "document": c["doc"], "open_projects": c.get("projects") or [c["doc"]], "minimized_or_covered": bool(c.get("hidden")),
             "seconds_since_used": round(time.time() - c.get("used", 0))} for cid, c in live() if c.get("can")]


def ask(op, args, doc=None, window=None, timeout=40, move=False):
    """Have a window do op and return its answer. Raises NoWindow, Elsewhere, or ValueError with the window's own reason."""
    if window and not (alive(window) and CLIENTS[window].get("can")):
        raise NoWindow("Window %r is not open. Open windows: %s" % (window, ", ".join(w["id"] for w in listing()) or "none"))
    cid = window or pick(doc)
    if cid is None:
        raise NoWindow(NONE_OPEN)
    rid, ev = uuid.uuid4().hex[:10], threading.Event()
    with LOCK:
        ASKED[rid] = {"window": cid, "msg": {"id": rid, "op": op, "args": args, "doc": doc, "move": move}, "event": ev, "taken": False, "answer": None}
    try:
        end = time.time() + timeout
        while not ev.wait(1) and time.time() < end:
            r, c = ASKED[rid], CLIENTS.get(cid) or {}
            if not r["taken"] and not window and (c.get("closed") or time.time() - c.get("seen", 0) > 3):     # it went away: another one answers
                other = next((i for i, w in live() if i != cid and w.get("can") and time.time() - w["seen"] < 3), None)
                if other:
                    cid = r["window"] = other
                elif c.get("closed") or time.time() - c.get("seen", 0) > LIVE:
                    raise NoWindow(NONE_OPEN)
        if not ev.is_set():
            raise NoWindow("The GromaCAD window did not answer within %d s (it may be busy, or asleep in the background)" % timeout)
        a = ASKED[rid]["answer"]
    finally:
        with LOCK:
            ASKED.pop(rid, None)
    if a.get("elsewhere"):
        raise Elsewhere(a.get("error"))
    if a.get("error"):
        raise ValueError(a["error"])
    c = CLIENTS.get(cid)
    r = a.get("result") or {}
    if c and r.get("document"):        # known before the next poll, so a call right after this one finds the tab
        c.update(doc=r["document"], tab=(r.get("tab") or {}).get("id") or c.get("tab"))
    return r


def take(cid):
    """the next request for this window, oldest first"""
    with LOCK:
        for r in ASKED.values():
            if r["window"] == cid and not r["taken"]:
                r["taken"] = True
                return r["msg"]
    return None


def answer(rid, body):
    with LOCK:
        r = ASKED.get(rid)
        if r:
            r["answer"] = body
            r["event"].set()


def question(rid):
    """What an open question to the user says (op "approve"), None for anything else a window was asked."""
    with LOCK:
        r = ASKED.get(rid)
        return dict(r["msg"]["args"]) if r and r["msg"]["op"] == "approve" else None
