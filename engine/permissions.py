"""What AI agents may do without asking: the user's settings, per kind of change and per app, kept in
config/agents.json. engine/server.py (_gate_agent) enforces them before any agent tool runs; the window shows them
under menu > AI agent permissions (ui/js/permissions.js). No agent tool reads or changes them, on purpose."""
import hashlib
import json
import os
import re
import threading
import time

import caller
import hostos
import logs

KINDS = ("edit", "new", "remove", "files")
DEFAULT = {"edit": "allow", "new": "allow", "remove": "allow", "files": "ask"}      # until the user chooses something
SERVER_DEFAULT = dict.fromkeys(KINDS, "allow")     # server mode, until then: the access code or key is the approval
HOUR = 3600
LOCK = threading.RLock()
GRANTS = {}            # (app id, kind) -> until when. Only in memory: closing GromaCAD ends them
NAMES = {}             # process id -> the name an app gave when it connected (MCP initialize)

# tools that change nothing the user keeps: what is on screen, and reading (agent.annotations)
VIEW_TOOLS = {"set_view", "select", "set_visibility", "play_motion", "show_comment"}
VIEW_COMMANDS = re.compile(r"^(view|rotate|panel)\.|^sk\.toggle|^(fit|normalTo|help|comments|save|escape|toggle\.planes)$")
NEW_TOOLS = {"create_document": "Create a new project", "rename_document": "Rename a project"}


def _path():
    return os.path.join(hostos.config_dir(), "agents.json")


