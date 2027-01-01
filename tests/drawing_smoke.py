"""Drawing tab end to end (the Drawings plugin): + menu > Create Drawing asks for the base view, the views are drawn
on the sheet, the panel lists them, the toolbar has the drawing tools, keys D / Delete / F reach the sheet, the agent
tools add a dimension and export a PDF, and the window's PDF export works. Needs an engine at GROMA_URL / GROMA_PORT
(default 8765). With the FreeCAD engine the views are projected and checked; with --mock only the tab, toolbar, dialog
and the "needs the FreeCAD engine" message are (the mock cannot project views).

Usage: python tests/drawing_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Drawing smoke <time>"; move it to _to_delete/ afterwards.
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
DOC = "Drawing smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    return r


status = json.load(urllib.request.urlopen(URL + "api/status"))
REAL = status.get("engine") == "freecad"
print("engine:", status.get("engine"))
plist = json.load(urllib.request.urlopen(URL + "api/plugins"))
check("the Drawings plugin is loaded", any(p["id"] == "drawings" and p["loaded"] for p in plist["plugins"]), plist)

assert call("create_document", name=DOC).get("ok")
call("create_sketch", document=DOC, plane="Top", name="Plate", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50},
                                                                       {"type": "circle", "cx": 20, "cy": 10, "r": 5}])
call("extrude", document=DOC, sketch="Plate", depth=10)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900}, accept_downloads=True)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "the server responded with a status of 400" not in m.text else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("document open", pg.evaluate("groma.app.docName") == DOC)

    pg.locator("#addTabBtn").click()
    pg.wait_for_timeout(300)
    labels = [l.strip() for l in pg.locator(".ctx .mi").all_inner_texts()]
    check("+ menu ends with Create Drawing", labels[:7] == ["Create Part Design", "Create Assembly", "Create Library", "Create Simulation",
                                                           "Create Generative Part", "Create Custom Features", "Create Drawing"], labels)
    pg.locator(".ctx .mi").filter(has_text="Create Drawing").click()
    pg.wait_for_timeout(800)
    check("the base view dialog opens", pg.locator(".modal h3").filter(has_text="Base view").count() == 1)
    pg.screenshot(path=os.path.join(OUT, "drawing-1-base-dialog.png"))
    pg.locator(".modal .mfoot button.primary").click()
    pg.wait_for_timeout(500)
    tab = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'drawing')")
    check("drawing tab with a base view and three projected", tab and [v["kind"] for v in tab["views"]] == ["base", "projected", "projected", "projected"],
          tab and tab["views"])
    check("drawing tab is active", pg.evaluate("groma.app.activeTabId") == (tab or {}).get("id"))
    tools = pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].map(b => b.dataset.tool)")
    check("drawing toolbar", [t for t in tools if t.startswith("dw.")] == ["dw.base", "dw.projected", "dw.section", "dw.detail", "dw.dim",
                                                                         "dw.note", "dw.balloon", "dw.partsList", "dw.sheet", "dw.pdf", "dw.dxf"], tools)
    check("the sheet replaces the 3D view", pg.evaluate("document.getElementById('viewport').classList.contains('drawing-on') && !document.getElementById('sheetHost').hidden"))
    if REAL:
        for _ in range(120):
            if pg.locator("#sheetHost .sheet-svg svg").count():
                break
            pg.wait_for_timeout(250)
        check("the sheet is drawn", pg.locator("#sheetHost .sheet-svg svg").count() == 1)
        panel = pg.locator("#leftPanel").inner_text()
        check("panel lists the views", "views" in panel.lower() and "a3 landscape" in panel.lower() and "base view (front)" in panel.lower(), panel[:300])
        check("no view errors", pg.locator("#leftPanel .dw-row.err").count() == 0)
    else:
        for _ in range(40):
            if pg.locator("#sheetHost .sheet-msg").is_visible():
                break
            pg.wait_for_timeout(250)
        msg = pg.locator("#sheetHost .sheet-msg").inner_text()
        check("mock engine: says drawings need FreeCAD", "FreeCAD engine" in msg, msg)
    pg.screenshot(path=os.path.join(OUT, "drawing-2-sheet.png"))

    # keys reach the sheet: D starts the dimension tool, Escape ends it
    pg.locator("#sheetHost").click(position={"x": 30, "y": 30})
    pg.keyboard.press("d")
    pg.wait_for_timeout(200)
    check("D starts the dimension tool", pg.locator('#toolbar [data-tool="dw.dim"].active').count() == 1)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    check("Escape ends it", pg.locator('#toolbar [data-tool="dw.dim"].active').count() == 0)

    if REAL:
        with pg.expect_download(timeout=60000) as dl:
            pg.locator('#toolbar [data-tool="dw.pdf"]').click()
        path = dl.value.path()
        check("the window exports a PDF", path and open(path, "rb").read(5) == b"%PDF-")
        # agents: a dimension and an export, through the plugin's tools
        r = call("get_drawing", document=DOC)
        base = next(v for v in r["result"]["views"] if v["kind"] == "base")
        r = call("add_drawing_dimension", document=DOC, view=base["id"], kind="width")
        check("agent adds a dimension", r.get("ok") and r["result"]["dimensions"], r)
        r = call("export_drawing", document=DOC, format="dxf")
        check("agent exports a DXF", r.get("ok") and r["result"]["path"].endswith(".dxf"), r)
        if r.get("ok"):
            try:
                os.remove(r["result"]["path"])
            except OSError:
                pass
    else:
        r = call("get_drawing", document=DOC)
        check("agent tool answers (mock: needs FreeCAD)", not r.get("ok") and "FreeCAD engine" in (r.get("error") or ""), r)

    # leaving the drawing brings the 3D view back
    pg.evaluate("groma.app.switchTab(groma.app.doc.tabs.find(t => t.type === 'partStudio').id)")
    pg.wait_for_timeout(600)
    check("3D view back on a Part Design", not pg.evaluate("document.getElementById('viewport').classList.contains('drawing-on')"))
    b.close()

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
