"""The Updates page with official plugin updates, end to end on the mock engine: a local folder feed (signed with a
throwaway test key) offers Libraries 1.1.0; the page shows it with its changelog, nothing changes until Update is
clicked, the update is downloaded and checked, the engine restart swaps it in, the Library tab keeps working, and
"Use bundled" goes back. Development builds show only after opting in.

Starts its own mock engine (port GROMA_UPDATES_TEST_PORT, default 8780) in a temporary folder; nothing else is
touched. Usage: python tests/plugin_updates_ui_smoke.py [screenshot dir]     Exits 1 on a failed check or a page error.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, os.path.join(ROOT, "scripts", "packaging"))
import ed25519  # noqa: E402
import make_plugin_index as mpi  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(), "groma_shots")
os.makedirs(OUT, exist_ok=True)
PORT = int(os.environ.get("GROMA_UPDATES_TEST_PORT", "8780"))
URL = "http://127.0.0.1:%d/" % PORT
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
SECRET = bytes(range(7, 39))          # a throwaway test key
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def get(path):
    return json.load(urllib.request.urlopen(URL + path, timeout=10))


def libs():
    return next((p for p in get("api/plugins")["plugins"] if p["id"] == "libraries"), {})


tmp = tempfile.mkdtemp(prefix="groma-updates-ui-")
os.makedirs(os.path.join(tmp, "documents"))
for x in ("engine", "ui", "docs", "mcp", "licenses", "CHANGELOG.md", "plugins"):
    if os.path.exists(os.path.join(ROOT, x)):
        os.symlink(os.path.join(ROOT, x), os.path.join(tmp, x))
json.dump({"build": "v0.36-dev"}, open(os.path.join(tmp, "version.json"), "w"))
with open(os.path.join(ROOT, "plugins", "libraries", "plugin.json"), encoding="utf-8") as fh:
    BUNDLED = json.load(fh)["version"]
# the feed: Libraries 1.1.0 and 1.2.0-dev.1 (copies of the bundled plugin with a new version and changelog)
feed = os.path.join(tmp, "feed")
for ver in ("1.1.0", "1.2.0-dev.1"):
    src = os.path.join(tmp, "src-" + ver, "libraries")
    shutil.copytree(os.path.join(ROOT, "plugins", "libraries"), src, ignore=shutil.ignore_patterns("__pycache__"))
    m = json.load(open(os.path.join(src, "plugin.json")))
    m["version"] = ver
    json.dump(m, open(os.path.join(src, "plugin.json"), "w"), indent=1)
    open(os.path.join(src, "CHANGELOG.md"), "w").write("# Libraries\n\n## %s\n- Test entry for %s\n\n## 1.0.0\n- First\n" % (ver, ver))
    part = mpi.build(os.path.dirname(src), os.path.join(tmp, "out-" + ver), SECRET, "v9.9")
    os.makedirs(feed, exist_ok=True)
    for e in part["plugins"]:
        shutil.copy(os.path.join(tmp, "out-" + ver, e["file"]), feed)
    idx = json.load(open(os.path.join(feed, "plugins.json"))) if os.path.exists(os.path.join(feed, "plugins.json")) else dict(part, plugins=[])
    idx["plugins"] += part["plugins"]
    json.dump(idx, open(os.path.join(feed, "plugins.json"), "w"))

env = dict(os.environ, GROMA_ROOT=tmp, GROMA_PORT=str(PORT), GROMA_DEV="1", GROMA_PLUGIN_FEED=feed,
           GROMA_PLUGIN_TEST_KEY=ed25519.public_key(SECRET).hex(), GROMA_PLUGIN_HOME=os.path.join(tmp, "config"),
           GROMA_PLUGIN_DIR=os.path.join(tmp, "config", "plugins"))
for k in ("GROMA_BUNDLED_PLUGINS", "GROMA_PLUGIN_UPDATES"):
    env.pop(k, None)
srv = subprocess.Popen([sys.executable, os.path.join(tmp, "engine", "server.py"), "--mock"], env=env, cwd=tmp,
                       stdout=open(os.path.join(OUT, "updates-mock-engine.log"), "w"), stderr=subprocess.STDOUT)


def wait_engine(boot=None, seconds=40):
    t0 = time.time()
    while time.time() - t0 < seconds:
        try:
            st = get("api/status")
            if boot is None or st.get("boot") != boot:
                return st
        except OSError:
            pass
        time.sleep(0.5)
    return None


def open_updates(pg):
    pg.evaluate("import('/js/updates.js').then(m => { m.showUpdates(); })")
    for _ in range(60):
        if pg.locator('.updates-page .upd-row[data-plugin="libraries"]').count():
            return pg.locator('.updates-page .upd-row[data-plugin="libraries"]')
        pg.wait_for_timeout(250)
    return pg.locator('.updates-page .upd-row[data-plugin="libraries"]')


def restart(pg):
    boot = get("api/status").get("boot")
    pg.locator(".upd-restart button").click()
    st = wait_engine(boot, 60)
    pg.wait_for_timeout(4000)          # the window reloads when the engine comes back
    return st


try:
    wait_engine()
    check("bundled Libraries %s is loaded" % BUNDLED, libs().get("version") == BUNDLED and libs().get("source") == "bundled", libs())
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        pg = b.new_page(viewport={"width": 1400, "height": 900})
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to fetch" not in m.text and "ERR_CONNECTION" not in m.text else None)
        pg.goto(URL)
        pg.wait_for_timeout(2500)
        pg.locator("#docMenuBtn").click()
        pg.locator(".ctx .mi").filter(has_text="About GromaCAD").click()
        try:
            pg.wait_for_function("document.querySelector('.about-version')?.textContent === 'Version 0.36 Experimental'", timeout=5000)
        except Exception:
            pass
        about = pg.locator(".modal").inner_text()
        check("About shows the version", "Version 0.36 Experimental" in about, about[:120])
        pg.screenshot(path=os.path.join(OUT, "about.png"))
        pg.locator(".modal .mfoot button").click()
        pg.locator("#engineStatus").click()
        pg.wait_for_timeout(200)
        check("the engine menu has Updates…", pg.locator(".ctx .mi").filter(has_text="Updates…").count() == 1)
        pg.locator(".ctx .mi").filter(has_text="Updates…").click()
        for _ in range(60):
            if pg.locator('.updates-page .upd-row[data-plugin="libraries"]').count():
                break
            pg.wait_for_timeout(250)
        row = pg.locator('.updates-page .upd-row[data-plugin="libraries"]')
        txt = row.inner_text() if row.count() else ""
        check("Libraries %s → 1.1.0 is offered" % BUNDLED, BUNDLED + " → 1.1.0" in txt, txt)
        check("the core row is there", pg.locator('.updates-page .upd-row[data-plugin="core"]').count() == 1)
        row.locator("summary").click()
        check("its changelog shows", "Test entry for 1.1.0" in row.inner_text())
        pg.screenshot(path=os.path.join(OUT, "updates-1-page.png"))
        check("nothing installed before the click", libs().get("version") == BUNDLED and not os.path.exists(os.path.join(tmp, "config", "plugin-updates", ".staging")))

        dev = pg.locator(".upd-dev input")
        dev.check()
        pg.wait_for_timeout(1500)
        check("opting in shows the development build", BUNDLED + " → 1.2.0-dev.1" in pg.locator('.updates-page .upd-row[data-plugin="libraries"]').inner_text())
        pg.locator(".upd-dev input").uncheck()
        pg.wait_for_timeout(1500)
        row = pg.locator('.updates-page .upd-row[data-plugin="libraries"]')
        check("opting out hides it again", "1.2.0-dev.1" not in row.inner_text(), row.inner_text())

        row.locator("button").filter(has_text="Update").click()
        for _ in range(40):
            if pg.locator(".upd-restart").count():
                break
            pg.wait_for_timeout(250)
        check("the update is downloaded and waits for a restart", "restart the engine" in pg.locator(".updates-page").inner_text().lower())
        check("still %s until the restart" % BUNDLED, libs().get("version") == BUNDLED)
        pg.screenshot(path=os.path.join(OUT, "updates-2-staged.png"))
        restart(pg)
        check("after the restart Libraries 1.1.0 runs", libs().get("version") == "1.1.0" and libs().get("source") == "update" and libs().get("loaded"), libs())
        check("and counts as official", libs().get("official") is True)
        cat = get("api/p/libraries/catalog")
        check("the updated plugin works (its catalogue answers)", isinstance(cat, (dict, list)) and len(json.dumps(cat)) > 100)
        check("the window has the Library tools again", pg.evaluate("import('/js/plugins.js').then(m => !!m.TAB_KINDS.library)"))

        row = open_updates(pg)
        txt = row.inner_text()
        check("the page offers Use bundled (the bundled copy is the version before)", "Use bundled" in txt and "up to date" in txt, txt)
        row.locator("button").filter(has_text="Use bundled").click()
        pg.wait_for_timeout(800)
        restart(pg)
        check("Use bundled goes back to %s" % BUNDLED, libs().get("version") == BUNDLED and libs().get("source") == "bundled", libs())
        b.close()
finally:
    # the restarted engine is a new process: stop every engine running from this test's folder
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if pid.isdigit():
            try:
                if tmp.encode() in open("/proc/%s/cmdline" % pid, "rb").read():
                    os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
    srv.terminate()
    time.sleep(1)
    shutil.rmtree(tmp, ignore_errors=True)

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
