"""Sketch points and automatic constraints: the Point tool, and dragging a point onto a point, a line's
middle or a curve (coincident / midpoint / on curve). Needs a server (--mock is enough).
Usage: python tests/sketch_points_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import os, sys
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


SK = "() => window.__skf.sketch"
STATS = """() => { const sk = window.__skf.sketch; const cons = {};
  for (const k of sk.cons) cons[k.type] = (cons[k.type] || 0) + 1;
  return { free: Object.values(sk.points).filter((p) => p.standalone).length, lines: sk.curves.length, cons }; }"""

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto(URL); pg.wait_for_timeout(1500)
    run = lambda a: pg.evaluate(f"() => window.groma.run('{a}')")
    vp = pg.locator("#gl").bounding_box(); cx, cy = vp["x"] + vp["width"] / 2, vp["y"] + vp["height"] / 2

    def clicks(*pts):
        for x, y in pts:
            pg.mouse.move(cx + x, cy + y); pg.wait_for_timeout(40); pg.mouse.click(cx + x, cy + y); pg.wait_for_timeout(80)

    def drag(a, b, shift=False):
        pg.mouse.move(cx + a[0], cy + a[1]); pg.wait_for_timeout(60); pg.mouse.down()
        if shift: pg.keyboard.down("Shift")
        pg.mouse.move(cx + b[0], cy + b[1], steps=8); pg.wait_for_timeout(120)
        pg.mouse.up()
        if shift: pg.keyboard.up("Shift")
        pg.wait_for_timeout(200)

    st = lambda: pg.evaluate(STATS)
    # works on a fresh document and after other tests (which may leave another tab open)
    tab = pg.locator(".tab", has_text="Part Design")
    if tab.count(): tab.first.click(); pg.wait_for_timeout(500)
    pg.mouse.move(cx, cy); pg.keyboard.press("Shift+S"); pg.wait_for_timeout(300)
    top = pg.locator(".row.indent", has_text="Top")
    if not top.first.is_visible(): pg.locator(".row.folder").first.click(); pg.wait_for_timeout(200)
    top.first.click(); pg.wait_for_timeout(700)
    pg.evaluate("() => { window.__skf = window.groma.sketch.active.d.f; }")

    run("sk.line"); clicks((-300, 100), (-100, 100)); pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    # the P key picks the Point tool
    pg.mouse.move(cx + 200, cy - 200); pg.keyboard.press("p"); pg.wait_for_timeout(100)
    check("P key picks the Point tool", pg.evaluate("() => window.groma.sketch.active?.tool") == "point")
    if pg.evaluate("() => window.groma.sketch.active?.tool") != "point": run("sk.point")
    s0 = st()
    clicks((-200, 100))   # middle of the line
    s1 = st()
    check("point on a line's middle gets a midpoint constraint", s1["free"] == s0["free"] + 1 and s1["cons"].get("midpoint", 0) == s0["cons"].get("midpoint", 0) + 1, s1)
    clicks((-140, 100))   # on the line
    s2 = st()
    check("point on a line gets a point-on-line constraint", s2["free"] == 2 and s2["cons"].get("onLine", 0) == s1["cons"].get("onLine", 0) + 1, s2)
    clicks((100, -50))    # free space
    s3 = st()
    check("point in free space: no constraint", s3["free"] == 3 and sum(s3["cons"].values()) == sum(s2["cons"].values()), s3)
    clicks((100, -50))    # same spot again: already a point there
    check("click on an existing point adds nothing", st()["free"] == 3)
    pg.screenshot(path=os.path.join(OUT, "points_tool.png"))
    run("sk.point")       # tool off

    # drag the free point onto the line's end: coincident
    before = st()["cons"].get("coincident", 0)
    drag((100, -50), (-100, 100))
    s4 = st()
    check("dragging a point onto another point makes them coincident", s4["cons"].get("coincident", 0) == before + 1, s4)
    d = pg.evaluate("""() => { const sk = window.__skf.sketch;
      const k = sk.cons.filter((k) => k.type === 'coincident').pop(); const a = sk.points[k.p], b = sk.points[k.q];
      return Math.hypot(a.x - b.x, a.y - b.y); }""")
    check("coincident points end up together", d < 1e-6, d)

    # a second line; drag its free end onto the first line's middle region (not on a point): point on line
    run("sk.line"); clicks((150, -150), (250, -60)); pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    on0 = st()["cons"].get("onLine", 0)
    drag((250, -60), (-260, 100))
    s5 = st()
    check("dragging a line's end onto another line puts it on that line", s5["cons"].get("onLine", 0) == on0 + 1, s5)
    # second line's other end onto nothing with Shift held: no new constraint
    n0 = sum(st()["cons"].values())
    pts0 = pg.evaluate("() => JSON.stringify(window.__skf.sketch.points)")
    drag((150, -150), (60, -200), shift=True)
    check("Shift-drag moved the point", pg.evaluate("() => JSON.stringify(window.__skf.sketch.points)") != pts0)
    check("Shift while dragging places the point freely", sum(st()["cons"].values()) == n0, st())
    pg.screenshot(path=os.path.join(OUT, "points_drag.png"))

    # select the midpoint point and delete it: point and its constraint go
    m0 = st()
    pg.mouse.click(cx + 400, cy + 300); pg.wait_for_timeout(100)
    pg.mouse.click(cx - 200, cy + 100); pg.wait_for_timeout(100)
    run("sk.delete"); pg.wait_for_timeout(200)
    m1 = st()
    check("deleting a point removes it and its constraints", m1["free"] == m0["free"] - 1 and m1["cons"].get("midpoint", 0) == m0["cons"].get("midpoint", 0) - 1, m1)
    run("sk.undo"); pg.wait_for_timeout(200)
    check("undo brings it back", st()["free"] == m0["free"])


    # horizontal / vertical to a point the mouse passed over
    hv = lambda: (lambda c: (c.get("horizontal", 0), c.get("vertical", 0)))(st()["cons"])
    run("sk.point")
    h0, v0 = hv()
    pg.mouse.move(cx - 300, cy + 100); pg.wait_for_timeout(80)     # over the first line's start point
    pg.mouse.move(cx + 50, cy + 102, steps=6); pg.wait_for_timeout(80)
    pg.mouse.click(cx + 50, cy + 102); pg.wait_for_timeout(150)
    check("point lined up with a hovered point gets a horizontal constraint", hv() == (h0 + 1, v0), hv())
    pg.mouse.move(cx + 200, cy - 250, steps=4); pg.wait_for_timeout(80)
    pg.mouse.click(cx + 200, cy - 250); pg.wait_for_timeout(150)
    check("point away from any line-up gets none", hv() == (h0 + 1, v0), hv())
    run("sk.point")
    # drag that point over the line's start point, then straight down: vertical on release
    pg.mouse.move(cx + 200, cy - 250); pg.wait_for_timeout(60); pg.mouse.down()
    pg.mouse.move(cx - 300, cy + 100, steps=10); pg.wait_for_timeout(120)
    pg.mouse.move(cx - 302, cy - 200, steps=10); pg.wait_for_timeout(150)
    pg.screenshot(path=os.path.join(OUT, "points_align_drag.png"))
    pg.mouse.up(); pg.wait_for_timeout(200)
    check("dragging past a point and straight away adds a vertical constraint", hv() == (h0 + 1, v0 + 1), (hv(), st()))
    d = pg.evaluate("""() => { const sk = window.__skf.sketch;
      const k = sk.cons.filter((k) => k.type === 'vertical' && k.p).pop(); return Math.abs(sk.points[k.p].x - sk.points[k.q].x); }""")
    check("vertically constrained points line up", d < 1e-6, d)
    m0 = {"free": st()["free"]}

    # vertices of other geometry, dragged or drawn, get the same automatic constraints
    hvp = lambda: pg.evaluate("""() => { const c = window.__skf.sketch.cons;
      return [c.filter((k) => k.type === 'horizontal' && k.p).length, c.filter((k) => k.type === 'vertical' && k.p).length,
              c.filter((k) => k.type === 'midpoint').length]; }""")
    run("sk.line"); clicks((-300, 250), (-150, 280)); pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    h, v, m = hvp()
    drag((-150, 280), (-90, 251))
    check("dragging a line's end level with its other end makes them horizontal", hvp() == [h + 1, v, m], hvp())
    run("sk.line"); clicks((100, 300), (300, 300)); pg.keyboard.press("Escape"); pg.wait_for_timeout(100)
    h, v, m = hvp()
    run("sk.circle"); clicks((200, 300), (230, 330)); run("sk.circle"); pg.wait_for_timeout(100)
    check("a circle centred on a line's middle gets a midpoint constraint", hvp() == [h, v, m + 1], hvp())
    run("sk.rect")
    pg.mouse.move(cx + 300, cy + 300); pg.wait_for_timeout(80)        # over the line's end
    clicks((350, 200)); pg.mouse.move(cx + 420, cy + 260, steps=4); clicks((420, 302))
    run("sk.rect"); pg.wait_for_timeout(100)
    check("a rectangle corner level with a hovered point gets a horizontal constraint", hvp() == [h + 1, v, m + 1], hvp())
    pg.screenshot(path=os.path.join(OUT, "points_other_geometry.png"))
    m0 = {"free": st()["free"]}

    pg.keyboard.press("Enter"); pg.wait_for_timeout(800)
    check("points are kept after the sketch is accepted", st()["free"] == m0["free"])
    b.close()

errors = [e for e in errors if "favicon" not in e]
print("errors:", errors[:10])
sys.exit(1 if fails or errors else 0)
