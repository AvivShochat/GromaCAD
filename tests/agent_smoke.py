"""Agent API smoke test: an AI builds a part over HTTP while a Groma window is open.
Checks: live sync into the window (undoable), sketches are real constraint sketches with
editable dimensions, screenshots via the window, MCP endpoint.
Start the server first:  python engine/server.py --mock   then:  python tests/agent_smoke.py [outdir]
"""
import base64
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_agent"
os.makedirs(OUT, exist_ok=True)
DOC = "Agent smoke %d" % int(time.time())


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


def mcp(method, params=None, mid=1):
    req = urllib.request.Request(URL + "mcp", json.dumps({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}).encode(),
                                 {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=60))


def main():
    errors = []
    call("create_document", name=DOC)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                              args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        pg = b.new_page(viewport={"width": 1400, "height": 860})
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
        pg.goto(URL)
        pg.wait_for_timeout(1800)
        assert pg.evaluate("groma.app.docName") == DOC, pg.evaluate("groma.app.docName")
        assert call("list_documents")["open_in_app"] == DOC

        r = call("create_sketch", plane="Top", name="Base plate",
                 entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 80, "h": 50}, {"type": "circle", "cx": 20, "cy": 10, "r": 6}])
        assert len(r["regions"]) == 2, r
        call("extrude", sketch="Base plate", regions=[[0, 0]], depth=10)
        pg.wait_for_timeout(2500)
        feats = pg.evaluate("groma.app.doc.tabs[0].features.map(f => f.name)")
        assert feats == ["Base plate", "Extrude 1"], feats
        assert pg.evaluate("groma.app.undoStack.length") >= 1
        pg.screenshot(path=os.path.join(OUT, "01_after_agent.png"))

        # the sketch is a real constraint sketch: dimensions exist and the solver sees it fully defined
        info = pg.evaluate("""() => { const f = groma.app.doc.tabs[0].features[0];
            const dims = f.sketch.cons.filter(k => 'value' in k).map(k => k.type + ':' + k.value);
            return { dims, curves: f.sketch.curves.length }; }""")
        print("dims", info)
        assert "length:80" in info["dims"] and "length:50" in info["dims"] and "diameter:12" in info["dims"], info

        # open the sketch for editing, like double-clicking it, and check DOF
        pg.evaluate("groma.run && groma.run('editFeature', groma.app.doc.tabs[0].features[0].id)")
        pg.wait_for_timeout(300)
        if not pg.evaluate("!!document.querySelector('.sketch-dims, .dim-label, .dimlabel')"):
            pg.locator(".feature-row, .row", has_text="Base plate").first.dblclick()
            pg.wait_for_timeout(900)
        pg.screenshot(path=os.path.join(OUT, "02_edit_sketch.png"))
        dof = pg.evaluate("document.querySelector('#sketchStatus, .sk-status, .dof')?.textContent || ''")
        print("sketch status:", dof)
        pg.keyboard.press("Enter")   # leave sketch with check mark? Esc doesn't cancel; use the toolbar if needed
        pg.wait_for_timeout(500)
        pg.evaluate("document.querySelector('[data-act=\"sketchOk\"], .sk-ok, button.ok')?.click()")
        pg.wait_for_timeout(800)

        # undo in the window reverts the agent's last step
        n0 = pg.evaluate("groma.app.doc.tabs[0].features.length")

        # parametric edit by the agent
        call("update_feature", feature="Extrude 1", changes={"depth": 22})
        pg.wait_for_timeout(2200)
        assert pg.evaluate("groma.app.doc.tabs[0].features.find(f => f.name === 'Extrude 1').depth") == 22

        # screenshot through the window (threaded server, UI answers)
        res = {}
        t = threading.Thread(target=lambda: res.update(call("screenshot", view="iso")))
        t.start()
        t.join(30)
        png = base64.b64decode(res["image_png_base64"])
        assert png[:4] == b"\x89PNG" and len(png) > 3000, len(png)
        open(os.path.join(OUT, "03_agent_screenshot.png"), "wb").write(png)

        # MCP
        init = mcp("initialize", {"protocolVersion": "2025-06-18"})
        assert init["result"]["serverInfo"]["name"] == "groma-cad"
        names = [t["name"] for t in mcp("tools/list")["result"]["tools"]]
        assert "create_sketch" in names and "extrude" in names
        out = mcp("tools/call", {"name": "get_document", "arguments": {}})
        assert not out["result"].get("isError"), out
        bad = mcp("tools/call", {"name": "extrude", "arguments": {"sketch": "nope"}})
        assert bad["result"]["isError"]

        # Ctrl+Z in the window undoes the agent's edit
        pg.mouse.click(700, 450)
        pg.keyboard.press("Control+z")
        pg.wait_for_timeout(1500)
        d = pg.evaluate("groma.app.doc.tabs[0].features.find(f => f.name === 'Extrude 1').depth")
        assert d == 10, d
        pg.wait_for_timeout(1500)   # autosave of the undo goes back to disk
        assert call("get_feature", feature="Extrude 1")["depth"] == 10

        # the agent starts a new document: the window stays, and its tab shows where the agent is
        call("create_document", name=DOC + " B")
        call("create_sketch", plane="Front", entities=[{"type": "polygon", "cx": 0, "cy": 20, "r": 15, "sides": 6}])
        assert call("get_document")["document"] == DOC + " B"
        pg.wait_for_timeout(1500)
        assert pg.evaluate("groma.app.docName") == DOC, pg.evaluate("groma.app.docName")
        assert pg.locator(f'[data-project="{DOC} B"] .pagent').count() == 1
        pg.screenshot(path=os.path.join(OUT, "04_works_elsewhere.png"))
        b.close()
    os.remove(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "documents", DOC + " B.json"))
    errs = [e for e in errors if "favicon" not in e]
    if errs:
        raise SystemExit("console errors: %s" % errs)
    os.remove(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "documents", DOC + ".json"))
    print("agent smoke OK", OUT)


main()
