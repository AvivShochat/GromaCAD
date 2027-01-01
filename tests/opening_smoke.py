"""While a project opens and the engine is busy, the menu, help, guides and tab list open at once; opening another document
ends the builds of the one before (mock engine + headless Chrome; the engine's answers are held back here). Clicks are as
long as a person's, and nothing is taken off the screen first. Start the server first: python engine/server.py --mock
then: python tests/opening_smoke.py [screenshots folder]. Leaves a document "Opening smoke"."""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
DOC = "Opening smoke"
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


tabs = [{"id": "st%d" % i, "type": "partStudio", "name": "Part Design %d" % (i + 1), "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": [
    {"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": [{"id": "r", "type": "rect", "p1": [0, 0], "p2": [20, 20]}]},
    {"id": "B", "type": "extrude", "name": "Base", "op": "new", "endType": "blind", "depth": 5 + i, "regions": [{"kind": "region", "sketch": "S", "c": [10, 10, 0]}]}]}
    for i in range(3)]
doc = {"format": "groma/1", "name": DOC, "activeTab": "st0", "versions": [], "tabs": tabs}
urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps(doc).encode(), {"Content-Type": "application/json"})).read()

errors, held, left, hold = [], [], [], {"on": False}
SLOW = ("/api/docs", "/api/project/recent", "/api/agent/clients")      # what the menu and help ask for
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.on("pageerror", lambda e: errors.append(str(e)))

    def busy(route):
        u = route.request.url
        if "/api/bye" in u:
            left.append(u)
        if "/api/ui/poll" in u:
            return route.fulfill(json={"open": None})
        if u.split("?")[0].endswith("/api/regen") or hold["on"] and any(s in u for s in SLOW):
            held.append(route)
        else:
            route.continue_()

    def press(sel):
        r, was = pg.locator(sel).first.bounding_box(), None
        while r != was:                 # the help panel slides in: a person waits for it to stand still
            pg.wait_for_timeout(60)
            r, was = pg.locator(sel).first.bounding_box(), r
        pg.mouse.move(r["x"] + r["width"] / 2, r["y"] + r["height"] / 2)
        pg.mouse.down()
        pg.wait_for_timeout(100)
        pg.mouse.up()

    def opens(name, sel, js):
        t = time.time()
        press(sel)
        while not (ok := pg.evaluate(js)) and time.time() - t < 3:
            pg.wait_for_timeout(20)
        check("%s opens while the engine is busy" % name, ok and time.time() - t < 1.2, "%.1f s" % (time.time() - t))

    pg.route("**/api/**", busy)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    end = time.time() + 20
    while not pg.evaluate("import('/js/state.js').then(({ app }) => app.doc?.name === %s)" % json.dumps(DOC)) and time.time() < end:
        pg.wait_for_timeout(50)
    hold["on"] = True
    pg.wait_for_timeout(300)
    MENU = "!!document.querySelector('#menuHost .ctx')"
    opens("the menu", "#docMenuBtn", MENU)
    check("with everything but the recent documents", "New document" in pg.inner_text("#menuHost") and "loading" in pg.inner_text("#menuHost"), pg.inner_text("#menuHost")[:200])
    pg.screenshot(path=os.path.join(OUT, "opening_menu.png"))
    hold["on"] = False
    for r in [r for r in held if "/api/regen" not in r.request.url]:
        held.remove(r)
        r.continue_()
    pg.wait_for_timeout(700)
    check("which are added when they arrive", "loading" not in pg.inner_text("#menuHost") and DOC in pg.inner_text("#menuHost"), pg.inner_text("#menuHost")[-200:])
    hold["on"] = True
    pg.mouse.click(700, 20)
    opens("help", "#helpBtn", "document.querySelectorAll('.hp-body .hp-item:not(.hp-demo)').length > 3")
    opens("a guide", ".hp-item:not(.hp-demo)", "!!document.querySelector('.hp-doc') && document.querySelector('.hp-doc').innerText.length > 300")
    slow = []
    pg.route("**/guides/*.md", lambda route: slow.append(route))
    pg.evaluate("import('/js/help.js').then(({ openGuide }) => { openGuide('getting-started-nowhere'); })")
    pg.wait_for_timeout(400)
    check("a guide that takes long says so", "Loading" in pg.inner_text("#helpPanel"), pg.inner_text("#helpPanel")[:100])
    press("#helpBtn")
    for r in slow:
        r.fulfill(body="# Late", content_type="text/plain")
    pg.wait_for_timeout(300)
    check("and doesn't open help again after it was closed", not pg.evaluate("document.getElementById('helpPanel').classList.contains('open')"))
    opens("the tab list", "#tabListBtn", MENU)
    pg.mouse.click(700, 20)
    check("the project is still being built", any("/api/regen" in r.request.url for r in held) and not left, left)
    pg.evaluate("import('/js/state.js').then(({ setDoc, newDoc }) => { setDoc(newDoc('Opening smoke 2'), 'Opening smoke 2'); })")
    pg.wait_for_timeout(300)
    check("opening another document ends its builds", len(left) == 1 and "ids=" in left[0], left)
    for r in held:
        try:
            r.abort()
        except Exception:
            pass
    b.close()
check("no page errors", not errors, errors[:3])
sys.exit(1 if fails else 0)
