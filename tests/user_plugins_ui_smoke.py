"""Plugins other people made, in the window: add one from a file, the warning (a script can't press Run it), the restart,
on and off, an update with its download, an agent bringing one in, other sites being refused, and a plugin that hangs or
never finishes starting, which must not keep GromaCAD from opening.

Starts its own mock engine (port GROMA_USER_PLUGINS_TEST_PORT, default 8782) in a temporary folder.
Usage: python tests/user_plugins_ui_smoke.py [screenshot dir]     Exits 1 on a failed check or a page error.
"""
import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.environ["GROMA_DEV"] = "1"
import new_plugin  # noqa: E402
import pack_plugin  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(tempfile.gettempdir(), "groma_shots")
os.makedirs(OUT, exist_ok=True)
PORT = int(os.environ.get("GROMA_USER_PLUGINS_TEST_PORT", "8782"))
URL = "http://127.0.0.1:%d/" % PORT
CHROME = os.environ.get("CHROME") or ("/usr/bin/google-chrome" if os.path.exists("/usr/bin/google-chrome") else None)
errors, fails = [], []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info and not ok else ""))
    if not ok:
        fails.append(name)


def post(path, body, **headers):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {k.replace("_", "-"): v for k, v in headers.items()})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def boot():
    try:
        return json.load(urllib.request.urlopen(URL + "api/status", timeout=3)).get("boot")
    except OSError:
        return None


def plugin(pid):
    rows = json.load(urllib.request.urlopen(URL + "api/plugins", timeout=10))["plugins"]
    return next((p for p in rows if p["id"] == pid), {})


tmp = tempfile.mkdtemp(prefix="groma-user-plugins-ui-")
os.makedirs(os.path.join(tmp, "documents"))
for x in ("engine", "ui", "docs", "mcp", "licenses", "CHANGELOG.md", "plugins"):
    os.symlink(os.path.join(ROOT, x), os.path.join(tmp, x))


