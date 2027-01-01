"""Look and usability: what steps aside by itself, the More button and the tool search, a first extrude, clear messages.
Against a mock engine:  GROMA_URL=http://127.0.0.1:8765/ python tests/design_smoke.py [screenshot folder]"""
import os
import sys
import time

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else None
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  %s" % (info,)))
    if not ok:
        fails.append(name)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                          args=["--no-sandbox", "--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={"width": 1280, "height": 665})
    pg.set_default_timeout(8000)
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    wait, ev = pg.wait_for_timeout, pg.evaluate

    def click(pt):
        x, y = ev("p => { const r = groma.vp.canvas.getBoundingClientRect(), q = groma.vp.project(p); return [r.left + q.x, r.top + q.y]; }", pt)
        pg.mouse.move(x - 6, y - 4); wait(40); pg.mouse.move(x, y, steps=3); wait(100)
        pg.mouse.down(); wait(60); pg.mouse.up(); wait(150)

    def shot(n):
        if OUT:
            os.makedirs(OUT, exist_ok=True)
            pg.screenshot(path=os.path.join(OUT, "design-%s.png" % n))

    def menu(text):
        pg.click("#docMenuBtn"); wait(200)
        pg.locator(".ctx .mi", has_text=text).first.click(); wait(300)

    planes = "groma.vp.planes.children.filter(c => c.visible).length"
    sketches = "groma.vp.sketches.children.filter(c => c.visible).length"
    need = lambda: pg.locator(".fd-need:not([hidden])").all_inner_texts()
    ok = pg.locator("#dialogHost .fd-btn.ok")

    pg.goto(URL); pg.wait_for_function("window.groma?.app.doc"); wait(1500)
    menu("New document"); pg.keyboard.press("Escape"); wait(150)
    check("Esc closes a window", pg.locator(".modal-back").count() == 0)
    ev("groma.vp.camera.zoom = 9")
    menu("New document"); pg.keyboard.type("Design %d" % time.time()); pg.keyboard.press("Enter"); wait(1200)
    check("a new document starts centred", ev("groma.vp.camera.zoom") < 3)
    check("an empty document shows the planes", ev(planes) == 3)

    # the toolbar fits
    for w in (1280, 1000):
        pg.set_viewport_size({"width": w, "height": 665}); wait(300)
        box = pg.locator(".tool-search").bounding_box()
        check("search is on the screen at %d" % w, box["x"] + box["width"] <= w, box)
        check("no tool is cut off at %d" % w, ev("(() => { const t = document.querySelector('.tb-tools'); return t.scrollWidth <= t.clientWidth; })()"))
    pg.click(".tb-more"); wait(200)
    check("More lists the tools that don't fit", pg.locator(".ctx .mi", has_text="Reverse fillet").count() == 1)
    pg.keyboard.press("Escape"); pg.mouse.click(600, 640)
    pg.set_viewport_size({"width": 1900, "height": 800}); wait(300)
    check("a wide window has no More", pg.locator(".tb-more").count() == 0)
    pg.set_viewport_size({"width": 1280, "height": 665}); wait(300)

    # search
    def found(q):
        pg.fill(".tool-search input", q); wait(60)
        return pg.locator(".ts-item b").all_inner_texts()
    for q, first in (("round", "Fillet"), ("hollow", "Shell"), ("bevel", "Chamfer"), ("drill", "Hole"), ("ext", "Extrude")):
        r = found(q)
        check("searching %s finds %s first" % (q, first), r[:1] == [first], r)
    check("cut finds Extrude", "Extrude" in found("cut"))
    check("section view and export are found too", "Section view" in found("section") and "Export STEP" in found("step"))
    found("zzzz"); check("nothing found says so", "No tool called" in pg.locator(".ts-none").inner_text())
    found("p"); pg.keyboard.press("ArrowDown"); check("arrow keys move in the list", pg.locator(".ts-item.on").count() == 1 and ev("[...document.querySelectorAll('.ts-item')].findIndex(x => x.classList.contains('on'))") == 1)
    shot("1-search")
    found("sketch"); pg.keyboard.press("Enter"); wait(500)
    check("Enter starts the tool", pg.locator(".fd-title").inner_text().startswith("Sketch"))

    # a first part
    check("the check is off until a plane is picked", ok.is_disabled() and need(), need())
    click([20, 20, 0]); wait(800)
    pg.keyboard.press("r"); click([-30, -20, 0]); click([30, 20, 0]); wait(200)
    check("Undo works while the tool is on", not pg.locator('[data-tool="sk.undo"]').is_disabled())
    pg.keyboard.press("Escape"); pg.keyboard.press("Enter"); wait(900)
    check("the view turns back to 3D", abs(ev("groma.vp.viewDir().z")) < 0.9)
    pg.keyboard.press("Shift+E"); wait(1200)
    check("the only area is picked by itself", len(ev("groma.app.previewOwner.f.regions")) == 1)
    click([5, 5, 0]); wait(300)
    check("clicking it all the same keeps it", len(ev("groma.app.previewOwner.f.regions")) == 1)
    d = pg.locator("#dialogHost .num input").first
    d.fill("2 mm60"); d.press("Enter"); wait(200)
    check("a number that doesn't work says why", pg.locator(".fd-bad:not([hidden])").count() == 1)
    ok.click(); wait(300)
    check("and is not accepted", pg.locator("#dialogHost .fdialog").count() == 1)
    shot("2-number")
    d.fill("20"); d.press("Enter"); wait(300)
    check("a good number clears it", pg.locator(".fd-bad:not([hidden])").count() == 0)
    pg.locator("#dialogHost .selbox .item").first.hover(); pg.locator("#dialogHost .selbox .x").first.click(); wait(500)
    check("nothing picked: the check is off and says what is missing", ok.is_disabled() and need(), need())
    pg.keyboard.press("Enter"); wait(200)
    check("Enter doesn't accept it either", pg.locator("#dialogHost .fdialog").count() == 1)
    pg.keyboard.press("Escape"); wait(300)
    pg.keyboard.press("Shift+E"); wait(1200); pg.keyboard.press("Enter"); wait(1500)
    check("the part is made", len(ev("groma.app.results[groma.app.activeTabId].parts")) == 1)

    # what steps aside
    check("the planes are out of the way", ev(planes) == 0)
    check("the used sketch too", ev(sketches) == 0)
    row = pg.locator("#leftPanel .row", has_text="Sketch 1")
    row.hover(); wait(150)
    check("pointing at its row shows it", ev(sketches) == 1)
    pg.mouse.move(700, 620); wait(150)
    check("and it goes again", ev(sketches) == 0)
    row.locator(".eye").click(); pg.mouse.move(700, 620); wait(300)
    check("its eye keeps it shown", ev(sketches) == 1)
    row.locator(".eye").click(); pg.mouse.move(700, 620); wait(300)
    check("and hides it", ev(sketches) == 0)
    pg.keyboard.press("Shift+S"); wait(400)
    check("a new sketch brings the planes back", ev(planes) == 3)
    pg.keyboard.press("Escape"); wait(300)
    check("and they go when it is cancelled", ev(planes) == 0)
    pg.keyboard.press("y"); wait(300); check("Y shows the planes", ev(planes) == 3)
    pg.keyboard.press("y"); wait(300); check("Y hides them", ev(planes) == 0)

    # an edge under the mouse is drawn thick
    ev("(() => { const e = groma.vp.parts.children[0].children.find(o => o.userData.kind === 'edge'); groma.vp.setHover(e); })()")
    check("the edge under the mouse is thick", ev("groma.vp.thickOf.size") == 1)
    ev("groma.vp.setHover(null)"); check("and thin again after", ev("groma.vp.thickOf.size") == 0)

    pg.click("#exportBtn"); wait(200)
    t = pg.locator(".ctx").inner_text()
    check("Export / 3D print offers 3MF, STL and STEP", all(x in t for x in ("3MF", "STL", "STEP")), t)
    shot("3-export")
    pg.locator(".ctx .mi", has_text="How to 3D print").click(); wait(600)
    check("its guide opens", "slicer" in pg.locator("#helpPanel").inner_text())
    check("no errors in the window", not errors, errors)
    b.close()

print("\n%s" % ("all passed" if not fails else "%d failed: %s" % (len(fails), ", ".join(fails))))
sys.exit(1 if fails else 0)
