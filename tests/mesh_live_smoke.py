"""What the window shows while an imported mesh is converted (ui/js/meshlive.js), with the mock engine + headless Chrome:
the conversion itself is played here, tests/mesh_live_engine.py runs the real one.
Start the server first:  python engine/server.py --mock   then:  python tests/mesh_live_smoke.py [screenshots folder]"""
import json
import os
import struct
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
DOC = "Mesh live smoke"
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def save(name, d):
    urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + name.replace(" ", "%20"), json.dumps(d).encode(), {"Content-Type": "application/json"})).read()


imp = {"id": "I", "type": "import", "name": "Import 1", "file": "0_block.stl", "label": "block.stl", "units": "mm", "placement": "floor",
       "position": [5, 0, 0], "rotation": [0, 0, 0], "meshFaces": "find", "maxTriangles": 60000, "bodies": "auto"}
tab = {"id": "st", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": [imp]}
save(DOC, {"format": "groma/1", "name": DOC, "activeTab": "st", "versions": [], "tabs": [tab]})

P = [(x, y, z) for z in (10, 30) for y in (0, 20) for x in (0, 40)]
T = [(0, 2, 3), (0, 3, 1), (4, 5, 7), (4, 7, 6), (0, 1, 5), (0, 5, 4), (2, 6, 7), (2, 7, 3), (0, 4, 6), (0, 6, 2), (1, 3, 7), (1, 7, 5)]
MESH = struct.pack("<II", 8, 12) + b"".join(struct.pack("<3f", *p) for p in P) + b"".join(struct.pack("<3I", *t) for t in T)
state = {"stage": "find", "tris": 12, "kinds": 1, "flat": 2, "round": 1, "flatArea": .5, "roundArea": .2}
held, asked, drops = [], [], []
errors = []


def regen(route):
    q = json.loads(route.request.post_data)
    f = next((x for x in q["features"] if x["type"] == "import"), None)
    if f and f["meshFaces"] == "find" and not q["key"].endswith("|warm"):
        held.append(route)
        asked.append(q)
    else:
        route.fulfill(json={"parts": [], "sketches": [], "planes": [], "errors": {}, "engine": "mock", "detail": "fine"})


def live(route):
    job = dict(state, job=1, feature="I", rev=1, mesh=1, find=True, seconds=1) if held else None
    route.fulfill(json={"jobs": [job] if job else []})


def until(fn, seconds=15):
    """(the page's requests are only answered while it is asked something)"""
    end = time.time() + seconds
    while time.time() < end:
        if fn():
            return True
        pg.wait_for_timeout(100)
    return False


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1200, "height": 760})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route("**/api/ui/poll*", lambda r: r.fulfill(json={"open": None}))
    pg.route("**/api/regen", regen)
    pg.route("**/api/regen/drop", lambda r: (drops.append(json.loads(r.request.post_data)), r.fulfill(json={"ok": True})))
    pg.route("**/api/mesh/live*", live)
    pg.route("**/api/mesh/data*", lambda r: r.fulfill(body=MESH if "name=mesh" in r.request.url else bytes([1, 1, 1, 1, 2, 2] + [0] * 6), content_type="application/octet-stream"))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    card = pg.locator("#meshLive")
    card.wait_for(timeout=20000)
    pg.evaluate("document.getElementById('splash')?.remove()")
    look = """import('./js/viewport.js').then(({ vp }) => { const g = vp.meshLive?.children[0]; if (!g) return null; g.updateMatrixWorld(true);
      return { n: g.children.slice(0, 3).map((m) => (m.geometry.index?.count || 0) / 3), at: g.matrix.elements.slice(12, 15), on: g.visible }; })"""
    for _ in range(40):
        seen = pg.evaluate(look)
        if seen and seen["n"] == [6, 4, 2]:
            break
        time.sleep(0.1)
    check("the mesh is drawn, with what was found in it", seen and seen["n"] == [6, 4, 2], seen)
    check("where the feature puts it", seen and seen["at"] == [-15, -10, -10], seen)
    check("with the figures", "block.stl" in card.inner_text() and "2 flat and 1 round faces, 70% of the surface" in card.inner_text(), card.inner_text())
    pg.screenshot(path=os.path.join(OUT, "mesh_live.png"))
    state.update(stage="build", good=3, of=9)
    check("it says what it does now", until(lambda: "3 of 9 faces fit" in card.inner_text()), card.inner_text())

    # a closed dialog lets go of its preview
    pg.evaluate("import('./js/dialogs.js').then((m) => import('./js/state.js').then(({ tabById }) => { m.editFeature(tabById('st'), 0); }))")
    check("the dialog asks for its preview", until(lambda: any(q["key"].endswith(":p") for q in asked)), [q["key"] for q in asked])
    pg.wait_for_timeout(1000)
    pg.keyboard.press("Escape")
    check("a closed dialog is told to the engine", until(lambda: drops and drops[-1]["key"].endswith(":p")), drops)

    card.locator("button").first.click()
    check("keeping the triangles changes the feature", until(lambda: pg.evaluate("import('./js/state.js').then(({ tabById }) => tabById('st').features[0].meshFaces)") == "triangles"))
    for r in held:
        r.fulfill(json={"stale": True, "parts": [], "sketches": [], "planes": [], "errors": {}, "engine": "mock"})
    held.clear()
    check("and the card goes", until(lambda: card.count() == 0))
    check("with the drawing", pg.evaluate("import('./js/viewport.js').then(({ vp }) => vp.meshLive.children.length)") == 0)
    check("no errors in the window", not errors, errors)
    b.close()
save("Empty", {"format": "groma/1", "name": "Empty", "activeTab": "st", "versions": [], "tabs": [dict(tab, features=[])]})
print("%d failed" % len(fails) if fails else "all ok")
sys.exit(1 if fails else 0)
