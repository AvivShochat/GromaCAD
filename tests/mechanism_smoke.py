"""Closed-loop mechanisms through the agent API and in the window (mock engine + headless Chrome).
A four-bar linkage is built with mates; the last one closes the loop. Then: a typed value moves the whole loop, the
collision check walks it, and dragging a link with the mouse moves every joint while the loop stays closed.
Start the server first:  python engine/server.py --mock   then:  python tests/mechanism_smoke.py [screenshots folder]"""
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
DOC = "Mechanism smoke %d" % int(time.time())


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


def bar(name, length, z):
    """a flat link from (0, 0) to (length, 0), 4 thick"""
    call("create_tab", type="part_studio", name=name)
    call("create_sketch", part_studio=name, plane="Top", entities=[{"type": "rect", "cx": length / 2.0, "cy": 0, "w": length + 12, "h": 12}])
    call("extrude", part_studio=name, sketch="Sketch 1", depth=4)
    call("add_instance", assembly="Linkage", part_studio=name, name=name, position=[0, 0, z])


def pin(inst, x, z):
    return {"instance": inst, "origin": [x, 0, z], "z": [0, 0, 1]}


call("create_document", name=DOC)
call("create_tab", type="assembly", name="Linkage")
for n, L, z in (("Ground", 100, 0), ("Crank", 30, 5), ("Coupler", 90, 10), ("Rocker", 60, 5)):
    bar(n, L, z)
A = {"assembly": "Linkage"}
call("add_mate", type="revolute", first=pin("Ground", 0, 5), second=pin("Crank", 0, 0), flip=True, value=20, name="Crank pin", **A)
call("add_mate", type="revolute", first=pin("Crank", 30, 5), second=pin("Coupler", 0, 0), flip=True, value=30, name="Pin 2", **A)
call("add_mate", type="revolute", first=pin("Coupler", 90, 0), second=pin("Rocker", 60, 5), flip=True, value=40, name="Pin 3", **A)
r = call("add_mate", type="revolute", first=pin("Ground", 100, 5), second=pin("Rocker", 0, 0), name="Rocker pin", **A)      # no flip given
last = r["mates"][-1]
assert last["flip"] and last.get("closes_loop"), last
assert not [f for f in r.get("flags", []) if "cannot hold" in f], r["flags"]


def ends(res):
    """distance between the crank pin on the crank and the rocker pin on the rocker: the coupler's length"""
    at = {i["name"]: i for i in res["instances"]}
    tip = lambda n, L: [at[n]["position"][k] + L * f(math.radians(at[n]["rotation_deg"][2])) for k, f in ((0, math.cos), (1, math.sin))]
    (x, y), (u, v) = tip("Crank", 30), tip("Rocker", 60)
    assert abs(at["Rocker"]["position"][0] - 100) < 1e-3 and abs(at["Rocker"]["position"][1]) < 1e-3, at["Rocker"]
    return math.hypot(u - x, v - y)


assert abs(ends(r) - 90) < 1e-3, ends(r)
r = call("edit_assembly", mate="Crank pin", changes={"value": 200}, **A)
assert abs(r["mates"][0]["value"] - 200) < 1e-6 and abs(ends(r) - 90) < 1e-3, (r["mates"][0]["value"], ends(r))
r = call("edit_assembly", mate="Rocker pin", changes={"value": r["mates"][3]["value"] + 170}, **A)      # out of the rocker's reach
assert "cannot reach" in r.get("note", "") and abs(ends(r) - 90) < 1e-3, r.get("note")
call("edit_assembly", mate="Crank pin", changes={"value": 60}, **A)
r = call("check_design", assembly="Linkage", overlaps=True, motion=True)
assert not [f for f in r["flags"] if f["code"] in ("mate_not_satisfied", "motion_blocked", "motion_errors")], r["flags"]
bad = call("add_mate", type="fastened", first=pin("Ground", 50, 5), second=pin("Coupler", 10, 0), name="Too much", **A)
assert any("Too much" in f and "cannot hold" in f for f in bad["flags"]), bad["flags"]
r = call("edit_assembly", mate="Too much", delete=True, **A)
assert abs(ends(r) - 90) < 1e-3
print("agent API ok")

