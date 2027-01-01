"""GromaCAD plugins: discovery, manifests, version checks and the registries plugins add to.

A plugin is a folder with a plugin.json manifest (docs/PLUGINS.md has the full contract):

    plugins/<id>/plugin.json      id, name, version, api, requires, provides, permissions
    plugins/<id>/engine/          optional Python package; its register(groma) is called at engine start
    plugins/<id>/ui/main.js       optional ES module; the window calls its activate(groma)
    plugins/<id>/ui/phone.js      optional ES module for the phone viewer (view only)
    plugins/<id>/icons/, guides/  optional files the plugin's UI can load

Plugins come from two places:
  - the app's own plugins/ folder (bundled with GromaCAD, official), and
  - the user plugins folder (<config dir>/plugins, or GROMA_PLUGIN_DIR): plugins other people made. None of their code
    runs before the user said yes to a warning about exactly these files (engine/userplugins.py). run_refusal() is the
    one place that decides.

`official` is set here from where the plugin was found; a manifest cannot claim it.

The core registers its own Part Design features through the same registry (regen.py), so the rebuild has one
way to find a feature's builder. The registries are plain module-level tables: the engine is one process.
"""
import importlib.util
import json
import os
import re
import sys
import threading
import traceback

PLUGIN_API_VERSION = "1.1.0"     # the plugin API, separate from the app version (see docs/PLUGINS.md > Versioning)

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
# ids that are the core's own prefixes for actions ("sk.line") or would read as the core
RESERVED_IDS = ("core", "groma", "gromacad", "tool", "view", "rotate", "toggle", "check", "project", "sk", "sim", "asm", "lib", "dw", "gen")
PERMISSIONS = ("network", "files", "processes")


class FeatureError(Exception):
    """A problem with a feature the user should see (shown red in the feature list). regen.py uses this class too."""


class PluginError(Exception):
    pass


# Tab types the core draws itself: no plugin may take them.
CORE_TAB_TYPES = ("partStudio", "assembly", "simulation")


# Part Design feature types the core builds itself (regen.Studio's f_<type> methods; tests check the two agree).
# The mock engine uses this list, since it cannot import regen.py without FreeCAD.
CORE_FEATURE_TYPES = (
    "sketch", "extrude", "revolve", "fillet", "chamfer", "plane", "shell", "mirror", "linearPattern", "circularPattern",
    "transform", "boolean", "sweep", "loft", "helix", "thicken", "offsetSurface", "fillSurface", "knit", "deleteFace",
    "trimSurface", "split", "hole", "draft", "rib", "custom", "import", "derived", "curvePoints", "projectCurve", "intersectCurve", "curvePattern",
    "sketchPattern", "fillPattern", "moveFace", "thread", "wrap",
)

# Official plugins and the feature types / tab kinds they provide, so a document can say which plugin it needs
# even when that plugin is not installed. (Later this comes from the official plugin index.)
OFFICIAL_CATALOG = {      # plugin id -> {"name": ..., "features": [...], "tabs": [...]}
    "libraries": {"name": "Libraries", "features": ["standard"], "tabs": ["library"]},
    "drawings": {"name": "Drawings", "features": [], "tabs": ["drawing"],
                 "tools": ["create_drawing", "get_drawing", "set_drawing_sheet", "add_drawing_view", "add_drawing_dimension",
                           "add_drawing_note", "add_balloons", "delete_drawing_item", "move_drawing_item", "export_drawing"]},
    "generative": {"name": "Generative", "features": [], "tabs": ["generative"],
                   "tools": ["create_generative_part", "set_generative_part", "add_generative_load", "run_generative_part",
                             "get_generative_part", "export_generative_part"]},
    "sheetmetal": {"name": "Sheet metal", "features": ["sheetBase", "sheetFlange", "sheetBend", "flatPattern"], "tabs": [],
                   "tools": ["sheet_metal_base", "edge_flange", "fold", "flat_pattern", "export_flat_pattern"]},
}

# ------------------------------------------------------------------ semantic versions and ranges

