"""Opening a document builds the open tab first and the others quietly after it (mock engine + headless Chrome).
Start the server first:  python engine/server.py --mock   then:  python tests/open_tab_smoke.py [screenshots folder]"""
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
DOC, N = "Open tab smoke", 14
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


def save(d):
    urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps(d).encode(), {"Content-Type": "application/json"})).read()


tabs = [{"id": "st%d" % i, "type": "partStudio", "name": "Part Design %d" % (i + 1), "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": [
    {"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": [{"id": "c", "type": "circle", "c": [0, 0], "r": 4 + i}]},
    {"id": "B", "type": "extrude", "name": "B", "op": "new", "endType": "blind", "depth": 5 + i, "regions": [{"kind": "region", "sketch": "S", "c": [0, 0, 0]}]}]}
    for i in range(N)]
tabs.append({"id": "asm", "type": "assembly", "name": "Assembly", "mates": [], "instances": [
    {"id": "i%d" % i, "studio": "st%d" % i, "part": "B.0", "name": "Block %d" % i, "placement": {"t": [i * 40, 0, 0], "r": [0, 0, 0]}} for i in (2, 11, 12)]})
doc = {"format": "groma/1", "name": DOC, "activeTab": "st9", "versions": [], "tabs": tabs}
save(doc)

asked, errors = [], []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.route("**/api/ui/poll*", lambda route: route.fulfill(json={"open": None}))      # no other document from an agent test
    pg.add_init_script("""localStorage.setItem('groma.lastDoc', %s);
      // every rebuild takes a while; count how many are under way
      const real = window.fetch; window.__n = 0; window.__max = 0;
      window.fetch = async (u, o) => { if (!String(u).endsWith('/api/regen')) return real(u, o);
        const q = JSON.parse(o.body); (window.__asked ||= []).push([q.key.split('|')[1], !!q.helper]);
        window.__max = Math.max(window.__max, ++window.__n); await new Promise((r) => setTimeout(r, 250));
        try { return await real(u, o); } finally { window.__n--; } };""" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_function("window.__asked?.length >= 3", timeout=20000)
    asked = pg.evaluate("window.__asked")
    check("the open tab is asked for first", asked[0] == ["st9", False], asked)
    check("the others follow in the background", all(q[1] for q in asked[1:]), asked)
    check("one at a time", pg.evaluate("window.__max") <= 2, pg.evaluate("window.__max"))
    chip = pg.locator("#backChip")
    check("the window says what it prepares", chip.is_visible() and "other tab" in chip.inner_text(), chip.inner_text())
    check("without the rebuild indicator", not pg.locator("#rebuildChip").is_visible())
    pg.evaluate("document.getElementById('splash')?.remove()")
    pg.screenshot(path=os.path.join(OUT, "open_tab.png"))
    # another tab: what it shows goes first
    n = pg.evaluate("window.__asked.length")
    pg.locator(".tab", has_text="Assembly").click()
    end = time.time() + 10                  # (wait_for_function would take the promise for a yes)
    while time.time() < end and not pg.evaluate("import('/js/state.js').then(({ app }) => ['st2', 'st11', 'st12'].every((i) => app.results[i]))"):
        pg.wait_for_timeout(50)
    after = pg.evaluate("window.__asked")[n:]
    first = [q[0] for q in after][:4]           # one for the background may have been on its way
    check("an opened assembly's parts go to the front", {"st11", "st12"} <= set(first), after)
    # Insert parts lists designs that aren't built yet and fills in
    pg.evaluate("import('/js/actions.js').then((m) => import('/js/state.js').then((s) => m.startInsert(s.tabById('asm'))))")
    pg.wait_for_function("!document.querySelector('.ins-tree')?.textContent.includes('Building')", timeout=15000)
    check("Insert parts fills in as designs arrive", pg.locator(".ins-tree .ins-row").count() == N, pg.locator(".ins-tree .ins-row").count())
    pg.wait_for_function("document.getElementById('backChip').hidden", timeout=15000)
    asked = pg.evaluate("window.__asked")
    check("in the end every Part Design is built, each once", sorted(q[0] for q in asked) == sorted("st%d" % i for i in range(N)), asked)
    b.close()
# the next test's window opens the newest document: leave it an empty Part Design
save(dict(doc, activeTab="st0", tabs=[dict(tabs[0], features=[])]))
check("no page errors", not errors, errors[:3])
sys.exit(1 if fails else 0)
