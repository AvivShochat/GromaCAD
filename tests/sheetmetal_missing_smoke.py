"""GromaCAD without the Sheet metal plugin: a document with sheet metal features still opens, keeps every bit of them,
and says they need the Sheet metal plugin; agents are told which plugin the sheet metal tools need. Run it against an
engine started with no plugins/sheetmetal folder, e.g. GROMA_BUNDLED_PLUGINS=<an empty folder>, at GROMA_URL /
GROMA_PORT (mock or FreeCAD).

Usage: python tests/sheetmetal_missing_smoke.py [screenshot dir]     Exits 1 on a failed check or a page error.
The test document is "Sheet metal missing <time>"; move it to _to_delete/ afterwards.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Sheet metal missing %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def http(path, body=None):
    req = urllib.request.Request(URL + path, json.dumps(body).encode() if body is not None else None, {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        return json.load(e)


plist = http("api/plugins")
check("the Sheet metal plugin is not installed", not any(p["id"] == "sheetmetal" for p in plist.get("plugins", [])), plist)

sketch = {"id": "S1", "type": "sketch", "name": "Floor", "plane": "Top", "entities": [{"type": "rect", "p1": [0, 0], "p2": [160, 100]}]}
base = {"id": "FB", "type": "sheetBase", "name": "Base flange 1", "material": "foam", "foam": True, "thickness": 5, "radius": 0,
        "kFactor": 1, "foldStyle": "bfold", "depth": 30, "flip": False, "regions": [{"kind": "region", "sketch": "S1", "c": [80, 50, 0]}]}
flange = {"id": "FE", "type": "sheetFlange", "name": "Edge flange 1", "edges": [{"kind": "edge", "part": "FB.0", "c": [80, 100, 5]}],
          "length": 40, "angle": 90, "lengthType": "outside", "position": "edge", "flip": False, "startOffset": 0, "endOffset": 0, "relief": "rect"}
flat = {"id": "FP", "type": "flatPattern", "name": "Flat pattern 1", "parts": []}
box_sk = {"id": "S2", "type": "sketch", "name": "Block", "plane": "Top", "entities": [{"type": "rect", "p1": [200, 0], "p2": [220, 10]}]}
block = {"id": "E1", "type": "extrude", "name": "Extrude 1", "op": "new", "endType": "blind", "depth": 5,
         "regions": [{"kind": "region", "sketch": "S2", "c": [210, 5, 0]}]}
studio = {"id": "T1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {},
          "features": [box_sk, block, sketch, base, flange, flat]}
doc = {"format": "groma/1", "name": DOC, "activeTab": "T1", "versions": [], "tabs": [studio]}
r = http("api/doc?name=" + urllib.request.quote(DOC), doc)
check("document saved", r.get("ok"), r)

res = http("api/regen", {"features": studio["features"]})
check("the engine says which plugin the feature needs", res["errors"].get("FB") == "Needs the Sheet metal plugin, which is not installed", res["errors"])
check("features after it wait", res["errors"].get("FE", "").startswith("Not rebuilt") and res["errors"].get("FP", "").startswith("Not rebuilt"), res["errors"])
check("features before it still build", "E1" not in res["errors"] and len(res.get("parts", [])) == 1, (res["errors"], len(res.get("parts", []))))
r = http("api/agent/call", {"tool": "sheet_metal_base", "arguments": {"document": DOC, "sketch": "Floor"}})
check("agents are told the tools need the plugin", "needs the Sheet metal plugin" in (r.get("error") or ""), r)
tools = [t["name"] for t in http("api/agent/tools").get("tools", [])]
check("no sheet metal tools are listed", not any(t in tools for t in ("sheet_metal_base", "edge_flange", "fold", "export_flat_pattern")))

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("the app starts and opens the document", pg.evaluate("groma.app.docName") == DOC)
    for _ in range(40):
        if pg.evaluate("!!groma.app.results['T1']"):
            break
        pg.wait_for_timeout(250)
    check("the other part still builds", pg.evaluate("(groma.app.results['T1']?.parts || []).length") == 1)
    rows = pg.locator("#leftPanel .feature-list .error").count()
    check("the sheet metal features show red", rows >= 3, rows)
    tools = pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].map(b => b.dataset.tool)")
    check("no sheet metal tools", not any(t.startswith("tool.sheet") or t == "tool.flatPattern" for t in tools), tools)
    seq = pg.evaluate("import('/js/toolbar.js').then(m => m.TOOLSETS.partStudio.map(t => t === '|' ? '|' : t.group ? 'group' : t[0]))")
    check("no double separator where the group was", all(not (a == "|" and b2 == "|") for a, b2 in zip(seq, seq[1:])), seq)
    pg.evaluate("import('/js/dialogs.js').then(m => m.editFeature(groma.app.doc.tabs[0], 3))")
    pg.wait_for_timeout(500)
    check("its dialog does not open", pg.locator("#dialogHost .fdialog").count() == 0)
    check("a note says why", "Sheet metal plugin" in pg.locator("body").inner_text())
    pg.screenshot(path=os.path.join(OUT, "sheetmetal-missing-1.png"))
    pg.evaluate("import('./js/state.js').then(m => m.commit(d => { d.tabs[0].name = 'Part Design A'; }, { regen: false }))")
    pg.wait_for_timeout(2500)
    b.close()

saved = http("api/doc?name=" + urllib.request.quote(DOC))
t1 = (saved.get("tabs") or [{}])[0]
check("the window saved", t1.get("name") == "Part Design A")
# (sketches are upgraded to constraint sketches when the window opens them; every other feature is kept as it was)
kept = [f for f in t1.get("features", []) if f["type"] != "sketch"]
check("sheet metal features kept exactly", kept == [block, base, flange, flat], json.dumps(kept)[:300])

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
