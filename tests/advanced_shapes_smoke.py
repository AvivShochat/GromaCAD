"""Advanced shape dialogs in the browser: every dialog opens, features are picked in the list for a pattern, a pattern dot
skips an instance, and a curve goes through picked corners and typed points. With the mock engine only the dialogs
themselves are checked. Usage: python tests/advanced_shapes_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT, default 8765)"""
import json, os, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
TYPES = ["curvePoints", "projectCurve", "intersectCurve", "moveFace", "reverseFillet", "thread", "wrap", "curvePattern", "sketchPattern", "fillPattern",
         "mirror", "linearPattern", "circularPattern", "sweep", "loft"]
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


real = json.load(urllib.request.urlopen(URL + "api/status", timeout=30)).get("engine") == "freecad"
call("create_document", name="Advanced shapes UI %d" % int(time.time()))
call("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}])
call("extrude", sketch="Plate", depth=5, name="Plate body")
if real:
    call("create_sketch", plane="Top", name="Dot", entities=[{"type": "circle", "cx": 10, "cy": 10, "r": 3}])
    call("extrude", sketch="Dot", end="through_all", operation="remove", name="Hole cut")

FEATS = "() => { const a = window.groma.app; const t = a.doc.tabs.find((x) => x.id === a.activeTabId) || a.doc.tabs[0]; return t.features; }"
AT = """(p) => { const { vp } = window.groma; const v = new vp.camera.position.constructor(...p); const r = vp.canvas.getBoundingClientRect(), s = vp.project(v);
  return [r.left + s.x, r.top + s.y]; }"""

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(URL)
    pg.wait_for_selector(".row:has-text('Plate body')")
    pg.wait_for_timeout(1200)
    host, dlg = pg.locator("#dialogHost"), pg.locator("#dialogHost .fdialog")
    run = lambda t: (pg.evaluate("(t) => { window.groma.run('tool.' + t); }", t), dlg.wait_for())
    feature = lambda name: pg.locator(".row", has_text=name).first
    ok = lambda: (pg.keyboard.press("Enter"), dlg.wait_for(state="detached"))
    settle = lambda ms=900: pg.wait_for_timeout(ms)

    for t in TYPES:
        run(t)
        check("dialog " + t, dlg.locator(".selbox").count() >= 1)
        pg.keyboard.press("Escape")
        dlg.wait_for(state="detached")

    # a curve through typed points
    run("curvePoints")
    dlg.locator("textarea").fill("0, 0, 40\n50 30 60\n(100, 0, 40)")
    dlg.get_by_text("Add points").click()
    settle()
    check("typed points", dlg.locator(".selbox").first.inner_text().count("(") == 3, dlg.locator(".selbox").first.inner_text())
    dlg.locator("textarea").fill("1, 2")
    dlg.get_by_text("Add points").click()
    check("a bad line is refused", "not three numbers" in dlg.inner_text())
    if real:
        # and through a corner of the plate
        x, y = pg.evaluate(AT, [100, 60, 5])
        dlg.locator(".selbox").first.click()
        pg.mouse.move(x - 2, y + 1)
        pg.mouse.click(x - 2, y + 1)
        settle()
        check("a corner is picked as a point", "Vertex" in dlg.inner_text(), dlg.locator(".selbox").first.inner_text())
        pg.screenshot(path=os.path.join(OUT, "adv_curve.png"))
        ok()
        settle()
        f = pg.evaluate(FEATS)[-1]
        check("the corner's position is kept", f["type"] == "curvePoints" and [round(v, 3) for v in f["points"][-1].get("p", [])] == [100, 60, 5], f["points"][-1])
        check("the curve is drawn", pg.evaluate("() => { const a = window.groma.app; return JSON.stringify(Object.values(a.results || {})).includes('\"c0\"'); }"))

        # a grid of the hole, picked in the feature list
        run("linearPattern")
        dlg.get_by_text("Features", exact=True).click()
        feature("Hole cut").click()
        check("a feature is picked in the list", "Hole cut" in dlg.inner_text(), dlg.inner_text())
        dlg.locator(".selbox").nth(1).click()
        x, y = pg.evaluate(AT, [50, 0, 0])
        pg.mouse.move(x, y)
        pg.mouse.click(x, y)
        settle(1500)
        x, y = pg.evaluate(AT, [50, 10, 0])
        dots = "() => (window.groma.vp.manips || []).filter((m) => m.kind === 'dot').map((m) => [m.o, m.on])"
        d = pg.evaluate(dots)
        pg.screenshot(path=os.path.join(OUT, "adv_grid.png"))
        check("a dot on each copy", len(d) == 2 and all(on for _, on in d), d)
        if d:
            x, y = pg.evaluate(AT, d[0][0])
            pg.mouse.move(x, y)
            pg.mouse.down()
            pg.mouse.up()
            settle(1200)
            check("clicking a dot skips it", [on for _, on in pg.evaluate(dots)] == [False, True], pg.evaluate(dots))
        ok()
        f = pg.evaluate(FEATS)[-1]
        check("skip is saved", f.get("skip") == "2", f.get("skip"))
        settle()
        pg.screenshot(path=os.path.join(OUT, "adv_done.png"))
    b.close()

errors = [e for e in errors if "favicon" not in e]
check("no page errors", not errors, errors[:3])
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
