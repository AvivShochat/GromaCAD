"""GromaCAD without the Generative plugin: a document with a Generative Part still opens, keeps its setup and its parts
Part Design, and says it needs the Generative plugin; agents are told which plugin the Generative Part tools need.
Run it against an engine started with no plugins/generative folder, e.g. GROMA_BUNDLED_PLUGINS=<an empty folder>, at
GROMA_URL / GROMA_PORT (mock or FreeCAD).

Usage: python tests/generative_missing_smoke.py [screenshot dir]     Exits 1 on a failed check or a page error.
The test document is "Generative missing <time>"; move it to _to_delete/ afterwards.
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
DOC = "Generative missing %d" % int(time.time())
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
check("the Generative plugin is not installed", not any(p["id"] == "generative" for p in plist.get("plugins", [])), plist)

gen = {"id": "TG", "type": "generative", "name": "Generative Part 1", "studio": "TP", "roles": {"E1.0": "design"},
       "loads": [{"id": "L1", "type": "fixed", "name": "", "faces": [{"kind": "face", "part": "E1.0", "c": [0, 5, 2.5], "n": [-1, 0, 0]}],
                  "value": 0, "direction": "normal"}],
       "material": "PLA", "targetMode": "fill", "fill": 30, "targetMass": None, "minThickness": 0, "resolution": "coarse",
       "keepHolesOpen": True, "clearLoadFaces": True, "level": 0.5}
parts = {"id": "TP", "type": "partStudio", "name": "Generative Part 1 (parts)", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {},
         "genOf": "TG", "features": [{"id": "E1", "type": "extrude", "name": "Extrude 1", "op": "new", "endType": "blind", "depth": 5,
                                      "regions": []}]}
doc = {"format": "groma/1", "name": DOC, "activeTab": "TG", "versions": [], "tabs": [
    {"id": "T1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": []},
    gen, parts]}
r = http("api/doc?name=" + urllib.request.quote(DOC), doc)
check("document saved", r.get("ok"), r)
r = http("api/agent/call", {"tool": "get_generative_part", "arguments": {"document": DOC}})
check("agents are told the tools need the plugin", "needs the Generative plugin" in (r.get("error") or ""), r)
tools = [t["name"] for t in http("api/agent/tools").get("tools", [])]
check("no Generative Part tools are listed", not any("generative" in t for t in tools))

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("the app starts and opens the document", pg.evaluate("groma.app.docName") == DOC)
    check("the Generative Part tab is the active one", pg.evaluate("groma.app.doc.activeTab") == "TG")
    txt = pg.locator("#leftPanel").inner_text()
    check("the tab says it needs the Generative plugin", "needs the Generative plugin" in txt, txt[:200])
    check("no Generative Part tools", not pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].some(b => b.dataset.tool.startsWith('gen.'))"))
    chips = pg.locator("#tabs .tab").all_inner_texts() if pg.locator("#tabs .tab").count() else []
    check("its parts Part Design still has no chip", not any("(parts)" in c for c in chips), chips)
    pg.screenshot(path=os.path.join(OUT, "generative-missing-1.png"))
    pg.locator("#addTabBtn").click()
    pg.wait_for_timeout(300)
    labels = pg.locator(".ctx .mi").all_inner_texts()
    check("no Create Generative Part in the + menu", not any("Generative" in l for l in labels), labels)
    pg.keyboard.press("Escape")
    pg.mouse.click(700, 450)
    pg.evaluate("groma.app.switchTab('T1')")
    pg.wait_for_timeout(500)
    pg.evaluate("import('./js/state.js').then(m => m.commit(d => { d.tabs[0].name = 'Part Design A'; }, { regen: false }))")
    pg.wait_for_timeout(2500)
    b.close()

saved = http("api/doc?name=" + urllib.request.quote(DOC))
tabs = {t["id"]: t for t in saved.get("tabs", [])}
check("the window saved", tabs.get("T1", {}).get("name") == "Part Design A")
check("the Generative Part is kept exactly", tabs.get("TG") == gen, json.dumps(tabs.get("TG"))[:300])
check("its parts Part Design is kept", tabs.get("TP", {}).get("genOf") == "TG" and tabs["TP"]["features"] == parts["features"])

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
