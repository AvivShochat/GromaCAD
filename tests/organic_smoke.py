"""Edit organically in the window (the Organic shapes plugin): pick the top of a block, sculpt it with the mouse, undo,
accept, open it again, and drill a hole through it. Needs an engine at GROMA_URL / GROMA_PORT (default 8765). With --mock
only the button, the dialog and the "needs the FreeCAD engine" answer are checked.

Usage: python tests/organic_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
The test document is named "Organic smoke <time>"; move it to _to_delete/ afterwards.
"""
import json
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
    b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1500, "height": 900})
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('groma.lastDoc', %s); localStorage.setItem('groma.welcomeClosed','1');" % json.dumps(DOC))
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
    pg.mouse.click(*at([30, 20, 20]))
    wait("activeDialog()?.f.face", "the top face is picked")
    if not REAL:
        time.sleep(1)
        check("mock engine: it says it needs FreeCAD", "FreeCAD" in pg.locator(".fd-error").inner_text())
        shot("mock")
    else:
        wait("vp.handlers && activeDialog().f.grid", "the grid is laid on the face")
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
            time.sleep(0.1)

        peak = lambda: ev(f"""const f = {F}; if (!f.disp) return [0, 0]; const s = atob(f.disp), b = new DataView(Uint8Array.from(s, c => c.charCodeAt(0)).buffer);
            let hi = 0, lo = 0; for (let k = 4; k < s.length; k += 6) {{ const z = b.getInt16(k, true) * f.scale; hi = Math.max(hi, z); lo = Math.min(lo, z); }} return [hi, lo]""")
        stroke("clay", [[25, 30, 20], [75, 30, 20], [25, 30, 20]])
        hi1 = peak()[0]
        check("Clay raises the face", hi1 > 1, hi1)
        stroke("clay", [[80, 15, 20], [80, 45, 20]], ["Control"])
        check("Ctrl pushes in", peak()[1] < -0.3, peak())
        d2 = ev(f"return {F}.disp")
        pg.keyboard.press("Control+z")
        check("Ctrl+Z takes back one stroke", ev(f"return {F}.disp") != d2 and peak()[1] > -0.2, peak())
        pg.keyboard.press("Control+y")
        check("Ctrl+Y does it again", ev(f"return {F}.disp") == d2)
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
        g0 = ev(f"return {F}.grid")
        pg.locator(".fdialog select").select_option("128")
        wait(f"{F}.disp && {F}.grid[0] > {g0[0]}", "a finer grid is laid")
        check("finer detail keeps the shape", abs(peak()[0] - hi2) < 0.25 * hi2, (peak(), hi2))
        pg.locator(".fdialog select").select_option("64")
        wait(f"{F}.disp && {F}.grid[0] === {g0[0]}", "back to the medium grid")
        time.sleep(1)
        shown = ev("const g = vp.parts.children[0]; return [g.children.filter(m => !m.visible).length, vp.scene.children.length]")
        check("the flat face is hidden while sculpting", shown[0] == 1, shown)
        pg.locator(".fd-btn.ok").click()
        wait("!activeDialog()", "the dialog closes")
        wait(f"(app.results[app.activeTabId]?.parts?.[0]?.bbox?.[5] || 0) > 25", "the rebuilt part has the sculpt")
        f = ev(f"return {STUDIO}.features.at(-1)")
        check("the feature is saved without the live mark", f["type"] == "organic" and "live" not in f and f["disp"], list(f))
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
        wait("vp.handlers && activeDialog()?.f.live", "it opens again")
        time.sleep(1.2)
        check("opened again it has the sculpt", ev(f"return {F}.disp.length") > 1000 and peak()[0] > 0.7 * hi2, peak())
        shot("reopened")
        pg.keyboard.press("Escape")
        wait("!activeDialog()", "Esc closes it")
        check("cancel changes nothing", ev(f"return {STUDIO}.features.find(x => x.type === 'organic').disp") == f["disp"])
    check("no page errors", not errors, errors[:3])
    b.close()
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