_VER = re.compile(r"^\s*v?(\d+)(?:\.(\d+|x|\*))?(?:\.(\d+|x|\*))?(?:-([0-9A-Za-z.-]+))?\s*$")


def parse_version(s):
    """'1.2.3' -> (1, 2, 3). Missing parts are 0. Pre-release tags are ignored for comparisons."""
    m = _VER.match(str(s or ""))
    if not m or any(p in ("x", "*") for p in m.groups()[1:3] if p):
        raise PluginError("not a version: %r" % s)
    return tuple(int(p or 0) for p in m.groups()[:3])


def _bump(v, part):
    return (v[0] + 1, 0, 0) if part == 0 else (v[0], v[1] + 1, 0) if part == 1 else (v[0], v[1], v[2] + 1)


def _comparators(rng):
    """A range string -> list of (op, version). Supports ^1.2, ~1.2, 1.x, *, =1.2.3, 1.2.3, >=1 <2 (space = and)."""
    rng = str(rng or "").strip()
    if rng in ("", "*", "x"):
        return []
    out = []
    for tok in rng.split():
        m = re.match(r"^(\^|~|>=|<=|>|<|=)?(.+)$", tok)
        op, rest = m.group(1) or "", m.group(2)
        vm = _VER.match(rest)
        if not vm:
            raise PluginError("not a version range: %r" % rng)
        major, minor, patch = vm.group(1), vm.group(2), vm.group(3)
        wild_minor = minor in (None, "x", "*")
        wild_patch = patch in (None, "x", "*")
        v = (int(major), 0 if wild_minor else int(minor), 0 if wild_patch else int(patch))
        if op == "^":                 # same major (for 0.x: same minor; for 0.0.x: that patch)
            if v[0] > 0 or wild_minor:
                upper = _bump(v, 0)
            elif v[1] > 0 or wild_patch:
                upper = _bump(v, 1)
            else:
                upper = _bump(v, 2)
            out += [(">=", v), ("<", upper)]
        elif op == "~":
            out += [(">=", v), ("<", _bump(v, 0) if wild_minor else _bump(v, 1))]
        elif op in ("", "="):
            if wild_minor:            # 1, 1.x
                out += [(">=", v), ("<", _bump(v, 0))]
            elif wild_patch:          # 1.2, 1.2.x
                out += [(">=", v), ("<", _bump(v, 1))]
            else:                     # 1.2.3
                out += [("=", v)]
        else:
            out += [(op, v)]
    return out


def satisfies(version, rng):
    v = parse_version(version)
    for op, w in _comparators(rng):
        ok = {"=": v == w, ">=": v >= w, ">": v > w, "<=": v <= w, "<": v < w}[op]
        if not ok:
            return False
    return True


def valid_range(rng):
    try:
        _comparators(rng)
        return True
    except PluginError:
        return False


# ------------------------------------------------------------------ registries

FEATURES = {}      # feature type -> {"build": fn(regen_ctx, f), "mock": fn or None, "plugin": id or None}
ROUTES = {}        # (plugin id, sub path) -> {"fn": fn(request), "methods": (...)}
AGENT_TOOLS = []   # same shape as agent.TOOLS entries, plus "plugin"
TAB_KINDS = {}     # tab type -> {"plugin": id, "label": ...}
HOOKS = {}         # event name -> [(plugin id, fn)]
SERVICES = {}      # name -> (plugin id, object): what a plugin offers the core and other plugins
PLUGINS = {}       # plugin id -> PluginInfo, in discovery order
LOCK = threading.Lock()
ENGINE_LOCK = None  # set by server.py: plugins take it for geometry work (groma.engine_lock)
ENGINE_INFO = {"mock": False, "name": None}   # set by server.py
_ROOT = [None]


def register_core_features(cls):
    """regen.Studio's f_<type> methods are the core's feature builders: register each one (unbound method = fn(ctx, f))."""
    for name in dir(cls):
        if name.startswith("f_") and callable(getattr(cls, name)):
            FEATURES.setdefault(name[2:], {"build": getattr(cls, name), "mock": None, "plugin": None})


def feature_builder(ftype):
    e = FEATURES.get(ftype)
    return e and e["build"]


