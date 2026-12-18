"""GromaCAD without the Motion plugin: joints (a core feature) still work and are kept; Check design still checks the
parts at rest and says that checking for collisions while parts move needs the Motion plugin. Run it against an
engine started with no plugins/motion folder, e.g. GROMA_BUNDLED_PLUGINS=<an empty folder>, at GROMA_URL / GROMA_PORT
(mock or FreeCAD; the check itself only with FreeCAD).

Usage: python tests/motion_missing_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Motion missing <time>"; move it to _to_delete/ afterwards.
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
DOC = "Motion missing %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=600))
    except urllib.error.HTTPError as e:
        return json.load(e)


status = json.load(urllib.request.urlopen(URL + "api/status"))
REAL = status.get("engine") == "freecad"
print("engine:", status.get("engine"))
plist = json.load(urllib.request.urlopen(URL + "api/plugins"))
check("the Motion plugin is not installed", not any(p["id"] == "motion" for p in plist["plugins"]), [p["id"] for p in plist["plugins"]])

assert call("create_document", name=DOC).get("ok")
call("create_sketch", plane="Top", name="Base sketch", entities=[{"type": "rect", "x": 0, "y": 0, "w": 40, "h": 10}])
r1 = call("extrude", sketch="Base sketch", depth=10, name="Base")
call("create_sketch", plane="Top", name="Arm sketch", entities=[{"type": "rect", "x": 0, "y": 12, "w": 40, "h": 10}])
r2 = call("extrude", sketch="Arm sketch", depth=10, name="Arm", operation="new")
check("two parts", r1.get("ok") and r2.get("ok"), (r1, r2))
parts = [p["name"] for p in (call("get_document", document=DOC).get("result") or {}).get("parts", [])]
r = call("add_joint", type="revolute", axis={"part": parts[0], "origin": [0, 11, 10], "z": [1, 0, 0]}, moving_parts=[parts[1]],
         min=-60, max=60, name="Hinge")
check("agent adds a revolute joint", r.get("ok"), r)
if REAL:
    r = call("check_design", motion=True)
    flags = (r.get("result") or {}).get("flags") or []
    check("check_design works and says the motion check needs the plugin",
          r.get("ok") and any(f.get("code") == "motion_plugin" and "needs the Motion plugin" in f.get("message", "") for f in flags)
          and not any(f.get("code") == "motion_collision" for f in flags), flags)

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "status of 400" not in m.text else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(3000)
    check("document open", pg.evaluate("groma.app.docName") == DOC)
    check("the Motion list shows the joint", "Hinge" in pg.locator("#leftPanel").inner_text())
    if REAL:
        pg.evaluate("import('./js/checks.js').then(m => m.runCheck(groma.app.doc.tabs[0]))")
        txt = ""
        for _ in range(120):
            txt = pg.evaluate("document.body.innerText")
            if "needs the Motion plugin" in txt:
                break
            pg.wait_for_timeout(500)
        check("the Check design panel says the motion check needs the plugin", "needs the Motion plugin" in txt, txt[-400:])
        pg.screenshot(path=os.path.join(OUT, "motion-missing-1.png"))
    b.close()

doc = json.load(urllib.request.urlopen(URL + "api/doc?name=" + urllib.request.quote(DOC)))
joints = [j["name"] for t in doc["tabs"] for j in t.get("joints") or []]
check("the joint is kept in the document", joints == ["Hinge"], joints)

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
print("test document:", DOC)
sys.exit(1 if fails else 0)
