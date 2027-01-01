"""Edit organically in the window (the Organic shapes plugin): brush on the top of a block with the mouse, undo,
accept, open it again, drill a hole through it, then sculpt a tube and across the edge of a block. Needs an engine at GROMA_URL / GROMA_PORT (default 8765). With --mock
only the button, the dialog and the "needs the FreeCAD engine" answer are checked.

Usage: python tests/organic_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Organic smoke <time>"; move it to _to_delete/ afterwards.
"""
import json
from math import cos as c, sin as s_
import os
import sys
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)
URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Organic smoke %d" % int(time.time())
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=180))
    except urllib.error.HTTPError as e:
        return json.load(e)


REAL = json.load(urllib.request.urlopen(URL + "api/status")).get("engine") == "freecad"
assert call("create_document", name=DOC).get("ok")
call("create_sketch", document=DOC, plane="Top", name="Base", entities=[{"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}])
r = call("extrude", document=DOC, sketch="Base", depth=20)
assert r.get("ok"), r

STUDIO = "app.doc.tabs.find(t => t.id === app.activeTabId)"
STATE = "(async () => { const { app } = await import('/js/state.js'); const { activeDialog } = await import('/js/dialogs.js'); const { vp } = await import('/js/viewport.js');"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--enable-unsafe-webgpu", "--use-webgpu-adapter=swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s); localStorage.setItem('groma.welcomeClosed','1'); window.gromaTestGpu = true;" % json.dumps(DOC))
    # the window asks before an AI agent works here (tests/agent_allow_smoke.py checks the question): say Allow
    pg.add_init_script("""setInterval(() => [...document.querySelectorAll('.modal')].find((m) => m.textContent.includes('An AI agent wants to use GromaCAD'))
        ?.querySelector('.btn.primary').click(), 100)""")
    pg.goto(URL + "?doc=" + urllib.request.quote(DOC))
    ev = lambda js: pg.evaluate(STATE + js + "})()")
    shot = lambda n: pg.screenshot(path=os.path.join(OUT, "organic_%s.png" % n))

    def wait(js, name, t=20):
        end = time.time() + t
        while time.time() < end:
            if ev("return !!(%s)" % js):
                return True
            time.sleep(0.15)
        check(name, False, "timed out")
        return False

    wait(f"app.docName === {json.dumps(DOC)} && Object.values(app.results).some(r => r?.parts?.length)", "the document opens")
    pg.keyboard.press("Escape")
    ev("vp.fit(false)")
    time.sleep(0.5)
    at = lambda q: ev("const s = vp.project(%s), r = vp.canvas.getBoundingClientRect(); return [s.x + r.left, s.y + r.top]" % json.dumps(q))
    btn = pg.locator('[data-tool="tool.organic"]')
    check("the toolbar has Edit organically", btn.count() > 0)
    ev("const { startFeature } = await import('/js/dialogs.js'); startFeature('organic', %s)" % STUDIO)
    pg.wait_for_selector(".fdialog")
    if not REAL:
        time.sleep(1)
        pg.mouse.click(*at([30, 20, 20]))
        time.sleep(1)
        check("mock engine: it says it needs FreeCAD", "FreeCAD" in pg.locator(".fd-error").inner_text())
        shot("mock")
    else:
        wait("activeDialog()?.lastResult", "the dialog is ready")
        time.sleep(0.4)
        F = "activeDialog().f"

        def stroke(brush, pts, keys=()):
            pg.locator(f'[data-brush="{brush}"]').click()
            for k in keys:
                pg.keyboard.down(k)
            q = [at(x) for x in pts]
            pg.mouse.move(*q[0]); pg.mouse.down()
            for x, y in q[1:]:
                pg.mouse.move(x, y, steps=12)
                time.sleep(0.05)
            pg.mouse.up()
            for k in keys:
                pg.keyboard.up(k)
            wait(f"{F}.patches.length && {F}.patches.every(p => p?.grid)", "every brushed face has its grid")
            time.sleep(0.15)

        peak = lambda: ev(f"""const f = {F}.patches[0]; if (!f?.disp) return [0, 0]; const s = atob(f.disp), b = new DataView(Uint8Array.from(s, c => c.charCodeAt(0)).buffer);
            let hi = 0, lo = 0; for (let k = 4; k < s.length; k += 6) {{ const z = b.getInt16(k, true) * f.scale; hi = Math.max(hi, z); lo = Math.min(lo, z); }} return [hi, lo]""")
        stroke("clay", [[25, 30, 20], [75, 30, 20], [25, 30, 20]])
        hi1 = peak()[0]
        check("Clay raises the face", hi1 > 1, hi1)
        stroke("clay", [[80, 15, 20], [80, 45, 20]], ["Control"])
        check("Ctrl pushes in", peak()[1] < -0.3, peak())
        d2 = ev(f"return {F}.patches[0].disp")
        pg.keyboard.press("Control+z")
        check("Ctrl+Z takes back one stroke", ev(f"return {F}.patches[0].disp") != d2 and peak()[1] > -0.2, peak())
        pg.keyboard.press("Control+y")
        check("Ctrl+Y does it again", ev(f"return {F}.patches[0].disp") == d2)
        # Grab, straight up on the screen
        pg.locator('[data-brush="grab"]').click()
        x, y = at([40, 30, 20 + hi1])
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x, y - 120, steps=10); time.sleep(0.1); pg.mouse.up()
        hi2 = peak()[0]
        check("Grab pulls it up", hi2 > hi1 + 5, (hi1, hi2))
        stroke("clay", [[40, 30, 20 + hi2 * 0.7], [50, 30, 20 + hi2 * 0.4]], ["Shift"])
        time.sleep(1.5)
        check("the engine accepts the sculpt", pg.locator(".fd-error").is_hidden(), pg.locator(".fd-error").inner_text())
        shot("sculpting")
        g0 = ev(f"return {F}.patches[0].grid")
        pg.locator(".fdialog select").select_option("128")
        wait(f"{F}.patches[0]?.disp && {F}.patches[0].grid[0] > {g0[0]}", "a finer grid is laid")
        check("finer detail keeps the shape", abs(peak()[0] - hi2) < 0.25 * hi2, (peak(), hi2))
        # much finer: the brushes move to the graphics card (Chrome imitates one here)
        frames = "return (await import('/plugins/organic/ui/claygpu.js')).GpuBrushes.frames"
        check("coarse grids are sculpted on the processor", ev(frames) == 0, ev(frames))
        pg.locator(".fdialog select").select_option("320")
        wait(f"{F}.patches[0]?.disp && {F}.patches[0].grid[0] > 300", "a very fine grid is laid", 60)
        h3 = peak()
        stroke("clay", [[75, 45, 20], [85, 45, 20]], ["Control"])
        wait(f"{F}.patches[0]?.disp", "the fine stroke is in")
        check("fine grids are sculpted on the graphics card", ev(frames) > 0)
        wait("!document.querySelector('.fd-btn.ok').disabled", "the card has answered")
        time.sleep(1)
        check("  and the stroke is saved", peak()[1] < h3[1] - 0.3 and abs(peak()[0] - h3[0]) < 0.01, (h3, peak()))
        n0 = ev(frames)
        pg.locator('[data-brush="grab"]').click()
        x, y = at([20, 45, 20])
        pg.mouse.move(x, y); pg.mouse.down(); pg.mouse.move(x, y - 40, steps=6); time.sleep(0.3); pg.mouse.up()
        time.sleep(1.5)
        check("  Grab too", ev(frames) > n0 and ev(f"return {F}.patches[0].disp") != d2)
        pg.keyboard.press("Control+z"); pg.keyboard.press("Control+z")
        check("  undo takes both back", abs(peak()[1] - h3[1]) < 0.01, (h3, peak()))
        shot("fine")
        pg.locator(".fdialog select").select_option("64")
        wait(f"{F}.patches[0]?.disp && {F}.patches[0].grid[0] === {g0[0]}", "back to the medium grid")
        time.sleep(1)
        shown = ev("const g = vp.parts.children[0]; return [g.children.filter(m => !m.visible).length, vp.scene.children.length]")
        check("the flat face is hidden while sculpting", shown[0] == 1, shown)
        pg.locator(".fd-btn.ok").click()
        wait("!activeDialog()", "the dialog closes")
        wait(f"(app.results[app.activeTabId]?.parts?.[0]?.bbox?.[5] || 0) > 25", "the rebuilt part has the sculpt")
        f = ev(f"return {STUDIO}.features.at(-1)")
        check("the feature is saved without the live mark", f["type"] == "organic" and "live" not in f and len(f["faces"]) == 1 and f["patches"][0]["disp"], list(f))
        check("no errors in the model", not ev("return Object.keys(app.results[app.activeTabId].errors).length"))
        check("the sculpting mesh is gone", ev("return vp.scene.children.length") == shown[1] - 1)
        time.sleep(0.5)
        shot("accepted")
        # exact features after it, by an agent, then open the sculpt again
        r = call("create_sketch", document=DOC, plane="Top", name="Hole", entities=[{"type": "circle", "cx": 40, "cy": 30, "r": 6}])
        r = call("extrude", document=DOC, sketch="Hole", operation="remove", end="through_all")
        check("a hole through the sculpt", r.get("ok") and not r["result"].get("errors"), r)
        wait("app.results[app.activeTabId]?.parts?.[0]?.faces?.some(q => q.surf === 'cylinder')", "the hole shows as a true cylinder")
        rim = ev("return app.results[app.activeTabId].parts[0].edges.filter(q => q.p.length > 30).map(q => Math.max(...q.p.filter((_, i) => i % 3 === 2)))")
        check("  and comes out through the raised surface", rim and max(rim) > 21, rim)
        time.sleep(0.8)
        shot("hole")
        ev(f"const m = await import('/js/dialogs.js'); const st = {STUDIO}; m.editFeature(st, st.features.findIndex(x => x.type === 'organic'))")
        wait("vp.handlers && activeDialog()?.f.patches[0]?.dir", "it opens again")
        time.sleep(1.2)
        check("opened again it has the sculpt", ev(f"return {F}.patches[0]?.disp?.length || 0") > 1000 and peak()[0] > 0.7 * hi2, peak())
        shot("reopened")
        pg.keyboard.press("Escape")
        wait("!activeDialog()", "Esc closes it")
        check("cancel changes nothing", ev(f"return {STUDIO}.features.find(x => x.type === 'organic').patches[0].disp") == f["patches"][0]["disp"])
        # a tube: brush straight on its side, all the way round; and an edge that may move
        call("create_sketch", document=DOC, plane="Top", name="Round", entities=[{"type": "circle", "cx": 200, "cy": 0, "r": 20}])
        call("extrude", document=DOC, sketch="Round", depth=60)
        call("create_sketch", document=DOC, plane="Top", name="Square", entities=[{"type": "rect", "x": 260, "y": -20, "w": 50, "h": 40}])
        r = call("extrude", document=DOC, sketch="Square", depth=40)
        check("a tube and a block", r.get("ok"), r)
        wait("app.results[app.activeTabId]?.parts?.length === 3", "both parts are shown")
        ev("vp.fit(false)")
        time.sleep(0.8)
        eye = ev("return vp.camera.getWorldDirection(vp.camera.position.clone()).toArray()")
        ev("const { startFeature } = await import('/js/dialogs.js'); startFeature('organic', %s)" % STUDIO)
        wait("activeDialog()?.lastResult", "the dialog is ready again")
        h = (eye[0] ** 2 + eye[1] ** 2) ** 0.5
        pg.locator(".fdialog select").select_option("32")          # before the first stroke
        pg.locator(".fdialog select").select_option("64")
        time.sleep(0.5)
        front = lambda a, z: [200 + 20 * (-eye[0] * c(a) + eye[1] * s_(a)) / h, 20 * (-eye[1] * c(a) - eye[0] * s_(a)) / h, z]
        stroke("clay", [front(-0.8, 30), front(0, 30), front(0.8, 30), front(0, 30)])
        p0 = ev(f"return {F}.patches[0]")
        check("one stroke on the tube, with no face picked first", p0.get("disp") and p0["wrap"] == [True, False] and peak()[0] > 0.8, (p0.get("wrap"), peak()))
        shot("tube")
        pg.locator(".fdialog label.check", has_text="Let edges").click()
        time.sleep(1)
        side = -20 if eye[1] > 0 else 20          # the long side that faces the viewer
        stroke("clay", [[275, side * 0.9, 40], [295, side * 0.9, 40]] * 2)
        time.sleep(1.5)
        n = ev(f"return {F}.patches.filter(p => p.disp).length")
        check("a stroke along an edge sculpts both faces", n >= 3, n)
        check("the engine accepts it", pg.locator(".fd-error").is_hidden(), pg.locator(".fd-error").inner_text())
        shot("edge")
        pg.locator(".fd-btn.ok").click()
        wait("!activeDialog() && app.results[app.activeTabId]?.parts?.length === 3", "accepted")
        time.sleep(1.5)
        check("no errors in the model with both", not ev("return Object.keys(app.results[app.activeTabId].errors).length"), ev("return app.results[app.activeTabId].errors"))
        surf = ev("return app.results[app.activeTabId].parts.map(p => p.faces.map(f => f.surf + (f.planar ? ' flat' : '')))")
        check("the rest of the tube is still a cylinder", any("cylinder" in x for x in surf[1]), surf)
        top_z = ev("return Math.max(...app.results[app.activeTabId].parts[2].verts.filter((_, i) => i % 3 === 2))")
        check("the block's edge has moved up", top_z > 41, top_z)
        shot("both")
    check("no page errors", not errors, errors[:3])
    b.close()
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
