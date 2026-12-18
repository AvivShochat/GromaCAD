"""Plugins in the window, with the mock engine and the fixture plugins (tests/fixtures/plugins).

Starts its own mock engine (port GROMA_PLUGIN_TEST_PORT, default 8779) in a temporary folder, so it does not
need or touch another server. Checks: the hello plugin's UI activates and adds a toolbar button and a feature
dialog; its feature builds; the Plugins list shows loaded and refused plugins; a document with a feature type and a
tab type that no plugin provides opens, says what it needs, and keeps their data when the window saves it.

Usage: python tests/plugins_ui_smoke.py [screenshot dir]      Exits 1 on a failed check or a page error.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(), "groma_shots")
os.makedirs(OUT, exist_ok=True)
PORT = int(os.environ.get("GROMA_PLUGIN_TEST_PORT", "8779"))
URL = "http://127.0.0.1:%d/" % PORT
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
DOC = "Plugins smoke"
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


tmp = tempfile.mkdtemp(prefix="groma-plugins-ui-")
os.makedirs(os.path.join(tmp, "documents"))
for x in ("engine", "ui", "docs", "mcp", "licenses", "CHANGELOG.md"):
    if os.path.exists(os.path.join(ROOT, x)):
        os.symlink(os.path.join(ROOT, x), os.path.join(tmp, x))
doc = {"format": "groma/1", "name": DOC, "activeTab": "T1", "versions": [], "tabs": [
    {"id": "T1", "type": "partStudio", "name": "Part Design 1", "rollback": None, "partNames": {}, "partColors": {}, "hidden": {},
     "features": [{"id": "Fm", "type": "mysteryThing", "name": "Mystery 1", "payload": {"keep": [1, 2, 3]}}]},
    {"id": "T2", "type": "mysteryTab", "name": "Mystery tab", "stuff": {"a": 1, "b": [2, 3]}}]}
with open(os.path.join(tmp, "documents", DOC + ".json"), "w") as fh:
    json.dump(doc, fh)
env = dict(os.environ, GROMA_ROOT=tmp, GROMA_PORT=str(PORT), GROMA_BUNDLED_PLUGINS=os.path.join(HERE, "fixtures", "plugins"),
           GROMA_PLUGIN_HOME=os.path.join(tmp, "config"), GROMA_PLUGIN_DIR=os.path.join(tmp, "config", "plugins"))
srv = subprocess.Popen([sys.executable, os.path.join(tmp, "engine", "server.py"), "--mock"], env=env,
                       stdout=open(os.path.join(OUT, "plugins-mock-engine.log"), "w"), stderr=subprocess.STDOUT)
try:
    for _ in range(40):
        try:
            urllib.request.urlopen(URL + "api/status", timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        pg = b.new_page(viewport={"width": 1500, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        pg.add_init_script("localStorage.setItem('groma.lastDoc', %s)" % json.dumps(DOC))
        pg.goto(URL)
        pg.wait_for_timeout(2500)
        check("document open", pg.evaluate("groma.app.docName") == DOC)
        check("hello plugin UI activated", pg.evaluate("!!window.__helloPlugin?.activated"))
        check("its route answers through groma.api", pg.evaluate("window.__helloPlugin.ping().then(r => r.pong)") == "yo")
        check("its toolbar button is there", pg.locator('[data-tool="tool.helloBlock"]').count() == 1)
        rows = pg.locator("#leftPanel").inner_text()
        check("unknown feature listed", "Mystery 1" in rows, rows[:300])
        err = pg.evaluate("groma.app.results['T1']?.errors?.Fm || ''")
        check("unknown feature says it may need a plugin", "plugin" in err, err)
        pg.screenshot(path=os.path.join(OUT, "plugins-1-unknown-feature.png"))

        # the plugin's feature: button -> dialog -> accept -> a part
        pg.locator('[data-tool="tool.helloBlock"]').click()
        pg.wait_for_timeout(500)
        check("its dialog opens", pg.locator(".fdialog").count() == 1)
        pg.locator(".fdialog .fd-btn.ok").click()
        pg.wait_for_timeout(1200)
        feats = pg.evaluate("groma.app.doc.tabs[0].features.map(f => f.type)")
        check("the feature is added", feats == ["mysteryThing", "helloBlock"], feats)
        errs = pg.evaluate("groma.app.results['T1']?.errors || {}")
        hello_id = pg.evaluate("groma.app.doc.tabs[0].features[1].id")
        check("added after a missing-plugin feature, it waits", errs.get(hello_id, "").startswith("Not rebuilt"), errs)
        # move it in front of the mystery feature: now it builds
        pg.evaluate("""() => { const { app } = groma; const t = app.doc.tabs[0]; t.features.reverse(); app.emit('doc'); }""")
        pg.evaluate("import('./js/state.js').then(m => m.regenStudio(groma.app.doc.tabs[0]))")
        pg.wait_for_timeout(1200)
        parts = pg.evaluate("(groma.app.results['T1']?.parts || []).map(p => p.id)")
        check("the plugin's feature builds", parts == [hello_id + ".1"], parts)
        pg.screenshot(path=os.path.join(OUT, "plugins-2-hello-block.png"))

        # double-clicking a feature with no dialog explains instead of failing
        pg.locator("#leftPanel").get_by_text("Mystery 1").dblclick()
        pg.wait_for_timeout(400)
        check("no dialog for the unknown feature", pg.locator(".fdialog").count() == 0)

        # a tab whose plugin is missing
        pg.evaluate("groma.app.switchTab('T2')")
        pg.wait_for_timeout(600)
        txt = pg.locator("#leftPanel").inner_text()
        check("unknown tab says it needs a plugin", "needs a plugin" in txt, txt[:200])
        pg.screenshot(path=os.path.join(OUT, "plugins-3-unknown-tab.png"))

        # Plugins list
        pg.locator("#engineStatus").click()
        pg.locator(".ctx .mi").filter(has_text="Plugins…").click()
        pg.wait_for_timeout(300)
        body = pg.locator(".modal").inner_text()
        check("Plugins list shows hello loaded", "Hello (test plugin)" in body and "Loaded" in body, body[:400])
        check("and the refused ones with why", "needs plugin API ^2.0" in body and "deliberate failure" in body, body[:600])
        pg.screenshot(path=os.path.join(OUT, "plugins-4-list.png"))
        pg.locator(".modal .mfoot button").click()

        # the window saves: unknown data must survive
        pg.evaluate("groma.app.switchTab('T1')")
        pg.wait_for_timeout(2500)
        saved = json.load(open(os.path.join(tmp, "documents", DOC + ".json")))
        t2 = next((t for t in saved["tabs"] if t["id"] == "T2"), None)
        fm = next((f for f in saved["tabs"][0]["features"] if f["id"] == "Fm"), None)
        check("unknown tab kept after saving", t2 == doc["tabs"][1], t2)
        check("unknown feature kept after saving", fm == doc["tabs"][0]["features"][0], fm)
        b.close()
finally:
    srv.terminate()
    srv.wait(10)
    shutil.rmtree(tmp, ignore_errors=True)

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
