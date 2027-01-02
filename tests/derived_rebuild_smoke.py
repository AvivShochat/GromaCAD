"""A Part Design with Derived parts is built again only when a Part Design its parts come from changes (mock engine + headless
Chrome), and the mouse over a project that is still loading gives no error.
Start the server first:  python engine/server.py --mock   then:  python tests/derived_rebuild_smoke.py"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
DOC = "Derived rebuild smoke"
Q = "api/doc?name=" + DOC.replace(" ", "%20")
fails, errors = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def saved():
    return json.loads(urllib.request.urlopen(URL + Q).read())


def other(change):
    """another window or an AI agent saves a change"""
    d = saved()
    rev = d.pop("_rev", 0)
    d.pop("_link", None)
    change({t["id"]: t for t in d["tabs"]})
    urllib.request.urlopen(urllib.request.Request(URL + Q + "&client=other&base=%d" % rev, json.dumps(d).encode(), {"Content-Type": "application/json"})).read()


def studio(i, feats):
    return {"id": i, "type": "partStudio", "name": "Design " + i, "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": feats}


def block(depth):
    return [{"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": [{"id": "c", "type": "rect", "p1": [0, 0], "p2": [10, 10]}]},
            {"id": "B", "type": "extrude", "name": "B", "op": "new", "endType": "blind", "depth": depth, "regions": [{"kind": "region", "sketch": "S", "c": [5, 5, 0]}]}]


derived = [{"id": "D", "type": "derived", "name": "D", "doc": DOC, "tab": "A", "parts": ["B.0"]}]
body = {"format": "groma/1", "name": DOC, "activeTab": "C", "versions": [], "tabs": [studio("A", block(5)), studio("C", block(3)), studio("R", derived)]}
urllib.request.urlopen(urllib.request.Request(URL + Q, json.dumps(body).encode(), {"Content-Type": "application/json"})).read()

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1200, "height": 800})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    asked = []
    pg.on("request", lambda r: asked.append(r.post_data_json["key"].split("|")[1]) if r.url.endswith("/api/regen") else None)
    held = []
    pg.route("**/api/doc?*", lambda route: held.append(route) if route.request.method == "GET" and not held else route.continue_())
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    end = time.time() + 15
    while not held and time.time() < end:
        pg.wait_for_timeout(50)
    pg.evaluate("document.querySelectorAll('canvas').forEach((c) => c.dispatchEvent(new MouseEvent('mousemove', { clientX: 600, clientY: 400, bubbles: true })))")
    pg.wait_for_timeout(200)
    check("the mouse over a project that is loading gives no error", held and not errors, errors)
    held[0].continue_()

    state = lambda js: pg.evaluate("import('/js/state.js').then((s) => { const { app } = s; return %s; })" % js)
    height = lambda: state("Math.round(Math.max(...(app.results.R?.parts?.[0]?.verts || [0]).filter((_, i) => i % 3 === 2)))")

    def until(f, seconds=12):
        end = time.time() + seconds
        while time.time() < end:
            if f():
                return True
            pg.wait_for_timeout(100)
        return False

    check("the derived part is there", until(lambda: height() == 5), height())
    state("s.scheduleSave.flush()")          # the sketches as this version writes them
    pg.wait_for_timeout(1500)
    rev = state("app.rev")
    asked.clear()

    def unrelated(t):
        t["A"]["name"] = "Renamed"
        t["C"]["features"][1]["depth"] = 4
    other(unrelated)
    check("another change arrives", until(lambda: state("app.rev") > rev and state("app.doc.tabs.find((t) => t.id === 'A').name") == "Renamed"))
    pg.wait_for_timeout(2500)
    check("only the changed design is built again", "C" in asked and "R" not in asked, asked)
    asked.clear()
    other(lambda t: t["A"]["features"][1].update(depth=8))
    check("a change of its source builds it again", until(lambda: height() == 8), (height(), asked))
    pg.wait_for_timeout(1500)
    asked.clear()
    # made in this window: the engine reads the source in the saved document, so the change has to be there first
    state("s.commit((d) => { d.tabs.find((t) => t.id === 'A').features[1].depth = 11; })")
    check("so does one made in this window", until(lambda: height() == 11), (height(), asked))
    pg.wait_for_timeout(1500)
    check("once", asked.count("R") == 1, asked)
    check("no errors in the window", not errors, errors)
    b.close()
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