from playwright.sync_api import sync_playwright  # noqa: E402

errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 850})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(1500)
    pg.locator(".tab", has_text="Linkage").click()
    pg.wait_for_timeout(1200)
    pg.evaluate("() => { const v = window.groma.vp; v.setView('Top', false); v.fit(false); }")
    pg.wait_for_timeout(500)
    state = """() => { const { app, vp } = window.groma; const as = app.doc.tabs.find((t) => t.name === 'Linkage');
      const id = (n) => as.instances.find((i) => i.name === n).id;
      const at = (n, x, z) => { const M = app.asmMats.get(id(n)); return vp.origin.position.clone().set(x, 0, z).applyMatrix4(M); };
      const s = vp.project(at('Rocker', 40, 4)), b = vp.canvas.getBoundingClientRect(), a = at('Crank', 30, 0), c = at('Rocker', 60, 0);
      return { x: s.x + b.left, y: s.y + b.top, gap: Math.hypot(a.x - c.x, a.y - c.y), wpp: vp.worldPerPixel(), mates: as.mates.map((m) => m.value) }; }"""
    s0 = pg.evaluate(state)
    assert abs(s0["gap"] - 90) < 1e-3, s0
    pg.screenshot(path=os.path.join(OUT, "mech_1.png"))
    # drag the rocker sideways: the grabbed point follows, every pin turns, the loop stays closed
    pg.mouse.move(s0["x"], s0["y"])
    pg.mouse.down()
    for k in range(1, 9):
        pg.mouse.move(s0["x"] - 6 * k, s0["y"], steps=1)
    pg.wait_for_timeout(100)
    pg.mouse.up()
    pg.wait_for_timeout(400)
    s1 = pg.evaluate(state)
    pg.screenshot(path=os.path.join(OUT, "mech_2.png"))
    assert abs(s1["gap"] - 90) < 1e-3, s1
    assert all(abs(p - q) > 1 for p, q in zip(s0["mates"], s1["mates"])), (s0["mates"], s1["mates"])
    assert 30 < s0["x"] - s1["x"] < 50, (s0["x"], s1["x"])       # the grabbed point goes along its arc, nearest the mouse
    # a crank value typed in the mate dialog moves the loop too
    pg.locator(".parts-list .row", has_text="Crank pin").dblclick()
    pg.wait_for_timeout(300)
    box = pg.locator(".fdialog .field", has_text="Angle").locator("input")
    box.fill("100")
    box.press("Enter")
    pg.wait_for_timeout(200)
    pg.screenshot(path=os.path.join(OUT, "mech_3.png"))
    pg.locator(".fdialog .fd-btn.ok").click()
    pg.wait_for_timeout(400)
    s2 = pg.evaluate(state)
    assert abs(s2["mates"][0] - 100) < 1e-4 and abs(s2["gap"] - 90) < 1e-3, s2
    # Animate the crank all the way round
    pg.evaluate("() => { const as = window.groma.app.doc.tabs.find((t) => t.name === 'Linkage'); as.mates[0].min = 0; as.mates[0].max = 360; }")
    pg.locator("body").click(position={"x": 700, "y": 780})
    pg.locator('[title^="Animate"]').first.click()
    pg.wait_for_timeout(700)
    gaps = [pg.evaluate(state)["gap"] for _ in range(6)]
    stuck = pg.locator(".anim-dialog .mate-warn").is_visible()
    pg.screenshot(path=os.path.join(OUT, "mech_4.png"))
    assert max(abs(g - 90) for g in gaps) < 1e-3 and not stuck, (gaps, stuck)
    b.close()
assert not errors, errors[:5]
print("window ok")
