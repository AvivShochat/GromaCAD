"""GromaCAD without the Drawings plugin: a document with a Drawing tab still opens, keeps every bit of the drawing,
and says it needs the Drawings plugin; agents are told which plugin their drawing tools need. Run it against an
engine started with no plugins/drawings folder, e.g. GROMA_BUNDLED_PLUGINS=<an empty folder>, at GROMA_URL /
GROMA_PORT (mock or FreeCAD).

Usage: python tests/drawing_missing_smoke.py [screenshot dir]     Exits 1 on a failed check or a page error.
The test document is "Drawing missing <time>"; move it to _to_delete/ afterwards.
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
DOC = "Drawing missing %d" % int(time.time())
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
check("the Drawings plugin is not installed", not any(p["id"] == "drawings" for p in plist.get("plugins", [])), plist)

drawing = {"id": "T2", "type": "drawing", "name": "Drawing 1",
           "sheet": {"size": "A3", "orient": "landscape", "angle": "first", "scale": "auto", "decimals": 1},
           "title": {"title": "Plate", "number": "P-1", "author": "", "date": "", "material": "", "tolerance": "ISO 2768-m"},
           "views": [{"id": "Vb", "kind": "base", "source": {"tab": "T1"}, "orientation": "front"},
                     {"id": "Vp", "kind": "projected", "parent": "Vb", "pos": "below"}],
           "dims": [{"id": "D1", "view": "Vb", "kind": "h", "a": [-10.0, 0.0], "b": [10.0, 0.0], "t": [0.0, -5.0]}],
           "notes": [{"id": "N1", "text": "Break sharp edges", "at": [30, 250]}], "balloons": [], "partsList": {"show": False}}
doc = {"format": "groma/1", "name": DOC, "activeTab": "T2", "versions": [], "tabs": [
    {"id": "T1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {},
     "features": [{"id": "S1", "type": "sketch", "name": "Sketch 1", "plane": "Top",
                   "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]},
                  {"id": "E1", "type": "extrude", "name": "Extrude 1", "op": "new", "endType": "blind", "depth": 5,
                   "regions": [{"kind": "region", "sketch": "S1", "c": [10, 5, 0]}]}]},
    drawing]}
r = http("api/doc?name=" + urllib.request.quote(DOC), doc)
check("document saved", r.get("ok"), r)

r = http("api/agent/call", {"tool": "get_drawing", "arguments": {"document": DOC}})
check("agents are told the drawing tools need the plugin", "needs the Drawings plugin" in (r.get("error") or ""), r)
tools = [t["name"] for t in http("api/agent/tools").get("tools", [])]
check("no drawing tools are listed", not any("drawing" in t for t in tools), [t for t in tools if "drawing" in t])
r = http("api/p/drawings/render", {})
check("the drawing route is gone", not r.get("ok"), r)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "status of 404" not in m.text else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("the app starts and opens the document", pg.evaluate("groma.app.docName") == DOC)
    check("the Drawing tab is the active one", pg.evaluate("groma.app.doc.activeTab") == "T2")
    txt = pg.locator("#leftPanel").inner_text()
    check("the Drawing tab says it needs the Drawings plugin", "needs the Drawings plugin" in txt, txt[:200])
    check("no drawing tools", not pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].some(b => b.dataset.tool.startsWith('dw.'))"))
    check("no drawing sheet", not pg.evaluate("!!document.querySelector('#sheetHost:not([hidden])')"))
    for key in ("d", "Delete", "f", "Escape"):
        pg.keyboard.press(key)
    pg.wait_for_timeout(300)
    pg.screenshot(path=os.path.join(OUT, "drawing-missing-1-tab.png"))
    pg.locator("#addTabBtn").click()
    pg.wait_for_timeout(300)
    labels = pg.locator(".ctx .mi").all_inner_texts()
    check("no Create Drawing in the + menu", not any("Drawing" in l for l in labels), labels)
    pg.keyboard.press("Escape")
    pg.mouse.click(700, 450)
    pg.evaluate("groma.app.switchTab('T1')")
    for _ in range(40):
        if pg.evaluate("!!groma.app.results['T1']"):
            break
        pg.wait_for_timeout(250)
    check("the Part Design still builds", pg.evaluate("(groma.app.results['T1']?.parts || []).length") == 1)
    pg.evaluate("import('./js/state.js').then(m => m.commit(d => { d.tabs[0].name = 'Part Design A'; }, { regen: false }))")
    pg.wait_for_timeout(2500)
    b.close()

saved = http("api/doc?name=" + urllib.request.quote(DOC))
t2 = next((t for t in saved.get("tabs", []) if t["id"] == "T2"), None)
check("the window saved", saved.get("tabs", [{}])[0].get("name") == "Part Design A")
check("drawing tab kept exactly", t2 == drawing, json.dumps(t2)[:300])

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
