"""The AI agents that are at work, and where each one is. Several can work at once, each in its own project, while the user
works in another: so every agent has its own default document and tab, and none of them moves the user's window.

An agent is one conversation of an AI app. The bridge (mcp/groma_mcp.py) names it with X-Groma-Session, apps that speak MCP
over HTTP get a session id from us, and for anything else it is the program that calls. This only keeps them apart; what
they may do is decided by app (permissions.py)."""
import hashlib
import threading
import time

WORKING = 20         # seconds after its last call an agent still counts as working
SHOWN = 600          # and is shown where it was
FORGET = 6 * 3600
NEW_CHAT = 1800      # after such a pause it may be a new chat of the same app (one bridge can serve them all), which knows nothing yet
PAUSE = 60           # after such a pause the user may have asked for something new, about what they look at now
LOCK = threading.Lock()
AGENTS = {}          # key -> Agent


class Agent:
    def __init__(self, key, name):
        self.id = "a" + hashlib.sha1(key.encode()).hexdigest()[:10]
        self.name = name
        self.t = 0                 # its last call
        self.told = 0              # when it was last told to read the guide, or read it
        self.busy = 0              # calls that run now
        self.doc = None            # its default document
        self.user_doc = None       # what the user's window showed at its last call
        self.tabs = {}             # document -> the tab its calls are about when they name none
        self.user_tabs = {}        # document -> the tab the user had open at its last call
        self.at = None             # (document, tab id, tab name) of its last change
        self.away = None           # document its background view shows, when it looked at something the user isn't looking at
        self.lock = threading.Lock()       # one background view at a time


def key_of(who, session=None):
    """A session id is enough by itself: which program called can't always be told (it may be closing files just then), and
    the agent would be a stranger for that one call, which then lands in the project the user has open."""
    who = who or {}
    return "session|" + session if session else "%s|%s" % (who.get("id") or "", who.get("app_pid") or "")


def get(who, session=None):
    """the agent behind a call; the same object every time"""
    k = key_of(who, session)
    with LOCK:
        now = time.time()
        for x in [x for x, a in AGENTS.items() if now - a.t > FORGET and not a.busy and a.t]:
            del AGENTS[x]
        a = AGENTS.get(k)
        if a is None:
            a = AGENTS[k] = Agent(k, (who or {}).get("name") or "An AI agent")
        return a


def starts(a):
    """Is this call the first of a conversation, or the first after a long pause? (ask before needs_guide)"""
    return not a.told or bool(a.t and time.time() - max(a.t, a.told) > NEW_CHAT)


def needs_guide(a, tool):
    """Is this call the first of a new agent, so that the answer should tell it to read the guide? Once: it isn't told again
    until a long pause. An agent that reads the guide by itself is not told."""
    new = starts(a)
    if new or tool == "get_guide":
        a.told = time.time()
    return new and tool != "get_guide"


def by_id(aid):
    return next((a for a in list(AGENTS.values()) if a.id == aid), None)


def renamed(old, new):
    for a in list(AGENTS.values()):
        a.doc = new if a.doc == old else a.doc
        a.away = new if a.away == old else a.away
        for d in (a.tabs, a.user_tabs):
            if old in d:
                d[new] = d.pop(old)
        if a.at and a.at[0] == old:
            a.at = (new,) + a.at[1:]


def listing(exists=lambda doc: True):
    """for the windows: who works where"""
    now, out, names = time.time(), [], {}
    for a in sorted(list(AGENTS.values()), key=lambda a: a.id):
        if not a.at or (now - a.t > SHOWN and not a.busy) or not exists(a.at[0]):
            continue
        names[a.name] = names.get(a.name, 0) + 1
        out.append({"id": a.id, "name": a.name if names[a.name] == 1 else "%s (%d)" % (a.name, names[a.name]), "doc": a.at[0],
                    "tab": a.at[1], "tab_name": a.at[2], "working": bool(a.busy) or now - a.t < WORKING})
    return out
