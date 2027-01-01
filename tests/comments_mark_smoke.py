"""Pointing at a place in a comment: taking things out of the selection, brushing and drawing on a part, drawing on the picture, and
what an AI agent gets of it. Headless Chrome; needs a server, better with FreeCAD.  Usage: python tests/comments_mark_smoke.py [screenshot dir]"""
import base64, io, json, os, sys, time, urllib.error, urllib.request
from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
OUT = sys.argv[1] if len(sys.argv) > 1 else "."
DOC = "Comment marks %d-%d" % (time.time(), os.getpid())
fails, errors = [], []


def check(name, ok, got=None):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "   " + repr(got)[:600]))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": dict({"document": DOC}, **args)}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s %r failed: %s" % (tool, args, r.get("error")))
    return r["result"]


REAL = json.load(urllib.request.urlopen(URL + "api/status"))["engine"] == "freecad"
call("create_document", name=DOC)
call("create_sketch", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 80, "h": 40}], name="Plate")
call("extrude", sketch="Plate", regions="all", depth=10, name="Body")
call("add_instance", assembly="Assembly 1", part="Part 1")

with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_function("window.groma?.app.docName === %s && groma.app.results[groma.app.activeTabId]?.parts?.length" % json.dumps(DOC), timeout=60000)
    pg.wait_for_timeout(1500)
    pg.evaluate("document.querySelector('.welcome-close, #welcome .close')?.click()")
    ev, shot = pg.evaluate, lambda n: pg.screenshot(path=os.path.join(OUT, n + ".png"))
    wait = lambda js, ms=8000: pg.wait_for_function(js, timeout=ms)
    pg.set_default_timeout(8000)
    comments = lambda: ev("groma.app.doc.comments || []")
    chips = lambda: pg.locator(".cm-new .cm-chip").all_inner_texts()

    def at(q):
        """where a point of the model is in the window"""
        return ev("([q]) => { const r = groma.vp.canvas.getBoundingClientRect(), s = groma.vp.project(q); return [s.x + r.left, s.y + r.top]; }", [q])

    def drag(pts, steps=6):
        pg.mouse.move(*at(pts[0])); pg.mouse.down()
        for q in pts[1:]:
            pg.mouse.move(*at(q), steps=steps)
        pg.mouse.up()

    # ---- an x on what is selected
    pg.keyboard.press("m")
    ev("document.activeElement.blur()")
    pg.mouse.click(*at([60, 20, 10])); pg.mouse.click(*at([40, 0, 5]))
    n = len(chips())
    check("two things selected", n == 2, chips())
    pg.locator(".cm-new textarea").fill("half written")
    pg.locator(".cm-new .cm-chip button").first.click()
    left = ev("groma.app.selection.map(s => s.n)")
    check("the x takes one out", len(chips()) == 1 and len(left) == 1 and abs(left[0][1]) > 0.9, left)
    check("what was typed stays", pg.locator(".cm-new textarea").input_value() == "half written")
    pg.locator(".cm-new .cm-chip button").first.click()
    check("and the last one", chips() == [] and ev("groma.app.selection.length") == 0)

    # ---- brush
    cam = lambda: ev("groma.vp.camera.quaternion.toArray().map(x => +x.toFixed(4)).join()")
    was = cam()
    pg.locator("[data-tool=brush]").click()
    drag([[15, 30, 10], [40, 30, 10], [65, 30, 10]])
    check("a brushed area", chips() == ["Brushed area of Part 1\u00d7"] or len(chips()) == 1 and "Brushed area of Part 1" in chips()[0], chips())
    check("brushing selects nothing and leaves the view", ev("groma.app.selection.length") == 0 and cam() == was)
    shot("marks_1_brush")
    drag([[15, 10, 10], [30, 10, 10]])
    check("a second stroke belongs to the same area", len(chips()) == 1)
    pg.keyboard.press("Control+z")
    check("Ctrl+Z takes the stroke back, not the model's last step", len(chips()) == 1 and ev("groma.app.doc.tabs[0].features.length") == 2)
    v = call("get_view")
    check("an agent sees it before it is a comment", v["painted"][0]["part"] == "Part 1" and v["painted"][0]["faces"][0]["face"] == [40, 20, 10], v.get("painted"))
    x0, y0 = at([40, 20, 10])
    pg.mouse.move(x0, y0); pg.mouse.down(button="right"); pg.mouse.move(x0 + 40, y0 + 10, steps=4); pg.mouse.up(button="right")
    check("the right button turns the view", cam() != was)
    pg.keyboard.press("]")
    pg.keyboard.press("Escape")
    check("Esc puts the brush away", pg.locator("[data-tool=brush].on").count() == 0 and len(chips()) == 1)
    pg.locator(".cm-new textarea").fill("Put a seam along here")
    pg.keyboard.press("Enter")
    wait("groma.app.doc.comments?.[0]?.picture")
    pg.wait_for_timeout(1200)
    c = call("list_comments")["comments"][0]
    a = c["about"][0]
    check("the agent gets the place", a["selector"] == {"part": "Part 1"} and a["faces"][0]["face"] == [40, 20, 10] and a["faces"][0]["share_of_area"] > 0.9 and a["from"][0] < 17 and a["to"][0] > 63
          and abs(a["center"][1] - 30) < 1 and abs(a["center"][2] - 10) < 1e-3 and a["brush_radius"] > 0, c)
    open(os.path.join(OUT, "marks_picture_1.jpg"), "wb").write(base64.b64decode(call("get_comment_picture", comment=1)["image_jpeg_base64"]))

    # ---- a line around a place, over an edge
    ev("groma.vp.setView('iso', false)")
    pg.wait_for_timeout(300)
    pg.locator("[data-tool=line]").click()
    drag([[50, 10, 10], [70, 10, 10], [70, 25, 10], [50, 25, 10], [50, 10.5, 10]], 10)
    drag([[20, 20, 10], [20, 0.5, 10], [20, 0, 5]], 10)
    shot("marks_2_line")
    pg.locator(".cm-new textarea").fill("A hatch this size")
    pg.locator(".cm-new .btn.primary").click()
    pg.wait_for_timeout(1500)
    c = call("list_comments")["comments"][1]
    s = c["about"][0]["strokes"]
    check("a loop is known as one", s[0].get("closed_loop") and not s[1].get("closed_loop") and 55 < s[0]["length"] < 85, s)
    check("the line goes on over the edge", {tuple(f["face"]) for f in c["about"][0]["faces"]} == {(40, 20, 10), (40, 0, 5)}, c["about"][0]["faces"])

    # ---- the model changes: paint stays on the surface
    call("update_feature", feature="Body", changes={"depth": 25})
    wait("groma.app.doc.comments[0].anchors[0].strokes[0].p[2] > 24.9")
    pg.wait_for_timeout(1500)
    a = call("list_comments")["comments"][0]["about"][0]
    check("a thicker plate takes the paint up", a["center"][2] == 25 and a["faces"][0]["face"] == [40, 20, 25] and "unsure" not in a, a)
    shot("marks_3_thicker")
    pg.keyboard.press("Escape"); ev("document.activeElement.blur()")
    pg.keyboard.press("Control+z")
    wait("Math.abs(groma.app.doc.comments[0].anchors[0].strokes[0].p[2] - 10) < .01")
    check("Undo brings it back down", True)
    if REAL:
        pg.wait_for_timeout(1000)
        call("create_sketch", plane="Top", entities=[{"type": "circle", "cx": 40, "cy": 30, "r": 4}], name="Hole sketch")
        call("extrude", sketch="Hole sketch", depth=50, operation="remove", name="Hole")
        wait("groma.app.results[groma.app.activeTabId].parts[0].faces.length === 7", 20000)
        pg.wait_for_timeout(1500)
        a = call("list_comments")["comments"][0]["about"][0]
        check("a hole through the paint", "gone" not in a and a["from"][0] < 17 and a["to"][0] > 63, a)
        shot("marks_4_hole")

    # ---- draw on the picture
    ev("groma.vp.setView('iso', false); groma.vp.camera.zoom *= 0.6; groma.vp.camera.updateProjectionMatrix(); groma.vp.requestRender()"); pg.wait_for_timeout(300)
    tip = at([10, 5, 10]); cv = ev("(() => { const r = groma.vp.canvas.getBoundingClientRect(); return [r.left, r.top, r.width]; })()")
    pg.locator("[data-tool=picture]").click()
    pad = pg.locator(".ink-pad"); pad.wait_for()
    r = pad.bounding_box()
    to = lambda x, y: (r["x"] + (x - cv[0]) / cv[2] * r["width"], r["y"] + (y - cv[1]) / cv[2] * r["width"])
    pg.locator("[data-ink=arrow]").click()
    pg.mouse.move(*to(tip[0] - 60, tip[1] + 120)); pg.mouse.down(); pg.mouse.move(*to(*tip), steps=5); pg.mouse.up()
    pg.locator("[data-ink=pen]").click()
    q = at([60, 30, 10])
    pg.mouse.move(*to(*q)); pg.mouse.down(); pg.mouse.move(*to(q[0] + 30, q[1] + 20), steps=5); pg.mouse.up()
    pg.keyboard.press("Control+z")
    pg.locator("[data-ink=text]").click()
    pg.mouse.click(*to(tip[0] - 60, tip[1] + 140))
    pg.locator(".modal input").fill("3 mm deep"); pg.keyboard.press("Enter")
    pg.locator("[data-ink=ring]").click()
    pg.mouse.move(*to(q[0] - 30, q[1] - 20)); pg.mouse.down(); pg.mouse.move(*to(q[0] + 30, q[1] + 20), steps=5); pg.mouse.up()
    shot("marks_5_drawing")
    pg.locator(".modal.ink .btn.primary").click()
    check("the drawing waits in the box", pg.locator(".cm-shot img").count() == 1)
    shot("marks_6_box")
    pg.keyboard.press("Enter")                 # a drawing can go without words
    wait("groma.app.doc.comments[2]?.picture && groma.app.doc.comments[2].clean && groma.app.doc.comments[2].inkSig")
    pg.wait_for_timeout(1200)
    c = call("list_comments")["comments"][2]
    d = c["drawn_on_picture"]
    check("arrow, words and circle", [x["shape"] for x in d] == ["arrow", "words", "circle"] and d[1]["text"] == "3 mm deep" and "caution" not in d[1], d)
    t = d[0].get("points_at", [{}])[0].get("point", [0, 0, 0])
    check("what the arrow points at", abs(t[0] - 10) < 1.5 and abs(t[1] - 5) < 1.5 and abs(t[2] - 10) < 0.01, d)
    jpg = base64.b64decode(call("get_comment_picture", comment=3)["image_jpeg_base64"])
    open(os.path.join(OUT, "marks_picture_3.jpg"), "wb").write(jpg)

    # on one that is already there; the AI said it was finished
    call("answer_comment", comment=1, text="Seam added")
    wait("groma.app.doc.comments[0].status === 'look'")
    pg.locator("[data-comment='%s']" % comments()[0]["id"]).get_by_text("Draw", exact=True).click()
    pad.wait_for(); r = pad.bounding_box()
    pg.locator("[data-ink=pen]").click()
    pg.mouse.move(r["x"] + 100, r["y"] + 100); pg.mouse.down(); pg.mouse.move(r["x"] + 200, r["y"] + 160, steps=5); pg.mouse.up()
    first = comments()[0]["picture"]
    pg.locator(".modal.ink .btn.primary").click()
    wait("groma.app.doc.comments[0].ink?.length === 1")
    c = comments()[0]
    check("drawn on later: a new picture, the old one kept, and it is the AI's turn again", c["picture"] != first and c["clean"] == first and c["status"] == "open", c)
    pg.locator("[data-comment='%s']" % c["id"]).get_by_text("Draw", exact=True).click()
    pad.wait_for()
    pg.get_by_text("Clear", exact=True).last.click(); pg.locator(".modal.ink .btn.primary").click()
    wait("!groma.app.doc.comments[0].ink")
    check("and wiped off again", comments()[0]["picture"] == first)

    # ---- an agent points the same way
    n = call("add_comment", text="This wall gets thin", items=[{"part": "Part 1", "path": [[5, 0, 5], [30, 0, 5]], "radius": 2}], tab="Part Design 1")["comment"]
    wait(f"groma.app.doc.comments.some(c => c.n === {n})")
    pg.wait_for_timeout(600)
    shot("marks_7_agent")
    check("a note from the AI waits for the user", "A note from your AI" in pg.locator("#rightPanel").inner_text())

    # ---- in an assembly
    ev("(id) => groma.app.switchTab(id)", next(t for t in ev("groma.app.doc.tabs") if t["type"] == "assembly")["id"])
    wait("groma.vp.asm.children.length === 1")
    pg.wait_for_timeout(500)
    pg.locator("[data-tool=brush]").click()
    o = ev("groma.vp.asm.children[0].matrixWorld.elements.slice(12, 15)")
    drag([[o[0] + 15, o[1] + 10, o[2] + 10], [o[0] + 30, o[1] + 10, o[2] + 10]])
    pg.locator(".cm-new textarea").fill("Glue here"); pg.keyboard.press("Enter")
    pg.wait_for_timeout(1500)
    a = call("list_comments", tab="Assembly 1")["comments"][0]["about"][0]
    check("on an instance, in its part's coordinates", "instance" in a["selector"] and abs(a["center"][1] - 10) < 1 and 14 < a["from"][0] < 16, a)
    b.close()

errors = [e for e in errors if "409" not in e]
if errors:
    print("page errors:", errors[:5])
print("FAILED: %s" % fails if fails else "all passed")
sys.exit(1 if fails or errors else 0)
