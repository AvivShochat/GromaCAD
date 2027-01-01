"""Edit in place in a real window: into a part from its assembly, a sketch and an extrude that use the neighbours, back again.
Needs an engine with FreeCAD and Chrome. Usage: python tests/fits_smoke.py [folder for pictures]
(GROMA_PORT picks the engine, default 8765; CHROME the browser)"""
import json
import os
import sys
import time
import urllib.request
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765")
fails, errors = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=120))
    assert r.get("ok"), (tool, r)
    return r["result"]


NAME = "Bracket in place %d" % int(time.time())
call("create_document", name=NAME)
for n in ("Base", "Wall", "Bracket"):
    call("create_tab", type="part_studio", name=n)
call("create_sketch", part_studio="Base", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 90, "h": 60}])
call("extrude", part_studio="Base", sketch="Sketch 1", depth=8)
call("create_sketch", part_studio="Wall", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 8, "h": 60}])
call("extrude", part_studio="Wall", sketch="Sketch 1", depth=50)
call("create_sketch", part_studio="Wall", plane="Right", entities=[{"type": "circle", "cx": 30, "cy": 30, "r": 7}])
call("extrude", part_studio="Wall", sketch="Sketch 2", depth=8, operation="remove")
call("create_sketch", part_studio="Bracket", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 30, "h": 20}])
call("extrude", part_studio="Bracket", sketch="Sketch 1", depth=6)
call("create_tab", type="assembly", name="Frame")
call("add_instance", assembly="Frame", part_studio="Base", name="Base")
call("add_instance", assembly="Frame", part_studio="Wall", name="Wall", position=[82, 0, 8])
call("add_instance", assembly="Frame", part_studio="Bracket", name="Bracket", position=[30, 20, 8])

