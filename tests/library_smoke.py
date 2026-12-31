"""Library tab end to end, in the window: create a Library, add a standard part from the catalogue, pick another
size, insert it into an assembly, change the instance's parameters, edit the model and come back, and the
Standard part dialog. Needs a running engine at GROMA_URL / GROMA_PORT (default 8765). With the FreeCAD engine the
parts are built and checked; with --mock only the tab, catalogue and dialogs are (the mock cannot build them).

Usage: python tests/library_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Library smoke <time>"; move it to _to_delete/ afterwards.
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
DOC = "Library smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


status = json.load(urllib.request.urlopen(URL + "api/status"))
REAL = status.get("engine") == "freecad"
print("engine:", status.get("engine"))


def menu(pg, text):
    pg.locator(".ctx .mi").filter(has_text=text).first.click()
    pg.wait_for_timeout(400)


def results(pg, sid):
    return pg.evaluate("(id) => { const r = groma.app.results[id]; return r ? { parts: (r.parts || []).map(p => p.id), errors: r.errors || {} } : null; }", sid)


def wait_parts(pg, sid, secs=40):
    for _ in range(secs * 4):
        r = results(pg, sid)
        if r and (r["parts"] or r["errors"]):
            return r
        pg.wait_for_timeout(250)
    return results(pg, sid)


with sync_playwright() as p:
    call("create_document", name=DOC)
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(2500)
    check("document open", pg.evaluate("groma.app.docName") == DOC)

    # + menu -> Create Library
    pg.locator("#addTabBtn").click()
    pg.wait_for_timeout(300)
    labels = pg.locator(".ctx .mi").all_inner_texts()
    check("+ menu offers Create Library after Create Assembly",
          [l.strip() for l in labels][:3] == ["Create Part Design", "Create Assembly", "Create Library"], labels)
    menu(pg, "Create Library")
    check("a Library tab is active", pg.evaluate("groma.app.doc.tabs.find(t => t.id === groma.app.activeTabId)?.type") == "library")
    tools = pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].map(b => b.dataset.tool)")
    check("library toolbar", [t for t in tools if t.startswith("lib.")] == ["lib.standard", "lib.import", "lib.new"], tools)
    check("empty library panel", "Add a standard part" in pg.locator("#leftPanel").inner_text())
    pg.screenshot(path=os.path.join(OUT, "library-1-empty.png"))

    # Add a standard part: catalogue menu, socket head cap screw
    pg.locator("#leftPanel button").filter(has_text="Add a standard part").click()
    pg.wait_for_timeout(400)
    cat = pg.locator(".ctx").inner_text()
    check("catalogue lists screws, nuts and washers", all(x in cat for x in ("Socket head cap screw", "Hex nut", "Washer")), cat[:300])
    menu(pg, "Socket head cap screw")
    item = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'library').items[0]")
    check("item added with a standard feature", item and item["features"][0]["type"] == "standard"
          and item["features"][0]["kind"] == "socket_screw" and item["features"][0]["size"] == "M3", item)
    panel = pg.locator("#leftPanel").inner_text()
    check("item listed with its size", "Socket head cap screw" in panel and "M3" in panel, panel[:300])
    if REAL:
        r = wait_parts(pg, item["id"])
        check("the screw is built", r and len(r["parts"]) == 1 and not r["errors"], r)
    pg.screenshot(path=os.path.join(OUT, "library-2-screw.png"))

    # another size in the parameter panel: previews "<id>@length=..;size=M5"
    pg.locator(".lib-params select").select_option("M5")
    pg.wait_for_timeout(600)
    prev = pg.evaluate("[...Object.keys(groma.app.results)].find(k => k.includes('@')) || ''")
    if REAL:
        prev_id = item["id"] + "@length=10;size=M5"
        r = wait_parts(pg, prev_id)
        check("another size previews", r and len(r["parts"]) == 1 and not r["errors"], (prev, r))
    check("Make default is enabled", pg.locator(".lib-actions button").filter(has_text="Make default").is_enabled())
    pg.screenshot(path=os.path.join(OUT, "library-3-m5.png"))

    # insert into the assembly
    pg.locator(".lib-actions button").filter(has_text="Insert into assembly").click()
    pg.wait_for_timeout(1200)
    if REAL:
        inst = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'assembly').instances")
        check("inserted as a configured instance", len(inst) == 1 and inst[0]["studio"] == item["id"] + "@length=10;size=M5", inst)
        check("assembly tab is active", pg.evaluate("groma.app.doc.tabs.find(t => t.id === groma.app.activeTabId)?.type") == "assembly")
        check("instance shows its parameters", "M5" in pg.locator("#leftPanel").inner_text())
        pg.screenshot(path=os.path.join(OUT, "library-4-assembly.png"))

    # back to the library: edit the model, then Done
    lib_id = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'library').id")
    pg.evaluate("(id) => groma.app.switchTab(id)", lib_id)
    pg.wait_for_timeout(500)
    pg.locator(".lib-actions button").filter(has_text="Edit model").click()
    pg.wait_for_timeout(600)
    check("editing banner", "Editing" in pg.locator("#leftPanel").inner_text())
    tools = pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].map(b => b.dataset.tool)")
    check("Part Design tools while editing", "tool.extrude" in tools)
    # the Standard part dialog
    pg.locator("#leftPanel .row").filter(has_text="Socket head cap screw").first.dblclick()
    pg.wait_for_timeout(600)
    dlg = pg.locator(".fdialog").inner_text() if pg.locator(".fdialog").count() else ""
    check("Standard part dialog opens", "Socket head cap screw" in dlg and "Threads are not modelled" in dlg, dlg[:200])
    pg.screenshot(path=os.path.join(OUT, "library-5-dialog.png"))
    if pg.locator(".fdialog").count():
        pg.locator(".fdialog .fd-btn.cancel").click()
    pg.locator(".lib-banner button").filter(has_text="Done").click()
    pg.wait_for_timeout(500)
    check("back in the library", "Add to library" in pg.locator("#leftPanel").inner_html() or "Library" in pg.locator("#leftPanel").inner_text())

    # agents see the same catalogue
    kinds = call("list_library", document=DOC)
    check("list_library sees the item", any(i.get("name") == "Socket head cap screw" for l in kinds.get("libraries", []) for i in l.get("items", []))
          or "Socket head cap screw" in json.dumps(kinds), json.dumps(kinds)[:300])
    b.close()

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