def builder_tag(ftype):
    """Who builds a feature type, for the rebuild caches: "core", "<plugin>@<version>" or "missing". A cached result is
    only reused while the same code would build it again."""
    e = FEATURES.get(ftype)
    if e is None:
        return "core" if ftype in ("variable", "configuration") else "missing"
    p = PLUGINS.get(e["plugin"]) if e["plugin"] else None
    return "%s@%s" % (p.id, p.version) if p else "core"


def feature_entry(ftype):
    return FEATURES.get(ftype)


def known_feature(ftype):
    """True when something can build this feature type (the core or a loaded plugin)."""
    return ftype in CORE_FEATURE_TYPES or ftype in ("variable", "configuration") or ftype in FEATURES


def missing_feature_message(ftype):
    """Why a feature type has no builder: which plugin it needs, as far as we can tell."""
    for p in PLUGINS.values():
        if ftype in (p.provides.get("features") or []):
            why = p.status_text()
            return "Needs the %s plugin (%s)" % (p.name, why)
    for pid, c in OFFICIAL_CATALOG.items():
        if ftype in c.get("features", ()):
            return "Needs the %s plugin, which is not installed" % c["name"]
    if "." in str(ftype):                    # third-party names start with the plugin's id (Groma.own_name)
        return "Needs the “%s” plugin, which is not installed" % ftype.split(".", 1)[0]
    return "Unsupported feature type: %s (it may need a plugin that is not installed)" % ftype


def missing_tool_message(name):
    """Why an agent tool is not there, when an official plugin that is not loaded provides it; else None."""
    for p in PLUGINS.values():
        if name in (p.provides.get("agent_tools") or []):
            return "%s needs the %s plugin (%s)" % (name, p.name, p.status_text())
    for pid, c in OFFICIAL_CATALOG.items():
        if name in c.get("tools", ()):
            return "%s needs the %s plugin, which is not installed" % (name, c["name"])
    return None


def emit(event, **kw):
    """Call every plugin hook for an event. A failing hook is logged and never stops the engine."""
    for pid, fn in list(HOOKS.get(event, ())):
        try:
            fn(**kw)
        except Exception:
            _log("error", "plugin %s: %s hook failed:\n%s", pid, event, traceback.format_exc().rstrip())


def service(name):
    """An object the core (provide_core) or a loaded plugin (groma.provide) offers under this name, else None."""
    e = SERVICES.get(name)
    if not e:
        return None
    return e[1] if e[0] is None or (PLUGINS.get(e[0]) and PLUGINS[e[0]].loaded) else None


def provide_core(name, obj):
    """The core offers something to plugins: "geometry" (rebuild Part Designs, place shapes, hold the engine lock)."""
    SERVICES[name] = (None, obj)


def agent_tools():
    return [t for t in AGENT_TOOLS if PLUGINS.get(t["plugin"]) and PLUGINS[t["plugin"]].loaded]


def route(plugin_id, sub):
    return ROUTES.get((plugin_id, sub.strip("/")))


def _log(level, msg, *args):
    try:
        import logs
        logs.log(level, msg, *args)
    except Exception:
        print(msg % args if args else msg, file=sys.stderr)


def _unregister(pid):
    for k in [k for k, v in FEATURES.items() if v["plugin"] == pid]:
        del FEATURES[k]
    for k in [k for k in ROUTES if k[0] == pid]:
        del ROUTES[k]
    AGENT_TOOLS[:] = [t for t in AGENT_TOOLS if t["plugin"] != pid]
    for k in [k for k, v in TAB_KINDS.items() if v["plugin"] == pid]:
        del TAB_KINDS[k]
    for ev in HOOKS:
        HOOKS[ev] = [h for h in HOOKS[ev] if h[0] != pid]
    for k in [k for k, v in SERVICES.items() if v[0] == pid]:
        del SERVICES[k]


# ------------------------------------------------------------------ the API a plugin's register(groma) gets

