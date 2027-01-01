"""Sheet metal end to end (the Sheet metal plugin): the toolbar group sits where it always did, the Base flange
dialog opens with its Sheet metal / Foam board choice, the agent tools build a foam board tray, the part menu offers
the flat pattern, which opens as a 1:1 preview, and agents export the template. Needs an engine at GROMA_URL /
GROMA_PORT (default 8765). With --mock only the toolbar, dialog and the "needs the FreeCAD engine" answer are checked.

Usage: python tests/sheetmetal_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Sheet metal smoke <time>"; move it to _to_delete/ afterwards.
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
DOC = "Sheet metal smoke %d" % int(time.time())
SHEET_TOOLS = ["tool.sheetBase", "tool.sheetFlange", "tool.sheetBend", "tool.flatPattern"]
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        return json.load(e)


status = json.load(urllib.request.urlopen(URL + "api/status"))
REAL = status.get("engine") == "freecad"
print("engine:", status.get("engine"))
plist = json.load(urllib.request.urlopen(URL + "api/plugins"))
check("the Sheet metal plugin is loaded", any(p["id"] == "sheetmetal" and p["loaded"] for p in plist["plugins"]), plist)

assert call("create_document", name=DOC).get("ok")
call("create_sketch", document=DOC, plane="Top", name="Floor", entities=[{"type": "rect", "x": 0, "y": 0, "w": 160, "h": 100}])
r = call("sheet_metal_base", document=DOC, sketch="Floor", material="foam")
if REAL:
    check("agent adds a base flange", r.get("ok"), r)
    r = call("edge_flange", document=DOC, edges=[[80, 100, 5], [80, 0, 5]], length=40)
    check("agent adds edge flanges", r.get("ok") and not r["result"].get("errors"), r)
else:
    check("mock engine: agents are told the base flange needs FreeCAD", "needs the FreeCAD engine" in (r.get("error") or ""), r)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900}, accept_downloads=True)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("document open", pg.evaluate("groma.app.docName") == DOC)
    st = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'partStudio').id")
    for _ in range(120):
        if pg.evaluate("!!groma.app.results[%s]" % json.dumps(st)):
            break
        pg.wait_for_timeout(250)

    # the toolbar group is between the part tools and Boolean: Delete face, |, the sheet metal group, |, Boolean
    seq = pg.evaluate("""import('/js/toolbar.js').then(m => m.TOOLSETS.partStudio.map(t => t === '|' ? '|' : t.group ? t.group.map(g => g[0]) : t[0]))""")
    i = seq.index("tool.deleteFace")
    check("sheet metal toolbar group between Delete face and Boolean", i >= 0 and [t for t in seq[i + 1:i + 6] if "tool.beamFrame" not in t] == ["|", SHEET_TOOLS, "|", "tool.boolean"], seq[i:i + 6])
    check("the group's button shows", pg.locator('#toolbar [data-tool="tool.sheetBase"]').count() == 1)

    pg.locator('#toolbar [data-tool="tool.sheetBase"]').click()
    pg.wait_for_timeout(600)
    head = pg.locator("#dialogHost .fdialog").inner_text() if pg.locator("#dialogHost .fdialog").count() else ""
    check("the Base flange dialog opens", "Base flange" in head and "Foam board" in head and "Thickness" in head, head[:200])
    pg.locator("#dialogHost .fdialog .seg button").filter(has_text="Foam board").click()
    pg.wait_for_timeout(300)
    check("foam board shows the fold choices", "Folds" in pg.locator("#dialogHost .fdialog").inner_text())
    pg.screenshot(path=os.path.join(OUT, "sheetmetal-1-dialog.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(400)

    feats = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'partStudio').features.map(f => f.type)")
    errs = pg.evaluate("groma.app.results[%s]?.errors || {}" % json.dumps(st))
    if REAL:
        check("the tray is built", feats[-2:] == ["sheetBase", "sheetFlange"] and not errs, (feats, errs))
        part = pg.evaluate("(groma.app.results[%s]?.parts || [])[0]" % json.dumps(st)) or {}
        check("the part is a foam board sheet with two bends", (part.get("sheet") or {}).get("bends") == 2 and part["sheet"].get("foam"), part.get("sheet"))
        pg.evaluate("""import('/js/featurePanel.js').then(m => m.partMenu({ clientX: 400, clientY: 300 },
                       groma.app.doc.tabs.find(t => t.type === 'partStudio'), %s))""" % json.dumps(part.get("id")))
        pg.wait_for_timeout(300)
        labels = [l.strip() for l in pg.locator(".ctx .mi").all_inner_texts()]
        check("the part menu offers the flat pattern", all(x in labels for x in ("Flat pattern…", "Export flat pattern DXF…", "Export flat pattern SVG…")), labels)
        pg.locator(".ctx .mi").filter(has_text="Flat pattern…").click()
        for _ in range(80):
            if pg.locator(".flat-preview svg").count():
                break
            pg.wait_for_timeout(250)
        check("the flat pattern preview opens", pg.locator(".flat-preview svg").count() == 1)
        pg.screenshot(path=os.path.join(OUT, "sheetmetal-2-flat.png"))
        pg.locator(".modal .mfoot button").filter(has_text="Close").click()
        r = call("export_flat_pattern", document=DOC, format="dxf")
        check("agent exports the flat pattern DXF", r.get("ok") and r["result"]["path"].endswith(".dxf"), r)
        if r.get("ok"):
            try:
                os.remove(r["result"]["path"])
            except OSError:
                pass
        r = call("export_flat_pattern", document=DOC, format="json")
        check("flat pattern data", r.get("ok") and r["result"].get("size"), r)
    else:
        part_items = pg.evaluate("import('/js/plugins.js').then(m => m.MENU_ITEMS.part.map(x => x.label))")
        check("the plugin adds the part menu entries", [x for x in part_items if "lat pattern" in x] == ["Flat pattern…", "Export flat pattern DXF…", "Export flat pattern SVG…"], part_items)
    b.close()

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
