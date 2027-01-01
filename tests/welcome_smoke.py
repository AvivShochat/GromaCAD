"""The start card of a new install. Starts its own mock engine on an empty documents folder (port 8781).
    python tests/welcome_smoke.py [outdir]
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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = os.environ.get("WELCOME_PORT", "8781")
URL = "http://127.0.0.1:%s/" % PORT
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/groma_shots"
os.makedirs(OUT, exist_ok=True)


def main():
    tmp = tempfile.mkdtemp(prefix="groma-welcome-")
    for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
        os.symlink(os.path.join(ROOT, x), os.path.join(tmp, x))
    docs = os.path.join(tmp, "documents")
    os.makedirs(docs)
    srv = subprocess.Popen([sys.executable, os.path.join(tmp, "engine", "server.py"), "--mock"],
                           env=dict(os.environ, GROMA_ROOT=tmp, GROMA_PORT=PORT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    errors = []
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(URL + "api/status", timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"),
                                  args=["--no-sandbox", "--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])

            def window():
                pg = b.new_context(viewport={"width": 1500, "height": 900}).new_page()     # a new profile each time
                pg.on("pageerror", lambda e: errors.append(str(e)))
                pg.goto(URL)
                pg.wait_for_function("window.groma && window.groma.app.doc")
                pg.wait_for_timeout(500)
                return pg

            pg = window()
            card = pg.locator("#welcome")
            assert card.count() == 1, "no start card on a new install"
            assert "Made by Aviv Shochat" in pg.locator("#splash").text_content()
            pg.wait_for_function("getComputedStyle(document.querySelector('#splash')).visibility === 'hidden'", timeout=5000)
            pg.screenshot(path=os.path.join(OUT, "welcome.png"))
            pg.locator(".wc-item", has_text="Start a sketch").click()
            pg.wait_for_selector("#dialogHost .fdialog")
            assert card.count() == 0, "the card stays after starting a sketch"

            # still nothing made: the next start offers it again, until it is closed
            pg = window()
            card = pg.locator("#welcome")
            assert card.count() == 1, "no start card on an untouched document"
            card.locator("[title=Close]").click()
            pg.reload()
            pg.wait_for_timeout(1500)
            assert card.count() == 0, "a closed card came back"

            pg = window()
            pg.locator(".wc-item", has_text="Show me how").click()
            pg.wait_for_selector("#tourCard")
            assert pg.locator("#welcome").count() == 0
            pg.keyboard.press("Escape")

            pg.wait_for_timeout(500)
            pg.close()
            for f in os.listdir(docs):                # as on a new install again
                f = os.path.join(docs, f)
                shutil.rmtree(f) if os.path.isdir(f) else os.remove(f)
            pg = window()
            pg.locator(".wc-item", has_text="Open an example").click()
            pg.wait_for_function("groma.app.docName === 'Example: bracket' && groma.app.results[groma.app.activeTabId]?.parts?.length")
            types = pg.evaluate("groma.app.doc.tabs.map(t => t.type)")
            assert {"partStudio", "assembly", "drawing", "simulation"} <= set(types), types
            assert pg.locator("#welcome").count() == 0
            pg.screenshot(path=os.path.join(OUT, "welcome-example.png"))

            # work on this computer: no card
            json.dump({"name": "x"}, open(os.path.join(docs, "Another.json"), "w"))
            assert window().locator("#welcome").count() == 0, "start card shown although there are documents"
            b.close()
    finally:
        srv.terminate()
        srv.wait()
        shutil.rmtree(tmp, ignore_errors=True)
    assert not errors, errors
    print("start card: OK")


main()
