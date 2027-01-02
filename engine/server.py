"""Groma engine server.

Serves the UI and a small JSON API on http://127.0.0.1:8765
(or, in server mode with --remote, to other computers behind an access code: see engine/remote.py)

  POST /api/regen    {"features": [...], "rollback": n|null} -> regen result
  GET  /api/docs                    -> list of saved documents
  GET  /api/doc?name=X              -> document JSON
  POST /api/doc?name=X  (body=doc)  -> save
  POST /api/project/save {name, path?, link?, results?, thumbnail?} -> write a .groma project file (path: dialog)
  POST /api/project/open {path?, link?}  -> open a .groma file (linked: saves go back to it; else a copy)
  POST /api/project/unlink?name=X  -> stop saving a document to its project file
  GET  /api/project/recent          -> project files opened or saved lately
  POST /api/export   {"features": [...], "part": id, "format": "step"|"stl"} -> file
  GET  /api/status                  -> {"engine": "freecad"|"mock", "version": <of FreeCAD>, "app": <GromaCAD build, like "v0.36-dev">|None, ...}
  GET  /api/update/status           -> {"current", "latest", "available", "pending_restart", ...}
  POST /api/update/check            -> the same, after asking the release page now
  POST /api/update/apply            -> install the newest release and restart the engine

AI agents (see /llms.txt and docs/AGENT_API.md):
  GET  /api/agent/tools             -> tool list with JSON schemas
  POST /api/agent/call  {"tool": name, "arguments": {...}} -> {"ok": true, "result": ...}
  POST /mcp                         -> Model Context Protocol (streamable HTTP, JSON responses)
  GET  /llms.txt, /llms-full.txt    -> docs written for language models

Run with FreeCAD's Python (see scripts/run.bat) or `python server.py --mock`.
"""
import base64
import contextlib
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
import types
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

# Renamed from Strata: launchers, Claude extensions and MCP configs made before the rename still set STRATA_*.
for _k, _v in list(os.environ.items()):
    if _k.startswith("STRATA_"):
        os.environ.setdefault("GROMA_" + _k[7:], _v)

ROOT = os.environ.get("GROMA_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(ROOT, "ui")
DOC_DIR = os.path.join(ROOT, "documents")
EXPORT_DIR = os.path.join(ROOT, "exports")
SIM_DIR = os.path.join(ROOT, "sim-results")
PORT = int(os.environ.get("GROMA_PORT", "8765"))
MOCK = "--mock" in sys.argv or os.environ.get("GROMA_MOCK") == "1"
IDLE_EXIT = "--idle-exit" in sys.argv   # used by Groma.vbs: stop when no window has pinged for a while
                                        # (never in server mode, see main())
IDLE_SECONDS = 75
last_ping = [time.time()]
sys.path.insert(0, os.path.join(ROOT, "engine"))
import logs  # noqa: E402

logs.setup(ROOT, PORT, "mock" if MOCK else None)
# OCCT is not thread-safe: every geometry call and every agent edit runs under this lock,
# while the HTTP server itself is threaded so a waiting screenshot never blocks the UI.
# It logs long waits and long holds (logs/engine.log), so a stuck "Rebuilding..." names what holds it.
ENGINE_LOCK = logs.WatchedLock()


def load_freecad():
    """Import FreeCAD, adding its install folder to the path if needed."""
    try:
        import FreeCAD  # noqa: F401
        return
    except ImportError:
        pass
    fc = os.environ.get("FREECAD_DIR")
    if not fc and os.name != "nt":      # Linux / macOS: a FreeCAD found in the usual places (hostos.freecad_dirs)
        import hostos
        fc = hostos.find_freecad()[0]
    if not fc:
        raise SystemExit("FreeCAD not found. Set FREECAD_DIR to your FreeCAD install folder, "
                         "or run with --mock.")
    for sub in ("bin", "lib", "Mod"):
        p = os.path.join(fc, sub)
        if os.path.isdir(p):
            sys.path.append(p)
            if hasattr(os, "add_dll_directory") and sub == "bin":
                os.add_dll_directory(p)
    import FreeCAD  # noqa: F401


import agent  # noqa: E402
import windows  # noqa: E402
import comments  # noqa: E402   comments pinned to the model (doc["comments"])
import codexconfig  # noqa: E402   Groma in ~/.codex/config.toml
import hostos  # noqa: E402
import incontext  # noqa: E402   parts fitted to their neighbours in an assembly
from usererror import BadInput, UserError  # noqa: E402   problems the user fixes: plain notices
import report  # noqa: E402   error reports for GitHub issues (scrubbed logs)
import agentdesk  # noqa: E402   which AI agents are at work, each with its own default document
import agentnews
import docmerge  # noqa: E402   the user's and an agent's changes to one document put together
import caller  # noqa: E402   which program on this computer a request comes from
import permissions  # noqa: E402   what AI agents may do without asking
import remote  # noqa: E402   server mode (--remote): other computers on the network, behind an access code
import sim  # noqa: E402

if MOCK:
    import mock_engine as engine
    engine.DOC_DIR = DOC_DIR
    ENGINE_NAME, ENGINE_VERSION = "mock", "-"
else:
    load_freecad()
    import FreeCAD
    import regen as engine
    engine.DOC_DIR = DOC_DIR
    ENGINE_NAME = "freecad"
    ENGINE_VERSION = ".".join(FreeCAD.Version()[:3])

import builder  # noqa: E402   the process that builds the models, so this one always answers
import buildpool  # noqa: E402   several Part Designs built at once when a document opens
import meshjobs  # noqa: E402   imported meshes converted beside the engine, and how far that is
import savedmodels  # noqa: E402   built models kept on disk, so opening a document doesn't rebuild them
import later  # noqa: E402   slow answers that are fetched later, so they hold no connection
import progress  # noqa: E402   how far a request is, and stopping it
import plugins  # noqa: E402   plugin host (engine/plugins.py, docs/PLUGINS.md)
plugins.ENGINE_LOCK = ENGINE_LOCK
plugins.ENGINE_INFO.update(mock=MOCK, name=ENGINE_NAME, files=os.path.join(DOC_DIR, "_files"))

# ---------------------------------------------------------------- documents, live sync, agent host
DOC_REV = {}          # name -> {"rev": n, "writer": client id}
UI_CLIENTS = windows.CLIENTS       # client id -> {"doc": name, "seen": t, ...}
HISTORY = docmerge.History()       # the last versions of each document
SHOTS = {}            # id -> {"doc", "view", "event", "png", "taken"}
SHOT_LOCK = threading.Lock()


def doc_file(name):
    if not isinstance(name, str) or not SAFE_NAME.match(name):
        raise BadInput("Bad document name %r (letters, digits, spaces, - and _ only)" % (name,))
    return os.path.join(DOC_DIR, name + ".json")


def read_doc(name):
    p = doc_file(name)
    if not os.path.exists(p):
        return None
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


REGEN_LOCK = threading.Lock()
REGEN_LATEST = {}     # window + Part Design -> newest rebuild request number
PROGRESS = {}          # regen key -> builder.Follow of the rebuild that is running for it
DOC_LOCK = threading.RLock()   # document files (not the geometry engine: saving never waits for a rebuild)


def write_doc(name, doc, writer):
    with DOC_LOCK:
        return _write_doc(name, doc, writer)


def _write_doc(name, doc, writer):
    os.makedirs(DOC_DIR, exist_ok=True)
    p = doc_file(name)
    tmp = p + ".%d.tmp" % threading.get_ident()
    text = json.dumps(doc, indent=1)
    try:
        with open(p, "r", encoding="utf-8") as fh:
            before = fh.read()
    except OSError:
        before = "{}"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    for k in range(40):        # Windows: the file may be open for reading in another thread for a moment
        try:
            os.replace(tmp, p)
            break
        except PermissionError:
            if k == 39:
                raise
            time.sleep(0.05)
    r = DOC_REV.setdefault(name, {"rev": 0, "writer": None})
    HISTORY.put(name, r["rev"], before)
    r["rev"] += 1
    HISTORY.put(name, r["rev"], text)
    r["writer"] = writer
    note_saved(name, writer)
    return r["rev"]


def rename_doc(old, new):
    """False when there is a document of that name already."""
    src = doc_file(old)
    check_new_name(new)
    dst = doc_file(new)
    with DOC_LOCK:
        if os.path.exists(dst):
            return False
        if os.path.exists(src):
            os.replace(src, dst)
            DOC_REV[new] = DOC_REV.pop(old, {"rev": 0, "writer": None})
            rename_link(old, new)
            HISTORY.rename(old, new)
            agentdesk.renamed(old, new)
    return True


def list_docs():
    os.makedirs(DOC_DIR, exist_ok=True)
    out = []
    for fn in os.listdir(DOC_DIR):
        if fn.endswith(".json") and not fn.startswith("_"):     # _links.json is the app's, not a document
            out.append((os.path.getmtime(os.path.join(DOC_DIR, fn)), fn[:-5]))
    return [n for _, n in sorted(out, reverse=True)]


def open_in_ui():
    """The document on screen; with several windows open, the one the user touched last (engine/windows.py)."""
    return next((c["doc"] for _, c in windows.live() if os.path.exists(doc_file(c["doc"]))), None)


def user_tab(doc):
    """the tab the user has open in this document, as its window last said"""
    return windows.tab_of(doc)


def to_engine(features):
    """stored features as the engine wants them: plain sketch curves, and the parts they are fitted to"""
    return incontext.expand(engine.sketches_to_entities(features), engine.sketches_to_entities)


def meshes_ready(features, rollback=None, stale=None, key=None):
    """Before taking ENGINE_LOCK for a rebuild: converts imported meshes in a helper first (engine/meshjobs.py), which can
    take minutes. False when the request was replaced meanwhile."""
    return MOCK or meshjobs.ready(engine, features, rollback, stale, key)


class Host:
    """What agent.py needs from the server."""

    def active_document(self):
        """The document of a call that names none: where this agent works (not where another one does, and not where the
        user went meanwhile), else the one open in the window."""
        desk = _desk()
        ui = open_in_ui()
        if desk and desk.doc and os.path.exists(doc_file(desk.doc)):
            moved = ui and ui != desk.doc and ui != desk.user_doc
            if moved and time.time() - desk.t > agentdesk.PAUSE:      # after a pause it could mean either: wrong is worse than asking
                raise agent.AgentError("Say which document: you last worked in %r, and the user has opened %r since. Pass document." % (desk.doc, ui))
            if moved:
                _CALL.note = "This was about %r, where you work. The user has opened %r: pass document to work there." % (desk.doc, ui)
            name = desk.doc
        else:
            docs = [] if ui else list_docs()
            name = ui or (docs[0] if docs else None)
        if desk:
            _CALL.used = name
        return name

    def active_tab(self, name, doc):
        """Id of the tab a call is about that names none: the one that was open when this agent began to work in the document.
        The user can go to another tab meanwhile. After a pause it is again the one the user has open."""
        desk, now = _desk(), doc.get("activeTab")
        if desk is None:
            return now
        mine, shown = desk.tabs.get(name), user_tab(name)
        if mine and any(t["id"] == mine for t in doc["tabs"]) and (shown == desk.user_tabs.get(name) or time.time() - desk.t < agentdesk.PAUSE):
            return mine
        desk.tabs[name] = now
        return now

    def list_documents(self):
        return list_docs()

    def store_import(self, name, data):
        return store_import(name, data)

    def read_agent_file(self, path, limit=None):
        """Read a file an agent named by path, for import_model / the Photo tool. Returns (abspath, bytes).
        The path must be absolute and outside GromaCAD's own folders. Raises AgentError otherwise."""
        return read_agent_file(path, limit)

    def fetch_url(self, url, timeout=60, limit=None):
        """Download a url for an agent, only if it points at the public internet (engine/safeurl.py)."""
        import safeurl
        try:
            return safeurl.open_url(url, timeout=timeout, limit=limit)
        except safeurl.UrlNotAllowed as e:
            raise agent.AgentError("GromaCAD won't download that url: %s." % e)

    def open_in_app(self):
        return open_in_ui()

    def load_document(self, name):
        with DOC_LOCK:
            doc = read_doc(name)
            bases = getattr(_CALL, "bases", None)
            if doc is not None and bases is not None:      # what this call starts from (kept with the document itself, so its id stays its own)
                bases[id(doc)] = (doc, json.loads(json.dumps(doc)))
        return doc

    def save_document(self, name, doc):
        doc["name"] = name
        desk, bases = _desk(), getattr(_CALL, "bases", None)
        base = (bases or {}).get(id(doc), (None, None))[1]
        mine = json.loads(json.dumps(doc)) if desk else None
        if desk and base and doc.get("activeTab") != base.get("activeTab"):        # a tool opened a tab (create_drawing): the agent's, not the user's
            desk.tabs[name] = doc.get("activeTab")
        with DOC_LOCK:
            cur = read_doc(name)
            out = doc
            if cur is None:
                check_new_name(name)
            else:
                if base:               # the user, or another agent, may have saved since this call read it
                    out = docmerge.merge(base, cur, doc)
                    shown = cur.get("activeTab")
                    if user_tab(name) and any(t["id"] == shown for t in out["tabs"]):
                        out["activeTab"] = shown
                if cur.get("comments") or doc.get("comments"):
                    out = dict(out, comments=cur.get("comments") or [])     # the user may have written one while the tool worked (engine/comments.py)
            rev = write_doc(name, out, "agent")
        if bases is not None:
            bases[id(doc)] = (doc, mine)         # the same call may go on with this one and save again
        logs.log("debug", "agent saved [%s] rev %d", name, rev)
        if desk:
            _CALL.saved = name
            t = docmerge.changed_tab(base or {}, mine)
            if t or not desk.at or desk.at[0] != name:
                t = t or mine["tabs"][0]
                desk.at = (name, t["id"], t.get("name"))

    def edit_comments(self, name, change):
        """change(doc) edits doc["comments"] and returns the tool's result; nothing else can write in between"""
        with DOC_LOCK:
            doc = read_doc(name)
            if doc is None:
                raise agent.AgentError("Document %r not found" % name)
            out = change(doc)
            write_doc(name, doc, "agent")
        return out

    def comment_picture(self, name):
        return comments.read_picture(name, os.path.join(DOC_DIR, "_files"))

    def set_default_document(self, name):
        if _desk():
            _CALL.used = name

    # project files for agents: paths come from the user (given in the chat) or from the dialog the user answers
    def project_path(self, path, kind, name=None, results=False, overwrite=False):
        return agent_file_path(path, kind, name, results, overwrite)

    def project_save(self, name, path, link, include_results):
        with _user_errors():
            return save_project(name, path, link=link, include_results=include_results)

    def project_open(self, path, link):
        with _user_errors():
            r = open_project(path, link=link)
        self.set_default_document(r["name"])
        if _desk():
            doc = read_doc(r["name"])
            _desk().at = (r["name"], doc["tabs"][0]["id"], doc["tabs"][0].get("name"))
        return dict(r, note="The user's window stays where it is. set_view with document and show_user: true opens it there.") if open_in_ui() != r["name"] else r

    def project_status(self, name):
        return {"document": name, "project_file": link_info(name), "stored_results": results_summary(name),
                "recent_project_files": recent_projects()[:10]}

    def unlink_project(self, name):
        was = link_info(name)
        if not was:
            raise agent.AgentError("%r is not tied to a project file" % name)
        unlink(name)
        return {"stopped_saving_to": was.get("path")}

    def results_export(self, name, path, tabs=None):
        with _user_errors():
            return export_results(name, path, tabs)

    def results_import(self, name, path, force=False):
        with _user_errors():
            return import_results(name, path, force)

    def regen(self, features, rollback):
        meshes_ready(to_engine(features), rollback)
        with ENGINE_LOCK:
            return engine.regenerate(to_engine(features), rollback)

    def max_edge_size(self, features, index, budget=20.0):
        fn = getattr(engine, "max_edge_size", None)
        if fn is None:
            raise agent.AgentError("Finding the largest size needs the FreeCAD engine")
        with ENGINE_LOCK:
            return fn(to_engine(features), index, budget)

    def face_outline(self, features, rollback, part, index, c=None):
        fn = getattr(engine, "face_outline", None)
        if fn is None:
            return None
        with ENGINE_LOCK:
            return fn(to_engine(features), rollback, part, index, c)

    def check_studio(self, features, rollback, part_names, feature_names, overlap=True):
        if MOCK:
            return list(MOCK_CHECK["flags"])
        return geometry("check_studio", to_engine(features), rollback, part_names, feature_names, overlap)

    def check_surface(self, req):
        return geometry("check_surface", dict(req, features=to_engine(req["features"])))

    def check_bodies(self, bodies):
        if MOCK:
            return list(MOCK_CHECK["flags"])
        return geometry("check_bodies", [dict(b, features=to_engine(b["features"])) for b in bodies], False)

    def check_motion(self, doc, asm=None, studio=None, bodies=None, budget=None):
        if MOCK:
            return list(MOCK_CHECK["flags"]), []
        if studio is not None:
            return geometry("check_motion_studio", to_engine(studio["features"]), studio.get("rollback"), studio, studio.get("partNames"), None, None, budget)
        return geometry("check_motion", [dict(b, features=to_engine(b["features"])) for b in bodies], doc, asm, None, None, budget)

    def measure(self, sel):
        if MOCK:
            raise agent.AgentError("Measuring needs the FreeCAD engine")
        return geometry("measure", [dict(b, features=to_engine(b["features"])) for b in sel])

    def measure_refs(self, items):
        return {"error": "Exact measuring needs the FreeCAD engine"} if MOCK else geometry("measure_refs", items)

    def drawing(self, doc, tab_id):
        return _drawings().result(doc, tab_id)[1]

    def export_drawing(self, doc, tab_id, fmt):
        body, name = _drawings().file(doc, tab_id, fmt)
        return self.write_export(name, body)

    def write_export(self, name, data):
        """a file an agent tool made, in the exports folder -> its path"""
        os.makedirs(EXPORT_DIR, exist_ok=True)
        path = os.path.join(EXPORT_DIR, os.path.basename(name))
        with open(path, "wb") as fh:
            fh.write(data)
        return path

    def read_log(self, n, level, contains):
        return {"file": logs._state.get("path"), "lines": logs.tail(n, level, contains)}

    def standards(self):
        svc = plugins.service("standards")     # the Libraries plugin (plugins/libraries)
        return svc.catalog() if svc else []

    def export(self, features, pid, fmt, name):
        if MOCK:
            raise agent.AgentError("Export needs the FreeCAD engine (the server is running with --mock)")
        with ENGINE_LOCK:
            if fmt in ("dxf", "svg", "flat"):     # flat pattern of a sheet metal / foam board part
                if plugins.service("sheetmetal") is None:
                    raise agent.AgentError("Flat patterns need the Sheet metal plugin, which is not loaded")
                out = engine.flat_pattern(to_engine(features), pid, "json" if fmt == "flat" else fmt, name)
                if out is None:
                    raise agent.AgentError("Not a sheet metal part (make it with sheet_metal_base)")
                if fmt == "flat":
                    return out
                os.makedirs(EXPORT_DIR, exist_ok=True)
                path = os.path.join(EXPORT_DIR, re.sub(r"[^\w\- ]", "_", name) + " flat." + fmt)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(out)
                return path
            os.makedirs(EXPORT_DIR, exist_ok=True)
            path = os.path.join(EXPORT_DIR, re.sub(r"[^\w\- ]", "_", name) + "." + fmt)
            if not geometry("export_part", to_engine(features), pid, fmt, path, name):
                raise agent.AgentError("Part not found")
            return path

    def run_simulation(self, doc, tab_id, req, wait):
        if req.get("features") is not None:
            req["features"] = to_engine(req["features"])
        for b in req.get("bodies") or []:
            b["features"] = to_engine(b["features"])
        req["_doc"], req["_tab"] = doc, tab_id
        job = start_sim(req)
        if not wait:
            return job.status()
        while job.state == "running":
            time.sleep(0.5)
        st = job.status(full=True)
        res = st.pop("result", None)
        if res:
            st["summary"] = res.get("summary")
        st.pop("series", None)
        return st

    def run_generative(self, doc, tab_id, req, wait):
        req["doc"], req["tab"] = doc, tab_id
        try:
            job = start_gen(req)
        except RuntimeError as e:
            raise agent.AgentError(str(e))
        if not wait:
            return job.status()
        while job.state == "running":
            time.sleep(0.5)
        st = job.status(full=True)
        res = st.pop("result", None)
        if res:
            st["summary"] = res.get("summary")
        st.pop("series", None)
        return st

    def gen_file(self, mesh, name, fmt, action, slicer=None):
        """A Generative Part result as STL/3MF: written to the exports folder, stored as an import, or opened in a slicer."""
        gen = gen_mod()
        V, T = gen.mesh_arrays(mesh)
        name = re.sub(r"[^\w\- ]", "_", name or "Generative part").strip() or "Generative part"
        fmt = "3mf" if fmt == "3mf" else "stl"
        data = gen.threemf_bytes(V, T, name) if fmt == "3mf" else gen.stl_bytes(V, T)
        if action == "store":     # a body for a Part Design: lighter, so it becomes a solid in seconds
            with ENGINE_LOCK:
                V, T = gen.reduced(V, T)
            return store_import(name + ".stl", gen.stl_bytes(V, T))
        folder = EXPORT_DIR
        if action == "slicer":
            sl = next((x for x in find_slicers() if x["id"] == slicer), None)
            if sl is None:
                raise agent.AgentError("Slicer %r not found. Installed: %s" % (slicer, ", ".join(x["id"] for x in find_slicers()) or "none"))
            folder = os.path.join(EXPORT_DIR, "slicer", time.strftime("%Y%m%d-%H%M%S"))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name + "." + fmt)
        with open(path, "wb") as fh:
            fh.write(data)
        if action == "slicer":
            import subprocess
            subprocess.Popen([sl["exe"], path], cwd=folder, close_fds=True)
            return {"ok": True, "slicer": sl["name"], "file": path}
        return path

    def sim_last(self, doc, tab_id, full=False):
        """Status (+ result when full) of the latest run for a simulation tab, live or from disk."""
        jid = SIM_RUNS.get((doc, tab_id))
        j = sim.JOBS.get(jid) if jid else None
        if j is not None:
            st = j.status(full=full)
            st["sig"] = SIM_SIGS.get(jid)
            if not full and j.state == "done" and isinstance(j.result, dict):
                st["summary"] = j.result.get("summary")
            return st
        stored = load_sim_result(doc, tab_id)
        if not stored:
            return None
        st = dict(stored.get("status") or {}, state="done", sig=stored.get("sig"))
        if full:
            st["result"] = stored.get("result")
        else:
            st["summary"] = (stored.get("result") or {}).get("summary")
        return st

    def sim_cancel(self, doc, tab_id):
        j = sim.JOBS.get(SIM_RUNS.get((doc, tab_id)) or "")
        if j is not None and j.state == "running":
            j.cancel()
            return True
        return False

    def sim_catalog(self):
        c = sim.catalog()
        c["tools"] = sim_tools()
        return c

    def slicers(self):
        return [{"id": x["id"], "name": x["name"]} for x in find_slicers()]

    def open_in_slicer(self, req):
        for it in req.get("items", []):
            it["features"] = to_engine(it["features"])
        try:
            return open_in_slicer(req)
        except ValueError as e:
            raise agent.AgentError(str(e))

    # the open windows (engine/windows.py)
    def window(self, op, args, doc=None, window=None, show_user=False):
        """Ask a window. The user's own window is never taken to another document or tab, unless the user asked for it
        (show_user) or follows this agent: views, selections and motions then happen in the agent's background view."""
        desk, user = _desk(), windows.pick(doc)
        move = bool(show_user) or desk is None or (user and windows.CLIENTS[user].get("follows") == desk.id)
        own = op in ("view", "select", "motion") or (op in ("state", "commands") and doc)
        try:
            if desk and move:
                desk.away = None
            if desk and args.get("tab") and doc:        # what it shows is what it works on next
                desk.tabs[doc] = args["tab"]
            if own and desk and desk.away == doc and desk.away and not window:
                return self._background(desk, op, args, doc)
            try:
                return windows.ask(op, args, doc, window, move=move)
            except windows.Elsewhere as e:
                if op not in ("view", "select", "motion"):
                    raise agent.AgentError("%s. Going there would take the user away from what they do. Pass show_user: true if they "
                                           "asked you to, otherwise leave it" % e)
                return self._background(desk, op, args, doc)
        except (windows.NoWindow, ValueError) as e:
            raise agent.AgentError(str(e))

    def _background(self, desk, op, args, doc):
        cid = self._background_window(desk, doc, args.get("tab"))
        if op == "motion" and args.get("action") == "keep":
            raise agent.AgentError("This motion plays in your background view, which saves nothing: use edit_assembly or set_joint_value")
        r = windows.ask(op, args, doc, cid, move=True)
        desk.away = doc
        r["shown_to_user"] = False
        r["note"] = ((r.get("note") or "") + " The user works elsewhere and did not see this: it is in a view of your own, which screenshot "
                     "with view 'current' shows. Pass show_user: true when they asked to see it.").strip()
        return r

    def _background_window(self, desk, doc, tab=None):
        """the agent's own view, a hidden copy of the app in the user's window -> its window id"""
        cid = "bg-" + desk.id
        with desk.lock:
            if not windows.alive(cid, 5):
                windows.ask("background", {"id": cid, "doc": doc, "tab": tab}, timeout=40, move=False)
                end = time.time() + 40
                while not windows.alive(cid, 5):
                    if time.time() > end:
                        raise windows.NoWindow("The background view did not open within 40 s")
                    time.sleep(0.05)
        return cid

    def windows(self):
        return windows.listing()

    def window_tab(self, doc, window=None):
        desk = _desk()
        if desk and desk.away == doc and not window and windows.alive("bg-" + desk.id):
            return windows.tab_of(doc, "bg-" + desk.id)
        return windows.tab_of(doc, window)

    def rename_document(self, old, new):
        if windows.pick(old, only_showing=True):        # the window has it open: it renames it, so that its next save goes there
            self.window("rename", {"name": new}, old)
        elif not rename_doc(old, new):
            raise agent.AgentError("A document called %r already exists" % new)

    def screenshot(self, doc, view, tab=None, sim_view=None, section=None, surface=None):
        if not any(time.time() - c["seen"] < 10 for c in UI_CLIENTS.values()):
            raise agent.AgentError("No Groma window is open. Open Groma (the app or http://127.0.0.1:%d) to take screenshots." % PORT)
        desk, user = _desk(), windows.pick(doc, only_showing=True)
        if desk and desk.away == doc and windows.alive("bg-" + desk.id):       # its last view is in the background
            user = None
        try:
            if user and (not tab or tab == windows.tab_of(doc, user)):
                try:
                    return self._shot(user, doc, view, tab, sim_view, section, surface)
                except windows.Elsewhere:       # the user opened another tab just now
                    pass
            if desk is None:
                raise agent.AgentError("The document is not open in a GromaCAD window")
            cid = self._background_window(desk, doc, tab)
            windows.ask("view", {"tab": tab} if tab else {}, doc, cid, move=True)       # the right document and tab, and everything built
            return self._shot(cid, doc, view, tab, sim_view, section, surface)
        except (windows.NoWindow, ValueError) as e:
            raise agent.AgentError(str(e))

    def _shot(self, cid, doc, view, tab, sim_view, section, surface):
        sid = agent.uid("s")
        ev = threading.Event()
        with SHOT_LOCK:
            SHOTS[sid] = {"window": cid, "doc": doc, "view": view, "tab": tab, "simView": sim_view, "section": section, "surface": surface, "event": ev, "png": None, "taken": False}
        try:
            if not ev.wait(300 if surface else 25):      # the walls are measured first
                raise agent.AgentError("The Groma window did not answer the screenshot request")
            r = SHOTS[sid]
            if r.get("elsewhere"):
                raise windows.Elsewhere()
            if not r["png"]:
                raise agent.AgentError(r.get("error") or "Screenshot failed")
            _CALL.shows = r.get("shows")
            return r["png"]
        finally:
            with SHOT_LOCK:
                SHOTS.pop(sid, None)


