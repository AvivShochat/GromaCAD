"""Plane + linear pattern + mirror via the UI (run after ui_smoke.py)."""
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
    pg.locator(".tab", has_text="Part Studio 1").click(); pg.wait_for_timeout(500)
    # Plane offset from Front
    pg.evaluate("() => window.strata.run('tool.plane')"); pg.wait_for_timeout(300)
    if not pg.locator(".row.indent", has_text="Front").count():
        pg.locator(".row.folder").click()
    pg.locator(".row.indent", has_text="Front").click(); pg.wait_for_timeout(200)
    inp = pg.locator(".fdialog input[type=text]").first
    inp.fill("40"); inp.press("Enter"); pg.wait_for_timeout(400)
    shot("30_plane_dialog")
    pg.keyboard.press("Enter"); pg.wait_for_timeout(500)
    # Linear pattern: part from parts list, direction = a straight edge
    pg.evaluate("() => window.strata.run('tool.linearPattern')"); pg.wait_for_timeout(300)
    pg.locator(".parts-list .row").first.click(); pg.wait_for_timeout(200)
    pg.locator(".selbox").nth(1).dispatch_event("mousedown"); pg.wait_for_timeout(100)
    pt = pg.evaluate("""() => { const v = window.strata.vp; let best = null;
      v.parts.traverse((o) => { const d = o.userData; if (d.kind === 'edge' && d.curve === 'line' && Math.abs(d.a[0]-d.b[0]) > 1) best = best || d; });
      if (!best) return null; const p = v.project(best.c); const r = v.canvas.getBoundingClientRect(); return [p.x + r.left, p.y + r.top]; }""")
    print("edge pt", pt)
    if pt:
        pg.mouse.move(pt[0], pt[1]); pg.wait_for_timeout(100); pg.mouse.click(pt[0], pt[1]); pg.wait_for_timeout(500)
    shot("31_pattern_dialog")
    pg.keyboard.press("Enter"); pg.wait_for_timeout(600)
    pg.keyboard.press("f"); pg.wait_for_timeout(500)
    shot("32_after_pattern")
    feats = pg.evaluate("() => window.strata.app.doc.tabs[0].features.map(f => f.type + ':' + JSON.stringify(window.strata.app.results[window.strata.app.doc.tabs[0].id].errors[f.id] || 'ok'))")
    print(feats)
    print("parts:", pg.locator(".parts-list .row").count())
    # measure: click a top face
    pt = pg.evaluate("""() => { const v = window.strata.vp; let best = null;
      v.parts.traverse((o) => { const d = o.userData; if (d.kind === 'face' && d.n && d.n[2] > 0.9) best = best || d; });
      const p = v.project(best.c); const r = v.canvas.getBoundingClientRect(); return [p.x + r.left, p.y + r.top]; }""")
    pg.mouse.click(pt[0], pt[1]); pg.wait_for_timeout(300)
    print("measure:", pg.locator("#measure").inner_text().replace("\n", " | "))
    # sketch on the top face + Use an edge
    pg.mouse.click(pt[0], pt[1], button="right"); pg.wait_for_timeout(200)
    pg.locator(".ctx .mi", has_text="New sketch").click(); pg.wait_for_timeout(800)
    pg.keyboard.press("u")
    e = pg.evaluate("""() => { const v = window.strata.vp; let best = null;
      v.parts.traverse((o) => { const d = o.userData; if (d.kind === 'edge' && d.curve === 'line') best = best || d; });
      const p = v.project(best.c); const r = v.canvas.getBoundingClientRect(); return [p.x + r.left, p.y + r.top]; }""")
    pg.mouse.move(e[0], e[1]); pg.wait_for_timeout(100); pg.mouse.click(e[0], e[1]); pg.wait_for_timeout(400)
    shot("33_use_edge")
    print("used curves:", pg.evaluate("() => { const d = window.strata.app; return document.querySelectorAll('.fdialog').length; }"))
    b.close()
print("errors:", errors[:10])
