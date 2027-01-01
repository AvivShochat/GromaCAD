"""Importing a DXF into a sketch and tracing a picture, with the mouse. Needs a server (--mock is enough).
Usage: python tests/sketch_trace_smoke.py [screenshot dir]   (GROMA_URL or GROMA_PORT pick the server, default port 8765)
Exits 1 on a failed check or a page error."""
import json, math, os, struct, sys, tempfile, time, urllib.request, zlib
from playwright.sync_api import sync_playwright
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765")
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
errors, fails = [], []
TMP = tempfile.mkdtemp()


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  " + str(info) if info != "" and not ok else ""))
    if not ok:
        fails.append(name)


# ---- a drawing: a plate with round corners, two holes, a center line, a note and a layer that is switched off
g = lambda *p: "".join("%s\n%s\n" % (p[i], p[i + 1]) for i in range(0, len(p), 2))
b = math.tan(math.pi / 8)
plate = g(0, "LWPOLYLINE", 8, "Cut", 70, 1) + "".join(g(10, x, 20, y, 42, k) for x, y, k in (
    (510, 300, 0), (590, 300, b), (600, 310, 0), (600, 350, b), (590, 360, 0), (510, 360, b), (500, 350, 0), (500, 310, b)))
DXF = (g(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1027", 9, "$INSUNITS", 70, 4, 0, "ENDSEC", 0, "SECTION", 2, "TABLES",
         0, "LTYPE", 2, "CENTER", 73, 4, 0, "LAYER", 2, "Cut", 70, 0, 62, 1, 0, "LAYER", 2, "Axes", 70, 0, 62, 2, 6, "CENTER", 0, "LAYER", 2, "Old", 70, 0, 62, -1, 0, "ENDSEC",
         0, "SECTION", 2, "ENTITIES") + plate + g(0, "CIRCLE", 8, "Cut", 10, 520, 20, 330, 40, 6, 0, "CIRCLE", 8, "Cut", 10, 580, 20, 330, 40, 6,
         0, "LINE", 8, "Axes", 10, 490, 20, 330, 11, 610, 21, 330, 0, "LINE", 8, "Old", 10, 500, 20, 300, 11, 600, 21, 360, 0, "TEXT", 8, "Cut", 10, 500, 20, 290, 1, "PLATE")
       + g(0, "ENDSEC", 0, "EOF"))
dxf = os.path.join(TMP, "plate.dxf")
open(dxf, "w").write(DXF)
big = os.path.join(TMP, "big.dxf")
open(big, "w").write(g(0, "SECTION", 2, "ENTITIES") + "".join(g(0, "LINE", 8, "0", 10, x, 20, y, 11, x + 4, 21, y, 0, "LINE", 8, "0", 10, x + 4, 20, y, 11, x + 4, 21, y + 4,
                     0, "ARC", 8, "0", 10, x + 2, 20, y + 4, 40, 2, 50, 0, 51, 180, 0, "LINE", 8, "0", 10, x, 20, y + 4, 11, x, 21, y)
                     for x in range(0, 300, 10) for y in range(0, 300, 12)) + g(0, "ENDSEC", 0, "EOF"))
bad = os.path.join(TMP, "scan.dxf")
open(bad, "w").write("%PDF-1.7 not a drawing")

# ---- a picture, 300 x 200: a dark block from (50, 50) to (250, 150)
W, H = 300, 200
raw = b"".join(b"\0" + b"".join(b"\x30\x50\x90" if 50 <= x < 250 and 50 <= y < 150 else b"\xff\xf4\xd8" for x in range(W)) for y in range(H))
ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
png = os.path.join(TMP, "photo.png")
open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b""))

