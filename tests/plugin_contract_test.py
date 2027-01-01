"""The line between the core and plugins, checked without FreeCAD or a browser:

    python tests/plugin_contract_test.py

- A third-party plugin made by scripts/new_plugin.py loads once it is allowed, works, and never before.
- Its names must start with its id; official and core names cannot be taken.
- Everything groma_sdk.py and plugin-sdk.js promise exists.
- The bundled plugins use only the plugin API, apart from the core modules listed in INTERNAL below. That list may
  get shorter, not longer: when a plugin needs something else from the core, add it to the SDK.
- The official catalogue (what a document needs when a plugin is missing) matches the plugins' manifests.
"""
import glob
import json
import os
import re
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [os.path.join(ROOT, "engine"), os.path.join(ROOT, "scripts")]
tmp = tempfile.mkdtemp(prefix="groma-contract-")
os.environ.update(GROMA_PLUGIN_HOME=tmp, GROMA_PLUGIN_DIR=os.path.join(tmp, "plugins"), GROMA_PLUGIN_UPDATES=os.path.join(tmp, "up"))
for k in ("GROMA_DEV", "GROMA_TRUST_PLUGINS", "GROMA_DISABLE_PLUGINS", "GROMA_BUNDLED_PLUGINS"):
    os.environ.pop(k, None)

import agent  # noqa: E402
import mock_engine  # noqa: E402
import new_plugin  # noqa: E402
import plugins  # noqa: E402
import sim  # noqa: E402

fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def load(**env):
    for k in ("GROMA_DEV", "GROMA_TRUST_PLUGINS"):
        os.environ.pop(k, None)
    os.environ.update(env)
    return {p.id: p for p in plugins.load_all(ROOT)}


# ---- a third-party plugin, from the generator
new_plugin.create("my-gears", "My gears", os.environ["GROMA_PLUGIN_DIR"])
feat = {"id": "F1", "type": "my-gears.block", "name": "Block 1", "size": 5}
check("not allowed: it does not run", not load()["my-gears"].loaded and "needs your OK" in plugins.PLUGINS["my-gears"].error)
check("the trust variable does nothing outside a development engine", not load(GROMA_TRUST_PLUGINS="my-gears")["my-gears"].loaded)
check("a development engine without it does not run it", not load(GROMA_DEV="1")["my-gears"].loaded)
got = load(GROMA_DEV="1", GROMA_TRUST_PLUGINS="my-gears")
g = got["my-gears"]
check("allowed: it loads", g.loaded and not g.official, g.error)
check("its feature builds", [p["id"] for p in mock_engine.regenerate([feat])["parts"]] == ["F1.0"])
check("its agent tool is offered", any(t["name"] == "my_gears_block" for t in agent.tool_list()))
check("its files are served", plugins.ui_file("my-gears", "guides/start.md") is not None)
check("load order is known", sorted(p.order for p in got.values() if p.loaded) == list(range(sum(p.loaded for p in got.values()))))
shutil.rmtree(os.path.join(os.environ["GROMA_PLUGIN_DIR"], "my-gears"))
load()
msg = mock_engine.regenerate([feat])["errors"].get("F1", "")
check("removed: the document still says which plugin it needs", "my-gears" in msg, msg)

# ---- names
info = plugins.PluginInfo(os.path.join(tmp, "x-y"), False)
api = plugins.Groma(info)


def refused(fn):
    try:
        fn()
    except plugins.PluginError:
        return True
    plugins._unregister("x-y")
    return False


for what, bad, good in (("feature", lambda: api.feature("gear", lambda c, f: None), lambda: api.feature("x-y.gear", lambda c, f: None)),
                        ("tab type", lambda: api.tab_kind("gearbox"), lambda: api.tab_kind("x-y.gearbox")),
                        ("service", lambda: api.provide("gears", 1), lambda: api.provide("x-y.gears", 1)),
                        ("agent tool", lambda: api.agent_tool("gear", "", {}, fn=print), lambda: api.agent_tool("x_y_gear", "", {}, fn=print))):
    check("third party: a short %s name is refused, its own is fine" % what, refused(bad) and not refused(good))
