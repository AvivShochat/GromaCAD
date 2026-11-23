"""New sketch tools: slot, polygon, ellipse, spline, arcs, offset, mirror, patterns, symmetric/normal."""
import os, sys
from playwright.sync_api import sync_playwright
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/strata_shots"
errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto("http://127.0.0.1:8765/"); pg.wait_for_timeout(1500)
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, n + ".png"))
    run = lambda a: pg.evaluate(f"() => window.strata.run('{a}')")
    vp = pg.locator("#gl").bounding_box(); cx, cy = vp["x"] + vp["width"] / 2, vp["y"] + vp["height"] / 2
    def clicks(*pts):
        for x, y in pts:
            pg.mouse.move(cx + x, cy + y); pg.wait_for_timeout(40); pg.mouse.click(cx + x, cy + y); pg.wait_for_timeout(60)
    pg.mouse.move(cx, cy); pg.keyboard.press("Shift+S"); pg.wait_for_timeout(300)
    pg.locator(".row.folder").click(); pg.locator(".row.indent", has_text="Top").click(); pg.wait_for_timeout(700)
    run("sk.slot"); clicks((-300, -150), (-180, -150), (-240, -120)); run("sk.slot")
    run("sk.polygon"); pg.keyboard.press("5"); clicks((-60, -150), (-10, -150)); run("sk.polygon")
    run("sk.ellipse"); clicks((120, -150), (190, -150), (120, -120)); run("sk.ellipse")
    run("sk.spline"); clicks((240, -170), (280, -120), (320, -170), (360, -120)); pg.keyboard.press("Escape")
    run("sk.line"); clicks((-300, 50), (-200, 50)); pg.keyboard.press("Escape")
    run("sk.tangentArc"); clicks((-200, 50), (-150, 100)); run("sk.tangentArc")
    run("sk.centerArc"); clicks((0, 80), (60, 80), (0, 20)); run("sk.centerArc")
    # offset the polygon: box-select it, then offset 3 mm
    pg.mouse.move(cx - 120, cy - 220); pg.mouse.down(); pg.mouse.move(cx + 50, cy - 80, steps=5); pg.mouse.up(); pg.wait_for_timeout(200)
    pg.evaluate("() => setTimeout(() => {}, 0)")
    run("sk.offset"); pg.wait_for_timeout(300)
    inp = pg.locator(".modal input")
    if inp.count(): inp.fill("3 mm"); inp.press("Enter")
    pg.wait_for_timeout(400)
    # mirror: vertical construction line as axis, then mirror the slot
    run("sk.line"); clicks((-120, 150), (-120, 250)); pg.keyboard.press("Escape")
    run("sk.mirror"); clicks((-120, 200), (-240, -180)); run("sk.mirror")
    # circular pattern of the ellipse around origin
    pg.mouse.click(cx + 120, cy - 120); pg.wait_for_timeout(100)
    run("sk.circularPattern"); pg.wait_for_timeout(300)
    inp = pg.locator(".modal input")
    if inp.count(): inp.fill("4, 360"); inp.press("Enter")
    pg.wait_for_timeout(500)
    pg.keyboard.press("f"); pg.wait_for_timeout(500)
    shot("40_sketch_tools")
    info = pg.evaluate("""() => { const d = document.querySelector('.fdialog') && window.strata; const sk = window.strata.app; 
      const f = [...document.querySelectorAll('.fdialog')].length; return f; }""")
    stats = pg.evaluate("""() => { const t = window.strata; return null }""")
    pg.keyboard.press("Enter"); pg.wait_for_timeout(800)
    sk = pg.evaluate("""() => { const st = window.strata.app.doc.tabs[0]; const f = st.features[0]; if (!f) return 'no sketch';
      const by = {}; for (const c of f.sketch.curves) by[c.type] = (by[c.type] || 0) + 1;
      const cons = {}; for (const k of f.sketch.cons) cons[k.type] = (cons[k.type] || 0) + 1; return {by, cons}; }""")
    print(sk)
    print(pg.evaluate("""() => { const f = window.strata.app.doc.tabs[0].features[0].sketch; const P = (id) => f.points[id];
      const onC = new Set(f.cons.filter(k => k.type === 'onCircle').map(k => k.pt));
      const circ = f.curves.find(c => c.type === 'circle' && c.construction); const C = P(circ.c);
      const lines = f.curves.filter(c => c.type === 'line' && (onC.has(c.p1)));
      const off = f.curves.filter(c => c.type === 'line' && f.cons.some(k => k.type === 'lineDistance' && k.l2 === c.id));
      const r = (ls) => ls.map(l => Math.hypot(P(l.p1).x - C.x, P(l.p1).y - C.y)).reduce((a,b)=>a+b,0)/ls.length;
      return {orig: r(lines).toFixed(2), offset: r(off).toFixed(2)}; }"""))
    regions = pg.evaluate("() => { const st = window.strata.app.doc.tabs[0]; return window.strata.app.results[st.id]?.sketches?.[0]?.regions.length }")
    print("regions:", regions)
    shot("41_sketch_tools_done")
    b.close()
print("errors:", errors[:10])