def load():
    try:
        with open(_path(), encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    d = d if isinstance(d, dict) else {}
    d["apps"] = {k: v for k, v in d["apps"].items() if isinstance(v, dict)} if isinstance(d.get("apps"), dict) else {}
    return d


def _save(d):
    p = _path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(d, fh, indent=1)
    os.replace(tmp, p)


def clean(rules):
    """Rules as they came from a file or the window: every kind is there, and anything unclear asks."""
    if rules is None:
        return None
    rules = rules if isinstance(rules, dict) else {}
    return {k: "allow" if rules.get(k) == "allow" else "ask" for k in KINDS}


def rules_for(app_id, server=False):
    d = load()
    own = (d["apps"].get(app_id) or {}).get("rules")
    return clean(own) or clean(d.get("rules")) or dict(SERVER_DEFAULT if server else DEFAULT)


# ---------------------------------------------------------------- apps
def app_of(program, claimed=None):
    """{"id", "name", "program", "claimed"} for the app behind a call."""
    claimed = re.sub(r"[^\w .()+-]", "", str(claimed or ""))[:60].strip() or None
    b = caller.base(program)
    plain = bool(program) and not caller.INTERPRETERS.match(b.lower())
    # an update moves many apps to a folder with the new version number: still the same app
    key = re.sub(r"\d+(\.\d+)+[\w-]*", "*", program or "")
    if not plain:
        key += "|" + (claimed or "")        # 'node' or an unknown program can be anything: the name tells them apart
    name = b[:1].upper() + b[1:] if plain else claimed or b or "An unknown program"
    return {"id": hashlib.sha1(key.lower().encode()).hexdigest()[:12], "name": name, "program": program, "claimed": claimed}


def known(app_id):
    return app_id in load()["apps"]


def asks_new():
    return load().get("ask_new") is not False


def add_app(app):
    with LOCK:
        d = load()
        if app["id"] in d["apps"]:
            return
        d["apps"][app["id"]] = {"name": app["name"], "program": app.get("program"), "claimed": app.get("claimed"), "added": time.strftime("%Y-%m-%d")}
        try:
            _save(d)
        except OSError as e:          # not remembered: the next call asks again
            logs.warn("could not save the AI agent settings: %s", e)


# ---------------------------------------------------------------- what a call does
def kind_of(tool, a, annotation=None):
    """(kind, what it does in words), or (None, None) when it changes nothing. A tool nobody listed counts as a change."""
    a = a if isinstance(a, dict) else {}
    path = a.get("path") if isinstance(a.get("path"), str) else None
    if tool == "save_project_file":
        return "files", "Save this project as a file on your computer" + (": %s" % path if path else " (you choose where)")
    if tool == "open_in_slicer":
        return "files", "Open the part in your slicer program"
    # (without a path these open GromaCAD's own file dialog, where the user picks the file)
    if path and tool == "export_simulation_results":
        return "files", "Save simulation results as a file on your computer: %s" % path
    if path and tool in FILE_READERS:
        return "files", "%s: %s" % (FILE_READERS[tool], path)
    if a.get("url") and tool in FILE_READERS:        # the address itself could carry something out of a design
        return "files", "Download from the internet: %s" % a["url"]
    if (annotation or {}).get("readOnlyHint") or tool in VIEW_TOOLS:
        return None, None
    act = a.get("action")
    if tool == "versions":
        if act in ("restore", "delete"):
            return "remove", "%s the version “%s”" % (act.capitalize(), a.get("version") or a.get("name") or "")
        if act == "list" or act is None:
            return None, None
    if tool == "edit_tab" and act in ("delete", "delete_folder"):
        return "remove", "Delete the %s “%s”" % ("folder" if act == "delete_folder" else "tab", a.get("tab") or "")
    if tool == "delete_comment":
        return "remove", "Delete a comment for good"
    if tool == "remove_saved_feature":
        return "remove", "Remove a custom feature from your saved ones"
    if tool in NEW_TOOLS:
        return "new", "%s: “%s”" % (NEW_TOOLS[tool], a.get("name") or "")
    if tool == "run_window_command" and VIEW_COMMANDS.search(str(a.get("command") or "")):
        return None, None
    return "edit", tool.replace("_", " ").capitalize() + _details(a)


FILE_READERS = {"open_project_file": "Open a project file from your computer", "import_simulation_results": "Read simulation results from a file on your computer",
                "import_model": "Import a file from your computer", "add_photo": "Read a picture from your computer",
                "import_dxf": "Import a drawing from your computer", "trace_picture": "Read a picture from your computer"}


def _details(a):
    out = []
    for k, v in a.items():
        if k in ("document", "data_base64") or isinstance(v, (dict, list)) or v is None:
            continue
        out.append("%s %s" % (k.replace("_", " "), str(v)[:60]))
    return " (%s)" % ", ".join(out[:6]) if out else ""


# ---------------------------------------------------------------- "allow for an hour"
def granted(app_id, kind):
    with LOCK:
        return GRANTS.get((app_id, kind), 0) > time.time()


def grant(app_id, kind):
    with LOCK:
        GRANTS[(app_id, kind)] = time.time() + HOUR


# ---------------------------------------------------------------- the window's settings
def view(server=False):
    d = load()
    now = time.time()
    with LOCK:
        until = {i: max(t for (j, _), t in GRANTS.items() if j == i) for i, _ in GRANTS}
    return {"rules": clean(d.get("rules")) or dict(SERVER_DEFAULT if server else DEFAULT), "ask_new": asks_new(), "server": server,
            "apps": [{"id": i, "name": x.get("name"), "program": x.get("program"), "claimed": x.get("claimed"), "added": x.get("added"),
                      "rules": clean(x.get("rules")), "allowed_until": until[i] if until.get(i, 0) > now else None}
                     for i, x in sorted(d["apps"].items(), key=lambda x: str(x[1].get("name")).lower())]}


def change(req):
    """{rules}, {ask_new}, {app, rules} (rules null: same as all apps), {app, remove: true} or {app, stop: true}.
    What was allowed for an hour ends with any change of the rules it came under."""
    with LOCK:
        d, i = load(), req.get("app")
        if i is not None:
            for k in [k for k in GRANTS if k[0] == i]:
                GRANTS.pop(k)
            if i in d["apps"]:
                if req.get("remove"):
                    d["apps"].pop(i)
                elif "rules" in req:
                    d["apps"][i]["rules"] = clean(req["rules"])
        else:
            if "rules" in req:
                GRANTS.clear()
                d["rules"] = clean(req["rules"])
            if "ask_new" in req:
                d["ask_new"] = req["ask_new"] is not False
        d.pop("allowed", None)           # 0.35: one yes for every program
        _save(d)