class Request:
    """What a plugin route handler gets: method, sub path, query (dict of lists), json() for the body."""

    def __init__(self, handler, method, sub, query):
        self.handler, self.method, self.path, self.query = handler, method, sub, query
        self._body = None

    def arg(self, name, default=None):
        v = self.query.get(name)
        return v[0] if v else default

    def json(self):
        if self._body is None:
            self._body = self.handler.read_json() if self.method == "POST" else {}
        return self._body


class Response:
    """Return one from a route for something other than JSON (a file, SVG ...)."""

    def __init__(self, body, content_type="application/octet-stream", status=200, headers=None):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.content_type, self.status, self.headers = content_type, status, headers or {}


class Groma:
    """The object passed to a plugin's register(groma). Everything a plugin adds goes through it, so it can be
    removed again (when register() fails, or when the plugin is turned off)."""
    FeatureError = FeatureError
    Response = Response
    api_version = PLUGIN_API_VERSION

    def __init__(self, info):
        self.plugin = info
        self.id = info.id

    def own_name(self, name, what, sep="."):
        """Names saved in documents (feature and tab types) or shared by everyone (services, agent tools) must not clash
        with another plugin's or with one the core adds later. Official plugins use short names; every other plugin's
        start with its own id: "gears.spur" (agent tools: "gears_spur"). A document then also says what it needs."""
        pre = (self.id.replace("-", "_") if sep == "_" else self.id) + sep
        if not self.plugin.official and not (name.startswith(pre) and len(name) > len(pre)):
            raise PluginError("%s %r must start with %r (the plugin's id)" % (what, name, pre))
        return name

    # -- Part Design features
    def feature(self, ftype, build=None, mock=None):
        """Register the builder of a feature type: build(ctx, f) where ctx is the rebuild (regen.Studio: add_part,
        resolve_face, ...) and f the feature dict. mock(ctx, f) is an optional stand-in for the mock engine.
        Usable as a decorator: @groma.feature("gear")."""
        self.own_name(ftype, "feature type")

        def deco(fn):
            if ftype in CORE_FEATURE_TYPES or ftype in ("variable", "configuration"):
                raise PluginError("feature type %r belongs to the core" % ftype)
            if ftype in FEATURES and FEATURES[ftype]["plugin"] != self.id:
                raise PluginError("feature type %r is already provided by %s" % (ftype, FEATURES[ftype]["plugin"] or "the core"))
            FEATURES[ftype] = {"build": fn, "mock": mock, "plugin": self.id}
            return fn
        return deco(build) if build else deco

    # -- HTTP routes, served at /api/p/<plugin id>/<path>
    def route(self, path, fn=None, methods=("GET", "POST")):
        def deco(f):
            ROUTES[(self.id, path.strip("/"))] = {"fn": f, "methods": tuple(m.upper() for m in methods)}
            return f
        return deco(fn) if fn else deco

    # -- AI agent tools (MCP and /api/agent/call): fn(host, args) like the core's tools in agent.py
    def agent_tool(self, name, description, props, required=(), fn=None):
        self.own_name(name, "agent tool", "_")

        def deco(f):
            core = getattr(sys.modules.get("agent"), "TOOLS", ())
            if any(t["name"] == name for t in list(AGENT_TOOLS) + list(core)):
                raise PluginError("agent tool %r is already registered" % name)
            AGENT_TOOLS.append({"name": name, "description": description, "plugin": self.id, "fn": f,
                                "inputSchema": {"type": "object", "properties": dict(props), "required": list(required)}})
            return f
        return deco(fn) if fn else deco

    # -- tab kinds this plugin adds (their UI comes from ui/main.js)
    def tab_kind(self, kind, label=None):
        self.own_name(kind, "tab type")
        if kind in CORE_TAB_TYPES or (kind in TAB_KINDS and TAB_KINDS[kind]["plugin"] != self.id):
            raise PluginError("tab type %r is already provided by %s" % (kind, (TAB_KINDS.get(kind) or {}).get("plugin") or "the core"))
        TAB_KINDS[kind] = {"plugin": self.id, "label": label or kind}

    # -- events: "engine_started", "doc_saved" (name, doc)
    def on(self, event, fn=None):
        def deco(f):
            HOOKS.setdefault(event, []).append((self.id, f))
            return f
        return deco(fn) if fn else deco

    # -- something the core or other plugins can use: plugins.service(name)
    def provide(self, name, obj):
        self.own_name(name, "service")
        if name in SERVICES and SERVICES[name][0] != self.id:
            raise PluginError("service %r is already provided by %s" % (name, SERVICES[name][0]))
        SERVICES[name] = (self.id, obj)

    def service(self, name):
        """What the core or another plugin provides under this name (None when nothing does)."""
        return service(name)

    # -- long work: run(job, req) in the background, with progress and Cancel
    def start_job(self, run, req=None, doc=None, tab=None, kind=None):
        """Start run(job, req) on a thread and return the job at once; a route usually returns job.status(). In run, call
        job.step("Meshing", 0.3) often: it reports progress and stops the run when the user cancelled. What run returns
        (JSON) is the result. With doc and tab (document name, tab id) it is stored beside the document, so it is there
        after a restart. The window follows it with groma.job(id, onStatus)."""
        jobs = service("jobs")
        if jobs is None:
            raise PluginError("background jobs need the GromaCAD engine")
        return jobs.start(kind or self.id, run, {} if req is None else req, doc, tab)

    @property
    def mock(self):
        """True when the engine runs without FreeCAD (server.py --mock): build nothing that needs it."""
        return bool(ENGINE_INFO.get("mock"))

    @property
    def engine_lock(self):
        """Hold it for any geometry work outside a feature build (OpenCASCADE is not thread-safe)."""
        return ENGINE_LOCK

    @property
    def data_dir(self):
        """A folder of the plugin's own for settings and caches (created on first use)."""
        d = os.path.join(_user_base(), "plugin-data", self.id)
        os.makedirs(d, exist_ok=True)
        return d

    def log(self, msg, *args, level="info"):
        _log(level, "plugin %s: " % self.id + msg, *args)


