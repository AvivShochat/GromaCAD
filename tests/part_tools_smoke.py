"""Part tool dialogs in the window: sketch points picked for a Hole ("add the other points"), the size table, Draft,
Rib, the extrude end options and the variable fillet. Works on --mock (what the dialogs store); with the FreeCAD
engine it also checks the volumes. Usage: python tests/part_tools_smoke.py [screenshot dir]
GROMA_URL or GROMA_PORT pick the server (default port 8765). Exits 1 on a failed check or a page error."""
import json, math, os, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Part tools smoke %d" % int(time.time())
errors, fails = [], []
web = urllib.request.build_opener(urllib.request.ProxyHandler({}))
REAL = json.load(web.open(URL + "api/status"))["engine"] == "freecad"


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(web.open(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


with sync_playwright() as p:
    call("create_document", name=DOC)
    call("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}])
    call("extrude", sketch="Plate", depth=10)
    call("create_sketch", plane={"face": "top"}, name="Spots", entities=[{"type": "point", "x": x, "y": y} for x in (-30, 30) for y in (-15, 15)])
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.set_default_timeout(8000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_function("window.groma?.app?.docName === %s" % json.dumps(DOC))
    pg.wait_for_timeout(1500)
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, "parttools_" + n + ".png"))
    feats = lambda: pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'partStudio').features")
    volume = lambda: pg.evaluate("(Object.values(groma.app.results)[0].parts || []).reduce((s, q) => s + (q.volume || 0), 0)")
    dialog = pg.locator(".fdialog")
    row = lambda label: dialog.locator(".field", has=pg.locator("label", has_text=label)).first

    def click3d(x, y, z):
        q = pg.evaluate("(p) => { const { vp } = groma, r = vp.canvas.getBoundingClientRect(), s = vp.project(p); return [r.left + s.x, r.top + s.y]; }", [x, y, z])
        pg.mouse.move(*q); pg.mouse.click(*q); pg.wait_for_timeout(300)

    def tool(name):
        pg.evaluate("groma.app.selection = []")
        pg.mouse.move(900, 860)
        pg.locator(f"#toolbar [data-tool='tool.{name}']").first.click()
        pg.wait_for_selector(".fdialog")

    def accept():
        pg.wait_for_timeout(700)
        err = dialog.locator(".fd-error")
        if REAL:
            check("no error in the dialog", not err.is_visible(), err.is_visible() and err.text_content())
        dialog.locator(".fd-btn.ok").click(); pg.wait_for_timeout(900)
        return feats()[-1]

    # Hole at sketch points
    tool("hole")
    click3d(30, -15, 10)  # the one at (-30, -15) is behind the dialog
    check("a sketch point is picked", dialog.locator(".selbox .item", has_text="Point of Spots").count() == 1)
    dialog.locator("button", has_text="Add the other 3 points").click(); pg.wait_for_timeout(200)
    check("one click adds the other points", dialog.locator(".selbox .item").count() == 4)
    dialog.locator(".seg.tabs button", has_text="Counterbore").click()
    row("Size").locator("select").select_option("M4")
    check("the table's sizes are shown", "counterbore ⌀8 × 4.4 mm" in dialog.text_content(), dialog.text_content())
    pg.wait_for_timeout(900); shot("hole")
    f = accept()
    check("hole stored", (f["type"], f["style"], f["size"], len(f["locations"])) == ("hole", "counterbore", "M4", 4), f)
    if REAL:
        want = 40000 - 4 * math.pi * (16 * 4.4 + 2.25 ** 2 * 5.6)
        check("hole volume", abs(volume() - want) < 1, (volume(), want))

    # Extrude: start offset, draft and a second direction
    call("create_sketch", plane="Top", name="Post", entities=[{"type": "rect", "cx": 0, "cy": 60, "w": 20, "h": 20}])
    pg.wait_for_timeout(2500)
    v0 = volume()
    tool("extrude")
    click3d(0, 60, 0)
    row("Depth").locator("input").fill("10"); row("Depth").locator("input").press("Enter")
    for label in ("Second direction", "Draft", "Start offset"):
        dialog.locator("label.check", has_text=label).locator("input").check(); pg.wait_for_timeout(150)
    for label, v in (("Offset from the sketch", "2"), ("Draft angle", "5"), ("Second depth", "6")):
        row(label).locator("input").fill(v); row(label).locator("input").press("Enter")
    pg.wait_for_timeout(900); shot("extrude")
    f = accept()
    check("extrude options stored", (f.get("startOffset"), f.get("draftAngle"), f.get("second"), f.get("depth2"), f.get("endType2")) == (2, 5, True, 6, "blind"), f)
    if REAL:
        t = math.tan(math.radians(5))
        pr = lambda h: 400 * h - 40 * t * h * h + 4 * t * t * h ** 3 / 3
        check("extrude volume", abs(volume() - v0 - pr(10) - pr(6)) < 1, (volume() - v0, pr(10) + pr(6)))

    # Up to face: the next pick is the face
    call("create_sketch", plane="Top", name="Pin", entities=[{"type": "circle", "cx": 60, "cy": 0, "r": 8}])
    pg.wait_for_timeout(2500)
    v0 = volume()
    tool("extrude")
    click3d(60, 0, 0)
    row("End type").locator("select").select_option("upToFace"); pg.wait_for_timeout(200)
    check("the end face box waits for a pick", "Select a face or plane" in dialog.locator(".selbox.active").text_content())
    click3d(0, 0, 10)
    f = accept()
    check("up to face stored", f["endType"] == "upToFace" and (f.get("endRef") or {}).get("kind") == "face", f)
    if REAL:
        check("up to face volume", abs(volume() - v0 - math.pi * 640) < 1, volume() - v0)

    # Draft, Rib (in a toolbar group) and the variable fillet
    tool("draft")
    click3d(0, 0, 10)
    check("faces are picked after the neutral plane", dialog.locator(".selbox").nth(1).evaluate("(e) => e.classList.contains('active')"))
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    pg.evaluate("groma.app.selection = []")
    pg.locator("#toolbar [data-tool='tool.draft'] .caret").click()
    pg.locator(".ctx .mi", has_text="Rib:").dispatch_event("mousedown"); pg.wait_for_timeout(400)
    check("rib dialog", "Rib profile" in dialog.text_content()); shot("rib")
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    tool("fillet")
    click3d(20, -25, 10)
    dialog.locator("label.check", has_text="Variable radius").locator("input").check(); pg.wait_for_timeout(200)
    row("End radius").locator("input").fill("6"); row("End radius").locator("input").press("Enter")
    pg.wait_for_timeout(900); shot("fillet")
    f = accept()
    check("variable fillet stored", (f["type"], f.get("variable"), f.get("radius"), f.get("radius2")) == ("fillet", True, 2, 6), f)
    check("no errors after all of it", not REAL or not pg.evaluate("Object.keys(Object.values(groma.app.results)[0].errors || {}).length"))
    b.close()

# The same tools for AI agents (the mock engine cannot build them)
if REAL:
    call("create_document", name=DOC + " agent")
    call("create_sketch", plane="Top", name="Base", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}])
    vol = lambda r: sum(q["volume_mm3"] for q in r["parts"])
    vol0 = vol(call("extrude", sketch="Base", depth=10))
    call("create_sketch", plane={"face": "top"}, name="Pts", entities=[{"type": "point", "x": -20, "y": 0}, {"type": "point", "x": 20, "y": 0}])
    r = call("hole", sketch="Pts", size="M5", tapped=True)
    check("agent: tapped holes", abs(vol0 - vol(r) - 2 * math.pi * 2.1 ** 2 * 10) < 0.5, vol0 - vol(r))
    v = vol(r)
    r = call("draft", part="Part 1", faces=["front", "back"], neutral="Top", angle=5)
    check("agent: draft", abs(v - vol(r) - 2 * 80 * 10 * 10 * math.tan(math.radians(5)) / 2) < 0.5, v - vol(r))
    v = vol(r)
    r = call("fillet", part="Part 1", edges=[40, 0, 10], radius=1, end_radius=3)
    check("agent: variable fillet", 0 < v - vol(r) < 50 * (1 - math.pi / 4) * 9, v - vol(r))
    call("create_document", name=DOC + " agent rib")
    call("create_sketch", plane="Right", name="L", entities=[{"type": "polyline", "points": [[0, 0], [40, 0], [40, 5], [5, 5], [5, 40], [0, 40]], "closed": True}])
    v = vol(call("extrude", sketch="L", depth=30, end="symmetric"))
    call("create_sketch", plane="Right", name="Gusset", entities=[{"type": "line", "x1": 5, "y1": 25, "x2": 25, "y2": 5}])
    r = call("rib", sketch="Gusset", thickness=4)
    check("agent: rib", abs(vol(r) - v - 20 * 20 / 2 * 4) < 0.5, vol(r) - v)
    for name, args in (("hole", {"sketch": "Gusset", "size": "M5"}), ("extrude", {"sketch": "L", "end": "up_to_face"})):
        try:
            call(name, **args); check("agent: %s refuses missing input" % name, False)
        except SystemExit as e:
            check("agent: %s refuses missing input" % name, "needs" in str(e), e)

# The UI tests that follow draw in the document used last: leave them an empty one
call("create_document", name=DOC + " end")
check("no page errors", not errors, errors[:3])
print("%d failed" % len(fails) if fails else "all part tool dialog checks passed")
sys.exit(1 if fails else 0)
