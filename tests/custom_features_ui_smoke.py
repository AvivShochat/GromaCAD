"""Custom features in the window: the toolbar menu, the dialog made from a script, its build steps, the code tab, saving
for all documents. Works on --mock (everything but the shapes); with the FreeCAD engine it also checks the model.
Usage: python tests/custom_features_ui_smoke.py [screenshot dir]
GROMA_URL or GROMA_PORT pick the server (default port 8765). Exits 1 on a failed check or a page error."""
import json, os, sys, time, urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Custom features UI %d" % int(time.time())
errors, fails = [], []
web = urllib.request.build_opener(urllib.request.ProxyHandler({}))
REAL = json.load(web.open(URL + "api/status"))["engine"] == "freecad"


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def post(path, body):
    return json.load(web.open(urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"}), timeout=120))


post("api/agent/call", {"tool": "create_document", "arguments": {"name": DOC}})
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-proxy-server"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.set_default_timeout(8000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_function("window.groma?.app?.docName === %s" % json.dumps(DOC))
    pg.wait_for_timeout(1000)
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, "custom_" + n + ".png"))
    feats = lambda: pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'partStudio').features")
    parts = lambda which="results": pg.evaluate("(w) => { const a = groma.app, r = w === 'preview' ? a.preview?.result : a.results[a.doc.tabs.find((t) => t.type === 'partStudio').id]; return (r?.parts || []).map((q) => [q.id, q.volume]); }", which)
    dialog, menu = pg.locator(".fdialog"), pg.locator(".ctx .mi")

    def open_menu():
        pg.click('[data-tool="custom.menu"]')
        pg.wait_for_selector(".ctx .mi")

    def settle():
        pg.wait_for_timeout(1500 if REAL else 600)

    open_menu()
    shot("menu")
    check("the menu has the examples", menu.filter(has_text="Airfoil wing").count() == 1 and menu.filter(has_text="Coil spring").count() == 1)
    menu.filter(has_text="Airfoil wing").dispatch_event("mousedown")
    dialog.wait_for()
    settle()
    check("its dialog has the inputs of the script", dialog.locator(".field").count() >= 9, dialog.locator(".field").count())
    span = dialog.locator(".field", has=pg.locator("label", has_text="Span")).locator("input")
    span.fill("250"); span.press("Enter"); settle()
    if REAL:
        whole = parts("preview")
        check("the preview shows the wing", len(whole) == 1 and whole[0][1] > 1e5, whole)
        steps = dialog.locator(".gs-step")
        check("the dialog lists the build steps", [s.split("\n")[-1] for s in steps.all_inner_texts()] == ["Airfoil points", "Root section", "Tip section", "Wing", "Finished"], steps.all_inner_texts())
        steps.nth(0).click(); settle()
        check("the first step shows the points, as one thing", len(parts("preview")) == 1 and 0 < parts("preview")[0][1] < 1e3, parts("preview"))
        shot("step_points")
        dialog.locator(".gs-step").nth(2).click(); settle()
        check("the third one the two sections", len(parts("preview")) == 2 and all(v == 0 for _, v in parts("preview")), parts("preview"))
        shot("step_sections")
    dialog.locator(".fd-btn.ok").click(); settle()
    f = feats()[0]
    check("OK while a step is shown adds the whole feature", "showStep" not in f and f["p_span"] == 250 and f["type"] == "custom", {k: v for k, v in f.items() if k != "code"})
    if REAL:
        check("and the model has the finished wing", len(parts()) == 1 and parts()[0][1] > 1e5, parts())
    shot("wing")
    pg.locator(".row:visible", has_text="Airfoil wing 1").first.dblclick()
    dialog.wait_for(); settle()
    dialog.locator("text=Show the code").click()
    pg.wait_for_selector("#scriptHost .gs-input")
    settle()
    shot("code")
    tab = pg.evaluate("groma.app.doc.tabs.find((t) => t.type === 'customFeatures')")
    check("Show the code opens it in a tab that the feature belongs to", tab and feats()[0]["def"]["tab"] == tab["id"])
    ta = pg.locator("#scriptHost .gs-input")
    code = ta.input_value()
    ta.fill(code.replace("camber_line(x, m, p) {", "camber_line(x, m, p) { oops")); settle()
    check("a mistake shows its line", "Line" in pg.locator(".gs-status.bad").inner_text())
    check("and leaves the feature on the code that works", feats()[0]["code"] == code)
    new = code.replace('"Airfoil wing")\n    }', '"Airfoil wing")\n        new_part(box(chord, 10, 10), "Stand")\n    }')
    ta.fill(new); settle()
    check("a change reaches the feature made with it", feats()[0]["code"] == new and new != code)
    if REAL:
        check("and the model", len(parts()) == 2, parts())
    pg.keyboard.press("Control+Home")
    pg.click("text=Save for all documents"); settle()
    saved = [e for e in json.load(web.open(URL + "api/p/custom-features/saved"))["features"] if not e["example"]]
    check("Save for all documents keeps it", any(e["code"] == new for e in saved), [e["name"] for e in saved])
    for e in saved:
        if e["code"] == new:
            post("api/p/custom-features/remove", {"id": e["id"]})
    pg.click("text=Use in a Part Design"); dialog.wait_for(); settle()
    check("Use in a Part Design opens the dialog there", dialog.locator(".fd-title").inner_text() == "Airfoil wing 2" and pg.locator("#scriptHost").is_hidden())
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    if dialog.count():
        dialog.locator(".fd-btn.cancel").click()
    open_menu(); menu.filter(has_text="Write a new feature").dispatch_event("mousedown"); settle()
    check("Write a new feature opens a working example", "No errors" in pg.locator(".gs-status").inner_text())
    pg.click("text=Groma Script guide"); settle()
    check("the language guide opens, with its code", pg.locator("#helpPanel pre.code").count() == 1)
    shot("guide")
    b.close()
check("no page errors", not errors, errors[:5])
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails or errors else 0)