# the author's server: the zip comes slowly, so the progress can be seen
class Srv(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a):
        super().__init__(*a, directory=os.path.join(tmp, "web"))

    def copyfile(self, src, out):
        if not self.path.endswith(".zip"):
            return super().copyfile(src, out)
        data = src.read()
        for i in range(20):
            out.write(data[i * len(data) // 20:(i + 1) * len(data) // 20])
            time.sleep(0.12)

    def log_message(self, *a):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Srv)
web.daemon_threads = True
threading.Thread(target=web.serve_forever, daemon=True).start()


def make(pid, name, version, ui=None, **manifest):
    d = new_plugin.create(pid, name, os.path.join(tmp, "src-" + version))
    m = json.load(open(os.path.join(d, "plugin.json")))
    json.dump(dict(m, version=version, **manifest), open(os.path.join(d, "plugin.json"), "w"))
    open(os.path.join(d, "CHANGELOG.md"), "w").write("# %s\n\n## %s\n- Finer teeth\n" % (name, version))
    open(os.path.join(d, "ui", "data.bin"), "wb").write(os.urandom(400000))
    if ui:
        open(os.path.join(d, "ui", "main.js"), "w").write(ui)
    return d


feed = "http://127.0.0.1:%d/gears-update.json" % web.server_port
about = dict(author="Dana Example", description="Spur and helical gears from a tooth count and a module.", permissions=["network"])
gears1 = pack_plugin.pack(make("gears", "Gears", "1.0.0", updates=feed, **about), os.path.join(tmp, "dist"))[0]
pack_plugin.pack(make("gears", "Gears", "1.1.0", updates=feed, **dict(about, permissions=["network", "files"])), os.path.join(tmp, "web"))
slow = pack_plugin.pack(make("slow", "Slow", "1.0.0", "export const activate = () => new Promise(() => {});"), os.path.join(tmp, "dist"))[0]
hang = pack_plugin.pack(make("hang", "Hang", "1.0.0", "export function activate() { if (!window.__let) for (;;) { /* stuck */ } }"), os.path.join(tmp, "dist"))[0]

env = dict(os.environ, GROMA_ROOT=tmp, GROMA_PORT=str(PORT), GROMA_DEV="1", GROMA_PLUGIN_HOME=os.path.join(tmp, "config"))
for k in ("GROMA_BUNDLED_PLUGINS", "GROMA_PLUGIN_UPDATES", "GROMA_PLUGIN_DIR", "GROMA_TRUST_PLUGINS", "GROMA_PLUGIN_FEED"):
    env.pop(k, None)
srv = subprocess.Popen([sys.executable, os.path.join(tmp, "engine", "server.py"), "--mock"], env=env, cwd=tmp,
                       stdout=open(os.path.join(OUT, "user-plugins-engine.log"), "w"), stderr=subprocess.STDOUT)


def until(fn, seconds=20):
    t = time.time()
    while time.time() - t < seconds:
        try:
            if fn():
                return True
        except Exception:  # noqa: BLE001   the page may be reloading
            pass
        pg.wait_for_timeout(100)
    return False


def ready():
    return until(lambda: pg.evaluate("!!window.groma && document.getElementById('splash')?.classList.contains('done') !== false"), 30)


def open_plugins():
    pg.locator("#engineStatus").click()
    pg.locator(".ctx .mi").filter(has_text="Plugins…").click()
    until(lambda: pg.locator(".pm-row").count())


def restart():
    b = boot()
    pg.evaluate("window.__old = true")
    pg.locator(".upd-restart:visible button").click()
    until(lambda: boot() not in (None, b), 60)
    until(lambda: pg.evaluate("!window.__old"), 30)
    return ready()


def add(path):
    with pg.expect_file_chooser() as fc:
        pg.locator("button", has_text="Add a plugin from a file").click()
    fc.value.set_files(path)
    return until(lambda: pg.locator(".plugin-warning").count())


row = lambda pid: pg.locator('.plugins-list .pm-row[data-plugin="%s"]' % pid)  # noqa: E731
try:
    for _ in range(60):
        if boot():
            break
        time.sleep(0.5)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME, args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"])
        ctx = b.new_context(viewport={"width": 1400, "height": 900})
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to" not in m.text and "ERR_" not in m.text
              and "could not reach" not in m.text else None)
        pg.goto(URL)
        ready()

        # only GromaCAD's own window may add or allow plugins
        check("a page of another site is refused", post("api/user-plugins/list", {}, Origin="https://evil.example", X_Groma_Window="1")[0] == 403
              and post("api/user-plugins/accept", {"id": "gears"}, Content_Type="text/plain")[0] == 403)
        check("so is a name that points here", post("api/user-plugins/list", {}, Host="evil.example", X_Groma_Window="1")[0] == 403)

        # from a file
        open_plugins()
        pg.screenshot(path=os.path.join(OUT, "user-plugins-1-list.png"))
        check("the warning opens", add(gears1))
        txt = pg.locator(".modal:has(.plugin-warning)").inner_text()
        check("it says not official, a source you trust, and who made it", all(t in txt for t in ("not official", "source you trust", "Dana Example", "gears-1.0.0.zip", "the internet")), txt)
        pg.screenshot(path=os.path.join(OUT, "user-plugins-2-warning.png"))
        pg.evaluate("[...document.querySelectorAll('.modal button')].find(b => b.textContent === 'Run it').click()")
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(300)
        check("a script can't press Run it, nor does Enter", pg.locator(".plugin-warning").count() == 1)
        pg.locator("button", has_text="Don’t run").click()
        until(lambda: not pg.locator(".plugin-warning").count())
        pg.wait_for_timeout(300)
        check("Don't run leaves nothing", row("gears").count() == 0 and pg.locator("[data-waiting]").count() == 0)
        add(gears1)
        pg.locator("button", has_text="Run it").click()
        check("it waits for the restart", until(lambda: "when the engine restarts" in row("gears").inner_text()), row("gears").all_inner_texts())
        check("and does not run yet", not plugin("gears"))
        pg.screenshot(path=os.path.join(OUT, "user-plugins-3-restart.png"))
        restart()
        check("after the restart it runs", plugin("gears").get("loaded") is True, plugin("gears"))
        check("its button is in the toolbar", until(lambda: pg.locator('[data-tool="tool.gears.block"]').count() == 1))

        # an update
        pg.evaluate("import('/js/updates.js').then(m => { m.showUpdates(); })")
        up = pg.locator('.upd-others .upd-row[data-plugin="gears"]')
        check("the update is offered", until(lambda: "1.0.0 → 1.1.0" in up.inner_text()), up.all_inner_texts())
        check("nothing was downloaded for it", not os.path.exists(os.path.join(tmp, "config", "plugin-installs", "incoming", "gears")))
        up.locator("button", has_text="Update…").click()
        seen = []
        until(lambda: (seen.append(pg.evaluate("document.querySelector('.pl-bar > div')?.style.width || ''")), pg.locator(".plugin-warning").count())[1])
        steps = sorted({int(s[:-1]) for s in seen if s.endswith("%")})
        check("the download shows how far it is", len([s for s in steps if 0 < s < 100]) >= 4, steps)
        txt = pg.locator(".modal:has(.plugin-warning)").inner_text()
        check("the warning again, with what it newly wants", "new in this version" in txt and "Keep 1.0.0" in txt, txt)
        pg.screenshot(path=os.path.join(OUT, "user-plugins-4-update.png"))
        pg.locator("button", has_text="Run it").click()
        check("the page offers the restart", until(lambda: pg.locator(".upd-restart:visible").count() == 1))
        restart()
        check("1.1.0 runs", plugin("gears").get("version") == "1.1.0" and plugin("gears").get("loaded"), plugin("gears"))

        # off and on
        open_plugins()
        check("the version before is offered", "Back to 1.0.0" in row("gears").inner_text())
        row("gears").locator(".switch").click()
        until(lambda: "Turns off" in row("gears").inner_text())
        row("drawings").locator(".switch").click()
        until(lambda: "Turns off" in row("drawings").inner_text())
        restart()
        check("turned off: a made one and an official one", not plugin("gears")["loaded"] and not plugin("drawings")["loaded"])
        check("its button is gone", pg.locator('[data-tool="tool.gears.block"]').count() == 0)
        open_plugins()
        for pid in ("gears", "drawings"):
            row(pid).locator(".switch").click()
            until(lambda: "Turns on" in row(pid).inner_text())
        restart()
        check("and on again, without a question", plugin("gears")["loaded"] and plugin("drawings")["loaded"])

        # an agent brings one in: the user decides
        s, r = post("api/agent/call", {"tool": "manage_plugins", "arguments": {"action": "add_file", "path": slow}})
        check("an agent can bring one in, not allow it", s == 200 and r["result"]["waiting_for_user"] and "hash" not in r["result"]["plugin"], r)
        check("the window shows its warning", until(lambda: "Slow" in pg.locator(".modal:has(.plugin-warning)").inner_text()))
        pg.locator("button", has_text="Run it").click()
        check("then the list with the restart", until(lambda: "when the engine restarts" in row("slow").inner_text()))
        s, r = post("api/agent/call", {"tool": "list_plugins", "arguments": {}})
        check("the agent sees it", r["result"]["restart_needed"] and any(x["id"] == "slow" and x.get("pending") for x in r["result"]["plugins"]), r)
        old = boot()
        pg.evaluate("window.__old = true")
        post("api/agent/call", {"tool": "manage_plugins", "arguments": {"action": "restart"}})
        note = []
        until(lambda: (note.append(pg.evaluate("document.querySelector('.splash-plugin')?.textContent || ''")), "Starting the Slow plugin" in note[-1])[1], 40)
        check("the opening screen says which plugin it waits for", "Starting the Slow plugin" in note[-1], set(note))
        check("an agent can ask for the restart", until(lambda: boot() not in (None, old), 60) and until(lambda: pg.evaluate("!window.__old")))

        # one that never finishes starting
        check("the window opens although a plugin never finishes starting", until(lambda: pg.evaluate("!!window.groma"), 30))
        open_plugins()
        check("and says so", "not ready after" in row("slow").inner_text(), row("slow").all_inner_texts())
        row("slow").locator("button", has_text="Remove").click()
        pg.locator(".modal button", has_text="Remove").last.click()
        check("remove", until(lambda: "Goes when" in row("slow").inner_text()))
        add(hang)
        pg.locator("button", has_text="Run it").click()
        until(lambda: "when the engine restarts" in row("hang").inner_text())
        old = boot()
        pg.locator(".upd-restart:visible button").click()
        t = time.time()
        while boot() in (None, old) and time.time() - t < 60:
            time.sleep(0.3)
        check("the removed one is gone, its files kept", not plugin("slow") and any(n.startswith("slow-") for n in os.listdir(os.path.join(tmp, "config", "plugin-installs", "removed"))))
        time.sleep(4)          # the window reloads and hangs in the plugin's endless loop; the user closes it
        pg.close()
        pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        try:
            pg.goto(URL, timeout=20000)
        except Exception as e:  # noqa: BLE001
            print("note: goto", str(e)[:80])
        check("a window that hung in a plugin opens the next time", until(lambda: pg.evaluate("!!window.groma"), 30))
        open_plugins()
        check("and names the plugin", "did not get past it" in row("hang").inner_text(), row("hang").all_inner_texts())
        pg.wait_for_timeout(1800)          # the opening screen fades
        pg.screenshot(path=os.path.join(OUT, "user-plugins-5-stuck.png"))
        pg.locator(".modal .mfoot button").click()
        pg.evaluate("import('./js/help.js').then(m => m.openGuide('plugins'))")
        check("the guide opens", until(lambda: "Add a plugin someone else made" in pg.locator("#helpPanel").inner_text()))
        pg.screenshot(path=os.path.join(OUT, "user-plugins-6-guide.png"))
        b.close()
finally:
    for pid in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if pid.isdigit():
            try:
                if tmp.encode() in open("/proc/%s/cmdline" % pid, "rb").read():
                    os.kill(int(pid), signal.SIGTERM)
            except OSError:
                pass
    srv.terminate()
    web.shutdown()
    time.sleep(1)
    shutil.rmtree(tmp, ignore_errors=True)

real = [e for e in errors if "favicon" not in e]
check("no page errors", not real, real[:5])
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
