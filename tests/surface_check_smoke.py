"""Check surfaces in the window and for agents: wall thickness, draft and smoothness in colour, the findings, and the
check_surfaces and screenshot tools. Draft and stripes work with --mock; the rest is tested when the FreeCAD engine runs.
Usage: python tests/surface_check_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import base64, json, os, sys, threading, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Surface smoke %d" % (time.time() * 1000 + os.getpid() % 1000)
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def call(tool, fine=True, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": dict(args, document=DOC)}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if fine and not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"] if fine else r


real = json.load(urllib.request.urlopen(URL + "api/status", timeout=20)).get("engine") == "freecad"
call("create_document", name=DOC)
call("create_sketch", name="S1", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}])
call("extrude", sketch="S1", depth=20)
if real:      # a tray: walls of 2 mm, one of 0.5 mm, rounded corners
    call("fillet", edges="vertical", radius=6)
    call("create_sketch", name="S2", plane="Top", entities=[{"type": "rect", "x": 0.5, "y": 6, "w": 57.5, "h": 28}])
    call("extrude", sketch="S2", depth=18, operation="remove")

COLOUR = """() => { const { vp } = window.groma; return vp.parts.children.map((g) => g.children.filter((o) => o.userData.surfaceCheck).map((o) => o.type)); }"""
ROWS = "() => [...document.querySelectorAll('#surfacePanel .check-row')].map((r) => r.innerText)"


def red(page):
    """share of the model's pixels that are red"""
    return page.evaluate("""() => { const { vp } = window.groma; vp.renderer.render(vp.scene, vp.camera);
      const c = document.createElement('canvas'); c.width = vp.canvas.width; c.height = vp.canvas.height; const g = c.getContext('2d');
      g.drawImage(vp.canvas, 0, 0); const d = g.getImageData(0, 0, c.width, c.height).data; let on = 0, r = 0;
      for (let i = 0; i < d.length; i += 4) if (d[i + 3] > 250) { on++; if (d[i] > 110 && d[i] > 2 * d[i + 1] && d[i] > 2 * d[i + 2]) r++; }
      return r / Math.max(on, 1); }""")


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-webgl", "--ignore-gpu-blocklist"])
    page = b.new_page(viewport={"width": 1280, "height": 800})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load" not in m.text else None)
    page.goto(URL)
    page.wait_for_function("() => window.groma?.vp?.parts?.children.length > 0", timeout=60000)
    page.wait_for_timeout(600)
    press = lambda text: page.locator("#surfacePanel .seg button", has_text=text).first.click()

    page.evaluate("() => window.groma.run('check.surface')")
    page.wait_for_selector("#surfacePanel")
    if real:
        page.wait_for_function("() => document.querySelector('#surfacePanel .check-group')", timeout=60000)
        rows = page.evaluate(ROWS)
        check("the thin wall is listed", len(rows) == 1 and "0.5 mm" in rows[0], rows)
        check("the part is coloured", page.evaluate(COLOUR) == [["Mesh"]], page.evaluate(COLOUR))
        page.evaluate("() => window.groma.vp.setSection({ o: [30, 20, 10], n: [0, -1, 0], offset: 0 })")
        check("  and a section view cuts the colours too", page.evaluate("() => window.groma.vp.parts.children[0].children.find((o) => o.userData.surfaceCheck).material.clippingPlanes.length") == 1)
        page.evaluate("() => { window.groma.vp.setSection(null); window.groma.vp.setView('left', false); }")
        check("  with the thin wall in red", red(page) > 0.3, red(page))
        page.evaluate("() => { window.groma.vp.setView('iso', false); window.groma.vp.fit(false); }")
        page.locator("#surfacePanel .check-row").first.click()
        page.wait_for_timeout(450)
        page.screenshot(path=OUT + "/thickness.png")
        page.fill("#surfacePanel .num input", "0.4 mm")
        page.press("#surfacePanel .num input", "Enter")
        page.wait_for_selector("#surfacePanel .check-ok .sev", timeout=30000)
        text = page.inner_text("#surfacePanel .check-list")
        check("a smaller minimum passes and says the thinnest", "No wall is thinner than 0.4 mm" in text and "0.5 mm" in text, text)
        box = page.locator("#gl").bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_timeout(200)
        tip = page.evaluate("() => document.querySelector('.sc-probe:not([hidden])')?.textContent")
        check("the mouse reads a thickness", bool(tip) and tip.endswith("mm"), tip)
    else:
        page.wait_for_selector("#surfacePanel .check-row.warning")
        check("without FreeCAD it says what is missing", "FreeCAD" in page.inner_text("#surfacePanel .check-list"))

    press("Draft")
    page.wait_for_timeout(300)
    rows = page.evaluate(ROWS)
    check("draft: the upright sides are listed", len(rows) >= 4 and all("Upright" in r for r in rows), rows)
    check("  and red", red(page) > 0.2, red(page))
    page.screenshot(path=OUT + "/draft.png")
    page.evaluate("""() => { const { app } = window.groma; app.selection = [{ kind: 'face', planar: true, n: [1, 1, 1], key: 'x' }]; app.emit('selection'); }""")
    press("Face")
    page.wait_for_timeout(300)
    check("  none along a slanted direction" if not real else "  a slanted direction changes it", len(page.evaluate(ROWS)) < len(rows), page.evaluate(ROWS))
    page.evaluate("() => { const { app } = window.groma; app.selection = []; app.emit('selection'); }")

    press("Smoothness")
    page.wait_for_timeout(300)
    check("stripes are drawn", page.evaluate(COLOUR)[0][:1] == ["Mesh"])
    page.screenshot(path=OUT + "/stripes.png")
    press("How tightly")
    if real:
        page.wait_for_function("() => window.groma.vp.parts.children[0].children.some((o) => o.userData.surfaceCheck)", timeout=30000)
        page.wait_for_selector("#surfacePanel .check-ok .sev")
        check("how tightly it bends: the 6 mm corners end the scale", "6 mm" in page.inner_text("#surfacePanel .sc-legend"), page.inner_text("#surfacePanel .sc-legend"))
        page.screenshot(path=OUT + "/bend.png")
        press("Thickness")
        page.wait_for_timeout(500)
        call("create_sketch", name="S3", plane="Top", entities=[{"type": "rect", "x": 80, "y": 0, "w": 20, "h": 20}])
        call("extrude", sketch="S3", depth=5)
        page.wait_for_selector("#surfacePanel .check-stale", timeout=30000)
        check("a change of the model takes the colours away and offers Check again", page.evaluate(COLOUR)[0] == [])
        page.locator("#surfacePanel .check-stale a").click()
        page.wait_for_function("() => window.groma.vp.parts.children.every((g) => g.children.some((o) => o.userData.surfaceCheck))", timeout=30000)
        check("  which colours both parts", True)
    page.keyboard.press("Escape")
    page.wait_for_timeout(200)
    check("Esc closes it and the part looks as before", page.evaluate("""() => !document.getElementById('surfacePanel') && window.groma.vp.parts.children.every((g) =>
      g.children.every((o) => !o.userData.surfaceCheck && o.material.visible))"""))

    # agents
    if real:
        r = call("check_surfaces", checks=["thickness", "draft", "smoothness"], part="Part 1")["parts"][0]
        check("agent: the same thin wall", len(r["thickness"]["walls"]) == 1 and r["thickness"]["walls"][0]["min_mm"] == 0.5, r["thickness"])
        check("  draft and smoothness", len(r["draft"]["faces"]) >= 4 and r["smoothness"]["tightest_bulge_mm"] == 6, r)
        check("  a wrong direction is explained", "direction" in call("check_surfaces", False, direction="up").get("error", ""))
        got = {}
        th = threading.Thread(target=lambda: got.update(r=call("screenshot", False, view="left", surface_check={"show": "thickness"})))
        th.start()
        while th.is_alive():
            page.wait_for_timeout(200)
        img = json.dumps(got["r"])
        check("agent: a picture in colour", got["r"].get("ok"), img[:300])
        k = img.find("iVBOR")
        if k >= 0:
            open(OUT + "/agent.png", "wb").write(base64.b64decode(img[k:img.index('"', k)]))
        check("  and the window is as it was", page.evaluate(COLOUR) == [[], []], page.evaluate(COLOUR))
    b.close()

check("no page errors", not errors, errors[:5])
print("FAILED: %d" % len(fails) if fails else "all ok")
sys.exit(1 if fails else 0)
