"""Opening an assembly asks for each of its Part Designs once, however slowly they arrive, and draws them all.
(It used to ask again for every missing one each time one arrived, and the new requests replaced the waiting ones, so
a big assembly could take minutes.) Needs a running engine at GROMA_URL / GROMA_PORT; --mock is enough.
The test document is named "Assembly open smoke"; move it to _to_delete/ afterwards. Exits 1 on a failed check."""
import collections, json, os, sys, time, urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC, N, EACH = "Assembly open smoke", 12, 5
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if not ok else ""))
    if not ok:
        fails.append(name)


tabs = [{"id": "st%d" % i, "type": "partStudio", "name": "Part Design %d" % (i + 1), "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": [
    {"id": "S", "type": "sketch", "name": "S", "plane": "Top", "entities": [{"id": "c", "type": "circle", "c": [0, 0], "r": 4 + i}]},
    {"id": "B", "type": "extrude", "name": "B", "op": "new", "endType": "blind", "depth": 5 + i, "regions": [{"kind": "region", "sketch": "S", "c": [0, 0, 0]}]}]}
    for i in range(N)]
tabs.append({"id": "asm", "type": "assembly", "name": "Assembly", "mates": [], "instances": [
    {"id": "i%d_%d" % (i, k), "studio": "st%d" % i, "part": "B.0", "name": "Block %d <%d>" % (i, k + 1), "placement": {"t": [i * 40, k * 40, 0], "r": [0, 0, 0]}}
    for i in range(N) for k in range(EACH)]})
doc = {"format": "groma/1", "name": DOC, "activeTab": "asm", "versions": [], "tabs": tabs}


def save(d):
    urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps(d).encode(), {"Content-Type": "application/json"})).read()


save(doc)

asked, errors = collections.Counter(), []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page()
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "404" not in m.text else None)

    def slow(route):
        r = json.loads(route.request.post_data)
        asked[(r["key"].split("|")[1], r["detail"])] += 1
        time.sleep(0.15)
        route.continue_()

    def own_document(route):       # an agent test that ran just before must not pull the window to its document
        r = route.fetch()
        route.fulfill(response=r, json=dict(r.json(), open=None))

    pg.route("**/api/regen", slow)
    pg.route("**/api/ui/poll*", own_document)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    drawn = "import('/js/viewport.js').then(({vp}) => vp.asm.children.length)"
    end = time.time() + 30
    while time.time() < end and pg.evaluate(drawn) < N * EACH:
        pg.wait_for_timeout(200)
    pg.wait_for_timeout(800)
    check("every instance is drawn", pg.evaluate(drawn) == N * EACH, pg.evaluate(drawn))
    check("each Part Design was asked for once", len({k[0] for k in asked}) == N and max(asked.values()) == 1, dict(asked))
    same = pg.evaluate("""async () => {
        const { app, tabById } = await import('/js/state.js'), { vp } = await import('/js/viewport.js');
        const before = [...vp.asm.children], as = tabById('asm');
        as.instances[0].placement.t = [0, -100, 0]; tabById('st1').partColors['B.0'] = 0xff0000;
        app.emit('results', 'asm');
        const after = vp.asm.children, g = after.find((x) => x.userData.inst === 'i0_0'), red = after.filter((x) => !before.includes(x)).map((x) => x.userData.studio);
        return { n: after.length, y: g.matrix.elements[13], kept: before.includes(g), red: [...new Set(red)], reds: red.length,
          hex: after.find((x) => x.userData.studio === 'st1').children[0].material.color.getHex() }; }""")
    check("a moved instance moves without being made again", same["kept"] and same["y"] == -100 and same["n"] == N * EACH, same)
    check("a recoloured part is redrawn, and only that", same["red"] == ["st1"] and same["reds"] == EACH and same["hex"] == 0xff0000, same)
    b.close()
# the next test's window opens the newest document: leave it an empty Part Design, not a small part it zooms in on
save(dict(doc, activeTab="st0", tabs=[dict(tabs[0], name="Part Design 1", features=[])]))
check("no page errors", not errors, errors[:3])
sys.exit(1 if fails else 0)
