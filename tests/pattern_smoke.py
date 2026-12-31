"""Duplicate, linear / circular patterns of parts and the exploded view, through the agent API and in the window
(mock engine + headless Chrome). Start the server first:  python engine/server.py --mock
then:  python tests/pattern_smoke.py [screenshots folder]"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
DOC = "Pattern smoke %d" % int(time.time())


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


def near(a, b, tol=1e-3):
    return all(abs(p - q) < tol for p, q in zip(a, b))


call("create_document", name=DOC)
call("create_tab", type="assembly", name="Asm")
A = {"assembly": "Asm"}
for n, w, d in (("Plate", 100, 5), ("Post", 10, 20)):
    call("create_tab", type="part_studio", name=n)
    call("create_sketch", part_studio=n, plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": w, "h": w}])
    call("extrude", part_studio=n, sketch="Sketch 1", depth=d)
    call("add_instance", part_studio=n, name=n, position=[0, 0, 0], **A)
call("add_mate", type="slider", first={"instance": "Plate", "origin": [40, 0, 5], "z": [1, 0, 0]}, second={"instance": "Post", "origin": [0, 0, 0], "z": [1, 0, 0]},
     flip=True, value=0, name="Slide", **A)
r = call("pattern_instance", instance="Post", type="circular", axis={"z": [0, 0, 1], "origin": [0, 0, 0]}, count=4, **A)
assert len(r["copies"]) == 3, r
r = call("get_assembly", **A)
at = {i["name"]: i["position"] for i in r["instances"]}
seed = at["Post"]
rad = math.hypot(seed[0], seed[1])
assert abs(rad - 40) < 1e-3, at
assert near(at["Post <3>"], [-seed[0], -seed[1], seed[2]]), at
assert len(r["mates"]) == 1 and r["patterns"][0]["count"] == 4, r
r = call("edit_assembly", mate="Slide", changes={"value": 5}, **A)           # the copies go with the seed
moved = {i["name"]: i["position"] for i in r["instances"]}
d = [p - q for p, q in zip(moved["Post"], seed)]
assert abs(math.hypot(*d) - 5) < 1e-3, d
assert near([p - q for p, q in zip(moved["Post <3>"], at["Post <3>"])], d), (d, moved)
r = call("pattern_instance", pattern="Circular pattern 1", count=6, **A)       # changed: still a full circle; then back
assert len(r["copies"]) == 5 and call("get_assembly", **A)["patterns"][0]["step"] == 60, r
call("pattern_instance", instance="Plate", type="linear", axis={"z": [0, 1, 0]}, count=2, step=200, name="Row", **A)
call("pattern_instance", pattern="Row", delete=True, **A)
r = call("pattern_instance", pattern="Circular pattern 1", count=4, **A)
assert r["copies"] == ["Post <2>", "Post <3>", "Post <4>"], r
r = call("get_assembly", **A)
back = {i["name"]: i["position"] for i in r["instances"]}
assert set(back) == set(moved) and all(near(back[k], moved[k]) for k in moved), (back, moved)
r = call("edit_assembly", instance="Post", delete=True, **A)                    # the copies stay, free, where they were
left = {i["name"]: i["position"] for i in r["instances"]}
assert set(left) == {"Plate", "Post <2>", "Post <3>", "Post <4>"} and near(left["Post <3>"], moved["Post <3>"]), left
assert not r.get("patterns") and not r["mates"], r
call("add_mate", type="fastened", first={"instance": "Plate", "origin": [40, 0, 5], "z": [0, 0, 1]}, second={"instance": "Post <2>", "origin": [0, 0, 0], "z": [0, 0, 1]},
     flip=True, name="Hold", **A)
print("agent API ok")

from playwright.sync_api import sync_playwright  # noqa: E402

errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.set_default_timeout(5000)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(1500)
    pg.locator(".tab", has_text="Asm").click()
    pg.wait_for_timeout(1000)
    state = """() => { const { app } = window.groma; const as = app.doc.tabs.find((t) => t.name === 'Asm');
      return { at: Object.fromEntries(as.instances.map((i) => [i.name, app.asmMats.get(i.id).elements.slice(12, 15)])),
        patterns: (as.patterns || []).map((x) => [x.name, x.count, x.step, x.skip || []]), mates: as.mates.length }; }"""
    drawn = """() => { const { app, vp } = window.groma, as = app.doc.tabs.find((t) => t.name === 'Asm'), h = {};
      for (const g of vp.asm.children) { const i = as.instances.find((x) => x.id === g.userData.inst); if (i) h[i.name] = g.matrix.elements.slice(12, 15); } return h; }"""
    row = lambda t: pg.locator(".parts-list .row, .feature-list .row, .row", has_text=t).first
    menu = lambda t: pg.locator(".ctx .mi", has_text=t).first.click()

    s0 = pg.evaluate(state)
    row("Post <2>").click(button="right")
    menu("Duplicate")
    pg.wait_for_timeout(400)
    s1 = pg.evaluate(state)
    assert len(s1["at"]) == 5 and "Post <5>" in s1["at"], s1
    # linear pattern of it along Y, spacing and count typed
    row("Post <5>").click(button="right")
    menu("Linear pattern…")
    pg.wait_for_timeout(300)
    pg.locator(".fdialog .seg button", has_text="Y").last.click()
    for label, v in (("Total count", "4"), ("Spacing", "15")):
        box = pg.locator(".fdialog .field", has_text=label).locator("input")
        box.fill(v)
        box.press("Enter")
    pg.wait_for_timeout(300)
    pg.screenshot(path=os.path.join(OUT, "pattern_1.png"))
    assert len(pg.evaluate(state)["at"]) == 5                                     # only a preview so far
    pg.locator(".fdialog .fd-btn.ok").click()
    pg.wait_for_timeout(400)
    s2 = pg.evaluate(state)
    o = s2["at"]["Post <5>"]
    assert len(s2["at"]) == 8 and near(s2["at"]["Post <8>"], [o[0], o[1] + 45, o[2]]), s2
    # a deleted copy stays out, also after the pattern is changed
    row("Post <7>").click(button="right")
    pg.locator(".ctx .mi", has_text="Delete").last.click()
    pg.wait_for_timeout(300)
    row("Linear pattern").dblclick()
    pg.wait_for_timeout(200)
    box = pg.locator(".fdialog .field", has_text="Spacing").locator("input")
    box.fill("20")
    box.press("Enter")
    pg.locator(".fdialog .fd-btn.ok").click()
    pg.wait_for_timeout(400)
    s3 = pg.evaluate(state)
    assert len(s3["at"]) == 7 and s3["patterns"][0][3] == [2] and near(s3["at"]["Post <8>"], [o[0], o[1] + 60, o[2]]), s3
    # round the assembly's Z axis; Post <2> stands on the plate at x = 40
    row("Post <2>").click(button="right")
    menu("Circular pattern…")
    pg.wait_for_timeout(300)
    pg.locator(".fdialog .seg button", has_text="Z").last.click()
    box = pg.locator(".fdialog .field", has_text="Total count").locator("input")
    box.fill("4")
    box.press("Enter")
    pg.locator(".fdialog .fd-btn.ok").click()
    pg.wait_for_timeout(400)
    sc = pg.evaluate(state)
    c = sorted([round(v, 3) + 0.0 for v in at_] for n, at_ in sc["at"].items() if n not in s3["at"])
    assert c == [[-40, 0, 5], [0, -40, 5], [0, 40, 5]] and sc["patterns"][1][2] == 90, sc
    s3 = sc
    # exploded view: the picture changes, the document does not
    doc = pg.evaluate("() => JSON.stringify(window.groma.app.doc.tabs)")
    pg.locator('[title^="Exploded view"]').first.click()
    pg.wait_for_timeout(500)
    pg.screenshot(path=os.path.join(OUT, "pattern_2.png"))
    far = pg.evaluate(drawn)
    pg.locator(".explode-dialog .fd-btn.cancel").click()
    pg.wait_for_timeout(300)
    back = pg.evaluate(drawn)
    assert far and any(not near(far[k], back[k], 1) for k in back), (far, back)
    assert all(near(back[k], s3["at"][k]) for k in back), back
    up = [far["Post <2>"][k] - back["Post <2>"][k] for k in range(3)]
    assert up[2] > 20 and abs(up[0]) + abs(up[1]) < 1e-3, up                     # off the plate, along the mate that holds it
    assert doc == pg.evaluate("() => JSON.stringify(window.groma.app.doc.tabs)")
    pg.screenshot(path=os.path.join(OUT, "pattern_3.png"))
    # deleting the first part leaves its copies where they are
    row("Post <5>").click(button="right")
    menu("Delete")
    pg.wait_for_timeout(300)
    s4 = pg.evaluate(state)
    assert "Post <5>" not in s4["at"] and len(s4["patterns"]) == 1 and near(s4["at"]["Post <8>"], s3["at"]["Post <8>"]), s4
    b.close()
assert not errors, errors[:5]
print("window ok")
