"""GromaCAD without the Libraries plugin: a document with standard parts still opens, keeps every bit of its data,
and says it needs the Libraries plugin. Run it against an engine started with no plugins/libraries folder, e.g.
GROMA_BUNDLED_PLUGINS=<an empty folder>, at GROMA_URL / GROMA_PORT (mock or FreeCAD).

Usage: python tests/library_missing_smoke.py [screenshot dir]     Exits 1 on a failed check or a page error.
The test document is "Library missing <time>"; move it to _to_delete/ afterwards.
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
DOC = "Library missing %d" % int(time.time())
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
check("the Libraries plugin is not installed", not any(p["id"] == "libraries" for p in plist.get("plugins", [])), plist)

screw = {"id": "Fs", "type": "standard", "kind": "socket_screw", "name": "Socket head cap screw", "size": "M4", "length": 16}
item = {"id": "Lscrew", "type": "partStudio", "lib": True, "name": "Socket head cap screw", "category": "Screws",
        "features": [screw], "rollback": None, "partNames": {}, "partColors": {}, "hidden": {},
        "params": [{"key": "size", "label": "Size", "type": "choice", "default": "M4", "options": ["M3", "M4", "M5"]},
                   {"key": "length", "label": "Length", "type": "number", "default": 16, "unit": "mm", "min": 1}]}
doc = {"format": "groma/1", "name": DOC, "activeTab": "T1", "versions": [], "tabs": [
    {"id": "T1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {},
     "features": [{"id": "S1", "type": "sketch", "name": "Sketch 1", "plane": "Top",
                   "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]},
                  {"id": "E1", "type": "extrude", "name": "Extrude 1", "op": "new", "endType": "blind", "depth": 5,
                   "regions": [{"kind": "region", "sketch": "S1", "c": [10, 5, 0]}]}]},
    {"id": "T2", "type": "library", "name": "Library", "items": [item]},
    {"id": "T3", "type": "assembly", "name": "Assembly 1", "mates": [],
     "instances": [{"id": "I1", "studio": "Lscrew@length=16;size=M5", "part": "Fs.0", "name": "Socket head cap screw <1>",
                    "placement": {"t": [0, 0, 0], "r": [0, 0, 0]}, "fixed": True}]}]}
r = http("api/doc?name=" + urllib.request.quote(DOC), doc)
check("document saved", r.get("ok"), r)

res = http("api/regen", {"features": [screw]})
check("the engine says which plugin the feature needs", res["errors"].get("Fs") == "Needs the Libraries plugin, which is not installed", res["errors"])
res = http("api/regen", {"features": [screw, doc["tabs"][0]["features"][0]]})
check("features after it wait", res["errors"].get("S1", "").startswith("Not rebuilt"), res["errors"])
r = http("api/agent/call", {"tool": "create_library_item", "arguments": {"document": DOC, "standard": "socket_screw"}})
check("agents are told the plugin is missing", "Libraries plugin" in (r.get("error") or ""), r)
r = http("api/agent/call", {"tool": "list_library", "arguments": {"document": DOC}})
check("list_library still lists the items", r.get("ok") and "Socket head cap screw" in json.dumps(r), r)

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
    check("the Part Design still builds", pg.evaluate("(groma.app.results['T1']?.parts || []).length") == 1)
    pg.evaluate("groma.app.switchTab('T2')")
    pg.wait_for_timeout(800)
    txt = pg.locator("#leftPanel").inner_text()
    check("the Library tab says it needs the Libraries plugin", "needs the Libraries plugin" in txt, txt[:200])
    check("no library tools", not pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].some(b => b.dataset.tool.startsWith('lib.'))"))
    pg.screenshot(path=os.path.join(OUT, "library-missing-1-tab.png"))
    pg.locator("#addTabBtn").click()
    pg.wait_for_timeout(300)
    labels = pg.locator(".ctx .mi").all_inner_texts()
    check("no Create Library in the + menu", not any("Library" in l for l in labels), labels)
    pg.keyboard.press("Escape")
    pg.mouse.click(700, 450)
    pg.evaluate("groma.app.switchTab('T3')")
    pg.wait_for_timeout(1500)
    err = pg.evaluate("Object.values(groma.app.results['Lscrew@length=16;size=M5']?.errors || {})[0] || ''")
    check("the instance's model says what it needs", "Libraries plugin" in err, err)
    pg.screenshot(path=os.path.join(OUT, "library-missing-2-assembly.png"))
    # make an edit elsewhere so the window saves, then compare
    pg.evaluate("groma.app.switchTab('T1')")
    pg.evaluate("import('./js/state.js').then(m => m.commit(d => { d.tabs[0].name = 'Part Design A'; }, { regen: false }))")
    pg.wait_for_timeout(2500)
    b.close()

saved = http("api/doc?name=" + urllib.request.quote(DOC))
t2 = next((t for t in saved.get("tabs", []) if t["id"] == "T2"), None)
t3 = next((t for t in saved.get("tabs", []) if t["id"] == "T3"), None)
check("the window saved", saved.get("tabs", [{}])[0].get("name") == "Part Design A")
check("library tab and items kept exactly", t2 == doc["tabs"][1], json.dumps(t2)[:300])
check("assembly instance kept exactly", t3 and t3["instances"] == doc["tabs"][2]["instances"], t3)

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