info.official = True
check("a core feature type cannot be taken", refused(lambda: api.feature("extrude", lambda c, f: None)))
check("a core tab type cannot be taken", refused(lambda: api.tab_kind("assembly")))
check("another plugin's tab type cannot be taken", refused(lambda: api.tab_kind("drawing")))
check("a core agent tool cannot be taken", refused(lambda: api.agent_tool(agent.TOOLS[0]["name"], "", {}, fn=print)))

# ---- background jobs
plugins.provide_core("jobs", type("Jobs", (), {"start": staticmethod(lambda kind, run, req, doc, tab: sim.start(kind, run, req))}))


def work(job, req):
    job.step("Half way", 0.5)
    return {"twice": req["n"] * 2}


job = api.start_job(work, {"n": 21})
for _ in range(100):
    if job.state != "running":
        break
    time.sleep(0.02)
check("a job runs and gives its result", job.state == "done" and job.kind == "x-y" and job.result == {"twice": 42}, (job.state, job.error))

# ---- what the SDK promises
import groma_sdk  # noqa: E402
for name, mod in groma_sdk.NAMES.items():
    if mod == "regen":      # needs FreeCAD: look at the source
        ok = re.search(r"^(def %s\(|%s = |class %s\b)" % (name, name, name), read(os.path.join(ROOT, "engine", "regen.py")), re.M)
    else:
        ok = getattr(groma_sdk, name, None) is not None
    check("groma_sdk.%s" % name, bool(ok))
js = os.path.join(ROOT, "ui", "js")
for names, mod in re.findall(r"^export \{ (.*?) \} from '\./(.*?)';", read(os.path.join(js, "plugin-sdk.js")), re.M):
    src = read(os.path.join(js, mod))
    missing = [n for n in names.split(", ") if not re.search(r"^export (async )?(function|const|let|class) %s\b" % n, src, re.M)]
    check("plugin-sdk.js: %s" % mod, not missing, missing)
a, b = (re.search(r"PLUGIN_API_VERSION = ['\"](.*?)['\"]", read(os.path.join(ROOT, p))).group(1) for p in ("engine/plugins.py", "ui/js/plugins.js"))
check("the engine and the window have the same plugin API version", a == b, (a, b))

# ---- core modules the bundled plugins still use directly (plugin -> modules)
INTERNAL = {
    "drawings": {"agent"},
    "generative": {"sim", "/js/simulation.js", "/js/viewport.js"},
    "libraries": {"/js/state.js", "/js/libitems.js", "/js/assembly.js"},
    "organic": {"meshfaces"},           # building solids from triangles; to the SDK when sculpting leaves its branch
    "sheetmetal": set(),
}
core = {os.path.basename(p)[:-3] for p in glob.glob(os.path.join(ROOT, "engine", "*.py"))} - {"groma_sdk"}
for d in sorted(glob.glob(os.path.join(ROOT, "plugins", "*", ""))):
    pid, used = os.path.basename(d.rstrip(os.sep)), set()
    for p in glob.glob(d + "engine/**/*.py", recursive=True):
        used |= {m for m in re.findall(r"^\s*(?:from|import) (\w+)", read(p), re.M) if m in core}
    for p in glob.glob(d + "ui/**/*.js", recursive=True):
        used |= {m for m in re.findall(r"""(?:from|import\()\s*['"](/js/[^'"]+)""", read(p)) if m != "/js/plugin-sdk.js"}
    check("%s uses only the plugin API" % pid, used <= INTERNAL.get(pid, set()), "add these to the SDK instead: %s" % (used - INTERNAL.get(pid, set())))
    check("%s: INTERNAL has nothing it no longer uses" % pid, INTERNAL.get(pid, set()) <= used, INTERNAL.get(pid, set()) - used)
    m = json.loads(read(d + "plugin.json"))
    c, prov = plugins.OFFICIAL_CATALOG.get(pid) or {}, m.get("provides") or {}
    check("%s: OFFICIAL_CATALOG matches its plugin.json" % pid, c.get("name") == m["name"]
          and all(sorted(c.get(k) or []) == sorted(prov.get(j) or []) for k, j in (("features", "features"), ("tabs", "tabs"), ("tools", "agent_tools"))), (c, prov))

shutil.rmtree(tmp, ignore_errors=True)
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
