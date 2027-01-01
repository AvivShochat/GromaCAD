"""An AI agent adds a feature GromaCAD does not have: the Custom features plugin against a running engine.

    python tests/custom_features_agent.py            GROMA_URL or GROMA_PORT pick the engine (default port 8765)

With the FreeCAD engine: a general feature is accepted, used, changed and looked at step by step; one-off shapes, dead
inputs, hidden builds and pasted tables are refused. With --mock only what needs no geometry is checked.
It saves and removes one feature in the engine's collection ("Agent test wedge").
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("GROMA_URL") or "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765")
web = urllib.request.build_opener(urllib.request.ProxyHandler({}))
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  (%s)" % (info,)))
    if not ok:
        fails.append(name)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(web.open(req, timeout=180))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **a):
    """(result, error)"""
    r = post("api/agent/call", {"tool": tool, "arguments": a})
    return r.get("result"), r.get("error")


REAL = json.load(web.open(URL + "api/status"))["engine"] == "freecad"
DOC = "Custom features %d" % int(time.time())
call("create_document", name=DOC)

WEDGE = '''feature "Agent test wedge" icon part {
    w: length "Width" = 20 mm, min 1
    h: length "Height" = 10 mm, min 1
    cut_corner: boolean "Cut a corner"
    size: length "Corner size" = 3 mm, min 0.1, shown if cut_corner == true
    build {
        let pr = profile(front).polygon([vec(0, 0), vec(w, 0), vec(0, h)])
        step("Side view", pr)
        let part = new_part(extrude(pr, 8 mm), "Wedge")
        step("Wedge")
        if cut_corner { subtract(part, box(size, 100 mm, size, at: top)) }
        step("Corner")
    }
}'''


def refused(name, code, text, **a):
    r, e = call("create_custom_feature", document=DOC, code=code, description="x", **a)
    check("refused: " + name, r is None and text in (e or ""), e or r)


r, e = call("get_feature_language", document=DOC)
check("the language comes with the airfoil generator as example", "step(" in r["language"] and "Airfoil wing" in r["example"], e)
r, e = call("list_custom_features", document=DOC)
check("examples are listed with their inputs", any(f["feature"] == "Airfoil wing" and len(f["inputs"]) > 8 for f in r["features"]), e)
refused("code with an error, naming the line", WEDGE.replace("let pr", "let front"), "Line 7")
refused("a shape without inputs", 'feature "One airfoil" { build { new_part(box(1, 2, 3)) } }', "only ever make one shape")
refused("a pasted table of points", WEDGE.replace("let pr", "let t = [" + ", ".join(map(str, range(60))) + "]\n let pr"), "table of fixed numbers")
if REAL:
    refused("a build without steps", "\n".join(x for x in WEDGE.split("\n") if "step(" not in x), "step(")
    refused("an input that does nothing", WEDGE.replace("    h: length", "    idle: length \"Idle\" = 5 mm\n    h: length"), "change nothing in the model: idle")
    refused("a feature that changes nothing", 'feature "Nothing" { a: length "A" = 5 mm\n build { let b = box(a, a, a)\n step("Box", b) } }', "changes nothing")
    refused("a required selection without test_values", 'feature "Hole" { f: face "Face"\n r: length "R" = 2 mm\n build { subtract(f.part, cylinder(f.center, -f.normal, r, 5)) \n step("Hole") } }', "test_values for f")
r, e = call("create_custom_feature", document=DOC, code=WEDGE, description="A wedge.")
check("a general feature is accepted", r is not None, e)
if REAL and r:
    check("every input was tried, also the one that is hidden at first", sorted(r["inputs_checked"]) == ["cut_corner", "h", "size", "w"], r)
    check("its build steps are known", r["build_steps"] == ["Side view", "Wedge", "Corner"], r)
doc = json.load(web.open(URL + "api/doc?name=" + urllib.request.quote(DOC)))
doc = doc.get("doc", doc)
tab = next((t for t in doc["tabs"] if t["type"] == "customFeatures"), None)
check("its code is in a tab, in the Custom features folder", tab and tab["code"] == WEDGE and tab.get("folder") in [f["id"] for f in doc["folders"] if f["name"] == "Custom features"])
saved = json.load(web.open(URL + "api/p/custom-features/saved"))["features"]
check("it is saved for all documents", any(x["name"] == "Agent test wedge" and not x["example"] for x in saved))
r, e = call("add_custom_feature", document=DOC, feature="Agent test wedge", values={"w": 30, "Height": "1in"}, name="Ramp")
check("it can be used", r is not None, e)
if REAL and r:
    v = r["parts"][0]["volume_mm3"]
    check("with the values given, units too", abs(v - 30 * 25.4 / 2 * 8) < 1e-3, v)
    r, e = call("update_feature", document=DOC, feature="Ramp", changes={"p_w": 10})
    check("its inputs can be changed later", r and abs(r["parts"][0]["volume_mm3"] - 10 * 25.4 / 2 * 8) < 1e-3, e or r)
    r, e = call("get_custom_feature", document=DOC, feature="Ramp", step="Side view")
    s = r["build_steps"][0]
    check("one step can be looked at: the outline, no solid yet", s["shapes_shown"] == 1 and s["shows"][0]["volume_mm3"] == 0, e or r["build_steps"])
    r, e = call("create_custom_feature", document=DOC, code=WEDGE.replace("8 mm", "16 mm"), description="A wider wedge.")
    check("written again: the uses in the document follow", r and r.get("updated_features") == ["Ramp"] and not r.get("now_failing"), e or r)
    r, e = call("get_document", document=DOC)
    check("and the model has the new shape", abs(r["parts"][0]["volume_mm3"] - 10 * 25.4 / 2 * 16) < 1e-3, r["parts"])
    other = DOC + " b"
    call("create_document", name=other)
    r, e = call("create_custom_feature", document=other, code=WEDGE.replace("8 mm", "5 mm"), description="Another wedge.")
    check("another document can't write over the saved one unasked", r is None and "replace" in e, e or r)
    r, e = call("add_custom_feature", document=other, feature="Agent test wedge")
    check("but it can use it", r is not None, e)
    r, e = call("add_custom_feature", document=other, feature="Airfoil wing", values={"camber": 4, "span": 200, "place": "Right"})
    check("the airfoil generator works for an agent", r is not None and len(r["parts"]) == 2, e)
    r, e = call("add_custom_feature", document=other, feature="Bolt circle", values={"target": {"part": "Wedge", "face": "bottom"}, "pitch": 5, "hole": 1, "count": 3})
    check("a feature can be used on a picked face", r is not None, e)
    for n in ("airfoil-wing", "spring", "bolt-circle"):      # the examples keep the rules the agents have to keep
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins", "custom-features", "examples", n + ".groma-script"), encoding="utf-8").read()
        tv = {"test_values": {"target": {"part": "Wedge", "face": "bottom"}, "pitch": 5, "hole": 1}} if n == "bolt-circle" else {}
        r, e = call("create_custom_feature", document=other, code=src, description="x", save_for_all_documents=False, **tv)
        check("the example %s passes the same checks" % n, r is not None and not r.get("inputs_not_checked"), e or r)
r, e = call("remove_saved_feature", document=DOC, feature="Agent test wedge")
check("a saved feature can be removed", r is not None, e)
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
