"""While an assembly or a Part Design is being built the window shows stand-ins, and nobody can pick one (mock engine +
headless Chrome). Also: an assembly with many instances is drawn with few objects and still picked, selected and coloured
like any other. Start the server first:  python engine/server.py --mock   then:  python tests/standins_smoke.py [screenshots folder]"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
DOC, N, EACH = "Stand-ins smoke", 7, 10
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def save(d):
    urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps(d).encode(), {"Content-Type": "application/json"})).read()


tabs = [{"id": "st%d" % i, "type": "partStudio", "name": "Part Design %d" % (i + 1), "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": [
    {"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": [{"id": "r", "type": "rect", "p1": [0, 0], "p2": [20, 20]}]},
    {"id": "B", "type": "extrude", "name": "Base", "op": "new", "endType": "blind", "depth": 5 + i, "regions": [{"kind": "region", "sketch": "S", "c": [10, 10, 0]}]}]}
    for i in range(N)]
tabs.append({"id": "asm", "type": "assembly", "name": "Assembly", "mates": [], "instances": [
    {"id": "i%d_%d" % (i, k), "studio": "st%d" % i, "part": "B.0", "name": "Block %d <%d>" % (i, k + 1), "placement": {"t": [i * 40, k * 40, 0], "r": [0, 0, 0]}}
    for i in range(N) for k in range(EACH)]})
doc = {"format": "groma/1", "name": DOC, "activeTab": "asm", "versions": [], "tabs": tabs}
save(doc)

STATE = """async () => { const { vp } = await import('/js/viewport.js'), { app } = await import('/js/state.js');
  const s = vp.standins.children, lines = s.filter((o) => o.isLineSegments), lp = lines[0]?.geometry.getAttribute('position');
  let top = -1e9; if (lp) for (let i = 0; i < lp.count; i++) top = Math.max(top, lp.getZ(i));
  let objs = 0; vp.asm.traverse(() => objs++);
  return { drawn: vp.asm.children.length, boxes: lp ? lp.count / 24 : 0, top, models: s.filter((o) => o.isMesh).length, objs,
    parts: vp.parts.children.length, sel: app.selection.map((x) => ({ kind: x.kind, inst: x.inst })), chip: document.getElementById('rebuildChip').innerText }; }"""
AT = """async ([x, y, z]) => { const { vp } = await import('/js/viewport.js'); const p = vp.project(new vp.target.constructor(x, y, z)), r = document.getElementById('viewport').getBoundingClientRect(); return [p.x + r.left, p.y + r.top]; }"""

def until(pg, js, seconds=20):              # (wait_for_function takes a promise for a yes)
    end = time.time() + seconds
    while not (ok := pg.evaluate(js)) and time.time() < end:
        pg.wait_for_timeout(50)
    return ok


errors, block = [], {"on": True}
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    held = []
    old = json.loads(urllib.request.urlopen(urllib.request.Request(URL + "api/regen", json.dumps({"features": tabs[5]["features"]}).encode(), {"Content-Type": "application/json"})).read())

    def regen(route):                       # st0 is answered at once, the others when the test lets them
        r = json.loads(route.request.post_data)
        if r["key"].endswith("st0") or not block["on"]:
            route.continue_()
        else:
            held.append(route)

    def release():
        block["on"] = False
        while held:
            held.pop().continue_()

    def old_model(route):                   # an earlier version built st5
        f = json.loads(route.request.post_data)["features"]
        route.fulfill(json=old if f[-1]["depth"] == 10 else {"none": True})

    def poll(route):
        route.fulfill(json={"open": None})

    pg.route("**/api/regen", regen)
    pg.route("**/api/regen/look", old_model)
    pg.route("**/api/ui/poll*", poll)
    grown = {"i": 1, "n": 2, "feature": "B", "rev": 1, "fresh": True, "parts": [{k: old["parts"][0].get(k) for k in ("id", "verts", "idx", "norms")}]}
    pg.route("**/api/regen/progress*", lambda route: route.fulfill(json=grown if "st1" in route.request.url else {"n": 0}))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.evaluate("document.getElementById('splash')?.remove()")
    until(pg, "import('/js/viewport.js').then(({ vp }) => vp.asm.children.length === %d && vp.standins.children.filter((o) => o.isMesh).length === %d)" % (EACH, EACH))
    pg.wait_for_timeout(700)
    s = pg.evaluate(STATE)
    check("parts that are ready are shown in place", s["drawn"] == EACH, s)
    check("the others as boxes of their size", s["boxes"] == (N - 2) * EACH and s["top"] == 5 + N - 1, s)
    check("or as an earlier version built them", s["models"] == EACH, s)
    check("the window says how far it is", "1 of %d ready" % N in s["chip"], s["chip"])
    pg.screenshot(path=os.path.join(OUT, "standins.png"))
    for name, i, z in (("a box", 3, 8), ("an older model", 5, 10)):
        x, y = pg.evaluate(AT, [i * 40 + 10, 4 * 40 + 10, z])
        pg.mouse.move(x, y)
        pg.mouse.click(x, y)
        pg.wait_for_timeout(100)
        s = pg.evaluate(STATE)
        check("%s can't be picked" % name, not s["sel"], s["sel"])
    pg.keyboard.press("j")                  # a mate can't take one either
    pg.wait_for_timeout(300)
    x, y = pg.evaluate(AT, [3 * 40 + 10, 4 * 40 + 10, 8])
    pg.mouse.move(x, y)
    pg.mouse.click(x, y)
    pg.wait_for_timeout(200)
    m = pg.evaluate("import('/js/assembly.js').then((a) => { const d = a.activeMateDialog(); return d && { a: d.m.a || null }; })")
    check("nor used in a mate", m is not None and not m["a"], m)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(200)
    pg.keyboard.press("Escape")
    cam = "import('/js/viewport.js').then(({ vp }) => vp.viewHeight)"
    before = pg.evaluate(cam)
    release()
    until(pg, "import('/js/viewport.js').then(({ vp }) => vp.asm.children.length === %d)" % (N * EACH))
    pg.wait_for_timeout(500)
    s = pg.evaluate(STATE)
    check("the real parts replace them", s["boxes"] == 0 and s["models"] == 0, s)
    check("the view stays where the user left it", pg.evaluate(cam) == before)
    check("many instances take few objects", s["objs"] <= 3 * N * EACH + 1, s["objs"])
    x, y = pg.evaluate(AT, [3 * 40 + 10, 4 * 40 + 10, 8])
    pg.mouse.move(x, y)
    pg.wait_for_timeout(100)
    pg.mouse.click(x, y)
    pg.wait_for_timeout(200)
    s = pg.evaluate(STATE)
    check("and are picked as usual", [q["inst"] for q in s["sel"]] == ["i3_4"], s["sel"])
    c = pg.evaluate("""async () => { const { vp } = await import('/js/viewport.js'), { app, tabById } = await import('/js/state.js');
      tabById('st1').partColors['B.0'] = 0xff0000; app.emit('results', 'asm');
      const px = (id) => [...vp.asm.children.find((g) => g.userData.inst === id).children[0].geometry.getAttribute('color').array.slice(0, 3)].map((v) => +v.toFixed(2));
      return { red: px('i1_0'), other: px('i2_0') }; }""")
    check("a colour reaches every copy of its part only", c["red"] == [1, 0, 0] and c["other"] != [1, 0, 0], c)
    pg.screenshot(path=os.path.join(OUT, "standins_done.png"))

    # a Part Design that takes long: what is built so far, out of reach
    tabs[1]["hiddenPlanes"] = {"Top": True, "Front": True, "Right": True}      # only the part is under the mouse
    save(dict(doc, activeTab="st1"))
    block["on"] = True
    pg.goto(URL)
    pg.evaluate("document.getElementById('splash')?.remove()")
    until(pg, "import('/js/viewport.js').then(({ vp }) => vp.standins.children.some((o) => o.isMesh))")
    pg.wait_for_timeout(400)
    s = pg.evaluate(STATE)
    check("a Part Design is shown as far as it is built", s["models"] == 1 and s["parts"] == 0, s)
    check("with the feature it is at", "Building Base" in s["chip"] and "2 of 2" in s["chip"], s["chip"])
    x, y = pg.evaluate(AT, [10, 10, 10])
    pg.mouse.click(x, y)
    pg.wait_for_timeout(100)
    sel = pg.evaluate(STATE)["sel"]
    check("and can't be picked before it is done", not sel, sel)
    release()
    check("then the real one takes its place", until(pg, "import('/js/viewport.js').then(({ vp }) => vp.parts.children.length === 1 && !vp.standins.children.length)"))

    # stopped before there was a model: it says so and waits for Build again, here and after another tab was opened
    asked = {"st1": 0}

    def stopped(route):
        if json.loads(route.request.post_data)["key"].endswith("st1"):
            asked["st1"] += 1
            route.fulfill(json={"stale": True, "stopped": True, "parts": [], "sketches": [], "planes": [], "errors": {}, "engine": "mock"})
        else:
            route.continue_()

    pg.route("**/api/regen", stopped)
    pg.goto(URL)
    pg.evaluate("document.getElementById('splash')?.remove()")
    again = pg.locator("#rebuildChip .again")
    again.wait_for()
    check("a build that was stopped says so", "Build stopped" in pg.evaluate(STATE)["chip"], pg.evaluate(STATE)["chip"])
    n = asked["st1"]
    go = "import('/js/state.js').then(({ app, buildOpenTab }) => { app.activeTabId = '%s'; app.emit('tab'); return buildOpenTab().then(() => 1); })"
    pg.evaluate(go % "st0")
    check("another tab doesn't show that", not again.is_visible())
    pg.evaluate(go % "st1")
    check("it isn't built again by itself", again.is_visible() and asked["st1"] == n, asked)
    pg.screenshot(path=os.path.join(OUT, "build_stopped.png"))
    pg.unroute("**/api/regen", stopped)
    again.click()
    check("Build again builds it", until(pg, "import('/js/viewport.js').then(({ vp }) => vp.parts.children.length === 1)") and until(pg, "document.getElementById('rebuildChip').hidden"))
    b.close()
# the next test's window opens the newest document: leave it an empty Part Design
save(dict(doc, activeTab="st0", tabs=[dict(tabs[0], features=[])]))
check("no page errors", not errors, errors[:3])
sys.exit(1 if fails else 0)