# ------------------------------------------------------------------ discovery and loading

class PluginInfo:
    def __init__(self, path, official):
        self.path = path
        self.official = official
        self.id = os.path.basename(path)
        self.name = self.id
        self.version = "0.0.0"
        self.api = ""
        self.description = ""
        self.requires = {}
        self.provides = {}
        self.permissions = []
        self.author = ""
        self.homepage = ""          # https address, or ""
        self.updates = ""           # https address of its update file (third party: engine/userplugins.py), or ""
        self.needs_ok = None        # "new" | "changed": waits for the user's OK
        self.duplicate = False      # another plugin with this id was found first
        self.enabled = True
        self.loaded = False
        self.error = None
        self.module = None
        self.stopped = None         # why GromaCAD turned it off by itself
        self.order = None           # place in the load order: a plugin comes after the ones it requires
        self.source = "bundled" if official else "user"     # bundled | update (an official update) | user

    def ui_url(self, name):
        """The address of the plugin's ui/<name>, or None when it has none or is not loaded."""
        return "/plugins/%s/ui/%s" % (self.id, name) if self.loaded and os.path.isfile(os.path.join(self.path, "ui", name)) else None

    def status_text(self):
        if self.loaded:
            return "loaded"
        if not self.enabled:
            return self.stopped or "turned off"
        return self.error or "not loaded"

    def as_json(self):
        return {"id": self.id, "name": self.name, "version": self.version, "api": self.api, "description": self.description,
                "official": self.official, "enabled": self.enabled, "loaded": self.loaded, "error": self.error,
                "requires": self.requires, "provides": self.provides, "permissions": self.permissions, "source": self.source,
                "order": self.order, "author": self.author, "homepage": self.homepage, "updates": self.updates,
                "needs_ok": self.needs_ok, "stopped": self.stopped,
                "ui": self.ui_url("main.js"), "phone": self.ui_url("phone.js")}


def _user_base():
    import hostos
    return os.environ.get("GROMA_PLUGIN_HOME") or hostos.config_dir()


def user_dir():
    return os.environ.get("GROMA_PLUGIN_DIR") or os.path.join(_user_base(), "plugins")