class _user_errors:
    """Problems with a file the user chose go back to the agent as plain messages."""
    def __enter__(self):
        return self

    def __exit__(self, et, e, tb):
        if et is not None and issubclass(et, (ValueError, OSError)) or et is projectfile.ProjectError:
            raise agent.AgentError(str(e))
        return False


HOST = Host()
BOOT_ID = "%x" % int(time.time() * 1000)   # changes when the engine restarts: open windows reload to pick up new code


def app_build():
    """The GromaCAD version this engine was started from, like "v0.36-dev". None in a development copy."""
    try:
        with open(os.path.join(ROOT, "version.json"), encoding="utf-8-sig") as fh:
            return json.load(fh).get("build")
    except (OSError, ValueError, AttributeError):
        return None


APP_BUILD = app_build()                     # read once: an update replaces the file while the old version still runs


# ---------------------------------------------------------------- developer engine (testing without touching the user's window)
# ---------------------------------------------------------------- updates (engine/updater.py)
UPDATE_EVERY = 6 * 3600            # an installed copy checks the release page at start and then every 6 hours
UPDATE = {"checked": 0, "status": None, "applying": False}


def update_status(refresh=False):
    """What the window shows: {'current', 'latest', 'available', 'pending_restart', 'disabled'?, 'error'?}."""
    import updater
    if refresh or UPDATE["status"] is None:
        st = updater.check(ROOT)
        UPDATE.update(checked=time.time(), status=st)
    st = dict(UPDATE["status"], applying=UPDATE["applying"], checked=UPDATE["checked"])
    st["pending_restart"] = os.path.exists(os.path.join(ROOT, "freecad.new", ".complete"))
    return st


def update_loop():
    import updater
    if updater.updatable(ROOT):
        UPDATE["status"] = updater.check(ROOT)          # says why updates are off; no network
        return
    time.sleep(20)                                      # let the window load first
    while True:
        try:
            update_status(refresh=True)
        except Exception as e:                          # offline etc.: try again next round
            UPDATE["status"] = {"available": False, "error": str(e)}
        time.sleep(UPDATE_EVERY)


