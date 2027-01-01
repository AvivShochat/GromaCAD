"""Frames end to end (the Frames plugin): the toolbar group, the Frame dialog with its profile picture, a corner changed
by its dot, the cut list window, and the agent tools. Needs an engine at GROMA_URL / GROMA_PORT (default 8765). With
--mock, where no beams can be built, only the toolbar, the dialog, the profiles and the cut list's arithmetic are checked.

Usage: python tests/frames_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Frames smoke <time>"; move it to _to_delete/ afterwards.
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
DOC = "Frames smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(name)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **args):
    return post("api/agent/call", {"tool": tool, "arguments": args})


REAL = json.load(urllib.request.urlopen(URL + "api/status")).get("engine") == "freecad"
print("engine:", "freecad" if REAL else "mock")
plist = json.load(urllib.request.urlopen(URL + "api/plugins"))
check("the Frames plugin is loaded", any(p["id"] == "frames" and p["loaded"] for p in plist["plugins"]), plist)
r = call("list_beam_profiles", kind="ibeam", size="IPE 100")
check("agent: one profile", r.get("ok") and r["result"]["kg_per_m"] == 8.104 and r["result"]["height"] == 100, r)
r = call("list_beam_profiles")
check("agent: every kind with its sizes", r.get("ok") and len(r["result"]["profiles"]) == 11 and all(k["sizes"] for k in r["result"]["profiles"]), r)
check("agent: unknown size is explained", "no size" in (call("list_beam_profiles", kind="shs", size="41x41x3").get("error") or ""))

assert call("create_document", name=DOC).get("ok")
call("create_sketch", document=DOC, plane="Top", name="Top frame", entities=[{"type": "polyline", "points": [[0, 0], [800, 0], [800, 500], [0, 500]], "closed": True}])
call("create_sketch", document=DOC, plane="Front", name="Legs", entities=[{"type": "line", "x1": 0, "y1": 0, "x2": 0, "y2": -600}, {"type": "line", "x1": 800, "y1": 0, "x2": 800, "y2": -600}])

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 950}, accept_downloads=True)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_function("window.groma && groma.app.docName === %s && Object.values(groma.app.results).some(r => r?.sketches?.length === 2)" % json.dumps(DOC), timeout=30000)
    pg.wait_for_timeout(500)
    check("toolbar button", pg.locator('#toolbar [data-tool="tool.beamFrame"]').count() == 1)
    pg.locator('#toolbar [data-tool="tool.beamFrame"]').click()
    pg.wait_for_selector(".fdialog .frame-section svg")
    D = "import('/js/dialogs.js').then(m => { const d = m.activeDialog(); %s })"
    sketches = pg.evaluate("groma.app.doc.tabs[0].features.map(f => [f.id, f.sketch.curves.map(c => c.id)])")
    sid, cids = sketches[0]
    pg.evaluate(D % ("d.acceptRef({ kind: 'skline', sketch: '%s', entity: '%s', key: 'l|%s|%s', label: 'Sketch line' })" % (sid, cids[0], sid, cids[0])))
    pg.locator(".frame-all").wait_for()
    check("offers the sketch's other lines", "3 lines" in pg.locator(".frame-all").inner_text(), pg.locator(".frame-all").inner_text())
    pg.locator(".frame-all").click()
    check("all four lines picked", pg.evaluate(D % "return d.f.path.length") == 4)
    check("the picture shows nine points and the weight", pg.locator(".frame-section .pt").count() == 9 and "3.303 kg" in pg.locator(".frame-facts").inner_text(), pg.locator(".frame-facts").inner_text())
    pg.locator('.frame-section .pt[data-a="bl"]').click()
    check("clicking a point moves the profile", pg.evaluate(D % "return d.f.anchor") == "bl")
    pg.wait_for_timeout(200)
    pg.locator('.frame-section .pt[data-a="mc"]').click()
    size = pg.locator(".fdialog .field", has_text="Size").locator("select")
    size.select_option("custom")
    check("a size of one's own starts from the last one", pg.evaluate(D % "return [d.f.b, d.f.t]") == [40, 3])
    pg.locator(".fdialog .field", has_text="Size").locator("select").select_option("50x50x3")
    if REAL:
        pg.wait_for_function("document.querySelector('.fdialog .fd-note:last-child')?.textContent.startsWith('4 beams')", timeout=20000)
        check("the dialog sums up", "2.8 m" in pg.locator(".fdialog .fd-note").last.inner_text(), pg.locator(".fdialog .fd-note").last.inner_text())
        dots = pg.evaluate("import('/js/viewport.js').then(m => m.vp.manips.filter(x => x.kind === 'dot').map(x => x.o))")
        check("a dot on each corner", len(dots) == 4, dots)
        pg.evaluate("import('/js/viewport.js').then(m => m.vp.manips.find(x => x.kind === 'dot' && x.o[0] > 700 && x.o[1] < 1).onClick())")
        sel = pg.locator(".frame-corner select")
        sel.select_option("run1")
        pg.wait_for_function("Object.values(groma.app.results).concat([groma.app.preview?.result]).length && document.querySelector('.fdialog')")
        pg.wait_for_timeout(1500)
        pg.screenshot(path=os.path.join(OUT, "frames-1-dialog.png"))
    pg.locator(".fdialog .fd-btn.ok").click()
    pg.wait_for_timeout(1500)
    f = pg.evaluate("groma.app.doc.tabs[0].features.at(-1)")
    check("the feature is in the document", f["type"] == "beamFrame" and f["size"] == "50x50x3" and len(f["path"]) == 4, f)
    if REAL:
        lens = pg.evaluate("groma.app.results[groma.app.doc.tabs[0].id].parts.map(p => p.info.beam.length)")
        check("one corner changed, the rest mitred", sorted(lens) == [550, 550, 800, 850], lens)
        pg.evaluate("document.activeElement?.blur()")
        r = call("add_frame", document=DOC, path="Legs", kind="shs", size="40x40x3", trim_to="all", name="Legs frame")
        check("agent adds a frame that ends on the other one", r.get("ok") and [x["length"] for x in r["result"]["beams"]] == [575, 575], r)
        r = call("get_cut_list", document=DOC)
        check("agent: cut list", r.get("ok") and sum(x["qty"] for x in r["result"]["rows"]) == 6 and all(k["barCount"] == 1 for k in r["result"]["totals"]), r)
        pg.wait_for_function("groma.app.results[groma.app.doc.tabs[0].id]?.parts?.length === 6", timeout=20000)
        pg.wait_for_timeout(800)
        pg.evaluate("import('/js/viewport.js').then(m => m.vp.fit())")
        pg.evaluate("import('/js/plugins.js').then(m => { m.PLUGIN_ACTIONS['frames.cutlist'](groma.app.doc.tabs[0]); })")
        pg.wait_for_selector(".cut-list table")
        text = pg.locator(".cut-list").inner_text()
        check("the cut list window", "575 mm" in text and "Bars to buy" in text and "1 × 6000 mm" in text, text)
        pg.screenshot(path=os.path.join(OUT, "frames-2-cutlist.png"))
        stock = pg.locator(".cl-opts input").first
        stock.fill("800")
        stock.press("Enter")
        pg.wait_for_function("document.querySelector('.cut-list').innerText.includes('longer than a 800 mm bar')", timeout=8000)
        check("Enter in a field keeps the window open", pg.locator(".cut-list").count() == 1)
        stock.fill("")
        stock.press("Enter")
        with pg.expect_download() as dl:
            pg.locator(".modal .mfoot button", has_text="Save as CSV").click()
        head = open(dl.value.path(), encoding="utf-8-sig").read()
        check("saved as CSV", head.startswith("Item,Profile,Standard") and "575" in head, head[:200])
        # an assembly counts every copy
        r = call("create_tab", document=DOC, type="assembly", name="Two")
        ps = call("get_document", document=DOC)["result"]
        for _ in range(2):
            call("add_instance", document=DOC, assembly="Two", part_studio=ps["part_studio"], part=ps["parts"][0]["name"])
        r = call("get_cut_list", document=DOC, assembly="Two")
        check("agent: an assembly counts every copy", r.get("ok") and [x["qty"] for x in r["result"]["rows"]] == [2], r)
    else:
        r = call("add_frame", document=DOC, path="Legs")
        check("mock engine: agents are told it needs FreeCAD", "needs the FreeCAD engine" in (r.get("error") or ""), r)
        beam = {"profile": "Flat bar 40 x 5", "kind": "flat", "material": "STEEL", "length": 1900, "angles": [0, 45], "volume": 1, "mass": 3, "shape": "a"}
        r = post("api/p/frames/cutlist", {"beams": [{"name": "=A", "qty": 7, "beam": beam}], "stock": 6000, "kerf": 3})
        k = r["totals"][0]
        check("cut list arithmetic", k["barCount"] == 3 and k["bars"][0]["count"] == 2 and k["bars"][0]["left"] == 294 and "'=A" in r["csv"] and ",,Steel" in r["csv"], r)
    pg.evaluate("import('/js/help.js').then(m => m.openGuide('frames'))")
    pg.wait_for_selector("#helpPanel.open h2")
    check("the guide opens", "Cut list" in pg.locator("#helpPanel").inner_text() and pg.locator("#helpPanel table tr").count() == 4)
    pg.wait_for_timeout(300)
    pg.screenshot(path=os.path.join(OUT, "frames-3-guide.png"))
    b.close()

call("create_document", name="Frames smoke end %d" % int(time.time()))      # other tests draw in the document used last
real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
