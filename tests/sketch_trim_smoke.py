"""Trim / Extend / Split in sketches."""
import os, sys
from playwright.sync_api import sync_playwright
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/strata_shots"
os.makedirs(OUT, exist_ok=True)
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
            pg.mouse.move(cx + x, cy + y); pg.wait_for_timeout(40); pg.mouse.click(cx + x, cy + y); pg.wait_for_timeout(80)
    pg.mouse.move(cx, cy); pg.keyboard.press("Shift+S"); pg.wait_for_timeout(300)
    pg.locator(".row.folder").click(); pg.locator(".row.indent", has_text="Top").click(); pg.wait_for_timeout(700)
    run("sk.circle"); clicks((0, 0), (120, 0)); run("sk.circle")
    run("sk.line"); clicks((-220, 0), (220, 0)); pg.keyboard.press("Escape"); run("sk.line")
    stats = """() => { const f = window.strata.sketch.active.d.f.sketch;
      const by = {}; for (const c of f.curves) by[c.type] = (by[c.type] || 0) + 1; return by; }"""
    print("start", pg.evaluate(stats)); shot("49_start")
    run("sk.trim")
    pg.mouse.move(cx - 180, cy); pg.wait_for_timeout(200); shot("50_trim_hover")
    clicks((-180, 0))                  # left stub of the long line outside the circle
    clicks((0, -120))                  # top half of the circle
    print("after trim", pg.evaluate(stats))
    run("sk.trim")
    run("sk.line"); clicks((-60, -200), (-60, -90)); pg.keyboard.press("Escape"); run("sk.line")   # short vertical line above
    run("sk.extend"); clicks((-60, -95))   # its lower end grows down to the horizontal line
    run("sk.extend")
    run("sk.split"); clicks((60, 0)); run("sk.split")
    print("after extend+split", pg.evaluate(stats))
    shot("51_trim_done")
    print("errors", errors)
    b.close()
