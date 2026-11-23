"""Simulation tab smoke test (mock server): create a plate with the agent API, add a Simulation tab,
fixed support on one end face, force on the other, run, check the live progress + results + legend.
Start the server first:  python engine/server.py --mock   then:  python tests/sim_smoke.py [outdir]
"""
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("STRATA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/strata_sim"
os.makedirs(OUT, exist_ok=True)
DOC = "Sim smoke %d" % int(time.time())


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(), {"Content-Type": "application/json"})
    r = json.load(urllib.request.urlopen(req, timeout=60))
    assert r["ok"], r
    return r["result"]


call("create_document", name=DOC)
call("create_sketch", plane="Top", name="Bar", entities=[{"type": "rect", "x": 0, "y": -10, "w": 120, "h": 20}])
call("extrude", sketch="Bar", depth=8)
errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
    pg = b.new_page(viewport={"width": 1400, "height": 860})
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.add_init_script("localStorage.setItem('strata.lastDoc', %s)" % json.dumps(DOC))
    pg.goto(URL)
    pg.wait_for_timeout(1800)
    pg.click("#addTabBtn")
    pg.locator(".mi", has_text="Create Simulation").click()
    pg.wait_for_timeout(1200)
    assert pg.evaluate("strata.app.doc.tabs.find(t => t.id === strata.app.activeTabId).type") == "simulation"
    pg.screenshot(path=os.path.join(OUT, "01_sim_tab.png"))

    def add_load(tool, face_x):
        pg.locator(".sim-addloads .btn", has_text=tool.split()[0]).click()
        pg.wait_for_timeout(300)
        pg.evaluate("""(x) => { const st = strata.app.doc.tabs.find(t => t.type === 'partStudio');
            const p = strata.app.results[st.id].parts[0];
            const i = p.faces.findIndex(f => Math.abs(f.c[0] - x) < 1e-6);
            const f = p.faces[i];
            strata.app.simDialog.acceptPick({ data: { kind: 'face', part: p.id, c: f.c, n: f.n, planar: true, key: 'f|' + p.id + '|' + i } }); }""", face_x)
        pg.wait_for_timeout(200)
        pg.screenshot(path=os.path.join(OUT, "02_%s.png" % tool.split()[0].lower()))
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(400)

    add_load("Fixed support", 0)
    add_load("Force", 120)
    loads = pg.evaluate("strata.app.doc.tabs.find(t => t.type === 'simulation').loads.map(l => l.type + ':' + l.faces.length)")
    assert loads == ["fixed:1", "force:1"], loads
    pg.screenshot(path=os.path.join(OUT, "03_loads.png"))
    pg.locator(".sim-run").click()
    pg.wait_for_timeout(300)
    seen_progress = pg.evaluate("!!document.querySelector('.sim-progress')")
    pg.screenshot(path=os.path.join(OUT, "04_running.png"))
    pg.wait_for_selector(".sim-summary", timeout=20000)
    pg.wait_for_timeout(500)
    assert pg.evaluate("!!document.getElementById('simLegend')")
    pg.mouse.move(900, 450)
    pg.wait_for_timeout(300)
    pg.screenshot(path=os.path.join(OUT, "05_results.png"))
    pg.select_option("#simLegend select", "fos")
    pg.wait_for_timeout(400)
    pg.screenshot(path=os.path.join(OUT, "06_fos.png"))
    print("progress seen:", seen_progress)
    # fluid study on the same part (preview engine without OpenFOAM)
    pg.locator('.sim-seg .seg', has_text='Airflow').click()
    pg.wait_for_timeout(500)
    pg.screenshot(path=os.path.join(OUT, "07_fluid_setup.png"))
    pg.locator(".sim-run").click()
    pg.wait_for_selector(".sim-summary", timeout=20000)
    pg.wait_for_timeout(600)
    pg.screenshot(path=os.path.join(OUT, "08_fluid_pressure.png"))
    pg.select_option("#simLegend select", "cp")
    pg.locator(".flow-ctl .chip", has_text="Streamlines").click()
    pg.locator(".flow-ctl .chip", has_text="Arrows").click()
    pg.wait_for_timeout(800)
    pg.screenshot(path=os.path.join(OUT, "09_fluid_flow.png"))
    assert pg.locator(".flow-ctl .chip.on").count() >= 3
    assert "Drag" in pg.inner_text(".sim-summary")
    b.close()
errs = [e for e in errors if "favicon" not in e]
if errs:
    raise SystemExit("console errors: %s" % errs)
os.remove(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "documents", DOC + ".json"))
print("sim smoke OK", OUT)
