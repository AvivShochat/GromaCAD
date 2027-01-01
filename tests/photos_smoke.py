"""The Photo dialog in headless Chrome: choose or drop a picture, place it on a face, drag, resize and turn it.
Start the server first:  python engine/server.py --mock   then:  python tests/photos_smoke.py [screenshots folder]
(The shapes themselves are tested with the real engine in tests/photos_engine.py.)"""
import base64
import json
import os
import struct
import sys
import urllib.request
import zlib

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
DOC = "Photos smoke"
fails, errors = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def png(w, h, px):
    """a small PNG of px(x, y) -> (r, g, b)"""
    rows = b"".join(b"\0" + b"".join(bytes(px(x, y)) for x in range(w)) for y in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


shades = png(120, 80, lambda x, y: (x * 2, y * 3, 90))
logo = png(100, 100, lambda x, y: (0, 0, 0) if (x - 50) ** 2 + (y - 50) ** 2 < 1600 and not (40 < x < 60) else (255, 255, 255))

pts = [[-50, -35], [50, -35], [50, 35], [-50, 35]]
doc = {"format": "groma/1", "name": DOC, "activeTab": "st1", "versions": [], "tabs": [
    {"id": "st1", "type": "partStudio", "name": "Plate", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": [
        {"id": "S", "type": "sketch", "name": "Sketch 1", "plane": "Top", "entities": [{"id": "l%d" % i, "type": "line", "a": pts[i], "b": pts[(i + 1) % 4]} for i in range(4)]},
        {"id": "B", "type": "extrude", "name": "Plate", "op": "new", "endType": "blind", "depth": 5, "regions": [{"kind": "region", "sketch": "S", "c": [0, 0, 0]}]}]}]}
urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps(doc).encode(), {"Content-Type": "application/json"})).read()

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1300, "height": 850})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route("**/api/ui/poll*", lambda route: route.fulfill(json={"open": None}))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    js = lambda code, arg=None: pg.evaluate("async (arg) => { const { vp } = await import('/js/viewport.js'), { app } = await import('/js/state.js'), D = await import('/js/dialogs.js'); %s }" % code, arg)

    def wait(code, what, ms=15000):
        for _ in range(ms // 100):
            if js("return !!(%s)" % code):
                return True
            pg.wait_for_timeout(100)
        check("waited for " + what, False)
        return False

    wait("app.results.st1?.parts?.length", "the plate")
    pg.evaluate("document.getElementById('splash')?.remove()")
    js("vp.setView('top', false); vp.fit(false)")
    pg.wait_for_timeout(300)
    at = lambda q: js("const s = vp.project(arg), r = vp.canvas.getBoundingClientRect(); return [s.x + r.left, s.y + r.top]", q)
    f = lambda: js("return D.activeDialog()?.f")
    SHOWN = "D.activeDialog()?.lastResult?.parts?.some((q) => q.pictures?.length)"

    def drag(a, c):
        pg.mouse.move(*a)
        pg.mouse.down()
        for k in (0.2, 0.6, 1):
            pg.mouse.move(a[0] + (c[0] - a[0]) * k, a[1] + (c[1] - a[1]) * k)
        ghost = js("let n = 0; vp.scene.traverse((o) => { if (o.userData.picture === 'ghost') n++; }); return n")
        pg.mouse.up()
        pg.wait_for_timeout(200)
        return ghost

    # ---- choose a photo, click the face
    pg.locator('#toolbar [title^="Photo"]').first.click()
    with pg.expect_file_chooser() as fc:
        pg.get_by_text("Choose picture…").click()
    fc.value.set_files({"name": "My shades.png", "mimeType": "image/png", "buffer": shades})
    wait("D.activeDialog()?.f.file", "the picture to be read")
    q = f()
    check("the picture is kept as PNG with its shape", q["file"].endswith(".png") and abs(q["aspect"] - 1.5) < 1e-6 and q["label"] == "My shades.png", q)
    check("a photo starts as a relief, named after the file", q["look"] == "relief" and q["name"] == "My shades", q)
    check("nothing is red while the face is missing", not pg.locator(".fd-error").first.is_visible())
    pg.mouse.click(*at([0, 0, 5]))
    wait(SHOWN, "the picture on the face")
    wait("D.activeDialog().f.width !== 40", "the picture to be sized to the face")
    q = f()
    check("it starts at 70 % of the face", abs(q["width"] - 70) < 0.6, q["width"])

    # ---- drag, resize, turn
    ghost = drag(at([-20, 10, 5]), at([-10, 15, 5]))
    q = f()
    check("dragging moves it", abs(q["x"] - 10) < 0.5 and abs(q["y"] - 5) < 0.5, (q["x"], q["y"]))
    check("the picture follows while dragging", ghost == 1, ghost)
    w, h = q["width"], q["width"] / 1.5
    drag(at([10 + w / 2, 5 + h / 2, 5]), at([10 + w / 4, 5 + h / 4, 5]))
    q = f()
    check("a corner resizes it", abs(q["width"] - w / 2) < 1, q["width"])
    wpp = js("return vp.worldPerPixel()")
    drag(at([10, 5 + q["width"] / 3 + 26 * wpp, 5]), at([10 + 30, 5, 5]))
    q = f()
    check("the dot turns it", abs(q["angle"] + 90) < 1, q["angle"])
    pg.screenshot(path=os.path.join(OUT, "photo_dialog.png"))
    pg.get_by_text("Fill the face").click()
    q = f()
    check("Fill the face", abs(q["width"] - 100) < 0.6 and q["angle"] == 0 and q["x"] == 0, q)
    pg.locator(".fdialog .seg").get_by_text("Picture", exact=True).click()
    pg.wait_for_timeout(300)
    check("a shown picture has no height", pg.locator(".fdialog").get_by_text("Height", exact=True).count() == 0)
    pg.locator(".fd-btn.ok").click()
    wait("app.results.st1?.parts?.[0]?.pictures?.length", "the finished picture")
    left = js("return { handlers: vp.handlers, n: app.doc.tabs[0].features.length, look: app.doc.tabs[0].features[2].look }")
    check("accepted and cleaned up", left == {"handlers": None, "n": 3, "look": "picture"}, left)
    pg.wait_for_timeout(400)
    pg.screenshot(path=os.path.join(OUT, "photo_shown.png"))

    # ---- drop a logo on the window
    pg.evaluate("""(b64) => { const a = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)), t = new DataTransfer(); t.items.add(new File([a], 'Logo.png', { type: 'image/png' }));
      const c = document.querySelector('canvas'); for (const n of ['dragover', 'drop']) c.dispatchEvent(new DragEvent(n, { dataTransfer: t, bubbles: true, cancelable: true })); }""", base64.b64encode(logo).decode())
    wait("D.activeDialog()?.f.file", "the dropped logo")
    q = f() or {}
    check("a dropped logo starts as a cut-out", q.get("look") == "cut" and q.get("name") == "Logo", q)
    pg.locator(".fd-btn.cancel").click()
    check("cancel leaves no frame", js("return vp.handlers") is None)

    # ---- a file that is no picture
    pg.locator('#toolbar [title^="Photo"]').first.click()
    pg.locator(".fdialog input[type=file]").set_input_files({"name": "x.png", "mimeType": "image/png", "buffer": b"not a picture"})
    pg.wait_for_timeout(500)
    check("a broken file is explained", "can’t be read" in pg.locator(".fdialog").inner_text())
    b.close()

check("no errors in the window", not errors, errors)
sys.exit(1 if fails else 0)