def bundled_dir(root=None):
    return os.environ.get("GROMA_BUNDLED_PLUGINS") or os.path.join(root or _ROOT[0] or "", "plugins")


def restore_bundled(root=None):
    """Copies of GromaCAD from before plugins (v0.28, v0.29-dev.1 and .2) update themselves with a list of folders that
    has no plugins folder, so the update leaves it out. The app zip carries the plugins once more inside engine/
    (bundled-plugins.zip, made by make_package.py); put them in place when the folder is missing."""
    root = root or _ROOT[0]
    if not root or os.environ.get("GROMA_BUNDLED_PLUGINS"):
        return False
    dst, src = os.path.join(root, "plugins"), os.path.join(root, "engine", "bundled-plugins.zip")
    if os.path.exists(dst) or not os.path.isfile(src):
        return False
    import shutil
    import zipfile
    tmp = dst + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    with zipfile.ZipFile(src) as z:
        z.extractall(tmp)
    os.rename(tmp, dst)
    return True


def _disabled_ids():
    """Plugins the user turned off: <config>/plugins.json {"disabled": [...]}, plus GROMA_DISABLE_PLUGINS=a,b."""
    out = set(x.strip() for x in os.environ.get("GROMA_DISABLE_PLUGINS", "").split(",") if x.strip())
    try:
        with open(os.path.join(_user_base(), "plugins.json"), encoding="utf-8") as fh:
            out |= set(json.load(fh).get("disabled") or [])
    except (OSError, ValueError, AttributeError):
        pass
    return out


def _stopped():
    """{id: why} of the plugins GromaCAD turned off by itself."""
    try:
        with open(os.path.join(_user_base(), "plugins.json"), encoding="utf-8") as fh:
            return dict(json.load(fh).get("stopped") or {})
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def read_manifest(info):
    """Fill a PluginInfo from its plugin.json; raises PluginError with a reason a person can act on."""
    try:
        with open(os.path.join(info.path, "plugin.json"), encoding="utf-8") as fh:
            m = json.load(fh)
    except ValueError as e:
        raise PluginError("plugin.json is not valid JSON: %s" % e)
    if not isinstance(m, dict):
        raise PluginError("plugin.json must be an object")
    pid = m.get("id")
    if not isinstance(pid, str) or not ID_RE.match(pid):
        raise PluginError("bad id %r (lowercase letters, digits and '-', 2-40 characters)" % pid)
    if pid in RESERVED_IDS:
        raise PluginError("the id %r is reserved; pick another" % pid)
    if pid != os.path.basename(info.path):
        raise PluginError("id %r does not match its folder name %r" % (pid, os.path.basename(info.path)))
    info.id = pid
    info.name = str(m.get("name") or pid)
    info.description = str(m.get("description") or "")
    try:
        parse_version(m.get("version"))
    except PluginError:
        raise PluginError("bad version %r (use semantic versions like 1.0.0)" % m.get("version"))
    info.version = str(m["version"])
    if not m.get("api") or not valid_range(m.get("api")):
        raise PluginError("bad api range %r (for example \"^1.0\")" % m.get("api"))
    info.api = str(m["api"])
    req = m.get("requires") or {}
    if not isinstance(req, dict) or not all(isinstance(k, str) and valid_range(v) for k, v in req.items()):
        raise PluginError("requires must map plugin ids to version ranges")
    info.requires = req
    prov = m.get("provides") or {}
    if not isinstance(prov, dict):
        raise PluginError("provides must be an object")
    info.provides = prov
    perms = m.get("permissions") or []
    if not isinstance(perms, list) or any(p not in PERMISSIONS for p in perms):
        raise PluginError("permissions must be a list of %s" % ", ".join(PERMISSIONS))
    info.permissions = perms
    info.author = str(m.get("author") or "")
    for k in ("homepage", "updates"):
        v = m.get(k) or ""
        if not isinstance(v, str) or (v and not v.startswith("https://") and not (os.environ.get("GROMA_DEV") and v.startswith("http://127.0.0.1:"))):
            raise PluginError("%s must be an https:// address" % k)
        setattr(info, k, v)
    return m


