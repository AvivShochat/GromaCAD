"""Plugin host tests without FreeCAD: versions, manifests, loading, refusing, and documents with unknown features.

    python tests/plugins_test.py

Uses the fixture plugins in tests/fixtures/plugins (hello: works, future: needs plugin API 2, broken: fails in
register) and a temporary user plugin folder. Runs the mock engine's rebuild in-process.
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIX = os.path.join(HERE, "fixtures", "plugins")
sys.path.insert(0, os.path.join(ROOT, "engine"))

tmp = tempfile.mkdtemp(prefix="groma-plugins-test-")
os.environ["GROMA_BUNDLED_PLUGINS"] = FIX
os.environ["GROMA_PLUGIN_HOME"] = tmp
os.environ["GROMA_PLUGIN_DIR"] = os.path.join(tmp, "plugins")

import plugins  # noqa: E402
import mock_engine  # noqa: E402

failures = []


def check(name, cond, detail=""):
    print(("ok   " if cond else "FAIL ") + name + (("  " + str(detail)) if detail and not cond else ""))
    if not cond:
        failures.append(name)


# ---- versions and ranges
for v, r, want in [("1.0.0", "^1.0", True), ("1.4.2", "^1.0", True), ("2.0.0", "^1.0", False), ("0.9.9", "^1.0", False),
                   ("0.3.1", "^0.3", True), ("0.4.0", "^0.3", False), ("1.2.9", "~1.2", True), ("1.3.0", "~1.2", False),
                   ("1.7.0", "1.x", True), ("1.0.0", ">=1.0 <2", True), ("2.0.0", ">=1.0 <2", False), ("1.2.3", "1.2.3", True),
                   ("1.2.4", "1.2.3", False), ("9.9.9", "*", True)]:
    check("satisfies(%s, %s) is %s" % (v, r, want), plugins.satisfies(v, r) == want)
check("a bad range is refused", not plugins.valid_range("soon"))

# ---- a user (third party) plugin: listed, not run without the user's OK (tests/user_plugins_test.py has the rest)
os.makedirs(os.path.join(tmp, "plugins", "outsider", "engine"))
with open(os.path.join(tmp, "plugins", "outsider", "plugin.json"), "w") as fh:
    json.dump({"id": "outsider", "name": "Outsider", "version": "1.0.0", "api": "^1.0", "provides": {"features": ["outsiderThing"]}}, fh)
with open(os.path.join(tmp, "plugins", "outsider", "engine", "__init__.py"), "w") as fh:
    fh.write("raise SystemExit('third-party code must not run without the user's OK')\n")
os.makedirs(os.path.join(tmp, "plugins", "Bad_Name"))
with open(os.path.join(tmp, "plugins", "Bad_Name", "plugin.json"), "w") as fh:
    json.dump({"id": "Bad_Name", "version": "1", "api": "^1.0"}, fh)

infos = {p.id: p for p in plugins.load_all(ROOT)}
check("hello loads", infos["hello"].loaded and not infos["hello"].error, infos["hello"].error)
check("hello is official (bundled)", infos["hello"].official)
check("future is refused for its api range", not infos["future"].loaded and "needs plugin API ^2.0" in (infos["future"].error or ""),
      infos["future"].error)
check("broken records its load error", not infos["broken"].loaded and "deliberate failure" in (infos["broken"].error or ""))
check("broken's half-made registrations are removed", plugins.feature_builder("brokenThing") is None)
check("a user plugin is listed, not official, not run", "outsider" in infos and not infos["outsider"].official
      and not infos["outsider"].loaded and "needs your OK" in (infos["outsider"].error or ""), infos.get("outsider") and infos["outsider"].error)
check("a bad manifest is reported", "bad id" in (infos.get("Bad_Name").error or "") if "Bad_Name" in infos else False)
check("plugin feature registered", plugins.feature_builder("helloBlock") is not None)
check("plugin route registered", plugins.route("hello", "ping") is not None)
check("plugin agent tool registered", any(t["name"] == "hello_block" for t in plugins.agent_tools()))
listed = {p["id"]: p for p in plugins.installed()}
check("/api/plugins shape", set(["id", "name", "version", "api", "official", "enabled", "loaded", "error", "ui"]) <= set(listed["hello"]))
check("ui path only for loaded plugins", listed["hello"]["ui"] == "/plugins/hello/ui/main.js" and listed["future"]["ui"] is None)
check("plugin files stay inside the plugin", plugins.ui_file("hello", "ui/../plugin.json") is None
      and plugins.ui_file("hello", "ui/main.js") is not None and plugins.ui_file("future", "plugin.json") is None)

# ---- turning a plugin off
os.environ["GROMA_DISABLE_PLUGINS"] = "hello"
infos = {p.id: p for p in plugins.load_all(ROOT)}
check("a turned-off plugin does not load", not infos["hello"].loaded and not infos["hello"].enabled)
check("its feature is gone", plugins.feature_builder("helloBlock") is None)

# ---- a document with a feature whose plugin is off: loads, keeps data, says what it needs, later features wait
doc = [{"id": "F1", "type": "helloBlock", "name": "Block 1", "size": 5, "extra": {"keep": [1, 2, 3]}},
       {"id": "F2", "type": "variable", "name": "x", "value": "3"},
       {"id": "F3", "type": "mysteryThing", "name": "Mystery"}]
before = json.dumps(doc, sort_keys=True)
res = mock_engine.regenerate(doc)
check("missing plugin named in the error", "Needs the Hello (test plugin) plugin" in res["errors"].get("F1", ""), res["errors"])
check("later features are not rebuilt", res["errors"].get("F3", "").startswith("Not rebuilt: “Block 1” above needs"), res["errors"])
check("the feature data is untouched", json.dumps(doc, sort_keys=True) == before)
res = mock_engine.regenerate([{"id": "A", "type": "mysteryThing", "name": "Mystery"}])
check("an unknown type with no known plugin", "may need a plugin" in res["errors"]["A"], res["errors"])

# ---- and with it on, the mock stand-in builds
del os.environ["GROMA_DISABLE_PLUGINS"]
plugins.load_all(ROOT)
res = mock_engine.regenerate(doc[:1])
check("plugin feature builds in the mock engine", [p["id"] for p in res["parts"]] == ["F1.1"] and not res["errors"], res["errors"])
res = mock_engine.regenerate([dict(doc[0], size=0)])
check("plugin FeatureError reaches the feature", res["errors"].get("F1") == "Size must be greater than zero", res["errors"])

shutil.rmtree(tmp, ignore_errors=True)
print("\n%d failed" % len(failures) if failures else "\nall passed")
sys.exit(1 if failures else 0)
