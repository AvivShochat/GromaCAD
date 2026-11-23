"""Headless UI smoke test. Start the server first:  python engine/server.py --mock
Then:  python tests/ui_smoke.py [outdir]
Drives a real sketch -> extrude workflow with the mouse and saves screenshots.
"""
import os
import sys
import time

from playwright.sync_api import sync_playwright

URL = os.environ.get("STRATA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/strata_shots"
os.makedirs(OUT, exist_ok=True)


def main():
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                              args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        pg = b.new_page(viewport={"width": 1500, "height": 900})
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(URL)
        pg.wait_for_timeout(1500)
        shot = lambda n: pg.screenshot(path=os.path.join(OUT, n + ".png"))
        shot("01_start")

        vp = pg.locator("#gl").bounding_box()
        cx, cy = vp["x"] + vp["width"] / 2, vp["y"] + vp["height"] / 2

        # New sketch on Top plane (keyboard shortcut, then pick plane in feature list)
        pg.mouse.move(cx, cy)
        pg.keyboard.press("Shift+S")
        pg.wait_for_timeout(300)
        pg.locator(".row.folder").click()
        pg.locator(".row.indent", has_text="Top").click()
        pg.wait_for_timeout(700)
        shot("02_sketch_mode")

        # Corner rectangle
        pg.keyboard.press("r")
        pg.mouse.click(cx - 150, cy + 100)
        pg.mouse.move(cx + 60, cy - 60)
        pg.wait_for_timeout(150)
        shot("03_rubberband")
        pg.mouse.click(cx + 150, cy - 100)
        # Circle
        pg.keyboard.press("c")
        pg.mouse.click(cx + 250, cy)
        pg.mouse.click(cx + 310, cy)
        pg.keyboard.press("Escape")
        pg.wait_for_timeout(500)
        # Dimension rectangle width
        pg.keyboard.press("d")
        pg.mouse.click(cx, cy - 100)          # top edge: the dimension appears and follows the mouse
        pg.mouse.move(cx + 20, cy - 140); pg.wait_for_timeout(150)
        assert pg.evaluate("!!document.querySelector('.dim-label.preview')"), "no live dimension preview"
        shot("04a_dim_follow")
        pg.mouse.click(cx + 20, cy - 140)     # place it
        pg.wait_for_timeout(200)
        pg.keyboard.type("80")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(200)
        pg.mouse.click(cx + 310, cy)          # circle -> diameter
        pg.mouse.move(cx + 340, cy - 40); pg.wait_for_timeout(100)
        pg.mouse.click(cx + 340, cy - 40)
        pg.wait_for_timeout(200)
        pg.keyboard.type("30")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(200)
        # vertex to vertex: two points, then place
        pts = pg.evaluate("""() => { const s = window.strata.sketch.active; const P = s.d.f.sketch.points;
            const ids = Object.keys(P).filter(k => k !== 'O');
            return ids.map(k => { const v = window.strata.vp.project(window.strata.vp.sk2w(s.frame, [P[k].x, P[k].y]));
              const r = window.strata.vp.canvas.getBoundingClientRect(); return [k, v.x + r.left, v.y + r.top]; }); }""")
        ncons = pg.evaluate("window.strata.sketch.active.d.f.sketch.cons.length")
        (ka, xa, ya), (kb, xb, yb) = pts[0], pts[2]
        pg.mouse.click(xa, ya); pg.mouse.move(xb, yb); pg.wait_for_timeout(50); pg.mouse.click(xb, yb)
        pg.mouse.move((xa + xb) / 2 + 80, (ya + yb) / 2); pg.wait_for_timeout(120)
        shot("04b_dim_two_points")
        pg.mouse.click((xa + xb) / 2 + 80, (ya + yb) / 2)
        pg.wait_for_timeout(200)
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(200)
        assert pg.evaluate("window.strata.sketch.active.d.f.sketch.cons.length") == ncons + 1, "vertex-to-vertex dimension not added"
        pg.keyboard.press("Control+z")        # keep the rest of the test on the original sketch
        pg.wait_for_timeout(200)
        pg.keyboard.press("Escape")
        # auto intersection: a line from the circle/rect crossing to the origin
        pg.keyboard.press("l")
        pg.mouse.move(cx + 50, cy + 60); pg.wait_for_timeout(50)
        pg.mouse.click(cx + 50, cy + 60)
        pg.mouse.move(cx + 260, cy + 120); pg.wait_for_timeout(50)
        pg.mouse.click(cx + 260, cy + 120)
        pg.keyboard.press("Escape")
        pg.keyboard.press("l")
        pg.mouse.move(cx + 60, cy - 60); pg.wait_for_timeout(50)
        pg.mouse.click(cx + 60, cy - 60)
        ix = pg.evaluate("""() => { const v = window.strata.vp; return null; }""")
        pg.mouse.move(cx + 120, cy + 77); pg.wait_for_timeout(120)
        shot("04a_intersection_snap")
        pg.keyboard.press("Escape"); pg.keyboard.press("Escape")
        pg.wait_for_timeout(500)
        shot("04_sketch_done")
        pg.keyboard.press("Enter")  # accept sketch
        pg.wait_for_timeout(800)
        shot("05_after_sketch")

        # Extrude: click region then shortcut
        pg.keyboard.press("Shift+7")
        pg.wait_for_timeout(500)
        pg.keyboard.press("f")
        pg.wait_for_timeout(500)
        shot("06_iso")
        pg.keyboard.press("Shift+E")
        pg.wait_for_timeout(300)
        # click the rectangle region (find via JS: project region center)
        pt = pg.evaluate("""() => { const v = window.strata.vp; const r = window.strata.app.results;
            const st = window.strata.app.doc.tabs[0]; const res = r[st.id]; const reg = res.sketches[0].regions[0];
            const p = v.project(reg.c); const b = v.canvas.getBoundingClientRect(); return [p.x + b.left, p.y + b.top]; }""")
        pg.mouse.click(pt[0], pt[1])
        pg.wait_for_timeout(800)
        shot("07_extrude_dialog")
        # drag the depth arrow (modern CAD-style manipulator)
        end = pg.evaluate("""() => { const v = window.strata.vp; const m = v.manips[0]; if (!m || !m._end) return null;
            const p = v.project(m._end); const b = v.canvas.getBoundingClientRect(); return [p.x + b.left, p.y + b.top]; }""")
        if end:
            pg.mouse.move(end[0], end[1])
            pg.mouse.down()
            for k in range(1, 11):
                pg.mouse.move(end[0], end[1] - 6 * k)
                pg.wait_for_timeout(16)
            pg.mouse.up()
            pg.wait_for_timeout(500)
            print("depth after drag:", pg.locator(".fdialog input[type=text]").first.input_value())
            shot("07b_manip")
        else:
            print("no manipulator found")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(800)
        pg.keyboard.press("f")
        pg.wait_for_timeout(600)
        shot("08_part")

        # Edit the sketch: change width to 120 and see the part update
        pg.locator(".feature-list .row", has_text="Sketch 1").dblclick()
        pg.wait_for_timeout(800)
        lab = pg.locator(".dim-label", has_text="80").first
        if lab.count():
            lab.dblclick()
            pg.wait_for_timeout(150)
            pg.keyboard.press("Control+A")
            pg.keyboard.type("120")
            pg.keyboard.press("Enter")
        pg.wait_for_timeout(300)
        shot("08b_edit_sketch")
        pg.wait_for_timeout(500)
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(800)
        pg.keyboard.press("Shift+7")
        pg.wait_for_timeout(400)
        pg.keyboard.press("f")
        pg.wait_for_timeout(600)
        shot("09_after_edit")

        # Assembly tab
        pg.locator(".tab", has_text="Assembly 1").click()
        pg.wait_for_timeout(400)
        pg.keyboard.press("i")
        pg.wait_for_timeout(300)
        boxes = pg.locator(".fdialog input[type=checkbox]")
        if boxes.count():
            boxes.first.check()
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(800)
        shot("10_assembly")
        b.close()
    print("console errors:", len(errors))
    for e in errors[:30]:
        print("  ", e)


if __name__ == "__main__":
    main()
