"""Generative Part end to end (the Generative plugin): agents set up a Generative Part (a design-space block, a fixed
end, a force on the other end) and run it; the window shows its tab, panel and toolbar and offers "Create Generative
Part" in the + menu. With the FreeCAD engine the shape is grown (coarse, no strength check) and its result is stored;
with --mock only the setup, the window and the "needs the FreeCAD engine" answer are checked.
Needs an engine at GROMA_URL / GROMA_PORT (default 8765).

Usage: python tests/generative_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Generative smoke <time>"; move it to _to_delete/ afterwards.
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
DOC = "Generative smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=900))
    except urllib.error.HTTPError as e:
        return json.load(e)


status = json.load(urllib.request.urlopen(URL + "api/status"))
REAL = status.get("engine") == "freecad"
print("engine:", status.get("engine"))
plist = json.load(urllib.request.urlopen(URL + "api/plugins"))
check("the Generative plugin is loaded", any(p["id"] == "generative" and p["loaded"] for p in plist["plugins"]), plist)

assert call("create_document", name=DOC).get("ok")
r = call("create_generative_part", document=DOC)
check("agent adds a Generative Part", r.get("ok"), r)
parts_tab = (r.get("result") or {}).get("parts_tab")
call("create_sketch", document=DOC, part_studio=parts_tab, plane="Top", name="Space", entities=[{"type": "rect", "x": 0, "y": 0, "w": 60, "h": 20}])
r = call("extrude", document=DOC, part_studio=parts_tab, sketch="Space", depth=12)
check("the design space is built in its own Part Design", r.get("ok"), r)
r = call("set_generative_part", document=DOC, changes={"resolution": "coarse", "fill_percent": 30})
check("agent sets it up", r.get("ok"), r)
if REAL:
    r1 = call("add_generative_load", document=DOC, type="fixed", faces="left")
    r2 = call("add_generative_load", document=DOC, type="force", faces="right", value=20, direction="-z")
    check("agent adds a support and a load", r1.get("ok") and r2.get("ok"), (r1, r2))
    t0 = time.time()
    r = call("run_generative_part", document=DOC, check_strength=False)
    summ = (r.get("result") or {}).get("summary") or {}
    check("the shape is grown", r.get("ok") and (r["result"].get("state") == "done") and (summ.get("mass") or 0) > 0, r)
    print("   run took %.0f s, mass %s g" % (time.time() - t0, summ.get("mass")))
    r = call("get_generative_part", document=DOC)
    check("its last run is stored", r.get("ok") and "done" in json.dumps(r.get("result")), r)
else:
    r = call("run_generative_part", document=DOC)
    check("mock engine: agents are told it needs the FreeCAD engine", not r.get("ok"), r)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "status of 400" not in m.text else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("document open", pg.evaluate("groma.app.docName") == DOC)
    gid = pg.evaluate("groma.app.doc.tabs.find(t => t.type === 'generative')?.id")
    pg.evaluate("groma.app.switchTab(%s)" % json.dumps(gid))
    pg.wait_for_timeout(2500)
    chips = pg.locator("#tabs .tab").all_inner_texts() if pg.locator("#tabs .tab").count() else []
    check("the parts Part Design has no tab chip of its own", not any("(parts)" in c for c in chips), chips)
    tools = pg.evaluate("[...document.querySelectorAll('#toolbar [data-tool]')].map(b => b.dataset.tool)")
    check("Generative Part toolbar", any(t.startswith("gen.") for t in tools), tools)
    panel = pg.locator("#leftPanel").inner_text()
    check("the panel shows the setup", "Space" in panel or "Part 1" in panel or "design" in panel.lower(), panel[:300])
    if REAL:
        for _ in range(40):
            if pg.evaluate("!!document.querySelector('#leftPanel') && /\\d+(\\.\\d+)? ?g\\b/.test(document.querySelector('#leftPanel').innerText)"):
                break
            pg.wait_for_timeout(250)
        check("the window shows the stored result (mass)", pg.evaluate("/\\d+(\\.\\d+)? ?g\\b/.test(document.querySelector('#leftPanel').innerText)"))
    pg.screenshot(path=os.path.join(OUT, "generative-1-tab.png"))
    pg.locator("#addTabBtn").click()
    pg.wait_for_timeout(300)
    labels = [l.strip() for l in pg.locator(".ctx .mi").all_inner_texts()]
    i = labels.index("Create Simulation") if "Create Simulation" in labels else -1
    check("+ menu has Create Generative Part after Create Simulation", i >= 0 and labels[i + 1:i + 2] == ["Create Generative Part"], labels)
    n0 = pg.evaluate("groma.app.doc.tabs.length")
    pg.locator(".ctx .mi").filter(has_text="Create Generative Part").click()
    pg.wait_for_timeout(1200)
    new = pg.evaluate("(() => { const d = groma.app.doc, g = d.tabs.find(t => t.id === groma.app.activeTabId); "
                      "return { n: d.tabs.length, type: g.type, owned: d.tabs.some(t => t.genOf === g.id && t.id === g.studio) }; })()")
    check("Create Generative Part adds the tab and its parts Part Design", new["n"] == n0 + 2 and new["type"] == "generative" and new["owned"], new)
    b.close()

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
