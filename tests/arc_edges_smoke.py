"""Rounded (arc) edges of a part picked in the window: Use in a sketch draws the same arc, not a full circle, and a length field
takes its radius. Needs a server with the FreeCAD engine.
Usage: python tests/arc_edges_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)"""
import json, math, os, sys, time, urllib.parse, urllib.request
from playwright.sync_api import sync_playwright
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765")
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  " + str(info) if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


# a slot 40 x 20 with a 6 mm hole, 8 thick: two half round ends of radius 10
XY = {"A": (-10, -10), "B": (10, -10), "C": (10, 10), "D": (-10, 10), "L": (-10, 0), "R": (10, 0), "O": (0, 0)}
SLOT = {"points": {k: {"x": x, "y": y, "fixed": True} for k, (x, y) in XY.items()}, "cons": [], "curves": [
    {"id": "a", "type": "line", "p1": "A", "p2": "B"}, {"id": "b", "type": "arc", "c": "R", "s": "B", "e": "C"}, {"id": "c", "type": "line", "p1": "C", "p2": "D"},
    {"id": "d", "type": "arc", "c": "L", "s": "D", "e": "A"}, {"id": "h", "type": "circle", "c": "O", "r": 3, "fixedR": True}]}
DOC = "Arc edges %d" % time.time()
features = [{"id": "S1", "type": "sketch", "name": "Sketch 1", "plane": "Top", "sketch": SLOT},
            {"id": "E1", "type": "extrude", "name": "Extrude 1", "regions": [{"kind": "region", "sketch": "S1", "c": [0, 0, 0], "a": 400 + 91 * math.pi}], "depth": 8, "op": "new"}]
urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + urllib.parse.quote(DOC), json.dumps({
    "format": "groma/1", "name": DOC, "activeTab": "p1", "versions": [], "tabs": [{"id": "p1", "type": "partStudio", "name": "Part Design 1",
    "rollback": None, "partNames": {}, "partColors": {}, "hidden": {"S1": True}, "features": features}]}).encode(), {"Content-Type": "application/json"})).read()


def own_document(route):       # an agent test that ran just before must not pull the window to its document
    r = route.fetch()
    route.fulfill(response=r, json=dict(r.json(), open=None))


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route("**/api/ui/poll*", own_document)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    wait = pg.wait_for_timeout
    pg.wait_for_function("() => window.groma?.app?.results?.p1?.parts?.length", timeout=60000)
    wait(500)
    at = """(w) => { const G = window.groma, p = G.vp.project(new G.THREE.Vector3(...w)), r = document.getElementById('gl').getBoundingClientRect(); return [r.left + p.x, r.top + p.y]; }"""
    if not pg.evaluate("() => !!window.groma.THREE"):       # the point as the view's own vector
        at = at.replace("new G.THREE.Vector3(...w)", "G.vp.camera.position.clone().set(...w)")
    def click(*w):
        x, y = pg.evaluate(at, list(w))
        pg.mouse.move(x, y); wait(150); pg.mouse.click(x, y); wait(250)

    # ---- Use
    box = pg.locator("#gl").bounding_box()
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + 20)
    pg.keyboard.press("Shift+S"); wait(300)
    top = pg.locator(".row.indent", has_text="Top")
    if not top.first.is_visible(): pg.locator(".row.folder").first.click(); wait(200)
    top.first.click(); wait(1000)
    pg.evaluate("() => window.groma.run('sk.use')"); wait(150)
    c = math.sqrt(0.5) * 10
    h = math.sqrt(0.5) * 3
    for w in ((10 + c, c), (-10 - c, c), (5, 10), (-5, 10), (5, -10), (-5, -10), (h, h)):       # the long sides are two edges each
        click(*w, 8)
    pg.screenshot(path=os.path.join(OUT, "arc_use.png"))
    sk = pg.evaluate("() => window.groma.sketch.active.d.f.sketch")
    kinds = sorted(x["type"] for x in sk["curves"])
    check("Use: two arcs, the sides and the hole's circle", kinds == ["arc", "arc", "circle"] + ["line"] * 4, kinds)
    P = lambda i: (sk["points"][i]["x"], sk["points"][i]["y"])
    for a in (x for x in sk["curves"] if x["type"] == "arc"):
        C, S, E = P(a["c"]), P(a["s"]), P(a["e"])
        side = 1 if C[0] > 0 else -1
        right = math.dist(C, (10 * side, 0)) < 1e-3 and math.dist(S, (10 * side, -10 * side)) < 1e-3 and math.dist(E, (10 * side, 10 * side)) < 1e-3
        check("Use: the %s end is the outer half circle" % ("right" if side > 0 else "left"), right, (C, S, E))
    for _ in range(2): pg.keyboard.press("Escape"); wait(80)
    pg.keyboard.press("Enter"); wait(1500)
    regs = pg.evaluate("() => window.groma.app.results.p1.sketches.at(-1).regions.map((r) => r.a)")
    want = 400 + 100 * math.pi - 9 * math.pi
    check("Use: the outline closes to the slot's area", any(abs(r - want) < 0.01 for r in regs), (regs, want))

    # ---- a length field linked to an arc edge and to a circle edge
    for name, w, text in (("arc", (10 + c, c, 8), "radius(edge1)"), ("circle", (h, h, 8), "diameter(edge1)")):
        pg.evaluate("() => window.groma.run('tool.extrude')"); wait(600)
        pg.screenshot(path=os.path.join(OUT, "arc_field.png"))
        key = pg.evaluate("""() => { const i = [...document.querySelectorAll('input')].find((i) => i.offsetParent && /mm$/.test(i.value)); i.focus(); i.select(); return i.value; }""")
        click(*w)
        got = pg.evaluate("() => [...document.querySelectorAll('input')].filter((i) => i.offsetParent).map((i) => i.value)")
        check("a length field takes the %s of a picked %s edge" % (text.split("(")[0], name), text in got, (key, got))
        pg.screenshot(path=os.path.join(OUT, "arc_link_%s.png" % name))
        pg.keyboard.press("Escape"); wait(100); pg.keyboard.press("Escape"); wait(300)
    b.close()
check("no page errors", not errors, errors[:3])
print("%d failed" % len(fails))
sys.exit(bool(fails))
