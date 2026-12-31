"""Phone viewer (ui/mobile.html): a drawing opens as its sheet next to the Part Designs and assemblies; one finger moves
it, a pinch zooms, a double tap fits, a change made on the computer shows up, and going back to a Part Design brings
the 3D view and its tools back. With --mock (it can't project views) the sheet is a stand-in answered by this test.

Usage: python tests/phone_drawing_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import json, os, sys, time, urllib.error, urllib.parse, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Phone drawing smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **args):
    r = post("api/agent/call", {"tool": tool, "arguments": dict(args, document=DOC) if tool != "create_document" else args})
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


REAL = json.load(urllib.request.urlopen(URL + "api/status")).get("engine") == "freecad"
print("engine:", "freecad" if REAL else "mock")
call("create_document", name=DOC)
call("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}, {"type": "circle", "cx": 20, "cy": 10, "r": 5}])
call("extrude", sketch="Plate", depth=10)
if REAL:
    call("create_drawing", name="Sheet A")
else:       # the mock engine makes no drawings: put the tab in the document itself
    d = json.load(urllib.request.urlopen(URL + "api/doc?name=" + urllib.parse.quote(DOC)))
    d["tabs"].append({"id": "Tdraw", "type": "drawing", "name": "Sheet A", "sheet": {"size": "A3"}, "title": {}, "dims": [], "notes": [],
                      "balloons": [], "views": [{"id": "v1", "kind": "base", "source": {"tab": d["tabs"][0]["id"]}}]})
    r = post("api/doc?name=" + urllib.parse.quote(DOC), d)
    assert not r.get("error"), r

SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297"><rect width="420" height="297" fill="#fff"/><path d="M50 50 L200 50 L200 150 Z" fill="none" stroke="#000"/></svg>'
BOX = "() => { const s = document.querySelector('#m-paper svg'); if (!s) return null; const r = s.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; }"
TOOLS = "() => [...document.querySelectorAll('.m-tool')].filter((b) => !b.hidden).map((b) => b.dataset.act)"

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    cx = b.new_context(viewport={"width": 390, "height": 760}, has_touch=True, is_mobile=True, device_scale_factor=2)
    pg = cx.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "favicon" not in m.text else None)
    if not REAL:
        pg.route("**/api/p/drawings/render", lambda rt: rt.fulfill(json={"svg": SVG, "W": 420, "H": 297, "errors": []}))
    pg.goto(URL + "mobile.html#doc=" + urllib.parse.quote(DOC)); pg.wait_for_timeout(1500)
    pg.locator("#m-tabpick").tap(); pg.wait_for_timeout(300)
    check("the drawing is in the tab list", pg.locator("#m-sheet-body .m-row").filter(has_text="Sheet A").count() == 1)
    pg.locator("#m-sheet-body .m-row").filter(has_text="Sheet A").tap()
    try:
        pg.wait_for_selector("#m-paper svg", timeout=20000)
    except Exception:  # noqa: BLE001
        pass
    s0 = pg.evaluate(BOX)
    check("the sheet fits the screen", s0 and 300 < s0[2] <= 390 and abs(s0[2] / s0[3] - 420 / 297) < 0.02, s0)
    check("only Fit is offered", pg.evaluate(TOOLS) == ["fit"], pg.evaluate(TOOLS))
    check("no problems shown", pg.locator("#m-errors").is_hidden(), pg.locator("#m-errors").inner_text())
    pg.screenshot(path=os.path.join(OUT, "phone-drawing.png"))

    cdp = cx.new_cdp_session(pg)

    def touch(*steps):      # each step: a list of fingers [(x, y), ...]
        for i, pts in enumerate(steps):
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart" if i == 0 or len(pts) > len(steps[i - 1]) else "touchMove",
                                                 "touchPoints": [{"x": x, "y": y, "id": k} for k, (x, y) in enumerate(pts)]})
            pg.wait_for_timeout(30)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        pg.wait_for_timeout(100)

    touch([(195, 380)], [(170, 380), (220, 380)], [(120, 380), (270, 380)], [(70, 380), (320, 380)])
    s1 = pg.evaluate(BOX)
    check("a pinch zooms in", s1 and s1[2] > 3 * s0[2], (s0, s1))
    pg.screenshot(path=os.path.join(OUT, "phone-drawing-zoom.png"))
    touch([(200, 300)], [(220, 330)], [(250, 360)])
    s2 = pg.evaluate(BOX)
    check("one finger moves it", s2 and s2[2] == s1[2] and s2[0] > s1[0] + 20 and s2[1] > s1[1] + 20, (s1, s2))
    for _ in range(2):
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [{"x": 200, "y": 300}]})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        pg.wait_for_timeout(60)
    check("a double tap fits", [round(v) for v in pg.evaluate(BOX)] == [round(v) for v in s0], pg.evaluate(BOX))

    with pg.expect_response("**/api/p/drawings/render", timeout=15000):       # the poll sees the change
        call("create_sketch", plane="Top", name="More", entities=[{"type": "circle", "cx": -20, "cy": 0, "r": 4}])
    pg.wait_for_timeout(1500)
    check("still shown after a change on the computer", pg.evaluate(BOX) is not None and pg.locator("#m-paper").is_visible())

    pg.locator("#m-tabpick").tap(); pg.wait_for_timeout(300)
    pg.locator("#m-sheet-body .m-row").filter(has_text="Part Design").first.tap(); pg.wait_for_timeout(800)
    check("a Part Design brings the 3D view and tools back", pg.locator("#m-paper").is_hidden() and pg.evaluate(TOOLS) == ["tree", "views", "fit", "section"], pg.evaluate(TOOLS))
    pg.locator("[data-act=tree]").tap(); pg.wait_for_timeout(300)
    check("its tree opens", "Plate" in pg.locator("#m-sheet-body").inner_text())

    pg.unroute("**/api/p/drawings/render") if not REAL else None
    pg.route("**/api/p/drawings/render", lambda rt: rt.fulfill(json={"error": "The views failed"}))
    pg.reload(); pg.wait_for_timeout(1000)
    pg.locator("#m-tabpick").tap(); pg.wait_for_timeout(300)
    pg.locator("#m-sheet-body .m-row").filter(has_text="Sheet A").tap(); pg.wait_for_timeout(800)
    check("a failure is shown", "The views failed" in pg.locator("#m-errors").inner_text())
    check("no page errors", not errors, errors[:3])
    b.close()

print("FAILED: " + ", ".join(fails) if fails else "all phone drawing checks passed")
sys.exit(1 if fails else 0)