def update_apply():
    """Install the newest release: a detached updater waits for this engine to stop, updates the program
    files, and starts the engine again. The window reconnects by itself."""
    import updater
    why = updater.updatable(ROOT)
    if why:
        return {"error": "Updates are off here (%s)" % why}
    try:
        updater.fetch(ROOT, lambda what, done, total: progress.report(done, total, "%%%s, %.0f of %.0f MB" % (what, done / 1e6, total / 1e6)))
    except (updater.UpdateError, OSError, ValueError) as e:
        return {"error": str(e)}
    import subprocess
    log = open(os.path.join(ROOT, "update.log"), "a")
    env = dict(os.environ, GROMA_MOCK="1") if MOCK else None     # the restarted engine keeps the same mode
    subprocess.Popen([sys.executable, os.path.join(ROOT, "engine", "updater.py"), "--root", ROOT, "apply",
                      "--wait-port", str(PORT), "--restart"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                     stdin=subprocess.DEVNULL, close_fds=True, **hostos.detached())
    UPDATE["applying"] = True
    logs.info("installing an update: the updater restarts the engine")
    flush_links(all_now=True)
    threading.Timer(0.5, lambda: logs.exit_now("restart for an update")).start()
    return {"ok": True}


def plugin_updates(action, req):
    """POST /api/plugin-updates/<action>: check | install {id, version?} | rollback {id} | remove {id} | cancel {id} |
    settings {dev}. Nothing changes until the user clicks; installs take effect when the engine restarts."""
    import pluginupdates
    try:
        if action == "check":
            return pluginupdates.check(ROOT)
        if action == "settings":
            return {"ok": True, "settings": pluginupdates.set_settings(dev=bool(req.get("dev")))}
        pid = str(req.get("id") or "")
        if action == "install":
            out = pluginupdates.install(ROOT, pid, req.get("version"))
        elif action == "rollback":
            out = pluginupdates.rollback(pid)
        elif action == "remove":
            out = pluginupdates.remove(pid)
        elif action == "cancel":
            out = pluginupdates.cancel(pid)
        else:
            return {"error": "unknown action %r" % action}
        logs.info("plugin update: %s %s %s", action, pid, out.get("version") or "")
        return out
    except pluginupdates.PluginUpdateError as e:
        return {"error": str(e)}


def dev_allowed():
    """Test engines can be started over HTTP only when the Groma folder holds a .groma-dev file (or this is one)."""
    return bool(os.environ.get("GROMA_DEV")) or any(os.path.exists(os.path.join(ROOT, n)) for n in (".groma-dev", ".strata-dev"))


def spawn_dev_engine(port, replacing=False, idle=True):
    import subprocess
    if port == PORT and not replacing:
        return {"error": "That is this engine's port"}
    env = dict(os.environ, GROMA_PORT=str(port), GROMA_ROOT=ROOT, GROMA_RESTARTED="1")
    if port != PORT or os.environ.get("GROMA_DEV"):
        env["GROMA_DEV"] = "1"       # test engines; a restarted main engine stays a normal engine
    if port != PORT:                 # a test engine listens on this computer only, even next to a server-mode engine
        for k in ("GROMA_HOST", "GROMA_REMOTE", "GROMA_TLS_CERT", "GROMA_TLS_KEY"):
            env.pop(k, None)
    name = "engine.log" if port == 8765 else "engine-test.log"
    try:
        log = open(os.path.join(ROOT, name), "a")
    except OSError:      # the launcher keeps engine.log open while its engine runs
        log = open(os.path.join(ROOT, name.replace(".log", "-%d.log" % (int(time.time()) % 100000))), "a")
    p = subprocess.Popen([sys.executable, os.path.abspath(__file__)] + (["--idle-exit"] if idle else []) + (["--mock"] if MOCK else []),
                         env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         close_fds=True, **hostos.detached())
    return {"ok": True, "pid": p.pid, "port": port}


RESTARTING = [False]


def restart_engine(why):
    """The window's "Restart engine" button: stop every simulation (and its gmsh / CalculiX / OpenFOAM process),
    start a fresh engine on this port and exit. Needs no engine lock, so it also works when the engine is stuck.
    Open windows see the new engine's boot id and reload; documents are files, so nothing is lost."""
    if RESTARTING[0]:
        return {"ok": True, "already": True}
    RESTARTING[0] = True
    running = [j for j in list(sim.JOBS.values()) if j.state == "running"]
    for j in running:
        try:
            j.cancel()
        except Exception:
            pass
    holder = ENGINE_LOCK.what if ENGINE_LOCK.since else None
    logs.warn("restart asked from the window (%s): %d simulation(s) stopped%s", why or "button",
              len(running), "; the engine lock was held for %.0fs by %s" % (time.time() - ENGINE_LOCK.since, holder) if holder else "")
    logs.stopped("restart from the window")
    flush_links(all_now=True)       # linked project files get the last save first
    info = spawn_dev_engine(PORT, replacing=True, idle=IDLE_EXIT)
    buildpool.stop()
    builder.stop()
    threading.Timer(0.4, lambda: os._exit(0)).start()
    return dict(info, stopped_simulations=len(running))


BUSY = [0]   # agent calls in progress


def agent_call(name, args):
    """Run one tool. Returns (ok, result_or_error)."""
    BUSY[0] += 1
    t0 = time.time()
    inner = (args or {}).get("name") if name == "call_tool" else None
    what = "agent %s%s" % (name, " -> %s" % inner if inner else "")
    doc = (args or {}).get("document") or ((args or {}).get("arguments") or {}).get("document") if isinstance(args, dict) else None
    ok, res = False, "not run"
    who = getattr(_CALL, "who", None)
    demo = (who or {}).get("own_page") and doc == DEMO_DOC       # the live demos: not an agent, they run in the window
    desk = None if who is None or demo else agentdesk.get(who, who.get("session"))
    _CALL.desk, _CALL.used, _CALL.saved, _CALL.note, _CALL.shows, _CALL.bases = desk, None, None, None, None, {}
    # asked before the call, which makes a new app a known one
    news = agentnews.first_call(who.get("id"), APP_BUILD) if desk and agentdesk.starts(desk) else None
    tell = bool(desk) and agentdesk.needs_guide(desk, inner or name)
    if desk:
        desk.busy += 1
    try:
        ENGINE_LOCK.label(what)
        ok, res = _agent_call(name, args)
        # many apps don't pass on MCP_INSTRUCTIONS, so a new agent hears this with its first answer
        first = {k: v for k, v in (("new_agent", tell and agent.NEW_AGENT), ("whats_new", news)) if v}
        if first:
            res = dict(first, **res) if isinstance(res, dict) else "\n".join([str(res)] + list(first.values()))
        if ok and isinstance(res, dict):
            if _CALL.note:
                res = dict(res, document_note=_CALL.note)
            if _CALL.shows and "__image__" in res:
                res = dict(res, shows=_CALL.shows)
        return ok, res
    finally:
        if desk:
            desk.busy -= 1
            desk.t = time.time()
            # where its next call goes when that names no document: what it built in or showed, not what it only read by name
            at = _CALL.used or _CALL.saved or (doc if name == "set_view" else None)
            if ok and at and name != "list_documents" and os.path.exists(doc_file(at)):
                desk.doc = at
            if desk.doc:
                desk.user_doc = open_in_ui()
                desk.user_tabs[desk.doc] = user_tab(desk.doc)
        _CALL.desk, _CALL.bases = None, None
        BUSY[0] -= 1
        last_ping[0] = time.time()
        dt = time.time() - t0
        if ok:
            logs.log("warn" if dt > 60 else "info", "%s%s ok in %.2fs", what, " [%s]" % doc if doc else "", dt)
        else:
            logs.warn("%s%s failed in %.2fs: %s", what, " [%s]" % doc if doc else "", dt, str(res)[:500])


UNLOCKED_TOOLS = ("screenshot", "run_simulation", "build_propeller", "run_generative_part", "check_design", "check_surfaces", "read_log",
                  "get_view", "set_view", "select", "play_motion", "run_window_command", "list_window_commands", "rename_document",
                  "get_comment_picture", "answer_comment", "edit_comment", "delete_comment", "show_comment",
                  "save_project_file", "open_project_file", "export_simulation_results", "import_simulation_results")  # (file dialogs)


# ---- asking the window before agents act (engine/windows.py delivers the question to the open window) ----
# CI / automation only: let an agent's rare outside-the-design actions (save a file, open the slicer, import/photo
# from a local path) run when there is NO GromaCAD window to ask. Read once from the environment at startup, so an
# agent call can never set it and it lives in no saved setting. It must stay off in a normal install: the desktop app
# keeps the engine running after its window closes, and then a hijacked agent must still be unable to touch files
# without the window asking. Set only where the CI engine_exercise runs (.github/workflows, .github/scripts).
_ALLOW_RISKY_WITHOUT_WINDOW = os.environ.get("GROMA_ALLOW_AGENT_ACTIONS_WITHOUT_WINDOW") == "1"


DEMO_DOC = "GromaCAD demo"         # ui/js/demos.js
ASK_LOCK = threading.Lock()       # one question at a time: a yes to the first can answer the next (allowed for an hour)
_CALL = threading.local()         # .who: the app behind the agent call this thread runs (_who), None for the engine's own
#                                   .desk: that agent (agentdesk.Agent). .used, .saved, .note, .shows, .bases: see agent_call


def _desk():
    return getattr(_CALL, "desk", None)


def _ask_window_approve(title, detail, **more):
    """Ask the open window to allow something. Returns one of:
        "allow"    - a window was asked and the user clicked Allow,
        "hour"     - the user clicked Allow for an hour (only offered with hour=True),
        "deny"     - the user clicked Don't allow, a window was there but gave no answer, or the prompt errored,
        "nowindow" - there was no window to ask at all (headless engine, CI, server with no UI).
    A no-answer or an error is treated as "deny", never as a silent yes. The caller decides what "nowindow" may do,
    but it must never be remembered."""
    try:
        have_window = bool(windows.listing())
    except Exception as e:
        logs.warn("could not check for a window to ask (%s); refusing", e)
        return "deny"
    if not have_window:
        return "nowindow"
    try:
        r = windows.ask("approve", dict({"title": title, "detail": detail}, **more), timeout=120)
    except windows.NoWindow:                    # the window we saw closed or did not answer in time: treat as no
        return "deny"
    except Exception as e:                      # any prompt failure refuses, it never lets the action through
        logs.warn("approval prompt failed (%s); refusing", e)
        return "deny"
    if r.get("ok") is not True:
        return "deny"
    return "hour" if r.get("hour") is True and more.get("hour") else "allow"


def _who(handler):
    """The app behind a request (permissions.app_of), plus "own_page": it came from GromaCAD's own window."""
    key = remote.key_of(handler)
    if key:                       # from another computer: the key it signed in with is who it is
        who = {"id": "key:" + key["id"], "name": key["name"], "program": None, "claimed": None}
    else:
        c = caller.find(handler.client_address[1], PORT)
        claimed = handler.headers.get("X-Groma-Client") or permissions.NAMES.get(c["pid"])
        who = permissions.app_of(c["program"], claimed)
        who["pid"], who["app_pid"] = c["pid"], c["app_pid"]
    who["session"] = re.sub(r"[^\w-]", "", handler.headers.get("X-Groma-Session") or handler.headers.get("Mcp-Session-Id") or "")[:64] or None
    who["own_page"] = remote.own_page(handler)
    return who


def _user_only(handler, asking=None):
    """Why this request can't answer for the user or change what AI agents may do, or None. It has to come from
    GromaCAD's own window, which a browser shows, and not from one that an AI app runs. Headers alone are easy to copy
    and so would be a secret in the page, so it also looks at the program that really sent the request. This stops an
    agent with a shell; a program made to cheat can still start a browser of its own."""
    if not remote.own_page(handler):
        return "Only the user can do this, in the GromaCAD window."
    who = _who(handler)
    if not who["program"]:         # it may have sent this and ended at once, so that nobody can tell what it was
        return "GromaCAD could not tell which program sent this. Do it in the GromaCAD window on this computer and try again."
    if not caller.BROWSERS.search(caller.base(who["program"])):
        return "Only the user can do this, in the GromaCAD window in a browser such as Chrome or Edge. This came from %s." % who["name"]
    if who["id"] == asking or permissions.known(who["id"]):
        return "Do this in the GromaCAD window itself, not in a window inside %s." % who["name"]
    return None


def _gate_agent(name, args, who=None):
    """Before an agent tool runs: the user allows each new app once (local app, no server mode: there each agent
    signs in with a key the user made), and the kinds of change they chose to be asked about (permissions.py) are
    asked about. Raises agent.AgentError when the user says no."""
    tool, targs = name, (args if isinstance(args, dict) else {})
    if name == "call_tool" and isinstance(args, dict):
        tool = args.get("name") or name
        targs = dict(args.get("arguments") or {})
        if args.get("document"):
            targs.setdefault("document", args["document"])
    who = who or permissions.app_of(None)
    kind, what = permissions.kind_of(tool, targs, agent.annotations(tool))
    if who.get("own_page") and targs.get("document") == DEMO_DOC and kind != "files":
        return          # the live demos in GromaCAD's own window build in their own document with these tools
    if not remote.ENABLED and not permissions.known(who["id"]):
        if permissions.asks_new():
            with ASK_LOCK:
                d = "allow" if permissions.known(who["id"]) else _ask_window_approve(
                    "%s wants to use GromaCAD" % who["name"],
                    "This AI app on your computer asks to see, build and change your designs. Allow it?",
                    program=who.get("program") or "GromaCAD could not tell which program is asking.", claimed=who.get("claimed"), asker=who["id"])
                if d == "deny":
                    raise agent.AgentError("%s is not allowed to use GromaCAD yet. The user can allow it when the GromaCAD "
                                           "window asks. Don't try again until they say so." % who["name"])
                if d == "allow":
                    permissions.add_app(who)        # only a real click on Allow is remembered
            # d == "nowindow": nobody to ask, so nothing is remembered; what it may change is decided below
        else:
            permissions.add_app(who)
    if not kind or permissions.rules_for(who["id"], remote.ENABLED)[kind] == "allow" or permissions.granted(who["id"], kind):
        return
    with ASK_LOCK:
        if permissions.rules_for(who["id"], remote.ENABLED)[kind] == "allow" or permissions.granted(who["id"], kind):
            return      # the question before this one was answered with Allow for an hour
        doc = targs.get("document") or (HOST.active_document() if kind != "new" else None)
        d = _ask_window_approve("Allow %s to do this?" % who["name"], what, project=doc, asker=who["id"],
                                hour={"edit": "changes to designs", "new": "new and renamed projects", "remove": "deleting and restoring"}.get(kind))
    if d == "hour":
        permissions.grant(who["id"], kind)
    elif d == "deny":
        raise agent.AgentError("The user did not allow this (%s). Nothing was changed. Don't try again or reach the same "
                               "result another way: ask the user what they want." % tool)
    elif d == "nowindow" and not (kind == "files" and _ALLOW_RISKY_WITHOUT_WINDOW):
        # the engine may still be running after the window was closed: what the user wants to be asked about
        # is refused rather than done unseen
        raise agent.AgentError("%s needs a yes from the user in the GromaCAD window, but no GromaCAD window is open. "
                               "Open GromaCAD and try again." % tool)


_TURNS = {}          # document -> lock


def _turn(doc):
    with DOC_LOCK:
        return _TURNS.setdefault(doc, threading.RLock())


def _let_go():
    """While the builder works on an agent's model, the engine lock is free for other agents (builder.LET_GO). Only around an
    agent's tool: other holders of the lock count on nothing changing in between."""
    return ENGINE_LOCK.let_go() if getattr(_CALL, "lets_go", False) else contextlib.nullcontext()


def _agent_call(name, args):
    try:
        _gate_agent(name, args, getattr(_CALL, "who", None))
        # long waits must not hold the engine lock: they wait for another thread (a simulation, the window) that needs it.
        # call_tool runs another tool, so it counts as the tool it runs (holding the lock there deadlocked the engine).
        inner = (args or {}).get("name") if name == "call_tool" and isinstance(args, dict) else None
        if name in UNLOCKED_TOOLS or inner in UNLOCKED_TOOLS:
            return True, agent.call(HOST, name, args)
        # agents in one project take turns (two would give their sketches the same name); in different ones they don't
        doc = (args or {}).get("document") or ((args or {}).get("arguments") or {}).get("document") if isinstance(args, dict) else None
        desk = _desk()
        with _turn(str(doc or (desk and desk.doc) or open_in_ui() or "")), ENGINE_LOCK:
            _CALL.lets_go = desk is not None
            try:
                return True, agent.call(HOST, name, args)
            finally:
                _CALL.lets_go = False
    except (agent.AgentError, UserError) as e:
        return False, str(e)
    except (KeyError, TypeError, ValueError, IndexError) as e:
        # the agent's arguments didn't fit: it hears why and tries again. Logged as a warning, not as a GromaCAD error
        logs.warn("agent %s: bad arguments (%s: %s)\n%s", name, type(e).__name__, e, traceback.format_exc().rstrip())
        return False, "Bad arguments for %s: %s: %s" % (name, type(e).__name__, e)
    except Exception as e:
        traceback.print_exc()
        return False, "%s failed: %s" % (name, e)


def json_result(res):
    """Tool result -> plain JSON (images become base64)."""
    if isinstance(res, dict) and "__image__" in res:
        if res.get("mime") == "image/jpeg":
            return {"image_jpeg_base64": base64.b64encode(res["__image__"]).decode()}
        return dict({"image_png_base64": base64.b64encode(res["__image__"]).decode()}, **({"shows": res["shows"]} if res.get("shows") else {}))
    return res


IMPORT_EXTS = {"step", "stp", "iges", "igs", "brep", "brp", "stl", "obj", "3mf", "ply", "off", "amf"}
PICTURE_TYPES = {".png": "image/png", ".jpg": "image/jpeg"}        # the window and the Photos plugin turn every other picture format into one of these


def store_import(name, data):
    """Keep an imported model file with the documents (documents/_files), named by its content so the same
    file is stored once. Returns the name a feature refers to."""
    import hashlib
    ext = os.path.splitext(name)[1].lower()
    if ext.lstrip(".") not in IMPORT_EXTS and ext not in PICTURE_TYPES:
        raise BadInput("Can't import %s files. Use STEP, IGES, BREP, STL, OBJ, 3MF or PLY." % (ext or "these"))
    if len(data) > 300 * 1024 * 1024:
        raise BadInput("That file is over 300 MB")
    d = os.path.join(DOC_DIR, "_files")
    os.makedirs(d, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.splitext(os.path.basename(name))[0])[:40] or "model"
    fn = "%s_%s%s" % (hashlib.sha1(data).hexdigest()[:10], stem, ext)
    path = os.path.join(d, fn)
    if not os.path.exists(path):
        with open(path, "wb") as fh:
            fh.write(data)
    return {"file": fn, "name": os.path.basename(name), "size": len(data)}


# ---------------------------------------------------------------- project files (.groma), linked documents
# A document can live in a .groma file anywhere on disk. The app keeps working on its copy in documents/ (so
# agents, simulations and Derived parts, which all find documents by name, are unchanged) and, when the copy is
# "linked", writes every save back to the project file shortly after (atomic replace). documents/_links.json
# maps document name -> {path, mtime, sha1}; config_dir()/recent-projects.json lists project files opened lately.
import projectfile  # noqa: E402

LINK_LOCK = threading.RLock()
LINK_PENDING = {}     # document name -> time of the save to write back
LINK_ERRORS = {}      # document name -> last write-back problem
LINK_NOTICES = {}     # document name -> {kind: "conflict", original, path, message}: saved, but somewhere else
LINK_GONE = {}        # document name -> why it is no longer linked (its file became a newer format)


def _links_path():
    return os.path.join(DOC_DIR, "_links.json")


def read_links():
    try:
        with open(_links_path(), "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def write_links(d):
    os.makedirs(DOC_DIR, exist_ok=True)
    projectfile.write_atomic(_links_path(), json.dumps(d, indent=1).encode("utf-8"))


def _recent_path():
    return os.path.join(hostos.config_dir(), "recent-projects.json")


def read_recent():
    try:
        with open(_recent_path(), "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, list) else []
    except Exception:
        return []


def add_recent(path, name):
    path = os.path.abspath(path)
    lst = [r for r in read_recent() if os.path.normcase(r.get("path", "")) != os.path.normcase(path)]
    lst.insert(0, {"path": path, "name": name, "opened": time.time()})
    try:
        projectfile.write_atomic(_recent_path(), json.dumps(lst[:20], indent=1).encode("utf-8"))
    except OSError:
        pass


def app_version():
    try:
        return "v" + re.search(r"## v([\d.]+)", open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()).group(1)
    except Exception:
        return ""


def _thumb_path(name):
    return os.path.join(DOC_DIR, "_thumbs", name + ".png")


def _file_sig(path):
    import hashlib
    with open(path, "rb") as fh:
        return os.path.getmtime(path), hashlib.sha1(fh.read()).hexdigest()


def pack_document(name, include_results=False, thumbnail=None, created=None):
    doc = read_doc(name)
    if doc is None:
        raise BadInput("No document called “%s”" % name)
    if thumbnail is None and os.path.exists(_thumb_path(name)):
        with open(_thumb_path(name), "rb") as fh:
            thumbnail = fh.read()
    data, manifest = projectfile.pack(
        doc, name, os.path.join(DOC_DIR, "_files"), read_doc=read_doc, sim_file=sim_file,
        field_dir=os.path.join(SIM_DIR, "fields"), thumbnail=thumbnail, include_results=include_results,
        app_version=app_version(), created=created)
    if not doc.get("id"):          # remember the id the file was given, so the next save keeps it
        doc["id"] = manifest["doc_id"]
        write_doc(name, doc, "project")
    return data, manifest


def save_project(name, path, link=True, include_results=False, thumbnail_png=None):
    """Write document `name` to the project file `path`. link=True: later saves go to that file too."""
    path = os.path.abspath(os.path.expanduser(path))
    if not path.lower().endswith(projectfile.EXT):
        path += projectfile.EXT
    if thumbnail_png:
        os.makedirs(os.path.dirname(_thumb_path(name)), exist_ok=True)
        with open(_thumb_path(name), "wb") as fh:
            fh.write(thumbnail_png)
    old = projectfile.peek(path) if os.path.exists(path) else None
    created = old.get("created") if old and old.get("doc_id") == (read_doc(name) or {}).get("id") else None
    with LINK_LOCK:
        data, manifest = pack_document(name, include_results, created=created)
        projectfile.write_atomic(path, data)
        links = read_links()
        if link:
            # one document per file: another document linked to the same file lets go of it
            for k in [k for k, v in links.items() if k != name and os.path.normcase(v.get("path", "")) == os.path.normcase(path)]:
                links.pop(k)
            mt, sha = _file_sig(path)
            links[name] = {"path": path, "mtime": mt, "sha1": sha, "include_results": bool(include_results)}
            LINK_PENDING.pop(name, None)
            LINK_ERRORS.pop(name, None)
            LINK_NOTICES.pop(name, None)
        write_links(links)
    add_recent(path, name)
    return {"ok": True, "path": path, "linked": bool(link), "size": len(data), "missing": manifest["missing"]}


def _unique_name(base):
    base = re.sub(r"[^\w\- ]", " ", base or "Untitled document").strip()[:70]
    base = re.sub(r"\s+", " ", base).lstrip("_ ") or "Untitled document"     # _names are the app's own files
    if read_doc(base) is None:
        return base
    for k in range(2, 1000):
        n = "%s %d" % (base, k)
        if read_doc(n) is None:
            return n
    raise BadInput("Too many documents called “%s”" % base)


def install_project(proj, name):
    """Put an opened project's document, files, referenced documents and results into the app's folders as `name`."""
    warnings = list(proj["warnings"])
    fdir = os.path.join(DOC_DIR, "_files")
    os.makedirs(fdir, exist_ok=True)
    for fn, data in proj["assets"].items():         # imported files are named by content: same name, same file
        p = os.path.join(fdir, os.path.basename(fn))
        if not os.path.exists(p):
            projectfile.write_atomic(p, data)
    doc = proj["doc"]
    renamed = {}
    for rname, rdoc in proj["refs"].items():        # documents Derived parts read
        if not SAFE_NAME.match(rname):
            continue
        have = read_doc(rname)
        if have is not None and json.dumps(have.get("tabs"), sort_keys=True) == json.dumps(rdoc.get("tabs"), sort_keys=True):
            continue                                 # the same document is already here
        new = rname if have is None and rname != name else _unique_name(rname)
        rdoc["name"] = new
        write_doc(new, rdoc, "project")
        if new != rname:
            renamed[rname] = new
            warnings.append("Added the document “%s” (the sender's “%s”, which Derived parts in this project use; "
                            "you already have a different document with that name)" % (new, rname))
        else:
            warnings.append("Added the document “%s”, which Derived parts in this project use" % new)
    if renamed:                                      # point Derived parts at the copies just added
        for f in projectfile._all_features(doc):
            if f.get("type") == "derived" and f.get("doc") in renamed:
                f["doc"] = renamed[f["doc"]]
    doc["name"] = name
    install_results(name, doc, proj["results"], proj["fields"])
    if proj.get("thumbnail"):
        os.makedirs(os.path.dirname(_thumb_path(name)), exist_ok=True)
        projectfile.write_atomic(_thumb_path(name), proj["thumbnail"])
    with DOC_LOCK:
        write_doc(name, doc, "project")
    return warnings


def install_results(name, doc, results, fields):
    """Store results {tab id: result json bytes} (+ density fields {file: bytes}) for the tabs of document `name`.
    Results of tabs the document doesn't have are skipped. Returns the tab ids stored."""
    tabs = {t.get("id") for t in doc.get("tabs") or []}
    fdir = os.path.join(SIM_DIR, "fields")
    done = []
    for tab, data in results.items():
        if tab not in tabs:
            continue
        try:
            r = json.loads(data.decode("utf-8"))
        except ValueError:
            continue
        if not isinstance(r, dict):
            continue
        r["doc"] = name
        res = r.get("result") or {}
        old = os.path.basename(res.get("field") or "") if isinstance(res, dict) else ""
        if old and old in fields:
            new = "%s__%s.npz" % (projectfile.safe_key(name), projectfile.safe_key(tab))
            os.makedirs(fdir, exist_ok=True)
            projectfile.write_atomic(os.path.join(fdir, new), fields[old])
            res["field"] = new
        os.makedirs(SIM_DIR, exist_ok=True)
        projectfile.write_atomic(sim_file(name, tab), json.dumps(r).encode("utf-8"))
        if r.get("job"):
            SIM_RUNS[(name, tab)] = r["job"]
        done.append(tab)
    return done


def results_summary(name):
    """Tabs of document `name` that have stored simulation / generative results: [{tab, name, type, size}]."""
    doc = read_doc(name)
    if doc is None:
        return []
    out = []
    for t in doc.get("tabs") or []:
        p = sim_file(name, t.get("id") or "")
        if os.path.isfile(p):
            out.append({"tab": t["id"], "name": t.get("name"), "type": t.get("type"), "size": os.path.getsize(p)})
    return out


def _ensure_doc_id(name):
    doc = read_doc(name)
    if doc is None:
        raise BadInput("No document called “%s”" % name)
    if not doc.get("id"):
        import uuid
        doc["id"] = uuid.uuid4().hex
        write_doc(name, doc, "project")
    return doc


def export_results(name, path, tabs=None):
    """Write the stored results of document `name` to a standalone .gromaresults file."""
    path = os.path.abspath(os.path.expanduser(path))
    if not path.lower().endswith(projectfile.RESULTS_EXT):
        path += projectfile.RESULTS_EXT
    doc = _ensure_doc_id(name)
    data, manifest = projectfile.pack_results(doc, name, sim_file, os.path.join(SIM_DIR, "fields"), app_version(), tabs)
    if not any(e["kind"] == "result" for e in manifest["entries"]):
        raise BadInput("“%s” has no stored simulation results to export. Run a simulation first." % name)
    projectfile.write_atomic(path, data)
    return {"ok": True, "path": path, "size": len(data),
            "tabs": [{"tab": e["tab"], "name": e.get("tab_name")} for e in manifest["entries"] if e["kind"] == "result"]}


def import_results(name, path, force=False):
    """Read a .gromaresults file into document `name`. The file must belong to this document (same document id;
    copies opened from the same project file share it) unless force=True; results go to the tabs with the same id."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise BadInput("File not found: %s" % path)
    with open(path, "rb") as fh:
        rf = projectfile.read_results(fh.read())
    doc = read_doc(name)
    if doc is None:
        raise BadInput("No document called “%s”" % name)
    m = rf["manifest"]
    if m.get("doc_id") and doc.get("id") != m.get("doc_id") and not force:
        return {"ok": False, "mismatch": True, "from": m.get("name"), "path": path,
                "message": "These results were saved from the document “%s”, not from “%s”." % (m.get("name"), name)}
    names = {e.get("tab"): e.get("tab_name") for e in m.get("entries") or [] if e.get("kind") == "result"}
    done = install_results(name, doc, rf["results"], rf["fields"])
    skipped = [names.get(t) or t for t in rf["results"] if t not in done]
    warnings = list(rf["warnings"])
    if skipped:
        warnings.append("No matching tab in this document for: %s" % ", ".join(skipped))
    if not done:
        raise BadInput("None of the results in this file match a tab of “%s”" % name)
    tabname = {t.get("id"): t.get("name") for t in doc.get("tabs") or []}
    with DOC_LOCK:
        r = DOC_REV.setdefault(name, {"rev": 0, "writer": None})
        r["rev"] += 1                    # open windows reload the document and show the results
        r["writer"] = "project"
    return {"ok": True, "path": path, "tabs": [tabname.get(t) for t in done], "warnings": warnings}


def open_project(path, link=True):
    """Open a .groma file. link=True: the document stays tied to the file (saves go back to it); False: a copy
    is imported into the app's documents."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise BadInput("File not found: %s" % path)
    with open(path, "rb") as fh:
        raw = fh.read()
    proj = projectfile.read(raw)
    newer = link and proj.get("newer")
    if newer:
        # saving back would write it in this version's older format and lose what the newer version added
        link = False
        proj["warnings"].append("It was opened as a copy (not linked to the file), so saving never writes the file back "
                                "in this version's older format. Update GromaCAD to work in the file itself.")
    with LINK_LOCK:
        links = read_links()
        same = next((k for k, v in links.items() if os.path.normcase(v.get("path", "")) == os.path.normcase(path)), None)
        if newer and same:
            # a document linked to this file: the file is newer now, so stop writing to it (pending changes go to a
            # conflict copy beside it, as for any file changed elsewhere)
            moved = (unlink(same) or {}).get("path")
            LINK_GONE[same] = ("%s was saved by a newer GromaCAD, so “%s” no longer saves to it.%s" % (
                os.path.basename(path), same, " Your unsaved changes went to %s." % moved if moved else ""))
        if link and same and read_doc(same) is not None:
            name = same       # opening a file that is already open as a linked document: refresh that one
        else:
            name = _unique_name(proj["manifest"].get("name") or proj["doc"].get("name")
                                or os.path.splitext(os.path.basename(path))[0])
        warnings = install_project(proj, name)
        if link:
            import hashlib
            links[name] = {"path": path, "mtime": os.path.getmtime(path), "sha1": hashlib.sha1(raw).hexdigest(),
                           "include_results": bool(proj["results"])}   # a file that came with results keeps them
            LINK_PENDING.pop(name, None)
            LINK_ERRORS.pop(name, None)
            LINK_NOTICES.pop(name, None)
            write_links(links)
    add_recent(path, name)
    return {"ok": True, "name": name, "path": path, "linked": bool(link), "warnings": warnings,
            "app_version": proj["manifest"].get("app_version"), "newer": bool(newer)}


def refresh_linked(name):
    """The project file of a linked document changed on disk since we last wrote or read it (another computer,
    a sync folder): take the file's version. Nothing happens while a write-back of ours is pending."""
    with LINK_LOCK:
        ln = read_links().get(name)
        if not ln or name in LINK_PENDING:
            return False
        p = ln.get("path")
        try:
            mt = os.path.getmtime(p)
        except OSError:
            return False
        if abs(mt - (ln.get("mtime") or 0)) < 1e-6:
            return False
        if _file_sig(p)[1] == ln.get("sha1"):
            ln["mtime"] = mt
            links = read_links()
            links[name] = ln
            write_links(links)
            return False
        try:
            if (projectfile.peek(p) or {}).get("format_version", 1) > projectfile.FORMAT_VERSION:
                links = read_links()
                links.pop(name, None)
                write_links(links)
                LINK_GONE[name] = ("%s was saved by a newer GromaCAD, so this document no longer saves to it (that "
                                   "would write it back in this version's older format). Open the file again to get "
                                   "a copy of the newer version, or update GromaCAD." % os.path.basename(p))
                return False
            open_project(p, link=True)
        except Exception as e:
            LINK_ERRORS[name] = "Couldn't read the project file again: %s" % e
            return False
        return True


def flush_link(name):
    with LINK_LOCK:
        LINK_PENDING.pop(name, None)
        links = read_links()
        ln = links.get(name)
        if not ln:
            return
        p = ln["path"]
        try:
            if os.path.exists(p) and abs(os.path.getmtime(p) - (ln.get("mtime") or 0)) > 1e-6 and _file_sig(p)[1] != ln.get("sha1"):
                # someone else changed the file since we last saw it: keep theirs, put ours beside it
                stem = os.path.splitext(p)[0]
                p2 = "%s (conflict %s)%s" % (stem, time.strftime("%Y-%m-%d %H%M%S"), projectfile.EXT)
                data, _ = pack_document(name, ln.get("include_results", False))
                projectfile.write_atomic(p2, data)
                LINK_ERRORS.pop(name, None)
                LINK_NOTICES[name] = {"kind": "conflict", "original": p, "path": p2,
                                      "message": "%s was changed elsewhere, so your changes were saved to %s beside it. "
                                                 "This document now saves to that file." % (os.path.basename(p), p2)}
                p = p2
            else:
                data, _ = pack_document(name, ln.get("include_results", False))
                projectfile.write_atomic(p, data)
                LINK_ERRORS.pop(name, None)
            mt, sha = _file_sig(p)
            links = read_links()
            links[name] = dict(ln, path=p, mtime=mt, sha1=sha)
            write_links(links)
        except Exception as e:
            LINK_ERRORS[name] = "Couldn't save to the project file %s: %s" % (p, e)


def flush_links(all_now=False):
    for name, t in list(LINK_PENDING.items()):
        if all_now or time.time() - t > 1.5:
            flush_link(name)


def link_loop():
    while True:
        time.sleep(0.5)
        try:
            flush_links()
        except Exception:
            traceback.print_exc()


def note_saved(name, writer):
    """After a save of the working copy: queue the write-back if the document is linked."""
    if writer != "project" and name in read_links():
        LINK_PENDING[name] = time.time()


def link_info(name):
    ln = read_links().get(name)
    if not ln:
        if name in LINK_GONE:        # once: the window shows why the document stopped saving to its file
            return {"path": None, "unlinked": LINK_GONE.pop(name)}
        return None
    return {"path": ln.get("path"), "exists": os.path.exists(ln.get("path") or ""), "pending": name in LINK_PENDING,
            "error": LINK_ERRORS.get(name), "notice": LINK_NOTICES.get(name)}


def unlink(name):
    with LINK_LOCK:
        if name in LINK_PENDING:
            flush_link(name)
        links = read_links()
        links.pop(name, None)
        write_links(links)
        LINK_ERRORS.pop(name, None)
        return LINK_NOTICES.pop(name, None)     # a conflict copy the last write-back went to, if any


def rename_link(old, new):
    with LINK_LOCK:
        links = read_links()
        if old in links:
            links[new] = links.pop(old)
            write_links(links)
            LINK_PENDING[new] = time.time()     # the name inside the file changes too
        LINK_PENDING.pop(old, None)
        for d in (LINK_ERRORS, LINK_NOTICES, LINK_GONE):
            if old in d:
                d[new] = d.pop(old)
        if os.path.exists(_thumb_path(old)):
            os.replace(_thumb_path(old), _thumb_path(new))


def recent_projects():
    links = read_links()
    by_path = {os.path.normcase(v.get("path", "")): k for k, v in links.items()}
    out = []
    for r in read_recent():
        p = r.get("path") or ""
        out.append({"path": p, "name": r.get("name"), "opened": r.get("opened"), "exists": os.path.exists(p),
                    "linked_as": by_path.get(os.path.normcase(p))})
    return out


def dialog_path(kind, name=None, initial=None, results=False):
    """A path from the OS's own file dialog (None when cancelled). results=True: a .gromaresults file."""
    import filedialog
    if results:
        kw = {"ext": projectfile.RESULTS_EXT, "label": "GromaCAD simulation results"}
        if kind == "open":
            return filedialog.open_file(title="Import simulation results", initial=initial, **kw)
        return filedialog.save_file(title="Export simulation results", initial=initial,
                                    name="%s results%s" % (name or "Untitled document", projectfile.RESULTS_EXT), **kw)
    if kind == "open":
        return filedialog.open_file(initial=initial)
    return filedialog.save_file(initial=initial, name=(name or "Untitled document") + projectfile.EXT)


def dialog_start(name):
    """Where a file dialog starts: the document's project file, else the folder of the last project file used."""
    start = (read_links().get(name or "") or {}).get("path")
    if not start and read_recent():
        start = os.path.dirname(read_recent()[0]["path"])
    return start


def _inside_app_folders(p):
    """True if path p resolves into one of GromaCAD's own folders (documents, sim data, the install).
    Uses realpath on both sides so a symlink pointing into an app folder can't slip past the check."""
    rp = os.path.normcase(os.path.realpath(p))
    for inside in (DOC_DIR, SIM_DIR, os.path.join(ROOT, "engine"), os.path.join(ROOT, "ui"), hostos.config_dir()):
        base = os.path.normcase(os.path.realpath(inside))
        if rp == base or rp.startswith(base + os.sep):
            return True
    return False


def read_agent_file(path, limit=None):
    """Read a file an agent named (import_model, the Photo tool). The path must be absolute and outside GromaCAD's
    own folders, so an agent can't pull the app's documents, settings or the access code into a model. Returns
    (abspath, bytes). Raises AgentError otherwise. The window-approval gate (risky tools) runs before this."""
    if not path:
        raise agent.AgentError("Give the file's path.")
    p = os.path.abspath(os.path.expanduser(os.path.expandvars(str(path))))
    if not os.path.isabs(str(os.path.expanduser(os.path.expandvars(str(path))))):
        raise agent.AgentError("Give the full path to the file (%r is relative)." % path)
    if not os.path.isfile(p):
        raise agent.AgentError("No file at %s" % p)
    if _inside_app_folders(p):
        raise agent.AgentError("That path is inside GromaCAD's own folders; choose a file outside them.")
    with open(p, "rb") as fh:
        data = fh.read() if limit is None else fh.read(limit + 1)
    return p, data


def agent_file_path(path, kind, name=None, results=False, overwrite=False):
    """A file path for an agent's project-file tool. No path: the user picks one in the system's file dialog (None
    when they cancel). A given path must be one the user named: absolute, and when saving it must not replace a
    file unless overwrite is set and that file is a GromaCAD file of the same kind; the app's own folders are off
    limits."""
    import filedialog
    ext = projectfile.RESULTS_EXT if results else projectfile.EXT
    if not path:
        try:
            return dialog_path(kind, name, dialog_start(name), results=results)
        except filedialog.DialogUnavailable:
            raise agent.AgentError("No file dialog can be shown on this computer. Ask the user for the full path of "
                                   "the %s file and pass it as path." % ext)
    p = os.path.expanduser(os.path.expandvars(str(path)))
    if not os.path.isabs(p):
        raise agent.AgentError("Give the full path the user named (%r is relative), or leave path out so the user "
                               "picks the file." % path)
    p = os.path.abspath(p)
    for inside in (DOC_DIR, SIM_DIR, os.path.join(ROOT, "engine"), os.path.join(ROOT, "ui")):
        if os.path.normcase(p).startswith(os.path.normcase(os.path.abspath(inside)) + os.sep):
            raise agent.AgentError("That path is inside GromaCAD's own folders; choose a place outside them.")
    if kind == "open":
        if not os.path.isfile(p):
            raise agent.AgentError("No file at %s" % p)
        return p
    if not p.lower().endswith(ext):
        p += ext
    if not os.path.isdir(os.path.dirname(p)):
        raise agent.AgentError("The folder %s doesn't exist" % os.path.dirname(p))
    if os.path.exists(p):
        fmt = (projectfile.peek(p) or {}).get("format")
        if fmt != (projectfile.RESULTS_FORMAT if results else projectfile.FORMAT):
            raise agent.AgentError("%s exists and isn't a GromaCAD %s file; it was not replaced." %
                                   (p, "results" if results else "project"))
        if not overwrite:
            raise agent.AgentError("%s already exists. Pass overwrite=true only if the user said to replace it." % p)
    return p


# ---------------------------------------------------------------- opening a file from the desktop
# Double-clicking a .groma file runs the launcher (Groma.vbs / scripts/gromacad) with its path. The launcher starts
# the engine if needed and hands the path over with POST /api/project/launch; the open window (or the one the
# launcher opens next) picks it up from /api/ui/poll and opens it as a linked project file.
LAUNCH_QUEUE = []      # [{"path", "t"}]


def queue_launch(path):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise BadInput("File not found: %s" % path)
    LAUNCH_QUEUE.append({"path": path, "t": time.time()})
    del LAUNCH_QUEUE[:-5]
    now = time.time()
    window = any(now - c.get("seen", 0) < 5 for c in UI_CLIENTS.values())
    return {"ok": True, "queued": path, "window_open": window}


def take_launch():
    while LAUNCH_QUEUE:
        r = LAUNCH_QUEUE.pop(0)
        if time.time() - r["t"] < 120:       # a window that comes up much later shouldn't open an old request
            return r["path"]
    return None


# ---------------------------------------------------------------- document names
def check_new_name(name):
    """Names a new or renamed document may have. Names starting with _ are kept for the app's own files in the
    documents folder (_links.json, _files, _thumbs), which are hidden from the document list."""
    if not isinstance(name, str) or not name.strip():
        raise BadInput("Give the document a name")
    if name.startswith("_"):
        raise BadInput("A document name can't start with “_” (GromaCAD keeps those names for its own files). "
                         "Try “%s”." % (name.lstrip("_ ") or "Untitled document"))
    if not SAFE_NAME.match(name):
        raise BadInput("A document name can only have letters, digits, spaces, - and _ (up to 80 characters)")
    return name


def claude_extension():
    """A Claude Desktop extension (.mcpb, a zip): double-click it to add Groma's tools to Claude, no config editing.
    It carries this machine's paths: FreeCAD's python and this Groma folder."""
    import io
    import zipfile
    setup = agent_setup()
    try:
        ver = re.search(r"## v([\d.]+)", open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read()).group(1)
    except Exception:
        ver = "0.0"
    ver = ".".join((ver.split(".") + ["0", "0"])[:3])
    manifest = {
        "manifest_version": "0.3",
        "name": "groma-cad",
        "display_name": "GromaCAD",
        "version": ver,
        "description": "Model, assemble and simulate in Groma, the local parametric CAD app on this PC.",
        "long_description": "Gives Claude Groma's tools: sketches, features, assemblies, versions, strength and flow simulations "
                            "and their results, screenshots, and math tools (equation curves, airfoils, propeller design). "
                            "Groma starts by itself when Claude needs it.",
        "author": {"name": "GromaCAD"},
        "icon": "icon.png",
        "server": {
            "type": "python",
            "entry_point": "server/groma_mcp.py",
            "mcp_config": {
                "command": setup["python"],
                "args": ["${__dirname}/server/groma_mcp.py"],
                "env": {"GROMA_ROOT": ROOT, "GROMA_PORT": str(PORT)},
            },
        },
        "tools_generated": True,
        "compatibility": {"platforms": ["win32", "darwin", "linux"]},
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=2))
        z.write(os.path.join(ROOT, "mcp", "groma_mcp.py"), "server/groma_mcp.py")
        icon = os.path.join(UI_DIR, "groma.png")
        if os.path.exists(icon):
            z.write(icon, "icon.png")
    return buf.getvalue()


def google_ai_files(home):
    """Antigravity and Gemini CLI both keep their settings under ~/.gemini, so the folder alone doesn't say which one is here.
    Returns the settings files of each (Antigravity, Gemini CLI), empty for one that isn't on this computer."""
    base = os.path.join(home, ".gemini")
    ours = os.path.join(base, "settings.json")
    anti = []
    if any(os.path.isdir(os.path.join(base, d)) for d in ("config", "antigravity", "antigravity-ide", "antigravity-cli")):
        anti.append(os.path.join(base, "config", "mcp_config.json"))       # the app, the editor and the CLI share it
        old = os.path.join(base, "antigravity", "mcp_config.json")         # read by versions before 2.0 only
        if os.path.exists(old):
            anti.append(old)
    cli = bool(shutil.which("gemini")) or any(os.path.exists(os.path.join(base, f)) for f in (
        "projects.json", "oauth_creds.json", "google_accounts.json", "installation_id"))
    if not cli and os.path.exists(ours):
        try:
            with open(ours, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            # a file with nothing but Groma in it was written by an earlier Add, when only Antigravity was here
            cli = bool(set(data) - {"mcpServers"} or set(data.get("mcpServers") or {}) - {"groma", "strata"})
        except Exception:
            cli = True       # the user's own file, with a mistake in it: the list shows what is wrong
    return anti, [ours] if cli else []


def ai_client_targets():
    """Where each AI app keeps its MCP server list on this computer: (id, name, files, key, entry-style)."""
    import glob
    home = os.path.expanduser("~")
    appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
    local = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
    claude = []
    if os.name == "nt":
        # Store (MSIX) builds keep their data under Claude-Data\<package>; classic installs under %APPDATA%\Claude
        claude += [os.path.join(d, "claude_desktop_config.json") for d in glob.glob(os.path.join(local, "Claude-Data", "*")) if os.path.isdir(d)]
        if os.path.isdir(os.path.join(appdata, "Claude")):
            claude.append(os.path.join(appdata, "Claude", "claude_desktop_config.json"))
    elif sys.platform == "darwin":
        claude.append(os.path.join(home, "Library", "Application Support", "Claude", "claude_desktop_config.json"))
    else:
        claude.append(os.path.join(home, ".config", "Claude", "claude_desktop_config.json"))
    vscode = os.path.join(appdata, "Code", "User", "mcp.json") if os.name == "nt" else (
        os.path.join(home, "Library", "Application Support", "Code", "User", "mcp.json") if sys.platform == "darwin"
        else os.path.join(home, ".config", "Code", "User", "mcp.json"))
    antigravity, gemini = google_ai_files(home)
    return [
        ("claude", "Claude Desktop", claude, "mcpServers", "plain"),
        ("claude-code", "Claude Code", [os.path.join(home, ".claude.json")], "mcpServers", "typed"),
        ("codex", "ChatGPT desktop app and Codex", [codexconfig.path()], "mcp_servers", "toml"),
        ("cursor", "Cursor", [os.path.join(home, ".cursor", "mcp.json")], "mcpServers", "plain"),
        ("windsurf", "Windsurf", [os.path.join(home, ".codeium", "windsurf", "mcp_config.json")], "mcpServers", "plain"),
        ("vscode", "VS Code (Copilot)", [vscode], "servers", "typed"),
        ("antigravity", "Antigravity", antigravity, "mcpServers", "plain"),
        ("gemini", "Gemini CLI", gemini, "mcpServers", "plain"),
        ("lmstudio", "LM Studio", [os.path.join(home, ".lmstudio", "mcp.json")], "mcpServers", "plain"),
    ]


def ai_clients(install=None):
    """Which AI apps are on this computer and whether Groma is added to them; with install=<id>, add it
    (the file is merged, never replaced, and a .groma-backup copy is kept the first time)."""
    setup = agent_setup()
    out = []
    for cid, name, files, key, style in ai_client_targets():
        present = [f for f in files if os.path.isdir(os.path.dirname(f))]
        if cid == "claude-code":
            present = [f for f in files if os.path.exists(f)]
        if cid in ("antigravity", "gemini"):
            present = files                       # google_ai_files looked already; the folder may still have to be made
        entry = {"command": setup["python"], "args": [setup["bridge"]]}
        if style == "typed":
            entry = dict(type="stdio", **entry)
        status = {"id": cid, "name": name, "installed": bool(present), "added": False, "files": present, "error": None}
        for f in present:
            try:
                if style == "toml":
                    if install == cid:
                        codexconfig.add(f, codex_entry(setup))
                    status["added"] = status["added"] or codexconfig.added(f)
                    continue
                data = {}
                if os.path.exists(f) and os.path.getsize(f) > 0:
                    with open(f, "r", encoding="utf-8") as fh:
                        data = json.load(fh)
                has = isinstance(data.get(key), dict) and ("groma" in data[key] or "strata" in data[key])
                if install == cid:
                    data.setdefault(key, {})
                    data[key]["groma"] = entry
                    data[key].pop("strata", None)   # the same bridge under its pre-rename name
                    os.makedirs(os.path.dirname(f), exist_ok=True)
                    codexconfig.write_settings(f, json.dumps(data, indent=2))
                    has = True
                status["added"] = status["added"] or has
            except Exception as e:
                status["error"] = "%s: %s" % (os.path.basename(f), e)
        out.append(status)
    return out


def codex_entry(setup):
    """Codex starts servers with only a few of the user's environment variables, so what the bridge needs goes in the entry."""
    env = {}
    if os.environ.get("FREECAD_DIR"):
        env["FREECAD_DIR"] = os.environ["FREECAD_DIR"]
    if PORT != 8765:
        env["GROMA_PORT"] = str(PORT)
    return dict({"command": setup["python"], "args": [setup["bridge"]]}, **({"env": env} if env else {}))


def agent_setup():
    """Copy-paste configs for popular AI tools, with this machine's paths filled in."""
    py = sys.executable
    if os.name == "nt" and py.lower().endswith("pythonw.exe"):
        py = py[:-5] + ".exe"
    bridge = os.path.join(ROOT, "mcp", "groma_mcp.py")
    url = "http://127.0.0.1:%d/mcp" % PORT
    stdio = {"command": py, "args": [bridge]}
    j = lambda o: json.dumps(o, indent=2)
    q = lambda x: '"%s"' % x
    return {
        "python": py, "bridge": bridge, "url": url, "engine": ENGINE_NAME,
        "clients": [
            {"name": "Claude Desktop", "where": "Settings > Developer > Edit Config (claude_desktop_config.json), then restart Claude",
             "text": j({"mcpServers": {"groma": stdio}})},
            {"name": "Claude Code", "where": "Run in a terminal",
             "text": "claude mcp add groma --scope user -- %s %s" % (q(py), q(bridge))},
            {"name": "ChatGPT desktop app and Codex", "where": "Add to ~/.codex/config.toml (the desktop app, Codex CLI and IDE extension share it), then restart the app",
             "text": codexconfig.table(dict(codex_entry({"python": py, "bridge": bridge}), **codexconfig.TIMEOUTS))},
            {"name": "Cursor", "where": "Settings > MCP > Add new MCP server (or ~/.cursor/mcp.json)",
             "text": j({"mcpServers": {"groma": stdio}})},
            {"name": "Antigravity", "where": "~/.gemini/config/mcp_config.json (the app, the editor and the CLI share it), then restart it",
             "text": j({"mcpServers": {"groma": stdio}})},
            {"name": "Gemini CLI", "where": "~/.gemini/settings.json",
             "text": j({"mcpServers": {"groma": stdio}})},
            {"name": "Any MCP client (HTTP)", "where": "Streamable HTTP endpoint (Groma must be running)",
             "text": url},
            {"name": "Grok or any agent with a terminal", "where": "Paste this into the chat",
             "text": "You can control my CAD app Groma. It runs on this computer at http://127.0.0.1:%d . "
                     "Read http://127.0.0.1:%d/llms-full.txt first (curl it), then call tools with "
                     "curl -s http://127.0.0.1:%d/api/agent/call -H \"Content-Type: application/json\" "
                     "-d '{\"tool\": \"get_document\", \"arguments\": {}}'" % (PORT, PORT, PORT)},
        ],
    }


# ---------------------------------------------------------------- simulation
def sim_tools():
    if MOCK:
        return {"structural": "preview", "openfoam": None}
    return {"structural": bool(sim.gmsh_exe() and sim.ccx_exe()), "gmsh": sim.gmsh_exe(), "ccx": sim.ccx_exe(),
            "openfoam": getattr(sim, "find_openfoam", lambda: None)()}


SIM_RUNS = {}   # (document, simulation tab id) -> job id of the latest agent run, so open windows show it


SIM_SIGS = {}   # job id -> settings signature at run time (to tell stale results)


def sim_file(doc, tab):
    return os.path.join(SIM_DIR, re.sub(r"[^\w\- ]", "_", doc) + "__" + re.sub(r"[^\w\-]", "_", tab) + ".json")


def load_sim_result(doc, tab):
    path = sim_file(doc, tab)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def stored_job(jid):
    """A finished run from a previous engine session, by job id."""
    if not os.path.isdir(SIM_DIR):
        return None
    for fn in os.listdir(SIM_DIR):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(SIM_DIR, fn), "r", encoding="utf-8") as fh:
                    d = json.load(fh)
            except Exception:
                continue
            if d.get("job") == jid:
                return d
    return None


def restore_sim_runs():
    if not os.path.isdir(SIM_DIR):
        return
    for fn in os.listdir(SIM_DIR):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(SIM_DIR, fn), "r", encoding="utf-8") as fh:
                    d = json.load(fh)
                SIM_RUNS.setdefault((d["doc"], d["tab"]), d["job"])
            except Exception:
                pass


def ui_sim_sig(doc, tab):
    """Signature of a simulation's current settings, computed the agent's way from the saved document."""
    try:
        d = read_doc(doc)
        t = next(x for x in d["tabs"] if x["id"] == tab)
        s = agent.Session.__new__(agent.Session)
        s.doc = d
        return agent.sim_sig(agent.sim_req(s, t))
    except Exception:
        return None


def start_sim(req):
    req["_lock"] = ENGINE_LOCK
    doc, tab, sig = req.pop("_doc", None) or req.pop("doc", None), req.pop("_tab", None) or req.pop("tab", None), req.pop("_sig", None)
    kind = req.get("kind", "structural")
    if kind == "fluid":
        fn = getattr(sim, "fluid_mock" if MOCK else "fluid")
    else:
        fn = sim.structural_mock if MOCK else sim.structural
    if not doc or not tab:
        return sim.start(kind, fn, engine, req)
    if sig is None:
        sig = ui_sim_sig(doc, tab)

    def run_and_store(job, eng, r):
        ENGINE_LOCK.label("simulation %s %s" % (kind, job.id))
        res = fn(job, eng, r)
        try:
            os.makedirs(SIM_DIR, exist_ok=True)
            st = job.status()
            st.update(state="done", stage="Done", progress=1.0)
            st.pop("series", None)
            with open(sim_file(doc, tab), "w", encoding="utf-8") as fh:
                json.dump({"doc": doc, "tab": tab, "job": job.id, "sig": sig, "time": time.time(), "status": st, "result": res}, fh)
        except Exception:
            traceback.print_exc()
        return res
    job = sim.start(kind, run_and_store, engine, req)
    SIM_RUNS[(doc, tab)] = job.id
    SIM_SIGS[job.id] = sig
    return job


def gen_mod():
    """generative.py of the Generative plugin (plugins/generative), imported on first use (it needs numpy + scipy)."""
    svc = plugins.service("generative")
    if svc is None:
        raise UserError("Generative Parts need the Generative plugin, which is not loaded")
    try:
        generative = svc.module()
    except ImportError as e:
        raise RuntimeError("Generative Part needs numpy and scipy in the engine's Python (%s)" % e)
    generative.FIELD_DIR = os.path.join(SIM_DIR, "fields")
    return generative


def start_stored_job(kind, run, req, doc=None, tab=None):
    """Run run(job, req) as a background job (sim.JOBS: progress, Cancel, /api/sim/job). With a document and tab its
    result is stored like a simulation's, so it is there after a restart. Offered to plugins as groma.start_job."""
    def run_and_store(job, r):
        res = run(job, r)
        if doc and tab:
            try:
                os.makedirs(SIM_DIR, exist_ok=True)
                st = job.status()
                st.update(state="done", stage="Done", progress=1.0)
                st.pop("series", None)
                with open(sim_file(doc, tab), "w", encoding="utf-8") as fh:
                    json.dump({"doc": doc, "tab": tab, "job": job.id, "time": time.time(), "status": st, "result": res}, fh)
            except Exception:
                traceback.print_exc()
        return res
    job = sim.start(kind, run_and_store, req)
    if doc and tab:
        SIM_RUNS[(doc, tab)] = job.id
    return job


def start_gen(req):
    """A Generative Part study: topology optimisation + smooth surface (+ strength check), stored like a simulation."""
    req["_lock"] = ENGINE_LOCK
    req["features"] = to_engine(req.get("features") or [])
    doc, tab = req.pop("doc", None), req.pop("tab", None)
    req["_docKey"] = re.sub(r"[^\w\-]", "_", doc or "doc")
    req["_tabKey"] = re.sub(r"[^\w\-]", "_", tab or "tab")
    gen = gen_mod()

    def run(job, r):
        ENGINE_LOCK.label("generative part %s" % job.id)
        res = gen.run(job, engine, r)
        res["sig"] = r.get("sig")
        res["checkLevel"] = res["summary"].get("level")
        return res
    return start_stored_job("generative", run, req, doc, tab)


# ---------------------------------------------------------------- slicers
SLICERS = [
    ("bambu", "Bambu Studio", [r"%ProgramFiles%\Bambu Studio\bambu-studio.exe"]),
    ("orca", "OrcaSlicer", [r"%ProgramFiles%\OrcaSlicer\orca-slicer.exe", r"%LOCALAPPDATA%\Programs\OrcaSlicer\orca-slicer.exe"]),
    ("prusa", "PrusaSlicer", [r"%ProgramFiles%\Prusa3D\PrusaSlicer\prusa-slicer.exe"]),
    ("cura", "UltiMaker Cura", [r"%ProgramFiles%\UltiMaker Cura *\UltiMaker-Cura.exe", r"%ProgramFiles%\Ultimaker Cura *\Cura.exe"]),
    ("creality", "Creality Print", [r"%ProgramFiles%\Creality\Creality Print*\CrealityPrint.exe"]),
    ("elegoo", "ElegooSlicer", [r"%ProgramFiles%\ElegooSlicer\elegoo-slicer.exe"]),
    ("super", "SuperSlicer", [r"%ProgramFiles%\SuperSlicer\superslicer.exe"]),
]


def find_slicers():
    import glob
    out = []
    for sid, name, pats in SLICERS:
        for pat in pats:
            hits = sorted(glob.glob(os.path.expandvars(pat)))
            if hits:
                out.append({"id": sid, "name": name, "exe": hits[-1]})
                break
    return out


# ---------------------------------------------------------------- design checks (engine/analysis.py)
def _designs_in(x, found=None):
    """every (features, rollback) in the arguments of a geometry job"""
    found = [] if found is None else found
    if isinstance(x, dict):
        if isinstance(x.get("features"), list):
            found.append((x["features"], x.get("rollback")))
        else:
            for v in x.values():
                _designs_in(v, found)
    elif isinstance(x, (list, tuple)):
        if x and all(isinstance(f, dict) and "type" in f and "id" in f for f in x):
            found.append((list(x), None))
        else:
            for v in x:
                _designs_in(v, found)
    return found


def geometry(name, *args):
    """A function of geomjobs.py: in the builder process, or here when there is none."""
    if MOCK:
        raise BadInput("This needs the FreeCAD engine")
    for feats, rollback in _designs_in(args):
        meshes_ready(feats, rollback)
    if builder.available():
        return builder.call(name, list(args))
    import geomjobs
    with ENGINE_LOCK:
        return getattr(geomjobs, name)(*args)


MOCK_CHECK = {"flags": [{"severity": "info", "code": "mock", "message": "Design checks need the FreeCAD engine"}]}


def _drawings():
    """technical drawings: the Drawings plugin (plugins/drawings)"""
    svc = plugins.service("drawings")
    if svc is None:
        raise agent.AgentError("Drawings need the Drawings plugin, which is not loaded (GET /api/plugins)")
    return svc


def open_in_slicer(req):
    """Export the given parts (with optional assembly placement) as STL and open them in a slicer."""
    if MOCK:
        raise BadInput("Opening a slicer needs the FreeCAD engine")
    sl = next((x for x in find_slicers() if x["id"] == req.get("slicer")), None)
    if sl is None:
        raise BadInput("Slicer not found")
    import subprocess
    folder = os.path.join(EXPORT_DIR, "slicer", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(folder, exist_ok=True)
    items, used = [], set()
    for it in req.get("items", []):
        base = re.sub(r"[^\w\- ]", "_", it.get("name") or "part").strip() or "part"
        name, k = base, 2
        while name.lower() in used:
            name, k = "%s %d" % (base, k), k + 1
        used.add(name.lower())
        items.append(dict(it, name=name))
    files = geometry("export_parts", items, folder)
    if not files:
        raise BadInput("Nothing to send")
    subprocess.Popen([sl["exe"]] + files, cwd=folder, close_fds=True)
    return {"ok": True, "slicer": sl["name"], "files": files}


# ---------------------------------------------------------------- MCP (streamable HTTP, JSON responses)
MCP_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


def mcp_handle(msg):
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:            # notification
        return None
    ok = lambda r: {"jsonrpc": "2.0", "id": mid, "result": r}
    if method == "initialize":
        v, who, info = params.get("protocolVersion"), getattr(_CALL, "who", None) or {}, params.get("clientInfo")
        if who.get("pid") and isinstance(info, dict):       # the name this app gives itself, for the question in the window
            if len(permissions.NAMES) > 200:
                permissions.NAMES.clear()
            permissions.NAMES[who["pid"]] = str(info.get("title") or info.get("name") or "")[:60]
        return ok({"protocolVersion": v if v in MCP_VERSIONS else MCP_VERSIONS[0],
                   "capabilities": {"tools": {"listChanged": True}},
                   "serverInfo": {"name": "groma-cad", "version": "0.8"},
                   "instructions": MCP_INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": agent.tool_list()})
    if method == "tools/call":
        good, res = agent_call(params.get("name"), params.get("arguments") or {})
        if not good:
            return ok({"content": [{"type": "text", "text": "Error: " + res}], "isError": True})
        if isinstance(res, dict) and "__image__" in res:
            words = " ".join(x for x in (res.get("new_agent"), res.get("whats_new"), res.get("shows"), res.get("document_note")) if x)
            return ok({"content": [{"type": "image", "data": base64.b64encode(res["__image__"]).decode(), "mimeType": res.get("mime") or "image/png"}]
                       + ([{"type": "text", "text": words}] if words else [])})
        return ok({"content": [{"type": "text", "text": json.dumps(res, indent=1)}], "structuredContent": res if isinstance(res, dict) else {"result": res}})
    if method in ("resources/list", "prompts/list"):
        return ok({method.split("/")[0]: []})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found: %s" % method}}


# Under 2,000 characters: some apps cut it off after that (tests/guide_test.py). The details are in get_guide.
MCP_INSTRUCTIONS = (
    "Groma (GromaCAD) is a parametric CAD app. Units mm, Z up. Start with get_document, then call get_guide: without a topic it lists "
    "the kinds of work and their tools, with one it explains how. Read the topic before you begin that kind of work.\n"
    "Use the tool made for the job: hole for screw holes (not a circle cut with extrude), set_variable for the sizes the user may "
    "change (then \"=name\" in a feature's fields), compute for arithmetic, fillet / chamfer, linear_pattern / circular_pattern / mirror for "
    "repeats, create_library_item for screws, nuts and electronics, add_mate in assemblies, create_drawing, create_simulation, "
    "get_parts_list, sheet_metal_base, add_frame, import_model, import_dxf. Nothing fits (gears, lattices)? create_custom_feature. "
    "A tool missing from your list runs through call_tool.\n"
    "Change things with update_feature / update_sketch instead of rebuilding. Check with check_design and measure, not only "
    "screenshots; overlaps: true is slow, use it when asked.\n"
    "'This' or 'here' means what get_view says is selected. list_comments has notes the user pinned for you; answer each with "
    "answer_comment.\n"
    "The user and other agents may be at work too: name document (and part_studio or assembly) in your calls. Pass show_user: true "
    "only when asked to show something.\n"
    "The user decides what you may change: a call can wait for their answer in the window. When they say no, don't retry or work "
    "around it; ask them.")

MIME = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
        ".png": "image/png", ".json": "application/json", ".ico": "image/x-icon"}
SAFE_NAME = re.compile(r"^[\w\- ]{1,80}$")


class ClientGone(BaseException):
    """The window closed or reloaded before the request was finished: nothing is broken in the engine. Not an Exception, so
    the code that answers a failed request with an error (and reports it) lets it through to Handler._logged."""


class _ClientFile:
    """The answer going out to the client: a write that fails means that the client is gone."""

    def __init__(self, raw):
        self.raw = raw

    def write(self, data):
        try:
            return self.raw.write(data)
        except OSError as e:
            raise ClientGone(type(e).__name__) from None

    def __getattr__(self, k):
        return getattr(self.raw, k)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.wfile = _ClientFile(self.wfile)

    def handle(self):
        try:
            super().handle()
        except (OSError, ClientGone):      # closed before it asked for anything (a request's own errors end in _logged)
            pass

    def log_message(self, fmt, *args):
        if "--verbose" in sys.argv:
            sys.stderr.write("%s\n" % (fmt % args))

    def send_json(self, obj, code=200):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_raw_json(self, body):
        """body: JSON as bytes"""
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _what(req):
        return "a preview" if str(req.get("key") or "").endswith(":p") else "a rebuild"

    def send_gzip_json(self, data):
        """data: JSON that is already gzipped"""
        gz = "gzip" in (self.headers.get("Accept-Encoding") or "")
        body = data if gz else gzip.decompress(data)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        return json.loads(self.read_body() or b"{}")

    def read_body(self):
        n = int(self.headers.get("Content-Length", 0))
        try:
            data = self.rfile.read(n)
        except OSError as e:
            raise ClientGone(type(e).__name__) from None
        if len(data) < n:
            raise ClientGone("the request was cut off")
        return data

    def doc_path(self, q):
        name = (q.get("name") or ["Untitled"])[0]
        if not SAFE_NAME.match(name):
            raise BadInput("Bad document name")
        return os.path.join(DOC_DIR, name + ".json")

    # ---- request log: every API call with its status and time; polls and files only when slow or failing
    QUIET = ("/api/ui/poll", "/api/ui/answer", "/api/regen/progress", "/api/progress", "/api/later", "/api/mesh/live", "/api/mesh/data", "/api/status", "/api/ping", "/api/sim/job", "/api/gen/result", "/api/gen/preview",
             "/api/update/status", "/api/ui/log", "/api/log")

    def send_response(self, code, message=None):
        self._status = code
        super().send_response(code, message)

    def _logged(self, fn):
        t0 = time.time()
        self._status = None
        gone = False
        path = urlparse(self.path).path
        th = threading.current_thread()
        if th.name.startswith("Thread-"):
            th.name = "http-" + th.name.split("-")[1].split(" ")[0]
        ENGINE_LOCK.label("%s %s" % (self.command, path))
        try:
            return fn()
        except ClientGone as e:
            gone = True
            logs.warn("%s %s: client closed the connection after %.1fs (%s)", self.command, path, time.time() - t0, e)
        except Exception:
            logs.error("%s %s crashed the request handler:\n%s", self.command, path, traceback.format_exc().rstrip())
        finally:
            dt = time.time() - t0
            st = self._status
            quiet = (self.command == "GET" and not path.startswith(("/api/", "/mcp"))) or path in self.QUIET
            if gone:
                pass
            elif st is None or st >= 500:
                logs.error("%s %s -> %s in %.2fs", self.command, path, st or "no answer", dt)
            elif not quiet or dt > 2 or (st >= 400 and path.startswith("/api/")):
                logs.log("warn" if st >= 400 and st != 409 else "info", "%s %s -> %s in %.2fs%s", self.command, path, st, dt,
                         getattr(self, "_note", ""))
            ENGINE_LOCK.label(None)

    def end_headers(self):
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")   # no other site shows the app inside its page
        if getattr(self, "_session", None):
            self.send_header("Mcp-Session-Id", self._session)
            self._session = None
        super().end_headers()

    def refuse_foreign(self):
        """Answers 403 when another web site open in the browser made this request (remote.foreign)."""
        why = remote.foreign(self)
        if not why:
            return False
        try:       # take a small body off the connection, or the client may see a reset instead of the answer
            self.rfile.read(min(max(int(self.headers.get("Content-Length") or 0), 0), 65536))
        except (OSError, ValueError):
            pass
        self.send_json({"error": why}, 403)
        return True

    def do_GET(self):
        return self._logged(self._do_GET)

    def do_POST(self):
        rid = self.headers.get("X-Later")         # the window can come back for the answer (engine/later.py)
        if rid:
            return later.serve(self, rid[:80], Handler._post)     # what goes wrong is logged in _post
        return self._post()

    def _post(self):
        jid = self.headers.get("X-Progress")      # the window follows this one (/api/progress) and can stop it (/api/stop)
        if not jid:
            return self._logged(self._do_POST)
        with progress.Job(jid[:80], later.gone(self)):
            return self._logged(self._do_POST)

    def _do_GET(self):
        if remote.gate(self) or self.refuse_foreign():   # server mode: sign-in page / refusal without the access code
            return
        last_ping[0] = time.time()   # any client (window or agent) keeps the engine alive
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/status":
                since, work = ENGINE_LOCK.since, builder.busy()
                if since is None and work:
                    since = work[1]
                return self.send_json({"engine": ENGINE_NAME, "version": ENGINE_VERSION, "app": APP_BUILD, "boot": BOOT_ID,
                                       "busy": (ENGINE_LOCK.what or ENGINE_LOCK.owner or (work and work[0]) or "the engine") if since else None,
                                       "busy_s": round(time.time() - since, 1) if since else 0,
                                       "simulations": sum(1 for j in list(sim.JOBS.values()) if j.state == "running"),
                                       "windows": sum(1 for c in list(UI_CLIENTS.values()) if time.time() - c.get("seen", 0) < 5),     # Groma.vbs
                                       "remote": remote.ENABLED, "errors": logs.error_count(),
                                       "build": {"front": 3, "back": 1} if MOCK else buildpool.slots(),
                                       "crashed": report.previous_crashed(ROOT)})
            if u.path == "/api/regen/progress":       # ?key=<window>|<Part Design>&rev=<look the window has>
                p = PROGRESS.get((q.get("key") or [""])[0])
                if p is None:
                    return self.send_json({"n": 0})
                return self.send_raw_json(p.json(int((q.get("rev") or [0])[0])))
            if u.path == "/api/progress":             # ?id=<X-Progress of a request that is running>
                p = progress.JOBS.get((q.get("id") or [""])[0])
                return self.send_json({"done": p.done, "total": p.total, "text": p.text, "t": round(time.time() - p.t0, 1)} if p else {"gone": True})
            if u.path == "/api/later":                # ?ids=<X-Later,...>: which answers are ready. ?take=<one>: that answer
                if q.get("take"):
                    return later.take(self, q["take"][0])
                ready, gone = later.state((q.get("ids") or [""])[0].split(","))
                return self.send_json({"ready": ready, "gone": gone})
            if u.path == "/api/mesh/live":            # ?key=<window>|<Part Design>: imported meshes being converted for it
                return self.send_json({"jobs": meshjobs.live((q.get("key") or [""])[0])})
            if u.path == "/api/mesh/data":            # ?job=n&name=mesh<n>|kinds: what such a conversion works on (mesh_worker.py)
                body = meshjobs.data(int((q.get("job") or [0])[0]), (q.get("name") or [""])[0])
                if body is None:
                    return self.send_json({"error": "over"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/log":         # recent engine log lines: ?n=200&level=warn|error&contains=text
                return self.send_json({"file": logs._state.get("path"),
                                       "lines": logs.tail((q.get("n") or [200])[0], (q.get("level") or [None])[0],
                                                          (q.get("contains") or [None])[0])})
            if u.path == "/api/remote":    # server mode: addresses and access code (gate() let only signed-in clients here)
                return self.send_json(dict(remote.info(), port=PORT))
            if u.path == "/api/agent/bridge":   # the stdio MCP bridge, for an AI app on another computer
                with open(os.path.join(ROOT, "mcp", "groma_mcp.py"), "rb") as fh:
                    body = fh.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/x-python; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="groma_mcp.py"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/ping":
                return self.send_json({"ok": True})
            if u.path == "/api/update/status":
                return self.send_json(update_status())
            if u.path == "/api/ui/poll":
                return self.ui_poll(q)
            if u.path == "/api/picture":       # a picture behind a sketch, by its name in documents/_files
                name = os.path.basename((q.get("file") or [""])[0])
                ext = os.path.splitext(name)[1].lower()
                path = os.path.join(DOC_DIR, "_files", name)
                if ext not in PICTURE_TYPES or not os.path.isfile(path):
                    return self.send_json({"error": "No such picture"}, 404)
                return self.serve_file(path, PICTURE_TYPES[ext])
            if u.path == "/api/fonts":         # fonts for sketch text
                import textoutline
                return self.send_json({"fonts": textoutline.fonts()})
            if u.path == "/api/sim/catalog":
                c = sim.catalog()
                c["tools"] = sim_tools()
                return self.send_json(c)
            if u.path == "/api/sim/openfoam":
                return self.send_json(sim.openfoam_status())
            if u.path == "/api/sim/job":
                jid = (q.get("id") or [""])[0]
                j = sim.JOBS.get(jid)
                if not j:
                    d = stored_job(jid)
                    if d:
                        return self.send_json(dict(d.get("status") or {}, id=jid, state="done", result=d.get("result")))
                    return self.send_json({"error": "unknown job"}, 404)
                return self.send_json(j.status(full=True))
            if u.path == "/api/gen/result":
                d = load_sim_result((q.get("doc") or [""])[0], (q.get("tab") or [""])[0]) or {}
                res = d.get("result")
                return self.send_json({"result": res if (res or {}).get("kind") == "generative" else None})
            if u.path == "/api/gen/preview":
                j = sim.JOBS.get((q.get("id") or [""])[0])
                if not j:
                    return self.send_json({"error": "unknown job"}, 404)
                rev = j.live.get("preview", 0)
                have = int((q.get("have") or ["0"])[0] or 0)
                return self.send_json({"rev": rev, "mesh": getattr(j, "preview", None) if rev != have else None})
            if u.path == "/api/dev/call" and os.environ.get("GROMA_DEV"):
                fn = getattr(sim, "dev_" + (q.get("fn") or [""])[0], None)
                try:
                    return self.send_json({"result": fn({k: v[0] for k, v in q.items()})} if fn else {"error": "no such fn"})
                except Exception as e:
                    return self.send_json({"error": repr(e)})
            if u.path == "/api/dev/ls" and os.environ.get("GROMA_DEV"):
                pth = os.path.expandvars((q.get("path") or ["%USERPROFILE%"])[0])
                try:
                    return self.send_json({"path": pth, "entries": sorted(os.listdir(pth))[:500]})
                except Exception as e:
                    return self.send_json({"path": pth, "error": str(e)})
            if u.path == "/api/slicers":
                return self.send_json([{"id": x["id"], "name": x["name"]} for x in find_slicers()])
            if u.path == "/api/agent/setup":
                return self.send_json(agent_setup())
            if u.path == "/api/agent/clients":
                return self.send_json({"clients": ai_clients(), "url": "http://127.0.0.1:%d/mcp" % PORT})
            if u.path == "/api/agent/claude-extension":
                body = claude_extension()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", 'attachment; filename="GromaCAD.mcpb"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/plugins":     # installed plugins: id, name, version, api, official, enabled, load error
                return self.send_json({"api": plugins.PLUGIN_API_VERSION, "plugins": plugins.installed(),
                                       "official": plugins.official_catalog()})
            if u.path.startswith("/api/p/"):
                return self.plugin_route("GET", u, q)
            if u.path.startswith("/plugins/"):  # a loaded plugin's UI, icons and guides
                return self.plugin_file(u.path)
            if u.path == "/api/agent/permissions":     # what AI agents may do without asking (permissions.py)
                if not remote.is_local(self):
                    return self.send_json({"error": "These settings are in the GromaCAD window on the computer it runs on."}, 403)
                return self.send_json(permissions.view(remote.ENABLED))
            if u.path == "/api/agent/tools":
                return self.send_json({"tools": agent.tool_list()})
            if u.path in ("/llms.txt", "/llms-full.txt"):
                return self.serve_file(os.path.join(ROOT, "docs", u.path.lstrip("/")), "text/plain; charset=utf-8")
            if u.path == "/mcp":
                self.send_response(405)
                self.send_header("Allow", "POST")
                self.end_headers()
                return
            if u.path == "/api/docs":
                os.makedirs(DOC_DIR, exist_ok=True)
                docs = []
                links = read_links()
                for fn in sorted(os.listdir(DOC_DIR)):
                    if fn.endswith(".json") and not fn.startswith("_"):
                        p = os.path.join(DOC_DIR, fn)
                        d = {"name": fn[:-5], "modified": os.path.getmtime(p)}
                        if fn[:-5] in links:
                            d["path"] = links[fn[:-5]].get("path")
                        docs.append(d)
                return self.send_json(docs)
            if u.path == "/api/project/recent":
                return self.send_json(recent_projects())
            if u.path == "/api/project/results":
                return self.send_json(results_summary((q.get("name") or [""])[0]))
            if u.path == "/api/comments/picture":
                jpg = comments.read_picture((q.get("file") or [""])[0], os.path.join(DOC_DIR, "_files"))
                if not jpg:
                    return self.send_json({"error": "no picture"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                self.wfile.write(jpg)
                return
            if u.path == "/api/project/thumbnail":
                png = projectfile.read_thumbnail((q.get("path") or [""])[0])
                if not png:
                    return self.send_json({"error": "no thumbnail"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png)))
                self.end_headers()
                self.wfile.write(png)
                return
            if u.path == "/api/doc":
                name = (q.get("name") or ["Untitled"])[0]
                refresh_linked(name)       # its project file changed elsewhere (a sync folder, another computer)
                d = read_doc(name)
                if d is None:
                    return self.send_json({"error": "not found"}, 404)
                d["_rev"] = DOC_REV.get(name, {}).get("rev", 0)
                d["_link"] = link_info(name)
                return self.send_json(d)
            return self.serve_static(u.path)
        except UserError as e:
            return self.send_json({"error": str(e)}, 400)
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)

    def ui_poll(self, q):
        cid = (q.get("client") or [""])[0]
        name = (q.get("doc") or [""])[0]
        if cid:
            prev = UI_CLIENTS.get(cid, {}).get("doc")
            if cid not in UI_CLIENTS:
                logs.info("window %s connected (document %r)", cid, name)
            elif prev != name:
                logs.info("window %s opened document %r", cid, name)
            idle = (q.get("idle") or [""])[0]
            windows.seen(cid, name, hidden=bool(q.get("hidden")), idle=float(idle) if re.match(r"^\d+(\.\d+)?$", idle) else None,
                         can=bool(q.get("agent")), tab=(q.get("tab") or [None])[0], background=bool(q.get("background")),
                         follows=(q.get("follows") or [None])[0], projects=(q.get("projects") or [""])[0].split("|")[:40] if q.get("projects") else None)
        background = bool(q.get("background"))
        shot = None
        with SHOT_LOCK:
            for sid, r in SHOTS.items():
                # the window an agent's other calls go to, while it is there; else any that shows the document
                mine = r["window"] == cid or (not background and not r["window"].startswith("bg-") and time.time() - UI_CLIENTS.get(r["window"], {}).get("seen", 0) > 3)
                if not r["taken"] and mine and (not r["doc"] or r["doc"] == name):
                    r["taken"] = True
                    shot = {"id": sid, "doc": r["doc"], "view": r["view"], "tab": r.get("tab"), "simView": r.get("simView"), "section": r.get("section"), "surface": r.get("surface")}
                    break
        r = DOC_REV.get(name, {"rev": 0, "writer": None})
        agents = [] if background else agentdesk.listing(lambda d: os.path.exists(doc_file(d)))
        sims = {tab: jid for (doc, tab), jid in SIM_RUNS.items() if doc == name}
        ask = windows.take(cid) if cid else None
        return self.send_json({"rev": r["rev"], "writer": r["writer"], "shot": shot, "ask": ask, "agents": agents, "sims": sims, "boot": BOOT_ID,
                               "errors": logs.error_count(), "last_error": report.scrub(logs.last_error(), ROOT),
                              "link": link_info(name) if name else None, "open_project": None if ask or background else take_launch()})     # one thing at a time: it comes with the next poll

    def serve_file(self, full, ctype):
        if not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        with open(full, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def plugin_route(self, method, u, q):
        """/api/p/<plugin id>/<path>: a route a plugin registered (engine/plugins.py)."""
        parts = u.path[len("/api/p/"):].split("/", 1)
        pid, sub = parts[0], (parts[1] if len(parts) > 1 else "")
        r = plugins.route(pid, sub)
        if r is None or not plugins.PLUGINS.get(pid) or not plugins.PLUGINS[pid].loaded:
            return self.send_json({"error": "no such plugin route: %s" % u.path}, 404)
        if method not in r["methods"]:
            return self.send_json({"error": "%s is not allowed here" % method}, 405)
        try:
            if r.get("geometry") and not MOCK and builder.available():
                got = geometry("plugin_route", pid, sub, method, q, self.read_json() if method == "POST" else {})
                out = plugins.Response(base64.b64decode(got["file"]), got["type"], got["status"], got["headers"]) if "file" in got else (got["json"], got["status"])
            else:
                out = r["fn"](plugins.Request(self, method, sub, q))
        except (plugins.FeatureError, UserError) as e:
            return self.send_json({"error": str(e)}, 400)
        except Exception as e:
            logs.error("plugin %s route %s failed:\n%s", pid, sub, traceback.format_exc().rstrip())
            return self.send_json({"error": "%s: %s" % (type(e).__name__, e)}, 500)
        if isinstance(out, plugins.Response):
            self.send_response(out.status)
            self.send_header("Content-Type", out.content_type)
            self.send_header("Content-Length", str(len(out.body)))
            for k, v in out.headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(out.body)
            return
        if isinstance(out, tuple):
            return self.send_json(out[0], out[1])
        return self.send_json(out)

    def plugin_file(self, path):
        parts = path[len("/plugins/"):].split("/", 1)
        full = plugins.ui_file(parts[0], parts[1]) if len(parts) == 2 else None
        if full is None:
            self.send_response(404)
            self.end_headers()
            return
        ext = os.path.splitext(full)[1]
        return self.serve_file(full, MIME.get(ext, "text/markdown; charset=utf-8" if ext == ".md" else "application/octet-stream"))

    def serve_static(self, path):
        if path == "/":
            path = "/index.html"
        full = os.path.normpath(os.path.join(UI_DIR, path.lstrip("/")))
        if not full.startswith(os.path.normpath(UI_DIR)) or not os.path.isfile(full):
            self.send_response(404)
            self.end_headers()
            return
        with open(full, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(os.path.splitext(full)[1], "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _do_POST(self):
        if remote.gate(self) or self.refuse_foreign():
            return
        last_ping[0] = time.time()
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/api/update/check":
                return self.send_json(update_status(refresh=True))
            if u.path == "/api/update/apply":
                return self.send_json(update_apply())
            if u.path.startswith("/api/plugin-updates/"):     # official plugin updates (engine/pluginupdates.py)
                return self.send_json(plugin_updates(u.path.rsplit("/", 1)[-1], self.read_json()))
            if u.path == "/api/import/upload":
                name = (q.get("name") or ["model.stl"])[0]
                up = store_import(name, self.read_body())
                if not MOCK and engine.mesh_import({"type": "import", "file": up.get("file")}):
                    meshjobs.warm_up()
                return self.send_json(up)
            if u.path == "/api/agent/permissions":
                no = None if remote.is_local(self) else "These settings are in the GromaCAD window on the computer it runs on."
                no = no or _user_only(self)
                if no:
                    return self.send_json({"error": no}, 403)
                permissions.change(self.read_json())
                return self.send_json(permissions.view(remote.ENABLED))
            if u.path == "/api/agent/install":
                cid = (q.get("client") or [""])[0]
                return self.send_json({"clients": ai_clients(install=cid)})
            if u.path == "/api/check":
                req = self.read_json()
                return self.send_json(geometry("check", req) if not MOCK else dict(MOCK_CHECK, summary="", overlaps=[]))
            if u.path == "/api/check/motion":
                req = self.read_json()
                return self.send_json(geometry("check_moving", req) if not MOCK else dict(MOCK_CHECK, stats=[], overlaps=[]))
            if u.path == "/api/sketch/dxf":    # a DXF drawing for a sketch: the file itself -> {id, layers, units, ...}
                import dxf
                k, d = dxf.keep(self.read_body())
                return self.send_json(dict(d.about(), id=k))
            if u.path == "/api/sketch/dxf/lines":   # that drawing as sketch points, curves and constraints: {id, layers, units, ...}
                import dxf
                req = self.read_json()
                d = dxf.kept(str(req.get("id")))
                if d is None:
                    return self.send_json({"gone": True})     # the engine restarted, or other drawings came since: send it again
                return self.send_json(d.sketch(**{k: req[k] for k in dxf.OPTIONS if k in req}))
            if u.path == "/api/check/surface":     # wall thickness and smoothness of one part, to draw in colour
                return self.send_json(geometry("check_surface", self.read_json()))
            if u.path == "/api/text":          # outline of a sketch text: {text, font} -> {w, h, c, font}
                import textoutline
                req = self.read_json()
                try:
                    return self.send_json(textoutline.outline(req.get("text"), req.get("font")))
                except UserError as e:             # half-typed text, a letter the font lacks: shown beside the field
                    return self.send_json({"error": str(e)})
            if u.path == "/api/standards":     # older name of /api/p/libraries/catalog
                svc = plugins.service("standards")
                return self.send_json({"catalog": svc.catalog() if svc else []})
            if u.path == "/api/regen":
                req = self.read_json()
                key, seq = req.get("key"), req.get("seq")
                if key is not None and seq is not None:
                    with REGEN_LOCK:
                        REGEN_LATEST[key] = max(REGEN_LATEST.get(key, -1), seq)
                feats, preview = req.get("features", []), str(key or "").endswith(":p")
                skey = None if MOCK or preview else savedmodels.key(feats, req.get("rollback"), engine.import_files_dir())
                keep = lambda: savedmodels.still(skey, feats, req.get("rollback"), engine.import_files_dir())
                hit = savedmodels.load(skey)       # built before: the full-detail result, whatever detail was asked for
                if hit is not None:
                    self._note = " [saved]"
                    return self.send_gzip_json(hit)
                left = later.gone(self)
                stale = lambda: left() or (key is not None and seq is not None and REGEN_LATEST.get(key, -1) > seq)
                if not meshes_ready(feats, req.get("rollback"), stale, key):
                    return self.send_json({"stale": True, "parts": [], "sketches": [], "planes": [], "errors": {}, "engine": ENGINE_NAME})
                helper = bool(req.get("helper"))
                if not MOCK and not preview and (helper or int(req.get("missing") or 0) >= 3) and buildpool.available(helper):
                    # a part of the open assembly, side by side with others. Or a tab nobody looks at: built in a
                    # helper, so the engine stays free for the open one
                    try:
                        got = buildpool.build(feats, req.get("rollback"), stale)
                    except Exception as e:
                        logs.warn("build worker failed (%s): building in the engine instead", e)
                    else:
                        if got is None:
                            return self.send_json({"stale": True, "parts": [], "sketches": [], "planes": [], "errors": {}, "engine": ENGINE_NAME})
                        self._note = " [worker]"
                        if not got[1]:
                            savedmodels.store_bytes(keep(), got[0])
                        return self.send_gzip_json(got[0])
                gone = {"stale": True, "parts": [], "sketches": [], "planes": [], "errors": {}, "engine": ENGINE_NAME}
                detail = req.get("detail") or "fine"
                sink, stop = progress.current_sink()          # a dialog that rebuilds another document (Derived)
                if stop:
                    before, stale = stale, lambda: before() or stop()
                follow = builder.Follow(bool(req.get("grow")), stale)
                follow.also, follow.asked = sink, bool(stop)
                if key is not None:
                    PROGRESS[key] = follow
                try:
                    got = False
                    if not MOCK and builder.available():
                        try:
                            got = builder.regen(feats, req.get("rollback"), detail, follow, self._what(req))
                        except builder.Gone:
                            logs.warn("the builder does not work: models are built in the engine from now on")
                    if got is None:              # stopped is not the same as replaced: the window then says so (state.js)
                        return self.send_json(dict(gone, stopped=follow.stopped and not stale()))
                    if got:
                        if detail == "fine" and not got[1]:
                            savedmodels.store_bytes(keep(), lambda b=got[0]: gzip.compress(b[:-1] + b',"saved":true}', 1))
                        return self.send_raw_json(got[0])
                    with ENGINE_LOCK:
                        # a newer rebuild of the same Part Design arrived while this one waited: skip the work
                        if stale():
                            return self.send_json(gone)
                        follow.waiting = False
                        if MOCK:
                            res = engine.regenerate(feats, req.get("rollback"), detail)
                        else:
                            with progress.listen(follow.sink, lambda: follow.stopped or stale()):
                                res = engine.regenerate(feats, req.get("rollback"), detail,
                                                        lambda st, i, n: follow.step(i, n, feats[i].get("id") if i < n else None))
                except progress.Stopped:
                    return self.send_json(dict(gone, stopped=follow.stopped))
                finally:
                    if PROGRESS.get(key) is follow:
                        del PROGRESS[key]
                res["engine"] = ENGINE_NAME
                if res.get("detail") == "fine":
                    savedmodels.store(keep(), res)
                return self.send_json(res)
            if u.path == "/api/regen/again":       # build features again that were stopped
                builder.unhalt(self.read_json().get("features", []))
                return self.send_json({"ok": True})
            if u.path == "/api/bye":               # ?window=<first part of its X-Later ids>: it closed; ?ids=: it left a document
                later.bye((q.get("window") or [""])[0], (q.get("ids") or [""])[0].split(","))
                return self.send_json({"ok": True})
            if u.path == "/api/stop":              # ?id=<regen key or X-Progress id>
                jid = (q.get("id") or [""])[0]
                job = PROGRESS.get(jid) or progress.JOBS.get(jid)
                if isinstance(job, progress.Job):
                    job.stop()
                elif job:
                    job.stopped = True
                return self.send_json({"ok": bool(job)})
            if u.path == "/api/regen/drop":          # a dialog was closed: nobody waits for its preview any more
                req = self.read_json()
                with REGEN_LOCK:
                    REGEN_LATEST[req.get("key")] = max(REGEN_LATEST.get(req.get("key"), -1), float(req.get("seq") or 0))
                return self.send_json({"ok": True})
            if u.path == "/api/regen/look":
                # the model an earlier version of GromaCAD built of these features, to show until the new one is ready
                req = self.read_json()
                old = None if MOCK else savedmodels.look(savedmodels.key(req.get("features", []), req.get("rollback"), engine.import_files_dir()))
                return self.send_gzip_json(old) if old is not None else self.send_json({"none": True})
            if u.path == "/api/regen/warm":
                # the window shows a saved model of this Part Design: build its shapes now, so the first edit is quick
                req = self.read_json()
                if not MOCK:
                    key, seq = req.get("key"), req.get("seq")
                    if key is not None and seq is not None:
                        with REGEN_LOCK:
                            REGEN_LATEST[key] = max(REGEN_LATEST.get(key, -1), seq)
                    stale = lambda: key is not None and seq is not None and REGEN_LATEST.get(key, -1) > seq
                    if not meshes_ready(req.get("features", []), req.get("rollback"), stale):
                        return self.send_json({"ok": True, "stale": True})
                    if builder.available():
                        builder.warm(req.get("features", []), req.get("rollback"), stale)
                        return self.send_json({"ok": True, "stale": stale()})
                    with ENGINE_LOCK:
                        if stale():
                            return self.send_json({"ok": True, "stale": True})      # another tab was opened meanwhile
                        engine.Studio(req.get("features", []), req.get("rollback")).run()
                return self.send_json({"ok": True})
            if u.path == "/api/measure":
                req = self.read_json()
                return self.send_json(Host().measure_refs(req.get("items", [])))
            if u.path == "/api/outline":
                # the smooth outline a tangent mate rolls along: {features, rollback, part, index, c} -> {outline} (null: none)
                req = self.read_json()
                return self.send_json({"outline": Host().face_outline(req.get("features", []), req.get("rollback"), req.get("part"),
                                                                      int(req.get("index", -1)), req.get("c"))})
            if u.path == "/api/edge/max":
                # largest fillet radius / chamfer distance that builds: {features, index, budget?}
                req = self.read_json()
                fn = getattr(engine, "max_edge_size", None)
                if fn is None:
                    return self.send_json({"error": "Finding the largest size needs the FreeCAD engine"})
                with ENGINE_LOCK:
                    res = fn(req.get("features", []), req.get("index", 0), min(float(req.get("budget") or 8), 60))
                return self.send_json(res)
            if u.path == "/api/doc":
                doc = self.read_json()
                name = (q.get("name") or ["Untitled"])[0]
                client = (q.get("client") or ["ui"])[0]
                base = q.get("base")
                with DOC_LOCK:
                    if not os.path.exists(doc_file(name)):
                        check_new_name(name)      # a new document
                    cur = DOC_REV.get(name) if os.path.exists(doc_file(name)) else None
                    doc.pop("_rev", None)
                    doc.pop("_link", None)
                    # the window was editing an older copy than an agent just wrote: both changes are kept
                    merged = False
                    if base is not None and cur and cur["writer"] != client and int(base[0]) < cur["rev"]:
                        began = HISTORY.get(name, int(base[0]))
                        if began is None:      # too long ago to tell who changed what
                            self._note = " [%s] %s had rev %s, %s wrote rev %s: not saved" % (name, client, base[0], cur["writer"], cur["rev"])
                            return self.send_json({"error": "conflict", "rev": cur["rev"]}, 409)
                        doc, merged = docmerge.merge(began, doc, read_doc(name)), True
                    rev = write_doc(name, doc, "merge" if merged else client)
                    self._note = " [%s] rev %d by %s (base %s)" % (name, rev, client, base[0] if base else "none")
                plugins.emit("doc_saved", name=name, doc=doc)
                return self.send_json(dict({"ok": True, "rev": rev, "link": link_info(name)}, **({"merged": doc} if merged else {})))
            if u.path == "/api/engine/restart":
                req = self.read_json()
                return self.send_json(restart_engine(str(req.get("why") or "")[:200]))
            if u.path in ("/api/remote/agent/add", "/api/remote/agent/remove"):
                # managing per-agent keys is only for the window on this computer, never over the network
                if not remote.is_local(self):
                    return self.send_json({"error": "Only the GromaCAD window on this computer can manage agent keys."}, 403)
                if not remote.ENABLED:
                    return self.send_json({"error": "Agent keys are used in server mode. Turn on server mode first."}, 400)
                req = self.read_json()
                if u.path.endswith("add"):
                    return self.send_json(remote.add_agent_key(req.get("name")))
                return self.send_json({"removed": remote.remove_agent_key(req.get("id")), "agents": remote.agent_keys()})
            if u.path in ("/api/project/save", "/api/project/open"):
                req = self.read_json()
                saving = u.path.endswith("save")
                path = req.get("path")
                if not path:
                    import filedialog
                    try:
                        start = req.get("initial") or dialog_start(req.get("name"))
                        path = dialog_path("save" if saving else "open", req.get("name"), start)
                    except filedialog.DialogUnavailable as e:
                        return self.send_json({"error": "no_dialog", "message": str(e)}, 400)
                    if not path:
                        return self.send_json({"cancelled": True})
                try:
                    if saving:
                        png = req.get("thumbnail") or ""
                        png = base64.b64decode(png.split(",", 1)[-1]) if png else None
                        return self.send_json(save_project(req.get("name") or "", path, link=req.get("link", True) is not False,
                                                           include_results=bool(req.get("results")), thumbnail_png=png))
                    return self.send_json(open_project(path, link=req.get("link", True) is not False))
                except projectfile.ProjectError as e:
                    return self.send_json({"error": str(e)}, 400)
            if u.path in ("/api/project/results/export", "/api/project/results/import"):
                req = self.read_json()
                saving = u.path.endswith("export")
                name = req.get("name") or ""
                if saving and not results_summary(name):
                    return self.send_json({"error": "“%s” has no stored simulation results to export. Run a simulation first." % name}, 400)
                path = req.get("path")
                if not path:
                    import filedialog
                    try:
                        path = dialog_path("save" if saving else "open", name, req.get("initial") or dialog_start(name), results=True)
                    except filedialog.DialogUnavailable as e:
                        return self.send_json({"error": "no_dialog", "message": str(e)}, 400)
                    if not path:
                        return self.send_json({"cancelled": True})
                try:
                    if saving:
                        return self.send_json(export_results(name, path, req.get("tabs")))
                    return self.send_json(import_results(name, path, force=bool(req.get("force"))))
                except projectfile.ProjectError as e:
                    return self.send_json({"error": str(e)}, 400)
            if u.path == "/api/project/launch":
                return self.send_json(queue_launch(self.read_json().get("path") or ""))
            if u.path == "/api/project/unlink":
                unlink((q.get("name") or [""])[0])
                return self.send_json({"ok": True})
            if u.path == "/api/dev/spawn" and dev_allowed():
                return self.send_json(spawn_dev_engine(int((q.get("port") or ["8766"])[0])))
            if u.path == "/api/dev/restart" and dev_allowed():
                flush_links(all_now=True)
                info = spawn_dev_engine(PORT, replacing=True)
                threading.Timer(0.4, lambda: logs.exit_now("restart asked over /api/dev/restart")).start()
                return self.send_json(info)
            if u.path == "/api/dev/reload" and os.environ.get("GROMA_DEV"):
                import importlib
                importlib.reload(sim)
                importlib.reload(agent)
                for name in ("groma_plugin_generative.topopt", "groma_plugin_generative.generative"):
                    if not MOCK and name in sys.modules:
                        importlib.reload(sys.modules[name])
                if not MOCK:
                    import mathx
                    importlib.reload(mathx)
                    for name in ("skin", "advanced"):      # regen imports them again
                        sys.modules.pop(name, None)
                    importlib.reload(engine)
                    engine.DOC_DIR = DOC_DIR
                    engine.ELSEWHERE = builder
                    builder.restart()
                return self.send_json({"ok": True, "reloaded": ["sim", "agent"] + ([] if MOCK else ["mathx", "regen"])})
            if u.path == "/api/sim/run":
                req = self.read_json()
                return self.send_json(start_sim(req).status())
            if u.path == "/api/gen/run":
                if MOCK:
                    return self.send_json({"error": "Generative Part needs the FreeCAD engine"}, 400)
                try:
                    return self.send_json(start_gen(self.read_json()).status())
                except RuntimeError as e:
                    return self.send_json({"error": str(e)}, 400)
            if u.path == "/api/gen/surface":
                req = self.read_json()
                req["_lock"] = ENGINE_LOCK
                req["features"] = to_engine(req.get("features") or [])
                try:
                    out = gen_mod().resurface(engine, req)
                    d = load_sim_result(req.get("doc") or "", req.get("tab") or "") if req.get("doc") else None
                    if d and (d.get("result") or {}).get("kind") == "generative":     # the stored result follows the slider
                        r = d["result"]
                        r["mesh"] = out["mesh"]
                        r["summary"].update(level=out["level"], volume=out["volume"], mass=out["mass"], triangles=out["triangles"])
                        with open(sim_file(req["doc"], req["tab"]), "w", encoding="utf-8") as fh:
                            json.dump(d, fh)
                    return self.send_json(out)
                except Exception as e:
                    traceback.print_exc()
                    return self.send_json({"error": str(e)}, 400)
            if u.path == "/api/gen/file":
                return self.gen_file(self.read_json())
            if u.path == "/api/sim/open_folder":
                jid = (q.get("job") or [""])[0]
                j = sim.JOBS.get(jid)
                res = j.result if j is not None else None
                if res is None:
                    st = HOST.sim_last((q.get("doc") or [""])[0], (q.get("tab") or [""])[0], full=True) or {}
                    res = st.get("result")
                case = (res or {}).get("case")
                if not case or not os.path.isdir(case):
                    return self.send_json({"error": "The case folder of this run is no longer there"}, 404)
                hostos.open_folder(case)
                return self.send_json({"ok": True, "folder": case})
            if u.path == "/api/sim/openfoam/setup":
                return self.send_json(sim.setup_openfoam().status())
            if u.path == "/api/sim/cancel":
                j = sim.JOBS.get((q.get("id") or [""])[0])
                if j:
                    j.cancel()
                return self.send_json({"ok": True})
            if u.path == "/api/slicer/open":
                try:
                    return self.send_json(open_in_slicer(self.read_json()))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
            if u.path == "/api/agent/call":
                req = self.read_json()
                _CALL.who = _who(self)
                good, res = agent_call(req.get("tool") or req.get("name"), req.get("arguments") or req.get("args") or {})
                if good:
                    return self.send_json({"ok": True, "result": json_result(res)})
                return self.send_json({"ok": False, "error": res}, 400)
            if u.path == "/mcp":
                return self.mcp()
            if u.path == "/api/report":      # the error report dialog (ui/js/report.js): scrubbed logs for an issue
                req = self.read_json()
                ver = UPDATE.get("status") or {}
                win = [str(l) for l in (req.get("window") or [])[:100]]
                return self.send_json({"text": report.build(ROOT, ENGINE_NAME, ENGINE_VERSION, str(req.get("why") or "")[:500],
                                                            win, ver),
                                       "errors": logs.error_count(), "issues": report.ISSUES_URL})
            if u.path == "/api/report/open":  # open the new-issue page in the system browser (signed in to GitHub there)
                url = str(self.read_json().get("url") or "")
                if not url.startswith(report.ISSUES_URL + "?") or not remote.is_local(self):
                    return self.send_json({"opened": False})
                import webbrowser
                try:
                    ok = bool(webbrowser.open(url, new=2))
                except Exception as e:
                    logs.warn("could not open the browser for an error report: %s", e)
                    ok = False
                logs.info("error report: opened a new GitHub issue page in the browser (%s)", "ok" if ok else "failed")
                return self.send_json({"opened": ok})
            if u.path == "/api/ui/log":      # the window's log lines (ui/js/log.js)
                req = self.read_json()
                cid = str(req.get("client") or "ui")[:20]
                for l in (req.get("lines") or [])[:60]:
                    lvl = l.get("level") if l.get("level") in ("info", "warn", "error") else "info"
                    t = l.get("t")
                    lag = " (%.0fs ago)" % (time.time() - t / 1000.0) if isinstance(t, (int, float)) and time.time() - t / 1000.0 > 5 else ""
                    logs.log(lvl, "window %s: %s%s", cid, str(l.get("msg", ""))[:1500], lag)
                return self.send_json({"ok": True})
            if u.path == "/api/ui/answer":   # what a window did for an agent (engine/windows.py)
                req = self.read_json()
                if req.get("closed"):
                    windows.closed(req["closed"])
                    return self.send_json({"ok": True})
                asked = windows.question(req.get("id"))
                if asked is not None:             # an answer for the user has to come from the user's window
                    no = _user_only(self, asked.get("asker"))
                    if no:
                        windows.answer(req.get("id"), {"result": {"ok": False}, "error": None})
                        return self.send_json({"error": no}, 403)
                windows.answer(req.get("id"), {"result": req.get("result"), "error": req.get("error"), "elsewhere": bool(req.get("elsewhere"))})
                return self.send_json({"ok": True})
            if u.path == "/api/comments/sign":      # the user wrote (or approved) these words in this computer's window
                return self.send_json({"sigs": [comments.sign(x.get("id"), x.get("text")) for x in self.read_json().get("items") or []]})
            if u.path == "/api/comments/check":     # which of these were: [true, false, ...]
                return self.send_json({"here": [comments.written_here(x) for x in self.read_json().get("items") or []]})
            if u.path == "/api/comments/picture":
                try:
                    data = base64.b64decode(str(self.read_json().get("jpeg") or "").split(",", 1)[-1])
                    return self.send_json({"file": comments.store_picture(data, os.path.join(DOC_DIR, "_files"))})
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
            if u.path == "/api/ui/shot":
                req = self.read_json()
                with SHOT_LOCK:
                    r = SHOTS.get(req.get("id"))
                    if r:
                        data = req.get("png") or ""
                        r["png"] = base64.b64decode(data.split(",", 1)[-1]) if data else None
                        r["error"] = req.get("error")
                        r["elsewhere"], r["shows"] = bool(req.get("elsewhere")), req.get("shows")
                        r["event"].set()
                return self.send_json({"ok": True})
            if u.path == "/api/rename":
                if not rename_doc(q.get("from", [""])[0], q.get("to", [""])[0]):
                    return self.send_json({"error": "A document with that name already exists"}, 409)
                return self.send_json({"ok": True})
            if u.path == "/api/export":
                return self.export(self.read_json())
            if u.path.startswith("/api/p/"):
                return self.plugin_route("POST", u, q)
            return self.send_json({"error": "unknown endpoint"}, 404)
        except progress.Stopped:     # the user pressed Stop, or closed what asked for it
            return self.send_json({"error": "Stopped", "stopped": True}, 400)
        except UserError as e:       # the user can fix it: a plain message, no traceback, no error report
            return self.send_json({"error": str(e)}, 400)
        except Exception as e:
            traceback.print_exc()
            return self.send_json({"error": str(e)}, 500)

    def mcp(self):
        origin = self.headers.get("Origin")
        if origin and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", origin) and not remote.origin_allowed(self, origin):
            return self.send_json({"error": "forbidden origin"}, 403)   # DNS-rebinding guard
        try:
            msg = self.read_json()
        except ValueError:
            return self.send_json({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
        _CALL.who = _who(self)
        if not _CALL.who["session"] and isinstance(msg, dict) and msg.get("method") == "initialize":
            self._session = uuid.uuid4().hex       # the app sends it back with every call: that keeps its conversations apart
        out = [r for r in (mcp_handle(m) for m in msg) if r] if isinstance(msg, list) else mcp_handle(msg)
        if not out:
            self.send_response(202)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        return self.send_json(out)

    def gen_file(self, req):
        """The Generative Part result as a file: download it, keep it as an import for a Part Design, or open a slicer."""
        try:
            gen = gen_mod()
            V, T = gen.mesh_arrays(req.get("mesh") or {})
        except RuntimeError as e:
            return self.send_json({"error": str(e)}, 400)
        name = re.sub(r"[^\w\- ]", "_", req.get("name") or "Generative part").strip() or "Generative part"
        fmt = "3mf" if req.get("format") == "3mf" else "stl"
        data = gen.threemf_bytes(V, T, name) if fmt == "3mf" else gen.stl_bytes(V, T)
        action = req.get("action") or "download"
        if action == "store":     # a body for a Part Design: lighter, so it becomes a solid in seconds
            with ENGINE_LOCK:
                V, T = gen.reduced(V, T)
            return self.send_json(store_import(name + ".stl", gen.stl_bytes(V, T)))
        if action == "slicer":
            sl = next((x for x in find_slicers() if x["id"] == req.get("slicer")), None)
            if sl is None:
                return self.send_json({"error": "Slicer not found"}, 400)
            import subprocess
            folder = os.path.join(EXPORT_DIR, "slicer", time.strftime("%Y%m%d-%H%M%S"))
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, name + "." + fmt)
            with open(path, "wb") as fh:
                fh.write(data)
            subprocess.Popen([sl["exe"], path], cwd=folder, close_fds=True)
            return self.send_json({"ok": True, "slicer": sl["name"], "file": path})
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", 'attachment; filename="%s.%s"' % (name, fmt))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def export(self, req):
        if MOCK:
            return self.send_json({"error": "Export needs the FreeCAD engine"}, 400)
        fmt = req.get("format", "step").lower()
        if fmt in ("dxf", "svg", "flat"):     # flat pattern of a sheet metal / foam board part
            if plugins.service("sheetmetal") is None:
                return self.send_json({"error": "Flat patterns need the Sheet metal plugin, which is not loaded"}, 404)
            with ENGINE_LOCK:
                out = engine.flat_pattern(req.get("features", []), req.get("part"), "json" if fmt == "flat" else fmt,
                                          req.get("name") or "Flat pattern")
            if out is None:
                return self.send_json({"error": "Not a sheet metal part"}, 404)
            if fmt == "flat":
                return self.send_json(out)
            body = out.encode("utf-8")
            name = re.sub(r"[^\w\- ]", "_", req.get("name") or "part") + " flat." + fmt
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml" if fmt == "svg" else "application/dxf")
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        ext = {"step": ".step", "stl": ".stl", "3mf": ".3mf"}[fmt]
        fd, path = tempfile.mkstemp(suffix=ext)
        os.close(fd)
        try:
            if not geometry("export_part", req.get("features", []), req.get("part"), fmt, path, req.get("name") or "Part"):
                return self.send_json({"error": "Part not found"}, 404)
            with open(path, "rb") as fh:
                body = fh.read()
        finally:
            os.remove(path)
        name = re.sub(r"[^\w\- ]", "_", req.get("name") or "part") + ext
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if not MOCK:
    import geomjobs

    class _Shapes(geomjobs.ModelShapes):
        """here, other threads may be using the kernel"""
        host = HOST

        def studio(self, features):
            with ENGINE_LOCK:
                return super().studio(features)

        def locked(self, fn):
            with ENGINE_LOCK:
                return fn()
    plugins.provide_core("geometry", _Shapes())
else:
    plugins.provide_core("geometry", None)
plugins.provide_core("jobs", types.SimpleNamespace(start=start_stored_job))


def _apply_plugin_updates():
    """Plugin updates the user accepted are swapped in here, before the plugins load (engine/pluginupdates.py)."""
    import pluginupdates
    for pid, act, ok, msg in pluginupdates.apply_pending():
        if ok:
            logs.info("plugin %s: %s %s done", pid, act, msg)
        else:
            logs.warn("plugin %s: %s failed, kept as it was: %s", pid, act, msg)


try:
    _apply_plugin_updates()
except Exception:                           # never stop the engine over this: the plugins stay as they were
    logs.warn("plugin updates not applied:\n%s", traceback.format_exc())
plugins.load_all(ROOT)
if not MOCK:
    buildpool.setup(ROOT, DOC_DIR)
    builder.setup(ROOT, DOC_DIR)
    builder.LET_GO = _let_go
    engine.ELSEWHERE = builder
    meshjobs.setup(ROOT, DOC_DIR)
    savedmodels.setup(DOC_DIR, ENGINE_VERSION, os.path.dirname(os.path.abspath(__file__)),
                      sorted(p.path for p in plugins.PLUGINS.values() if p.loaded),
                      lambda t: not plugins.builder_tag(t).startswith("core"), logs.warn,
                      None if MOCK else engine.load_studio_features)


def main():
    if os.name == "nt":   # child tools (gmsh, ccx, OpenFOAM) must fail with an exit code, never a blocking error dialog
        try:
            import ctypes
            ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)
        except Exception:
            pass
    for attempt in range(40):    # a restarting dev engine may still hold the port for a moment
        try:
            srv = remote.make_server(ThreadingHTTPServer, Handler, PORT)   # geometry is serialised by ENGINE_LOCK
            break
        except OSError as e:
            if attempt == 39 or not (os.environ.get("GROMA_DEV") or os.environ.get("GROMA_RESTARTED")):
                logs.error("port %d is taken (%s): another engine is probably running", PORT, e)
                logs.stopped("could not open port %d" % PORT)
                raise
            time.sleep(0.25)
    srv.daemon_threads = True
    print("Groma engine (%s %s) on %s://%s:%d" % (ENGINE_NAME, ENGINE_VERSION, remote.SCHEME, remote.HOST, PORT), flush=True)
    if remote.ENABLED:
        print(remote.banner(PORT), flush=True)
    restore_sim_runs()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    plugins.emit("engine_started", port=PORT)
    threading.Thread(target=link_loop, daemon=True).start()
    if PORT == 8765 and not os.environ.get("GROMA_DEV") and not os.path.exists(os.path.join(ROOT, ".git")):
        # an installed copy: double-clicking a .groma file opens GromaCAD (once per install folder; a development
        # checkout never registers itself)
        def _assoc():
            try:
                import fileassoc
                fileassoc.ensure(ROOT)
            except Exception:
                traceback.print_exc()
        threading.Thread(target=_assoc, daemon=True).start()
    if PORT == 8765 and not os.environ.get("GROMA_DEV"):
        threading.Thread(target=update_loop, daemon=True).start()
    ENGINE_LOCK.watch()
    try:
        import signal
        signal.signal(signal.SIGTERM, lambda *a: (builder.stop(), buildpool.stop(), logs.exit_now("stopped by SIGTERM (killed by another program or the system)", 0)))
    except Exception:
        pass
    why = "Ctrl+C"
    next_beat = time.time() + 600
    try:
        while True:
            time.sleep(2)
            now = time.time()
            for cid, c in list(UI_CLIENTS.items()):     # a window that stopped polling: closed, reloading or asleep
                if now - c["seen"] > 15 and not c.get("gone"):
                    c["gone"] = True
                    logs.info("window %s stopped polling (closed, reloaded or asleep)", cid)
            if now > next_beat:                          # a heartbeat so a gap in the log means the engine was frozen or gone
                next_beat = now + 600
                logs.info("alive: memory %s MB, %d threads, %d windows, %d agent calls running, %d simulations running",
                          logs.rss_mb(), threading.active_count(), sum(1 for c in UI_CLIENTS.values() if not c.get("gone")),
                          BUSY[0], sum(1 for j in list(sim.JOBS.values()) if j.state == "running"))
            if BUSY[0] > 0 or any(j.state == "running" for j in list(sim.JOBS.values())):
                last_ping[0] = time.time()      # an agent call or a simulation is still working
            if IDLE_EXIT and not remote.ENABLED and time.time() - last_ping[0] > IDLE_SECONDS:
                why = "no Groma window or agent for %ds" % IDLE_SECONDS
                print("No Groma window or agent for %ds, stopping." % IDLE_SECONDS, flush=True)
                break
    except KeyboardInterrupt:
        pass
    flush_links(all_now=True)       # linked project files get the last save before the engine stops
    buildpool.stop()
    builder.stop()
    meshjobs.stop()
    logs.stopped(why)
    srv.shutdown()
    srv.server_close()


if __name__ == "__main__":     # run as a script by the launchers; importing the module (e.g. from a test) must not start the engine
    main()