def updates_dir():
    """Official plugin updates installed from the signed plugin index (engine/pluginupdates.py)."""
    return os.environ.get("GROMA_PLUGIN_UPDATES") or os.path.join(_user_base(), "plugin-updates")


def _scan(base, official, source):
    out = []
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return out
    for name in names:
        path = os.path.join(base, name)
        if name.startswith(".") or not os.path.isfile(os.path.join(path, "plugin.json")):
            continue
        info = PluginInfo(path, official)
        info.source = source
        try:
            read_manifest(info)
        except PluginError as e:
            info.error = "bad manifest: %s" % e
        except OSError as e:
            info.error = "cannot read plugin.json: %s" % e
        out.append(info)
    return out


def discover(root=None):
    """Find every plugin and read its manifest. Nothing runs here. Bundled (official) plugins first, then the user's.
    An installed official update (updates_dir()) takes the bundled copy's place when it is newer and fits this
    GromaCAD's plugin API; otherwise the bundled copy is used (and the update is noted in info.update_skipped)."""
    found = _scan(bundled_dir(root), True, "bundled")
    by_id = {i.id: n for n, i in enumerate(found)}
    for up in _scan(updates_dir(), True, "update"):
        n = by_id.get(up.id)
        cur = found[n] if n is not None else None
        fits = not up.error and satisfies(PLUGIN_API_VERSION, up.api)
        if cur is None:
            if fits:
                by_id[up.id] = len(found)
                found.append(up)
        elif fits and (cur.error or parse_version(up.version) > parse_version(cur.version)):
            up.bundled_version = cur.version
            found[n] = up
        else:
            cur.update_skipped = "%s %s (%s)" % (up.id, up.version, up.error or (
                "needs plugin API %s" % up.api if not fits else "not newer than the bundled %s" % cur.version))
    return found + _scan(user_dir(), False, "user")


def run_refusal(info):
    """Why a plugin that is otherwise fine may not run, or None when it may. Every plugin passes through here before any
    of its code runs. One that is not official needs the user's stored OK for its present files (engine/userplugins.py); a
    development engine (GROMA_DEV=1) also runs the ids in GROMA_TRUST_PLUGINS=a,b, so a plugin can be worked on."""
    if info.official:
        return None
    if os.environ.get("GROMA_DEV") and info.id in [x.strip() for x in os.environ.get("GROMA_TRUST_PLUGINS", "").split(",")]:
        return None
    import userplugins
    return userplugins.refusal(info)


# A third-party plugin that hangs or crashes the engine while loading would keep GromaCAD from ever starting again. While
# one loads, a note on disk names it; an engine that finds the note at its start turns that plugin off. Only the engine
# itself does this (ENGINE_INFO["port"]), not its helper processes; two engines never share a port.
def _loading_note():
    port = ENGINE_INFO.get("port")
    return port and os.path.join(_user_base(), "plugin-installs", "loading-%s" % port)


def _note_loading(pid):
    path = _loading_note()
    if not path:
        return
    try:
        if pid:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(pid)
        else:
            os.remove(path)
    except OSError:
        pass


def _stop_unfinished():
    """Turn off the plugin the last start of this engine never got past."""
    path = _loading_note()
    try:
        with open(path or "", encoding="utf-8") as fh:
            pid = fh.read().strip()
    except OSError:
        return
    _note_loading(None)
    if ID_RE.match(pid):
        import userplugins
        userplugins.stop_plugin(pid, "turned off, because GromaCAD did not get past it the last time it started")


def _import_engine(info):
    pkg = os.path.join(info.path, "engine")
    init = os.path.join(pkg, "__init__.py")
    if not os.path.isfile(init):
        return None
    modname = "groma_plugin_" + info.id.replace("-", "_")
    spec = importlib.util.spec_from_file_location(modname, init, submodule_search_locations=[pkg])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[modname] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        sys.modules.pop(modname, None)
        raise
    return mod


