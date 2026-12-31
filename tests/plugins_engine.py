"""Plugin features in the real rebuild (regen.py), with the fixture plugins. Run with FreeCAD's Python:
    <FreeCAD python> tests/plugins_engine.py
Checks that every core feature goes through the registry, that the list the mock engine uses (plugins.CORE_FEATURE_TYPES)
matches regen.Studio, that a plugin feature builds real geometry, and that a missing plugin's feature keeps the rest
of the document from rebuilding on a wrong model without losing anything."""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
tmp = tempfile.mkdtemp(prefix="groma-plugins-engine-")
os.environ["GROMA_BUNDLED_PLUGINS"] = os.path.join(HERE, "fixtures", "plugins")
os.environ["GROMA_PLUGIN_HOME"] = tmp
os.environ["GROMA_PLUGIN_DIR"] = os.path.join(tmp, "plugins")
import FreeCAD  # noqa: F401,E402
import plugins  # noqa: E402
import regen  # noqa: E402

fails = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info and not cond else ""))
    if not cond:
        fails.append(name)


core = sorted(n[2:] for n in dir(regen.Studio) if n.startswith("f_"))
check("CORE_FEATURE_TYPES matches regen.Studio", sorted(plugins.CORE_FEATURE_TYPES) == core,
      set(core) ^ set(plugins.CORE_FEATURE_TYPES))
check("every core feature is in the registry", all(plugins.feature_builder(t) for t in core))
check("FeatureError is one class", regen.FeatureError is plugins.FeatureError)

plugins.load_all(os.path.join(HERE, ".."))
check("hello loaded", plugins.PLUGINS["hello"].loaded, plugins.PLUGINS["hello"].error)

SK = {"id": "S", "type": "sketch", "plane": "Top", "name": "Sketch 1", "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]}
EX = {"id": "E", "type": "extrude", "name": "Extrude 1", "op": "new", "endType": "blind", "depth": 5,
      "regions": [{"kind": "region", "sketch": "S", "c": [10, 5, 0]}]}
HB = {"id": "H", "type": "helloBlock", "name": "Hello 1", "size": 4}

res = regen.regenerate([SK, EX, HB])
ids = [p["id"] for p in res["parts"]]
check("core and plugin features build together", ids == ["E.0", "H.1"] and not res["errors"], (ids, res["errors"]))
st = regen.Studio([HB]).run()
check("the plugin's box is 4 mm", abs(st.parts["H.1"].Volume - 64) < 1e-6)
res = regen.regenerate([dict(HB, size=-1)])
check("a plugin FeatureError shows on the feature", res["errors"].get("H") == "Size must be greater than zero", res["errors"])

# turn the plugin off: the feature reports it, later features wait, earlier ones still build
os.environ["GROMA_DISABLE_PLUGINS"] = "hello"
plugins.load_all()
doc = [SK, HB, EX]
before = json.dumps(doc, sort_keys=True)
res = regen.regenerate(doc)
check("needs the plugin", "Needs the Hello (test plugin) plugin (turned off)" == res["errors"].get("H"), res["errors"])
check("later features are not rebuilt", res["errors"].get("E", "").startswith("Not rebuilt: “Hello 1” above"), res["errors"])
check("earlier features still build", any(s["id"] == "S" for s in res["sketches"]))
check("the document data is untouched", json.dumps(doc, sort_keys=True) == before)
res = regen.regenerate([SK, EX, dict(HB, suppressed=True)])
check("a suppressed missing feature blocks nothing", not res["errors"] and [p["id"] for p in res["parts"]] == ["E.0"], res["errors"])
del os.environ["GROMA_DISABLE_PLUGINS"]
plugins.load_all()
res = regen.regenerate(doc)
check("back on, everything builds", not res["errors"], res["errors"])

print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
