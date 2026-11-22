"""Assembly smoke test (run after ui_smoke.py, which leaves a document with Part 1)."""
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
    pg.locator(".tab", has_text="Assembly 1").click(); pg.wait_for_timeout(600)
    # insert a second instance
    pg.keyboard.press("i"); pg.wait_for_timeout(300)
    pg.locator(".fdialog input[type=checkbox]").first.check(); pg.keyboard.press("Enter"); pg.wait_for_timeout(600)
    pg.keyboard.press("f"); pg.wait_for_timeout(500)
    shot("20_two_instances")
    # face centers of both instances, in screen space
    pts = pg.evaluate("""() => { const v = window.strata.vp; const out = {};
      v.asm.children.forEach((g) => { const faces = g.children.filter((o) => o.userData.kind === 'face' && o.userData.n && o.userData.n[2] > 0.9);
        if (!faces.length) return; const f = faces[0]; const p = new f.position.constructor(...f.userData.c).applyMatrix4(g.matrix);
        const s = v.project(p); const b = v.canvas.getBoundingClientRect(); out[g.userData.inst] = [s.x + b.left, s.y + b.top]; });
      return out; }""")
    ids = list(pts.keys())
    print("instances with top faces:", len(ids))
    pg.keyboard.press("j"); pg.wait_for_timeout(300)
    if len(ids) >= 2:
        pg.mouse.move(*pts[ids[1]]); pg.wait_for_timeout(100); pg.mouse.click(*pts[ids[1]]); pg.wait_for_timeout(300)
        pg.mouse.move(*pts[ids[0]]); pg.wait_for_timeout(100); pg.mouse.click(*pts[ids[0]]); pg.wait_for_timeout(500)
    shot("21_mate_dialog")
    pg.keyboard.press("Enter"); pg.wait_for_timeout(500)
    pg.keyboard.press("f"); pg.wait_for_timeout(500)
    shot("22_mated")
    print("mates:", pg.evaluate("() => window.strata.app.doc.tabs.find(t => t.type==='assembly').mates.length"))
    b.close()
print("errors:", errors[:10])
