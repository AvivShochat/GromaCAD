"""Sketch: show / hide constraints and dimensions, constraint icons, constraints of the hovered item.

Needs a server (python engine/server.py --mock) at GROMA_URL (default http://127.0.0.1:8765/).
Exits 1 on any failure.
"""
import json
import os
import sys
import time
import urllib.request
from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
fails, errors = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info else ""))
    if not ok:
        fails.append(name)


# a fresh document of its own, so earlier tests' documents don't matter
DOC = "Sketch visibility %d" % int(time.time())
req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": "create_document", "arguments": {"name": DOC}}).encode(),
                             {"Content-Type": "application/json"})
assert json.load(urllib.request.urlopen(req, timeout=60)).get("ok"), "create_document failed"

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(URL); pg.wait_for_timeout(500)
    pg.evaluate("(d) => { localStorage.removeItem('groma.sketch.visibility'); localStorage.setItem('groma.lastDoc', d); }", DOC)
    pg.reload(); pg.wait_for_timeout(1500)
    n_feat0 = pg.evaluate("() => window.groma.app.doc.tabs[0].features.length")
    run = lambda a: pg.evaluate(f"() => window.groma.run('{a}')")
    glyphs = lambda: pg.locator("#labels .cons-glyph:not(.infer)").count()
    dims = lambda: pg.locator("#labels .dim-label").count()
    vp = pg.locator("#gl").bounding_box(); cx, cy = vp["x"] + vp["width"] / 2, vp["y"] + vp["height"] / 2

    def click(x, y):
        pg.mouse.move(cx + x, cy + y); pg.wait_for_timeout(40); pg.mouse.click(cx + x, cy + y); pg.wait_for_timeout(80)

    pg.mouse.move(cx, cy); pg.keyboard.press("Shift+S"); pg.wait_for_timeout(300)
    pg.locator(".row.folder").click(); pg.locator(".row.indent", has_text="Top").click(); pg.wait_for_timeout(700)
    run("sk.rect"); click(-200, -100); click(100, 100); run("sk.rect")
    # a dimension on the top edge
    run("sk.dimension"); click(-50, -100); click(-50, -160); pg.wait_for_timeout(200)
    if pg.locator(".dim-input").count():
        pg.locator(".dim-input").press("Enter")
    pg.keyboard.press("Escape"); pg.mouse.move(cx + 300, cy + 250); pg.wait_for_timeout(300)

    n0 = glyphs()
    check("constraints shown by default", n0 > 0, f"{n0} glyphs")
    check("glyphs are icons, not letters",
          pg.locator("#labels .cons-glyph:not(.infer) svg").count() == n0 and pg.evaluate(
              "() => [...document.querySelectorAll('#labels .cons-glyph')].every(g => !g.textContent.trim())"))
    check("dimension shown", dims() == 1, f"{dims()} labels")
    check("toolbar buttons pressed while shown",
          pg.locator('[data-tool="sk.toggleConstraints"].active').count() == 1 and pg.locator('[data-tool="sk.toggleDimensions"].active').count() == 1)

    pg.keyboard.press("Shift+K"); pg.wait_for_timeout(300)
    check("Shift+K hides constraints", glyphs() == 0, f"{glyphs()} glyphs")
    check("dimensions stay", dims() == 1)
    check("toolbar shows constraints hidden", pg.locator('[data-tool="sk.toggleConstraints"].active').count() == 0)

    # hover the left edge: its constraints appear, highlighted
    pg.mouse.move(cx - 200, cy + 30); pg.wait_for_timeout(300)
    hov, hl = glyphs(), pg.locator("#labels .cons-glyph.hl").count()
    check("hovered edge shows its constraints while hidden", hov > 0 and hov == hl, f"{hov} shown, {hl} highlighted")
    # hover a corner point
    pg.mouse.move(cx - 200, cy - 100); pg.wait_for_timeout(300)
    check("hovered point shows its constraints", glyphs() > 0, f"{glyphs()} glyphs")
    pg.mouse.move(cx + 300, cy + 250); pg.wait_for_timeout(300)
    check("leaving hides them again", glyphs() == 0)

    pg.locator('[data-tool="sk.toggleDimensions"]').click(); pg.wait_for_timeout(300)
    check("toolbar button hides dimensions", dims() == 0)
    check("sketch keeps the dimension", pg.evaluate(
        "() => window.groma.sketch.active.d.f.sketch.cons.filter(k => k.type === 'length' || k.type.endsWith('Distance')).length") >= 1)

    pg.keyboard.press("Shift+K"); pg.wait_for_timeout(300)
    pg.mouse.move(cx - 200, cy + 30); pg.wait_for_timeout(300)
    check("shown again: all glyphs, hovered ones highlighted",
          glyphs() == n0 and 0 < pg.locator("#labels .cons-glyph.hl").count() < n0, f"{glyphs()} / {n0}")

    # a new dimension brings dimensions back
    pg.keyboard.press("Escape")
    run("sk.dimension"); click(100, 0); click(160, 0); pg.wait_for_timeout(200)
    if pg.locator(".dim-input").count():
        pg.locator(".dim-input").press("Enter")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    check("adding a dimension shows dimensions again", dims() == 2, f"{dims()} labels")

    # the choice is remembered
    pg.keyboard.press("Shift+K"); pg.wait_for_timeout(200)
    check("remembered", pg.evaluate("() => localStorage.getItem('groma.sketch.visibility')") == '{"constraints":false,"dimensions":true}')
    pg.keyboard.press("Shift+K")
    pg.locator(".fd-btn.cancel").click(); pg.wait_for_timeout(300)  # leave the document as it was
    check("sketch cancelled, document unchanged", pg.evaluate("() => !window.groma.sketch.active && window.groma.app.doc.tabs[0].features.length") == n_feat0)
    check("no page errors", not errors, "; ".join(errors[:3]))
    b.close()

print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