DOC = "Sketch trace %d" % time.time()
urllib.request.urlopen(urllib.request.Request(URL + "api/doc?name=" + DOC.replace(" ", "%20"), json.dumps({"format": "groma/1", "name": DOC, "activeTab": "p1", "versions": [], "tabs": [
    {"id": "p1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {}, "features": []}]}).encode(),
    {"Content-Type": "application/json"})).read()


def own_document(route):       # an agent test that ran just before must not pull the window to its document
    r = route.fetch()
    route.fulfill(response=r, json=dict(r.json(), open=None))


HELP = """() => { const G = window.groma; window.T = {
  sk: () => G.sketch.active.d.f.sketch,
  n: (t, c) => T.sk().curves.filter((k) => k.type === t && !!k.construction === !!c).length,
  pic: () => (T.sk().pictures || [])[0],
  px: (x, y) => { const f = G.sketch.active.frame, p = G.vp.project(G.vp.sk2w(f, [x, y])), r = document.getElementById('gl').getBoundingClientRect(); return [r.left + p.x, r.top + p.y]; },
  on: (u, v) => { const p = T.pic(), a = p.angle * Math.PI / 180, x = (u - 0.5) * p.w, y = (v - 0.5) * p.w / p.aspect; return T.px(p.x + x * Math.cos(a) - y * Math.sin(a), p.y + x * Math.sin(a) + y * Math.cos(a)); },
  drop: (name, text, type) => { const d = new DataTransfer(); d.items.add(new File([text], name, { type: type || '' })); window.dispatchEvent(new DragEvent('drop', { dataTransfer: d, bubbles: true, cancelable: true })); } }; }"""

with sync_playwright() as p:
    br = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = br.new_page(viewport={"width": 1500, "height": 900})
    pg.set_default_timeout(6000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "400" not in m.text else None)
    pg.route("**/api/ui/poll*", own_document)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL); pg.wait_for_timeout(1500)
    ev = lambda s: pg.evaluate("() => " + s)
    run = lambda a: ev(f"window.groma.run('{a}')")
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, n + ".png"))
    wait = pg.wait_for_timeout
    until = lambda s, ms=8000: pg.wait_for_function("() => " + s, timeout=ms)
    pg.evaluate(HELP)

    def choose(action, path):
        with pg.expect_file_chooser() as fc:
            run(action)
        fc.value.set_files(path)

    def click(at):
        pg.mouse.move(*at); wait(60); pg.mouse.click(*at); wait(120)

    # ---------------------------------------------------- a DXF dropped on the Part Design starts a sketch on the Top plane
    ev("T.drop('plate.dxf', %s)" % json.dumps(DXF))
    until("window.groma.sketch.active?.dxf?.built")
    wait(500)
    check("dropping a DXF opens a sketch on Top", ev("window.groma.sketch.active.d.f.plane") == "Top")
    text = pg.locator(".sk-panel").inner_text()
    check("the panel says what it is", "100 × 60 mm" in text or "120 × 60 mm" in text, text)
    check("and what was left out", "1 text." in text, text)
    check("far from the origin: centered", ev("window.groma.sketch.active.dxf.opts.place") == "center")
    check("the layer that is off is not ticked", not pg.locator("[data-layer=Old]").is_checked() and pg.locator("[data-layer=Cut]").is_checked())
    check("nothing is in the sketch yet", ev("T.sk().curves.length") == 0)
    shot("dxf_placing")
    pg.locator("[data-layer=Axes]").uncheck()
    until("window.groma.sketch.active.dxf.built && window.groma.sketch.active.dxf.built.count === 10")
    pg.locator("[data-layer=Axes]").check()
    pg.locator("[data-dxf=x]").fill("10 mm"); pg.locator("[data-dxf=x]").press("Enter")
    until("window.groma.sketch.active.dxf.built?.count === 11")
    pg.locator(".sk-panel .btn.primary").click(); wait(400)
    check("its lines, arcs and circles are in the sketch", [ev("T.n('line')"), ev("T.n('arc')"), ev("T.n('circle')"), ev("T.n('line', 1)")] == [4, 4, 2, 1], ev("T.sk().curves.map((c) => c.type)"))
    check("moved as typed", abs(ev("Math.max(...T.sk().curves.filter((c) => c.type === 'circle').map((c) => T.sk().points[c.c].x))") - 40) < 1e-6)
    c = ev("(() => { const l = T.sk().curves.find((c) => c.type === 'line' && Math.abs(T.sk().points[c.p1].x - T.sk().points[c.p2].x) < 1e-6 && T.sk().points[c.p1].x > 50); return [(T.sk().points[l.p1].x), (T.sk().points[l.p1].y + T.sk().points[l.p2].y) / 2 + 8]; })()")
    a, d = ev(f"T.px({c[0]}, {c[1]})"), ev(f"T.px({c[0] + 15}, {c[1]})")
    pg.mouse.move(*a); wait(80); pg.mouse.down(); pg.mouse.move(a[0] + 5, a[1], steps=3); pg.mouse.move(*d, steps=6); wait(80); pg.mouse.up(); wait(300)
    x = ev("Math.max(...T.sk().curves.filter((c) => c.type === 'line' && !c.construction).map((c) => T.sk().points[c.p1].x))")
    check("they can be dragged like drawn ones", abs(x - c[0] - 15) < 1, (c, x))
    run("sk.undo"); wait(200); run("sk.undo"); wait(300)
    check("one undo takes the whole drawing out", ev("T.sk().curves.length") == 0)
    run("sk.redo"); wait(300)
    check("and redo brings it back", ev("T.sk().curves.length") == 11)
    shot("dxf_added")

    # ---- cancel, a wrong file, finishing while placing
    choose("sk.dxf", dxf); until("window.groma.sketch.active.dxf?.built")
    pg.keyboard.press("Escape"); wait(200)
    check("Esc leaves it out", ev("T.sk().curves.length") == 11 and ev("!window.groma.sketch.active.dxf"))
    choose("sk.dxf", bad); until("window.groma.sketch.active.dxf?.error")
    check("another kind of file says so", "not a DXF" in pg.locator(".sk-panel").inner_text())
    pg.locator(".sk-panel .btn", has_text="Close").click(); wait(200)
    choose("sk.dxf", dxf); until("window.groma.sketch.active.dxf?.built")
    pg.keyboard.press("Enter"); wait(300)
    check("Enter adds it and stays in the sketch", ev("T.sk().curves.length") == 22 and ev("!!window.groma.sketch.active"))
    run("sk.undo"); wait(200)

    # ---- 3,000 lines stay quick
    choose("sk.dxf", big); until("window.groma.sketch.active.dxf?.built", 20000)
    pg.keyboard.press("Enter"); wait(800)
    n = ev("T.sk().curves.length")
    check("a big drawing comes in", n == 11 + 3000, n)
    at = ev("T.px(0, 0)")
    # the same frames with and without the mouse: the difference is the app's own work, as CI draws on a processor of unknown speed
    still, t = pg.evaluate("""async () => { const c = document.getElementById('gl'), r = c.getBoundingClientRect(), vp = window.groma.vp;
      const run = async (mouse) => { const t0 = performance.now();
        for (let i = 0; i < 20; i++) {
          const at = { clientX: r.left + 300 + i * 9, clientY: r.top + 300 + i * 5, bubbles: true };
          if (mouse) { c.dispatchEvent(new PointerEvent('pointermove', at)); c.dispatchEvent(new MouseEvent('mousemove', at)); } else vp.requestRender();
          await new Promise((k) => requestAnimationFrame(k));
        }
        return (performance.now() - t0) / 20; };
      await run(false); return [await run(false), await run(true)]; }""")
    print("     a frame with 3,000 lines: %.0f ms, with the mouse moving %.0f ms" % (still, t))
    check("the mouse moves smoothly over it", t - still < 50, (still, t))
    shot("dxf_big")
    run("sk.undo"); wait(500)

    # ---------------------------------------------------- a picture to trace
    run("fit"); wait(400)
    choose("sk.picture", png); until("T.pic()"); wait(700)
    check("the picture lies in the sketch", ev("T.pic().aspect") == 1.5 and ev("window.groma.vp.backdrop.children.length") == 1, ev("T.pic()"))
    w0 = ev("T.pic().w")
    a, d = ev("T.on(0.5, 0.5)"), ev("T.on(0.7, 0.6)")
    was = ev("[T.pic().x, T.pic().y]")
    pg.mouse.move(*a); pg.mouse.down(); pg.mouse.move(*d, steps=6); pg.mouse.up(); wait(200)
    now = ev("[T.pic().x, T.pic().y]")
    check("dragging moves it", abs(now[0] - was[0] - 0.2 * w0) < 0.03 * w0 and ev("T.pic().w") == w0, (was, now))
    a = ev("T.on(1, 0)"); d = ev("T.on(0.9, 0.1)")
    pg.mouse.move(*a); pg.mouse.down(); pg.mouse.move(*d, steps=6); pg.mouse.up(); wait(200)
    check("a corner resizes it", abs(ev("T.pic().w") - 0.8 * w0) < 0.03 * w0, (w0, ev("T.pic().w")))
    top = ev("T.on(0.5, 1)"); mid = ev("T.on(0.5, 0.5)")
    pg.mouse.move(top[0], top[1] - 26); pg.mouse.down(); pg.mouse.move(mid[0] + 200, mid[1] - 120, steps=8); pg.mouse.up(); wait(200)
    check("the orange dot turns it", -75 < ev("T.pic().angle") < -45, ev("T.pic().angle"))
    shot("picture_turned")
    # the block's lower edge is level again
    pg.locator("[data-pic=straighten]").click(); wait(150)
    click(ev("T.on(50 / 300, 50 / 200)")); click(ev("T.on(250 / 300, 50 / 200)")); wait(200)
    check("Straighten makes an edge level", min(abs(ev("T.pic().angle") % 90), 90 - abs(ev("T.pic().angle") % 90)) < 0.6, ev("T.pic().angle"))
    pg.locator("[data-pic=angle]").fill("0"); pg.locator("[data-pic=angle]").press("Enter"); wait(150)
    # the block is 80 mm wide in real life, so the picture is 120
    pg.locator("[data-pic=set-length]").click(); wait(150)
    click(ev("T.on(50 / 300, 50 / 200)")); click(ev("T.on(250 / 300, 50 / 200)"))
    shot("picture_length")
    pg.keyboard.type("80"); pg.keyboard.press("Enter"); wait(600)
    check("a known length sets its size", abs(ev("T.pic().w") - 120) < 1.2, ev("T.pic().w"))
    pg.locator("[data-pic=opacity]").fill("40"); wait(200)
    check("see-through", abs(ev("T.pic().opacity") - 0.4) < 1e-9 and abs(ev("window.groma.vp.backdrop.children[0].material.opacity") - 0.4) < 1e-9)
    pg.keyboard.press("Escape"); wait(200)
    check("Esc leaves the picture tool, not the sketch", ev("window.groma.sketch.active && !window.groma.sketch.active.picture"))
    # trace the block
    n, at0 = ev("T.sk().curves.length"), ev("[T.pic().x, T.pic().y]")
    run("sk.rect"); click(ev("T.on(50 / 300, 50 / 200)")); click(ev("T.on(250 / 300, 150 / 200)")); run("sk.rect"); wait(200)
    check("drawing on top of it leaves it where it is", ev("T.sk().curves.length") == n + 4 and ev("[T.pic().x, T.pic().y]") == at0)
    shot("picture_traced")
    f = ev("T.pic().file")
    pg.keyboard.press("Enter"); wait(900)
    check("the sketch closes, the picture is hidden with it", ev("!window.groma.sketch.active") and ev("window.groma.vp.backdrop.children.length") == 0)
    wait(1500)
    doc = json.load(urllib.request.urlopen(URL + "api/doc?name=" + DOC.replace(" ", "%20")))
    sk = doc["tabs"][0]["features"][0]["sketch"]
    check("it is saved with the document", [q["file"] for q in sk.get("pictures", [])] == [f], list(sk))
    r = urllib.request.urlopen(URL + "api/picture?file=" + f)
    check("the engine hands it out", r.headers["Content-Type"] == "image/jpeg" and r.read()[:2] == b"\xff\xd8")
    try:
        urllib.request.urlopen(URL + "api/picture?file=..%2F" + DOC.replace(" ", "%20") + ".json"); check("only pictures", False)
    except urllib.error.HTTPError as e:
        check("only pictures", e.code == 404)
    # open it again: a picture dropped on the sketch is added, Remove takes it out
    pg.locator(".row", has_text="Sketch 1").first.dblclick(); wait(900)
    check("there again when the sketch is opened", ev("window.groma.vp.backdrop.children.length") == 1)
    ev("T.drop('a.svg', '<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"40\" height=\"20\"><circle cx=\"9\" cy=\"9\" r=\"8\"/></svg>', 'image/svg+xml')")
    until("T.sk().pictures.length === 2"); wait(300)
    check("a see-through picture stays see-through", ev("T.sk().pictures[1].file").endswith(".png") and ev("T.sk().pictures[1].aspect") == 2, ev("T.sk().pictures"))
    pg.locator("[data-pic=remove]").click(); wait(200)
    check("Remove takes one out", ev("T.sk().pictures.length") == 1)
    run("sk.undo"); wait(200)
    check("undo brings it back", ev("T.sk().pictures.length") == 2)
    br.close()

print("page errors:", errors)
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails or errors else 0)