def load_all(root=None):
    """Discover and load plugins. Safe to call once at engine start; returns the PluginInfo list."""
    with LOCK:
        if root:
            _ROOT[0] = root
        for pid in list(PLUGINS):
            _unregister(pid)
        PLUGINS.clear()
        try:
            restore_bundled(root)
        except Exception as e:  # noqa: BLE001   start without them rather than not at all
            print("plugins: could not restore the bundled plugins: %s" % e, flush=True)
        try:
            _stop_unfinished()
        except OSError as e:
            _log("warn", "could not turn off the plugin that stopped the last start: %s", e)
        disabled, stopped = _disabled_ids(), _stopped()
        infos = discover(root)
        for info in infos:
            if info.id in PLUGINS:
                info.error = "another plugin with the id %r was found first (%s)" % (info.id, PLUGINS[info.id].path)
                info.enabled = False
                info.duplicate = True
                PLUGINS.setdefault("%s@%s" % (info.id, len(PLUGINS)), info)
                continue
            PLUGINS[info.id] = info
            if info.id in disabled:
                info.enabled = False
                info.stopped = stopped.get(info.id)
            if info.error:
                continue
            if not satisfies(PLUGIN_API_VERSION, info.api):
                info.error = "needs plugin API %s; this GromaCAD has %s" % (info.api, PLUGIN_API_VERSION)
            else:
                info.error = run_refusal(info)
        # load in dependency order: a plugin loads once everything it requires has loaded
        pending = [p for p in PLUGINS.values() if not p.error and p.enabled]
        progress = True
        while pending and progress:
            progress = False
            for info in list(pending):
                deps = info.requires
                missing = [d for d in deps if d not in PLUGINS or not PLUGINS[d].enabled or PLUGINS[d].error]
                if missing:
                    info.error = "needs the plugin%s %s" % ("s" if len(missing) > 1 else "", ", ".join(missing))
                    pending.remove(info)
                    progress = True
                    continue
                bad = [d for d in deps if not satisfies(PLUGINS[d].version, deps[d])]
                if bad:
                    info.error = "needs %s" % ", ".join("%s %s (installed: %s)" % (d, deps[d], PLUGINS[d].version) for d in bad)
                    pending.remove(info)
                    progress = True
                    continue
                if not all(PLUGINS[d].loaded for d in deps):
                    continue
                pending.remove(info)
                progress = True
                _load_one(info)
        for info in pending:
            info.error = "its required plugins form a loop"
        for info in PLUGINS.values():
            if info.error:
                _log("warn", "plugin %s %s not loaded: %s", info.id, info.version, info.error)
            elif info.loaded:
                _log("info", "plugin %s %s loaded (%s)", info.id, info.version, "official" if info.official else "third party")
        return list(PLUGINS.values())


def _load_one(info):
    if not info.official:
        _note_loading(info.id)
    try:
        mod = _import_engine(info)
        info.module = mod
        if mod is not None and hasattr(mod, "register"):
            mod.register(Groma(info))
        info.order = sum(1 for p in PLUGINS.values() if p.loaded)
        info.loaded = True
    except (Exception, SystemExit) as e:     # nothing a plugin does while loading may stop the engine
        _unregister(info.id)
        info.error = "failed to load: %s: %s" % (type(e).__name__, e)
        _log("warn", "plugin %s failed to load (a plugin problem, not a GromaCAD error):\n%s", info.id, traceback.format_exc().rstrip())
    finally:
        if not info.official:
            _note_loading(None)


def installed():
    return [p.as_json() for p in PLUGINS.values()]


def official_catalog():
    return [dict(c, id=pid) for pid, c in OFFICIAL_CATALOG.items()]


def ui_file(plugin_id, sub):
    """Absolute path of a plugin's UI / icon / guide file, or None (only loaded plugins serve files)."""
    info = PLUGINS.get(plugin_id)
    if not info or not info.loaded:
        return None
    top = sub.split("/", 1)[0]
    if top not in ("ui", "icons", "guides"):
        return None
    base = os.path.normpath(os.path.join(info.path, top))
    full = os.path.normpath(os.path.join(info.path, sub))
    if not (full == base or full.startswith(base + os.sep)) or not os.path.isfile(full):
        return None
    return full
