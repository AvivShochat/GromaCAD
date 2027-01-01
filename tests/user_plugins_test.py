"""Plugins other people made, without FreeCAD and without a window: the user's OK (and that changed files ask again),
adding from a zip (good ones, and ones that must be refused), on / off, going back, removing, updates from a server, the
file scripts/pack_plugin.py makes, and a plugin that stops the engine from starting.

    python tests/user_plugins_test.py      Exits 1 on a failed check.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
TMP = tempfile.mkdtemp(prefix="groma-user-plugins-")
os.environ.update(GROMA_DEV="1", GROMA_PLUGIN_HOME=os.path.join(TMP, "home"), GROMA_BUNDLED_PLUGINS=os.path.join(ROOT, "tests", "fixtures", "plugins"))
for k in ("GROMA_PLUGIN_DIR", "GROMA_TRUST_PLUGINS", "GROMA_DISABLE_PLUGINS", "GROMA_PLUGIN_UPDATES"):
    os.environ.pop(k, None)
import plugins  # noqa: E402
import userplugins as up  # noqa: E402
import pack_plugin  # noqa: E402

fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if info and not ok else ""))
    if not ok:
        fails.append(name)


def refused(name, fn, word):
    try:
        r = fn()
        check(name, False, "not refused: %r" % (r,))
    except up.PluginProblem as e:
        check(name, word in str(e), e)


def make(where, version="1.0.0", body="", **manifest):
    d = os.path.join(TMP, "src", where, "gears")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "engine"))
    json.dump(dict({"id": "gears", "name": "Gears", "version": version, "api": "^1.0", "author": "Someone"}, **manifest),
              open(os.path.join(d, "plugin.json"), "w"))
    open(os.path.join(d, "engine", "__init__.py"), "w").write(
        "def register(groma):\n    groma.route('v', lambda r: {'v': %r})\n%s" % (version, body))
    open(os.path.join(d, "CHANGELOG.md"), "w").write("# Gears\n\n## %s\n- news of %s\n" % (version, version))
    return d


def zipped(name, files):
    p = os.path.join(TMP, name)
    with zipfile.ZipFile(p, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return p


def start():
    """what the engine does when it starts"""
    done = up.apply_pending()
    plugins.load_all(ROOT)
    return done


def runs():
    r = plugins.route("gears", "v")
    return r["fn"](None)["v"] if r else None


def row():
    return next((p for p in up.listing()["plugins"] if p["id"] == "gears"), None)


# ---- from a file, with the warning in between
start()
z1, upd = pack_plugin.pack(make("a", permissions=["network"]), os.path.join(TMP, "dist"))
check("a plugin with no address gets no update file", upd is None)
r = up.add_file(z1)
check("the warning says who, what and where from", (r["id"], r["version"], r["author"], r["source"], r["permissions"]) ==
      ("gears", "1.0.0", "Someone", "gears-1.0.0.zip", ["network"]), r)
start()
check("nothing runs before the answer", runs() is None and row() is None)
check("it still waits for the answer after a restart", [w["id"] for w in up.listing()["waiting"]] == ["gears"])
refused("a yes to other files does not count", lambda: up.accept("gears", "0" * 64), "changed while")
up.decline("gears")
check("Don't run throws it away", up.listing()["waiting"] == [])
up.accept("gears", up.add_file(z1)["hash"])
check("accepted, it waits for the restart", runs() is None and up.listing()["restart"] and row()["pending"]["action"] == "install", row())
start()
check("after the restart it runs", runs() == "1.0.0" and row()["loaded"] and not row()["official"] and not up.listing()["restart"], row())

# ---- the OK is for these files only
code = os.path.join(plugins.user_dir(), "gears", "engine", "__init__.py")
open(code, "a").write("# changed\n")
start()
check("changed files don't run", runs() is None and row()["needs_ok"] == "changed", row())
check("turning it on does not get around that", up.set_enabled("gears", True).get("needs_ok") is True)
up.accept("gears", up.review("gears")["hash"])
check("the list says it starts at the restart", row().get("accepted") and up.listing()["restart"])
start()
check("after a new OK it runs again", runs() == "1.0.0")
cache = os.path.join(plugins.user_dir(), "gears", "engine", "__pycache__")
check("Python's own cache does not count as a change", os.path.isdir(cache) and not up.refusal(up._installed_info("gears")))
os.makedirs(os.path.join(TMP, "elsewhere"), exist_ok=True)
try:
    link = os.path.join(plugins.user_dir(), "gears", "more")
    os.symlink(os.path.join(TMP, "elsewhere"), link)
    start()
    check("a link to another folder is refused", runs() is None and "link" in row()["error"], row())
    os.remove(link)
except OSError:
    print("skip links (not allowed here)")
start()

# ---- on and off, also for the ones that come with GromaCAD
up.set_enabled("gears", False)
check("off takes a restart", runs() == "1.0.0" and not row()["on"] and up.listing()["restart"])
start()
check("off", runs() is None and not row()["loaded"] and not up.listing()["restart"])
up.set_enabled("gears", True)
up.set_enabled("hello", False)
start()
check("on again without asking; an official one off", runs() == "1.0.0" and not plugins.PLUGINS["hello"].loaded)
up.set_enabled("hello", True)
refused("an official plugin can't be removed", lambda: up.remove("hello"), "comes with GromaCAD")

# ---- files that are not fine
good = json.dumps({"id": "gears", "name": "Gears", "version": "1.0.0", "api": "^1.0"})
refused("not a zip", lambda: up.upload("x.zip", b"hello"), "can't be opened")
refused("no plugin.json", lambda: up.add_file(zipped("n.zip", {"readme.txt": "x"})), "not a GromaCAD plugin")
for n, bad in enumerate(("../evil.py", "/evil.py", "C:evil.py", "a/../../evil.py", "..\\evil.py")):
    refused("a path that leaves the folder: %s" % bad, lambda: up.add_file(zipped("p%d.zip" % n, {"plugin.json": good, bad: "x"})), "not safe")
check("nothing was written outside", not any("evil.py" in f for _, _, fs in os.walk(TMP) for f in fs))
refused("a bad manifest", lambda: up.add_file(zipped("m.zip", {"plugin.json": good.replace("1.0.0", "one")})), "bad version")
refused("another plugin API", lambda: up.add_file(zipped("i.zip", {"plugin.json": good.replace("^1.0", "^9.0")})), "plugin API ^9.0")
refused("the id of an official plugin", lambda: up.add_file(zipped("o.zip", {"plugin.json": good.replace('"gears"', '"drawings"')})), "comes with GromaCAD")
refused("an update address that is not https", lambda: up.add_file(zipped("h.zip", {"plugin.json": good[:-1] + ', "updates": "http://x.example/u"}'})), "https")
keep, up.MAX_UNPACKED = up.MAX_UNPACKED, 1000
refused("a file that unpacks to too much", lambda: up.add_file(zipped("b.zip", {"plugin.json": good, "big": "0" * 5000})), "too big")
up.MAX_UNPACKED = keep
r = up.add_file(zipped("gh.zip", {"gears-main/plugin.json": good.replace('"Gears"', '"Ge\\u202ears\\n\\u0007"'), "gears-main/ui/main.js": "", "gears-main/engine/__pycache__/x.pyc": "x"}))
check("a zip with one folder in it works (GitHub's Download ZIP), without hidden cache files", r["files"] == 2, r)
check("odd characters are taken out of the name", r["name"] == "Ge ars", r["name"])
up.decline("gears")
check("nothing is left behind", not [n for n in os.listdir(up._p("incoming"))], os.listdir(up._p("incoming")))


# ---- updates from the author's server
class Srv(http.server.SimpleHTTPRequestHandler):
    slow = False
    seen = []

    def __init__(self, *a):
        super().__init__(*a, directory=os.path.join(TMP, "web"))

    def do_GET(self):
        Srv.seen.append(self.path)
        if Srv.slow and self.path.endswith(".zip"):
            self.send_response(200)
            self.send_header("Content-Length", "100000000")
            self.end_headers()
            try:
                while Srv.slow:
                    self.wfile.write(b"0" * 1000)
                    time.sleep(0.05)
            except OSError:
                pass
            return
        super().do_GET()

    def log_message(self, *a):
        pass


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Srv)
web.daemon_threads = True
threading.Thread(target=web.serve_forever, daemon=True).start()
addr = "http://127.0.0.1:%d/gears-update.json" % web.server_port
WEB = os.path.join(TMP, "web")


def wait(job):
    t = time.time()
    while up.job_status(job["job"])["state"] == "running" and time.time() - t < 20:
        time.sleep(0.02)
    return up.job_status(job["job"])


refused("no address, no update", lambda: up.check_update("gears"), "does not say")
z2, _ = pack_plugin.pack(make("b", "1.1.0", updates=addr), WEB)
r = up.add_file(z2)
check("a newer file says what it replaces", r["replaces"] == "1.0.0" and not r["older"] and r["updates_from"] == "127.0.0.1" and r["updates_moved"], r)
refused("a plugin that is not there", lambda: up.check_update("nothere"), "no plugin")
up.accept("gears", r["hash"])
start()
check("1.1.0 runs, 1.0.0 can come back", runs() == "1.1.0" and row()["previous"] == "1.0.0", row())
kept = os.listdir(up._p("removed"))
check("the copy edited by hand is kept for good", len(kept) == 1 and kept[0].startswith("gears-1.0.0"), kept)
check("up to date", up.check_update("gears")["available"] is False)
z3, _ = pack_plugin.pack(make("c", "1.2.0", updates=addr, permissions=["files"]), WEB)
c = up.check_update("gears")
check("1.2.0 is offered with what is new", c["available"] and c["latest"] == "1.2.0" and "news of 1.2.0" in c["changelog"], c)
start()
check("offered is not installed", runs() == "1.1.0" and not any(p.endswith("1.2.0.zip") for p in Srv.seen))
j = wait(up.start_update("gears"))
check("the download ends at the warning, with the new wish named", j["state"] == "done" and j["result"]["new_permissions"] == ["files"]
      and j["result"]["replaces"] == "1.1.0", j)
start()
check("downloaded is not accepted", runs() == "1.1.0")
up.accept("gears", j["result"]["hash"])
start()
check("accepted: 1.2.0 runs", runs() == "1.2.0")
up.rollback("gears")
start()
check("back to 1.1.0, without asking again", runs() == "1.1.0" and row()["previous"] == "1.2.0", row())
code = os.path.join(plugins.user_dir(), "gears", "extra.txt")
open(code, "w").write("x")
n = len(Srv.seen)
refused("the address of a plugin that waits for the OK is not asked", lambda: up.check_update("gears"), "needs your OK")
check("really not", len(Srv.seen) == n)
os.remove(code)
open(os.path.join(WEB, "gears-1.2.0.zip"), "ab").write(b"x")
j = wait(up.start_update("gears"))
check("a damaged download is refused", j["state"] == "error" and "damaged" in j["error"] and up.listing()["waiting"] == [], j)
Srv.slow = True
job = up.start_update("gears")
t = time.time()
while not up.job_status(job["job"]).get("bytes") and time.time() - t < 10:
    time.sleep(0.02)
s = up.job_status(job["job"])
up.stop_job(job["job"])
check("progress in bytes, and Stop", s["total"] == 100000000 and s["bytes"] > 0 and up.job_status(job["job"])["state"] == "stopped", s)
Srv.slow = False
d = json.load(open(os.path.join(WEB, "gears-update.json")))
json.dump(dict(d, api="^9.0"), open(os.path.join(WEB, "gears-update.json"), "w"))
c = up.check_update("gears")
check("an update for a newer GromaCAD says so", not c["available"] and "^9.0" in c["reason"], c)
json.dump(dict(d, id="other"), open(os.path.join(WEB, "gears-update.json"), "w"))
refused("an update file of another plugin", lambda: up.check_update("gears"), "another plugin")
json.dump({"id": "gears"}, open(os.path.join(WEB, "gears-update.json"), "w"))
refused("an incomplete update file", lambda: up.check_update("gears"), "not complete")
web.shutdown()
web.server_close()
refused("a server that is gone", lambda: up.check_update("gears"), "could not be reached")

# ---- files that change between the yes and the restart
r = up.add_file(zipped("late.zip", {"plugin.json": good.replace("1.0.0", "1.3.0")}))
up.accept("gears", r["hash"])
open(up._p("ready", "gears", "late.py"), "w").write("x")
start()
check("they don't get in, and the list says so", runs() == "1.1.0" and "changed after" in " ".join(up.listing()["failed"]), up.listing()["failed"])

# ---- removing
up.remove("gears")
up.cancel("gears")
start()
check("Undo keeps it", runs() == "1.1.0")
up.remove("gears")
start()
check("removed, with its files kept", row() is None and len(os.listdir(up._p("removed"))) == 2, os.listdir(up._p("removed")))
up.add_file(z1)
up.decline("gears")
check("its OK is forgotten", not up._allowed("gears"))

# ---- a plugin that ends the engine while loading: the next start goes on without it
r = up.add_file(pack_plugin.pack(make("d", "2.0.0", "    import os\n    os._exit(7)\n"), os.path.join(TMP, "dist"))[0])
up.accept("gears", r["hash"])
prog = ("import sys; sys.path.insert(0, %r)\nimport plugins, userplugins\nplugins.ENGINE_INFO['port'] = 9\nuserplugins.apply_pending()\n"
        "plugins.load_all(%r)\np = plugins.PLUGINS['gears']\nprint('ALIVE', p.loaded, p.status_text())" % (os.path.join(ROOT, "engine"), ROOT))
one = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True)
two = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True)
check("it takes the first start down", one.returncode == 7, one)
check("the second start turns it off and says why", "ALIVE False turned off, because" in two.stdout, two)
up.set_enabled("gears", True)
check("turning it on tries it again", not plugins._stopped())

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
