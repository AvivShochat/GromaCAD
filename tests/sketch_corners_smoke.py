"""Sketch fillet, chamfer and text with the mouse, plus typed sizes, reference dimensions, tangent circles, lines in line,
the 3-point circle and the aligned rectangle. Needs a server (--mock is enough).
Usage: python tests/sketch_corners_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import json, os, sys, time, urllib.request
from playwright.sync_api import sync_playwright
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765")
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
errors, fails = [], []

def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  " + str(info) if info != "" and not ok else ""))
    if not ok:
        fails.append(name)

HELP = """() => { const G = window.groma; window.T = {
  sk: () => G.sketch.active.d.f.sketch,
  n: (t) => T.sk().curves.filter((c) => c.type === t && !c.construction).length,
  cons: (t) => T.sk().cons.filter((k) => k.type === t),
  px: (x, y) => { const f = G.sketch.active.frame, p = G.vp.project(G.vp.sk2w(f, [x, y])), r = document.getElementById('gl').getBoundingClientRect(); return [r.left + p.x, r.top + p.y]; },
  dof: () => G.sketch.active.analysis.dof }; }"""

# its own empty document: the view of whatever the test before left open may be zoomed in, so the clicks would miss
DOC = "Sketch corners %d" % time.time()
urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps({"format": "groma/1", "name": DOC, "activeTab": "p1", "versions": [], "tabs": [
    {"id": "p1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": []}]}).encode(),
    {"Content-Type": "application/json"})).read()


def own_document(route):       # an agent test that ran just before must not pull the window to its document
    r = route.fetch()
    route.fulfill(response=r, json=dict(r.json(), open=None))


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.route("**/api/ui/poll*", own_document)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL); pg.wait_for_timeout(1500)
    ev = lambda s: pg.evaluate("() => " + s)
    run = lambda a: ev(f"window.groma.run('{a}')")
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, n + ".png"))
    wait = pg.wait_for_timeout
    pg.evaluate(HELP)
    check("its own document is open", ev("window.groma.app.doc.name || window.groma.app.docName") == DOC)

    def new_sketch():
        tab = pg.locator(".tab", has_text="Part Design")
        if tab.count(): tab.first.click(); wait(300)
        box = pg.locator("#gl").bounding_box()
        pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        pg.keyboard.press("Shift+S"); wait(300)
        top = pg.locator(".row.indent", has_text="Top")
        if not top.first.is_visible(): pg.locator(".row.folder").first.click(); wait(200)
        top.first.click(); wait(900)

    def click(*pts):                          # sketch coordinates in mm
        for x, y in pts:
            px, py = pg.evaluate("([x, y]) => T.px(x, y)", [x, y])
            pg.mouse.move(px, py); wait(60); pg.mouse.click(px, py); wait(100)

    def hover(x, y):
        pg.mouse.move(*pg.evaluate("([x, y]) => T.px(x, y)", [x, y])); wait(100)

    def finish():
        for _ in range(3): pg.keyboard.press("Escape"); wait(60)
        pg.keyboard.press("Enter"); wait(900)

    # ---- a rectangle with typed sizes, then fillets with the mouse
    new_sketch()
    run("sk.rect"); click((0, 0)); hover(40, 25)
    pg.keyboard.type("60, 40"); shot("50_typed_size"); pg.keyboard.press("Enter"); wait(200)
    check("typed rectangle is 60 x 40 and fully defined", ev("T.dof()") == 0 and sorted(ev("T.cons('length').map((k) => k.value)")) == [40, 60], ev("T.cons('length')"))
    check("the panel says fully defined", "Fully defined" in pg.locator(".sk-status").inner_text())
    pg.keyboard.press("Shift+F"); wait(100)
    check("Shift+F picks the fillet tool with its radius field", ev("window.groma.sketch.active.tool") == "fillet" and pg.locator('[data-opt="radius"]').count() == 1)
    hover(60, 40); shot("51_fillet_preview")
    check("hovering a corner previews the arc", ev("!!window.groma.sketch.active.trimHover?.pl"))
    click((60, 40))
    ev("document.activeElement.blur()")       # as on a slow computer: the radius is typed before its box has the focus
    pg.keyboard.type("8"); pg.keyboard.press("Enter"); wait(200)
    click((0, 40))
    check("two arcs, the second equal to the first", ev("T.n('arc')") == 2 and ev("T.cons('radius').map((k) => k.value)") == [8] and ev("T.cons('equal').length") == 1)
    check("the typed radius is kept for the next corner", pg.locator('[data-opt="radius"]').input_value() == "8 mm")
    # two lines instead of their corner
    click((60, 15), (30, 0))
    check("clicking two lines rounds their corner", ev("T.n('arc')") == 3)
    check("still fully defined, still 60 x 40", ev("T.dof()") == 0 and pg.locator(".dim-label", has_text="60 mm").count() == 1)
    pg.locator('[data-opt="radius"]').fill("90"); wait(60)
    before = ev("JSON.stringify(T.sk())")
    click((0, 0))
    check("a radius that is too big changes nothing", ev("JSON.stringify(T.sk())") == before and "too big" in pg.locator("#toast").inner_text())
    pg.locator('[data-opt="radius"]').fill("8")
    # ---- chamfer the last corner
    pg.keyboard.press("Escape"); run("sk.chamfer"); wait(80)
    pg.locator(".sk-panel .seg button", has_text="Two sizes").click(); wait(60)
    pg.locator('[data-opt="d1"]').fill("6"); pg.locator('[data-opt="d2"]').fill("10"); hover(0, 0); shot("52_chamfer_preview")
    click((0, 0)); pg.keyboard.press("Escape"); wait(150)
    check("two-distance chamfer", ev("T.n('line')") == 5 and sorted(ev("T.cons('distance').map((k) => k.value)"))[:2] == [6, 10], ev("T.cons('distance')"))
    pg.keyboard.press("Escape"); wait(100); shot("53_corners")
    u = ev("T.n('arc')")
    pg.keyboard.press("Control+z"); wait(150)
    check("undo takes back the chamfer only", ev("T.n('line')") == 4 and ev("T.n('arc')") == u)
    pg.keyboard.press("Control+y"); wait(150)
    # ---- reference dimension
    run("sk.dimension"); click((60, 12), (80, 12)); wait(100)
    ref = ev("T.sk().cons.filter((k) => k.driven).map((k) => k.value)")
    check("a size that is already fixed becomes a reference", len(ref) == 1 and abs(ref[0] - 24) < 1e-6 and pg.locator(".dim-label.driven", has_text="(24 mm)").count() == 1, ref)
    pg.keyboard.press("Enter"); pg.wait_for_timeout(150)
    check("Enter after a reference dimension keeps the sketch open", ev("!!window.groma.sketch.active"))
    pg.keyboard.press("Escape")
    finish()
    f = ev("window.groma.app.doc.tabs[0].features.at(-1)")
    regs = ev("window.groma.app.results[window.groma.app.doc.tabs[0].id].sketches.at(-1).regions.map((r) => r.a)")
    want = 60 * 40 - 3 * (64 - 3.14159265 * 16) - 30
    check("the engine sees one region of the right area", len(regs) == 1 and abs(regs[0] - want) < want * 0.002, (regs, want))

    # ---- all corners at once: select the shape, then the tool
    new_sketch()
    run("sk.centerRect"); click((0, 0)); hover(20, 12); pg.keyboard.type("50,30"); pg.keyboard.press("Enter"); wait(150)
    run("sk.centerRect"); wait(60)
    ev("(() => { const s = window.groma.sketch.active; for (const c of T.sk().curves) if (!c.construction) s.selected.add('cv:' + c.id); })()")
    pg.locator('[data-tool="sk.fillet"]').click(); wait(200)
    check("fillet on a selected rectangle rounds all four corners", ev("T.n('arc')") == 4 and ev("T.cons('radius').length") == 1 and ev("T.dof()") == 0, ev("T.dof()"))
    pg.keyboard.press("Escape")
    # ---- more shapes and constraints
    run("sk.circle3"); click((50, 0), (60, 10), (70, 0)); run("sk.circle3")
    check("circle through three points", ev("T.sk().curves.some((c) => c.type === 'circle' && Math.abs(c.r - 10) < 0.3)"), ev("T.sk().curves.filter((c) => c.type === 'circle')"))
    run("sk.circle"); click((85, 0), (85, 8)); run("sk.circle")
    run("sk.tangent"); click((60, 10), (85, 8)); wait(100); pg.keyboard.press("Escape")
    check("two circles made tangent", ev("(() => { const c = T.sk().curves.filter((x) => x.type === 'circle'), P = T.sk().points; return Math.abs(Math.hypot(P[c[0].c].x - P[c[1].c].x, P[c[0].c].y - P[c[1].c].y) - c[0].r - c[1].r) < 1e-4; })()"))
    run("sk.alignedRect"); click((-70, -30), (-45, -20), (-50, -8)); run("sk.alignedRect")
    check("aligned rectangle", ev("T.cons('perpendicular').length") == 1 and ev("T.cons('parallel').length") == 2)
    run("sk.line"); click((-60, 25)); hover(-45, 31); pg.keyboard.type("15"); pg.keyboard.press("Enter"); wait(100); pg.keyboard.press("Escape")
    check("typed line length", 15 in ev("T.cons('length').map((k) => k.value)"))
    run("sk.line"); click((-35, 38), (-20, 40)); pg.keyboard.press("Escape")
    ev("(() => { const s = window.groma.sketch.active; s.tool = null; s.selected.clear(); for (const c of T.sk().curves.filter((x) => x.type === 'line' && !x.construction).slice(-2)) s.selected.add('cv:' + c.id); })()")
    run("sk.coincident"); wait(100)
    check("two lines put in line", ev("T.cons('onLine').filter((k) => !k.quiet).length") == 2)
    shot("54_shapes")
    finish()

    # ---- text
    new_sketch()
    pg.keyboard.press("Shift+T"); wait(500)
    check("text tool lists fonts", pg.locator('[data-opt="font"] option').count() >= 3)
    pg.locator('[data-opt="text"]').fill("GROMA"); pg.locator('[data-opt="height"]').fill("12"); wait(300)
    hover(-30, 5); shot("55_text_preview")
    click((-30, 5)); wait(300)
    check("text placed, 12 high, with its field ready", ev("T.n('text')") == 1 and ev("T.cons('length').map((k) => k.value)") == [12]
          and ev("document.activeElement?.dataset.opt") == "text")
    w = ev("(() => { const t = T.sk().curves.find((c) => c.type === 'text'), P = T.sk().points; return P[t.pts[1]].x - P[t.pts[0]].x; })()")
    pg.keyboard.type("GROMA 26"); wait(500)
    w2 = ev("(() => { const t = T.sk().curves.find((c) => c.type === 'text'), P = T.sk().points; return [P[t.pts[1]].x - P[t.pts[0]].x, P[t.pts[3]].y - P[t.pts[0]].y, P[t.pts[0]].x]; })()")
    check("typing changes it live and keeps its height and start", w2[0] > w * 1.3 and abs(w2[1] - 12) < 1e-6 and abs(w2[2] + 30) < 0.5, (w, w2))
    shot("56_text")
    pg.locator('[data-opt="text"]').fill("שלום 26"); wait(500); shot("57_text_hebrew")
    pg.locator('[data-opt="font"]').select_option("Allerta Stencil|Regular"); wait(400)
    check("a font without those letters says so", "has no" in pg.locator('[data-err="text"]').inner_text())
    pg.locator('[data-opt="font"]').select_option("Heebo|Bold"); wait(400)
    pg.locator('[data-opt="text"]').fill("GROMA"); wait(400)
    pg.keyboard.press("Escape"); wait(100)
    # mirrored about a vertical line, then taken back
    run("sk.line"); click((55, -20), (55, 30)); pg.keyboard.press("Escape"); wait(60)
    ev("(() => { const s = window.groma.sketch.active; s.selected.clear(); s.selected.add('cv:' + T.sk().curves.find((c) => c.type === 'text').id); })()")
    run("sk.mirror"); click((55, 25)); wait(200)
    m = ev("T.sk().curves.filter((c) => c.type === 'text').map((c) => { const P = T.sk().points; return [!!c.mirror, P[c.pts[0]].x, P[c.pts[1]].x]; })")
    check("a mirrored text reads backwards", len(m) == 2 and m[1][0] and m[1][2] < m[1][1] and abs(m[0][1] + m[1][1] - 110) < 1, m)
    shot("57b_text_mirrored"); pg.keyboard.press("Escape"); wait(60)
    pg.keyboard.press("Control+z"); wait(150)
    check("undo removes the copy and its box", ev("T.n('text')") == 1 and ev("T.sk().curves.length") == 6, ev("T.sk().curves.length"))
    finish()
    r = ev("(() => { const a = window.groma.app, s = a.results[a.doc.tabs[0].id].sketches.at(-1); return [s.regions.length, a.results[a.doc.tabs[0].id].errors]; })()")
    check("the text is one region", r[0] == 1 and not r[1], r)
    # extrude it by clicking on a letter
    pg.keyboard.press("Shift+7"); wait(300)
    n0 = ev("window.groma.app.results[window.groma.app.doc.tabs[0].id].parts.length")
    ev("(() => { const a = window.groma.app, st = a.doc.tabs[0], sk = a.results[st.id].sketches.at(-1), r = sk.regions[0]; a.selection = [{ kind: 'region', sketch: sk.id, c: r.c, a: r.a, key: `r|${sk.id}|0`, label: 'Text' }]; })()")
    pg.keyboard.press("Shift+E"); wait(1200); pg.keyboard.press("Enter"); wait(1500)
    n1 = ev("window.groma.app.results[window.groma.app.doc.tabs[0].id].parts.length")
    check("the text extrudes", n1 > n0, (n0, n1)); shot("58_text_extruded")
    # opening it again: double-click a letter to edit the text
    b.close()
if errors: print("page errors:", errors[:10])
print("FAILED: %s" % fails if fails else "all sketch corner and text checks passed")
sys.exit(1 if fails or errors else 0)