JS_DOC = "() => JSON.parse(JSON.stringify(window.groma.app.doc))"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-sandbox"])
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s); localStorage.setItem('groma.welcome', 'done')" % json.dumps(NAME))
    pg.goto(URL)
    pg.wait_for_function("() => window.groma?.app?.doc?.tabs?.length >= 4", timeout=20000)
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, n + ".png"))
    tab = lambda n: next(t for t in pg.evaluate(JS_DOC)["tabs"] if t["name"] == n)
    settle = lambda ms=700: pg.wait_for_timeout(ms)
    pg.evaluate("(id) => window.groma.app.switchTab(id)", tab("Frame")["id"])
    pg.wait_for_function("() => window.groma.vp.asm.children.length === 3", timeout=20000)
    settle()
    # where a point of the assembly is on the screen, before and after going in: the view must not jump
    at = lambda q: pg.evaluate("(q) => { const r = window.groma.vp.project(q); return [r.x, r.y]; }", q)
    p0 = at([82, 0, 58])
    shot("60_assembly")
    pg.locator(".row", has_text="Bracket").first.click(button="right")
    pg.get_by_text("Edit in place", exact=True).first.click()
    pg.wait_for_function("() => window.groma.vp.around.children.length === 2", timeout=10000)
    settle()
    p1 = at([52, -20, 50])        # the same corner, seen from the bracket
    check("the view does not jump", abs(p0[0] - p1[0]) < 1 and abs(p0[1] - p1[1]) < 1, (p0, p1))
    check("the panel says where you are", "Bracket in Frame" in " ".join(pg.locator(".lib-banner").inner_text().split()), pg.locator(".lib-banner").inner_text())
    check("nothing is written to the Part Design yet", not tab("Bracket").get("fits"))
    shot("61_in_place")

    def click(q):
        r = pg.evaluate("() => { const r = window.groma.vp.canvas.getBoundingClientRect(); return [r.left, r.top]; }")
        x, y = at(q)
        pg.mouse.move(x + r[0], y + r[1]); settle(80)
        pg.mouse.click(x + r[0], y + r[1]); settle(300)

    run = lambda c: (pg.evaluate("(c) => { window.groma.run(c); }", c), settle(400))
    # the wall's near side (x = 52 seen from the bracket), looked at from the bracket's side
    look = lambda: (pg.evaluate("() => { const v = window.groma.vp, V = v.target.constructor; v.setView({ dir: new V(1, .6, -.5).normalize(), up: new V(0, 0, 1) }, false); }"), settle(200))
    look()
    run("tool.sketch")
    click([52, 30, 12])
    sk = pg.evaluate("() => window.groma.sketch.active && { frame: window.groma.sketch.active.frame, plane: window.groma.sketch.active.d.f.plane }")
    check("a sketch starts on a neighbour's face", sk and abs(sk["frame"]["o"][0] - 52) < 1e-3 and "^" in sk["plane"]["part"], sk)
    settle(500)
    run("sk.use")
    click([52, 10 + 7 * .7071, 30 + 7 * .7071])
    shot("62_sketch_on_neighbour")
    cv = pg.evaluate("() => window.groma.sketch.active?.d.f.sketch.curves")
    check("Use projects the hole of the neighbour", cv and len(cv) == 1 and cv[0]["type"] == "circle" and abs(cv[0]["r"] - 7) < 1e-3 and cv[0].get("src"), cv)
    pg.keyboard.press("Escape"); settle(200)
    pg.locator(".fd-btn.ok").click(); settle(1200)
    st = tab("Bracket")
    check("the fit is kept with the Part Design", len(st.get("fits", [])) == 1 and len(st["fits"][0]["poses"]) == 2 and len(st["fits"][0]["parts"]) == 1, st.get("fits"))
    look()
    run("tool.extrude")
    click([52, 10, 30])
    pg.locator(".fd-btn.ok").click(); settle(1500)
    look()
    shot("63_plug")
    res = lambda: pg.evaluate("(id) => { const r = window.groma.app.results[id]; return { n: r.parts.length, e: r.errors, r: r.parts.flatMap((p) => p.edges).filter((e) => e.kind === 'circle').map((e) => [e.r, ...e.center]), planes: (r.planes || []).map((q) => q.frame.o) }; }", st["id"])
    r = res()
    check("the plug is built", not r["e"] and any(abs(c[0] - 7) < 1e-3 for c in r["r"]), r)
    # a picked face first, then the tool
    click([52, 33, 42])
    sel = pg.evaluate("() => window.groma.app.selection")
    check("a click picks a neighbour's face, with its instance name", len(sel) == 1 and "Wall" in sel[0]["label"], sel)
    run("tool.plane"); settle(500)
    pg.locator(".fd-btn.ok").click(); settle(1000)
    r = res()
    check("a plane is offset from it", len(r["planes"]) == 1 and not r["e"], r)
    x0 = r["planes"][0][0]
    # the menu of a neighbour's face has only what works on it; a comment on it names the neighbour
    look()
    r0 = pg.evaluate("() => { const r = window.groma.vp.canvas.getBoundingClientRect(); return [r.left, r.top]; }")
    q = at([52, 33, 42])
    pg.mouse.move(q[0] + r0[0], q[1] + r0[1]); settle(80)
    pg.mouse.click(q[0] + r0[0], q[1] + r0[1], button="right"); settle(300)
    menu = pg.locator(".ctx").inner_text()
    check("a neighbour's menu: sketch on it, no fillet, no hiding", "New sketch" in menu and "Fillet" not in menu and "Hide part" not in menu, menu)
    pg.locator(".ctx .mi", has_text="Comment…").click(); settle(300)
    pg.locator(".cm-text").first.fill("Make this wall taller"); pg.locator(".cm-text").first.press("Enter"); settle(500)
    c = (pg.evaluate("() => window.groma.app.doc.comments") or [{}])[-1]
    check("a comment on a neighbour names it", any("Wall" in a["label"] for a in c.get("anchors", [])) and not pg.get_by_text("is gone").count(), c.get("anchors"))
    pg.evaluate("() => { window.groma.app.selection = []; window.groma.app.emit('selection'); }")
    pg.keyboard.press("m"); settle(300)
    # a field that changes parts refuses a neighbour
    look()
    run("tool.fillet")
    click([52, 30, 50])
    check("fillet refuses a neighbour and says so", "another part of the assembly" in pg.locator("body").inner_text(), "")
    pg.locator(".fd-btn.cancel").click(); settle(400)
    shot("64_fitted")

    a0 = at([52, -20, 50])
    pg.get_by_role("button", name="Done").click(); settle()
    a1 = at([82, 0, 58])
    check("Done goes back to the assembly with the same view", tab("Frame")["id"] == pg.evaluate("() => window.groma.app.activeTabId") and abs(a0[0] - a1[0]) < 1 and abs(a0[1] - a1[1]) < 1, (a0, a1))
    check("no neighbours are left in the view", pg.evaluate("() => window.groma.vp.around.children.length") == 0)
    shot("65_back")

    # the wall moves 10 mm away: the bracket keeps its shape and says so
    pg.wait_for_function("() => document.getElementById('saveState').dataset.s === 'saved'", timeout=10000)
    call("transform_instance", document=NAME, assembly="Frame", instance="Wall", position=[92, 0, 8])
    settle(1500)
    pg.evaluate("(id) => window.groma.app.switchTab(id)", st["id"]); settle(800)
    check("the move is shown, the part is as it was", "Wall has moved" in pg.locator("#panel, .panel, body").first.inner_text() and res()["planes"][0][0] == x0, res())
    shot("66_moved")
    pg.get_by_role("button", name="Update positions").click(); settle(2000)
    r = res()
    check("Update positions moves what was fitted", abs(r["planes"][0][0] - x0 - 10) < 1e-3 and not r["e"] and not pg.get_by_role("button", name="Update positions").count(), r)
    # the hole in the wall gets smaller: the plug follows by itself
    pg.wait_for_function("() => document.getElementById('saveState').dataset.s === 'saved'", timeout=10000)
    call("update_sketch", document=NAME, part_studio="Wall", sketch="Sketch 2", entities=[{"type": "circle", "cx": 32, "cy": 28, "r": 5}])
    settle(3500)
    r = res()
    check("the plug follows the changed hole", not r["e"] and any(abs(c[0] - 5) < 1e-3 and abs(c[2] - 12) < 1e-3 and abs(c[3] - 28) < 1e-3 for c in r["r"]), r)
    pg.get_by_role("button", name="Edit in place").click(); settle(900)
    check("back in place from the Part Design", pg.evaluate("() => window.groma.vp.around.children.length") == 2)
    shot("67_again")
    # an AI agent sees where the user is and can point at a neighbour (needs the window, which polls the engine)
    ask = lambda tool, **a: pg.evaluate("""async ([tool, args]) => (await (await fetch('/api/agent/call', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ tool, arguments: args }) })).json())""", [tool, a])
    v = ask("get_view", document=NAME)
    check("get_view says what is edited in place", v.get("result", {}).get("edited_in_place", {}).get("instance") == "Bracket", v)
    v = ask("select", document=NAME, items=[{"part": "around:Wall", "face": "left"}])
    sel = v.get("result", {}).get("selection", [{}])
    check("select reaches a neighbour", sel and sel[0].get("selector", {}).get("part") == "around:Wall", v)
    v = ask("run_window_command", document=NAME, command="inPlace.done")
    check("an agent can go back to the assembly", v.get("result", {}).get("tab", {}).get("name") == "Frame", v)
    pg.keyboard.press("Escape")
    pg.evaluate("() => window.groma.run('help')"); settle(600)
    pg.get_by_text("Edit a part inside its assembly").first.click(); settle(500)
    shot("68_guide")
    b.close()
errors = [e for e in errors if "409" not in e]      # a save that met the AI agent's edit: the window takes that one in
print("errors:", errors[:10])
sys.exit(bool(fails or errors))
