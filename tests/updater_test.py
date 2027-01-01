"""engine/updater.py against a local fake GitHub release feed (no network, nothing published).

    python tests/updater_test.py
Checks: update found and installed, runtime fetched only when it changed (also from an older release), token
sent to the API but not to the storage host an asset download is redirected to, failed update rolls back,
development checkouts are left alone, a whole-package release works without an app zip.
"""
import http.server
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import threading
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))

TMP = tempfile.mkdtemp(prefix="groma-updater-test-")
os.environ["GROMA_UPDATES"] = "1"                               # the tests run with updates switched on
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")     # update-token.txt lives here on Linux
os.environ["APPDATA"] = os.path.join(TMP, "config")             # ... and here on Windows
import hostos  # noqa: E402
import updater  # noqa: E402

PLAT = updater.platform_id()
fails = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info else ""))
    if not cond:
        fails.append(name)


# ---------------------------------------------------------------- fake feed
FILES, RELEASES, SEEN = {}, [], []       # asset path -> bytes; newest first; (host, path, auth)


class Api(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        SEEN.append((self.server.server_port, self.path, self.headers.get("Authorization")))
        if self.path.endswith("/releases/latest"):
            full = [r for r in RELEASES if not r.get("prerelease") and not r.get("draft")]
            return self.send(json.dumps(full[0]).encode() if full else b'{"message":"Not Found"}', 200 if full else 404)
        if "/releases?" in self.path:
            n = int(self.path.split("per_page=")[1].split("&")[0]) if "per_page=" in self.path else 30
            return self.send(json.dumps(RELEASES[:n]).encode())
        if self.path.startswith("/assets/"):            # the API answers asset downloads with a redirect
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:%d/blob/%s" % (STORE.server_port, self.path[8:]))
            self.end_headers()
            return
        if self.path.startswith("/blob/"):
            if self.headers.get("Authorization"):
                return self.send(b"two credentials", 400)
            return self.send(FILES[self.path[6:]])
        self.send(b"{}", 404)

    def send(self, body, code=200):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


API, STORE = serve(), serve()
updater.API = "http://127.0.0.1:%d" % API.server_port


def zbytes(entries):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, data in entries.items():
            z.writestr(n, data)
    return b.getvalue()


def tgz(entries):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for n, data in entries.items():
            ti = tarfile.TarInfo(n)
            ti.size, ti.mode = len(data), 0o755
            t.addfile(ti, io.BytesIO(data))
    return b.getvalue()


def release(build, assets, prerelease=False):
    rel = {"tag_name": build, "prerelease": prerelease, "draft": False, "assets": []}
    for name, data in assets.items():
        FILES[name] = data
        rel["assets"].append({"name": name, "url": "%s/assets/%s" % (updater.API, name), "size": len(data)})
    RELEASES.insert(0, rel)


def app_zip(build, rid, engine_text, extra=None):
    ver = {"build": build, "runtimes": {PLAT: rid}, "runtime": rid}
    files = {"version.json": json.dumps(ver), "update.json": '{"repo": "x/y"}', "engine/server.py": engine_text,
             "ui/index.html": "<html>%s</html>" % build, "README.md": build}
    files.update(extra or {})
    return zbytes(files)


def runtime_archive(rid):
    py = "freecad/bin/python.exe" if hostos.WINDOWS else "freecad/bin/python3"
    entries = {py: b"#!/bin/sh\n", "freecad/id.txt": rid.encode()}
    return zbytes(entries) if hostos.WINDOWS else tgz(entries)


def runtime_name(rid):
    return "GromaCAD-runtime-%s-%s.%s" % (PLAT, rid, "zip" if hostos.WINDOWS else "tar.gz")


def make_install(build, rid):
    root = os.path.join(TMP, "install-%s" % build)
    os.makedirs(os.path.join(root, "engine"))
    os.makedirs(os.path.join(root, "freecad", "bin"))
    os.makedirs(os.path.join(root, "documents"))
    open(os.path.join(root, "engine", "server.py"), "w").write("old engine")
    open(os.path.join(root, "engine", "gone.py"), "w").write("removed in the new version")
    open(os.path.join(root, "documents", "my part.json"), "w").write("{}")
    open(os.path.join(root, "freecad", "bin", "python.exe" if hostos.WINDOWS else "python3"), "w").write("")
    open(os.path.join(root, "freecad", "id.txt"), "w").write(rid)
    json.dump({"repo": "x/y"}, open(os.path.join(root, "update.json"), "w"))
    json.dump({"build": build, "runtimes": {PLAT: rid}, "runtime": rid}, open(os.path.join(root, "version.json"), "w"))
    return root


def read(root, *p):
    return open(os.path.join(root, *p)).read()


# ---------------------------------------------------------------- tests
os.makedirs(os.environ["XDG_CONFIG_HOME"] + "/gromacad", exist_ok=True)
os.makedirs(os.path.join(os.environ["APPDATA"], "GromaCAD"), exist_ok=True)

root = make_install("v1", "fc-a")
release("v1", {"GromaCAD-app-v1.zip": app_zip("v1", "fc-a", "old engine"), runtime_name("fc-a"): runtime_archive("fc-a")})
# public releases repo: no key needed, and none is sent
SEEN.clear()
st = updater.check(root)
check("public release found without a key", st.get("latest") == "v1" and "error" not in st, st)
check("no key sent without update-token.txt", SEEN and all(auth is None for _, _, auth in SEEN), SEEN)
open(os.path.join(hostos.config_dir(), "update-token.txt"), "w").write("tok123\n")
release("v2", {"GromaCAD-app-v2.zip": app_zip("v2", "fc-a", "engine v2")})
release("v3-beta", {"GromaCAD-app-v3-beta.zip": app_zip("v3-beta", "fc-z", "beta")}, prerelease=True)

updater.PRERELEASES = True
st = updater.check(root)
check("experimental: check takes the newest pre-release", st["available"] and st["latest"] == "v3-beta", st)
updater.PRERELEASES = False
st = updater.check(root)
check("check finds v2 (pre-release ignored)", st["available"] and st["latest"] == "v2", st)
SEEN.clear()
r = updater.apply(root)
check("v2 installed", r["updated"] and read(root, "engine", "server.py") == "engine v2", r)
check("removed program file goes away", not os.path.exists(os.path.join(root, "engine", "gone.py")))
check("documents untouched", read(root, "documents", "my part.json") == "{}")
check("runtime not downloaded when unchanged", read(root, "freecad", "id.txt") == "fc-a" and
      not any("runtime" in p for _, p, _ in SEEN))
check("version.json says v2", json.load(open(os.path.join(root, "version.json")))["build"] == "v2")
check("update.json kept", json.load(open(os.path.join(root, "update.json"))) == {"repo": "x/y"})
check("token sent to the API", any(port == API.server_port and auth == "Bearer tok123" for port, _, auth in SEEN))
check("token not sent to the storage host", all(auth is None for port, _, auth in SEEN if port == STORE.server_port))
check("no backups left", not [n for n in os.listdir(root) if n.endswith(".old-update")], os.listdir(root))
check("up to date afterwards", updater.apply(root)["updated"] is False)

# a new runtime, uploaded with this release; then one only on an older release
release("v4", {"GromaCAD-app-v4.zip": app_zip("v4", "fc-b", "engine v4"), runtime_name("fc-b"): runtime_archive("fc-b")})
told = []
updater.fetch(root, lambda what, done, total: told.append((what, done, total)))       # what the window shows before the restart
check("the download says how far it is", told and told[-1][1] == told[-1][2] > 0 and len({t[0] for t in told}) == 2, told[-3:])
SEEN.clear()
r = updater.apply(root)
check("files that were fetched are not downloaded again", not any("/file" in p or "asset" in p for _, p, _ in SEEN), SEEN)
check("and are cleaned up", not os.path.exists(os.path.join(root, updater.READY)))
check("v4 with new runtime", r["updated"] and read(root, "freecad", "id.txt") == "fc-b" and
      read(root, "engine", "server.py") == "engine v4", r)
check("runtime swapped, nothing staged", not os.path.exists(os.path.join(root, "freecad.new")) and
      not os.path.exists(os.path.join(root, "freecad.old")))
if not hostos.WINDOWS:
    check("runtime keeps exec permission", os.access(os.path.join(root, "freecad", "bin", "python3"), os.X_OK))
root2 = make_install("v1b", "fc-a")
release("v5", {"GromaCAD-app-v5.zip": app_zip("v5", "fc-b", "engine v5")})
r = updater.apply(root2)
check("runtime found on an older release", r["updated"] and read(root2, "freecad", "id.txt") == "fc-b", r)

# a broken release: the runtime archive is not an archive -> everything stays as it was
release("v6", {"GromaCAD-app-v6.zip": app_zip("v6", "fc-c", "engine v6"), runtime_name("fc-c"): b"not an archive"})
before = read(root, "engine", "server.py")
try:
    updater.apply(root)
    check("broken release raises", False)
except updater.UpdateError as e:
    check("broken release raises", True, e)
check("rolled back: engine", read(root, "engine", "server.py") == before)
check("rolled back: runtime", read(root, "freecad", "id.txt") == "fc-b")
check("rolled back: version", json.load(open(os.path.join(root, "version.json")))["build"] == "v4")

# copying fails half way (engine already replaced, then ui fails): the program folders come back
release("v7", {"GromaCAD-app-v7.zip": app_zip("v7", "fc-b", "engine v7")})
real = updater._replace_dir
def failing(src, dst, backups):
    if os.path.basename(dst) == "ui":
        raise OSError("disk full (simulated)")
    return real(src, dst, backups)
updater._replace_dir = failing
try:
    updater.apply(root)
except updater.UpdateError:
    pass
updater._replace_dir = real
check("rolled back after a partial copy", read(root, "engine", "server.py") == before and
      read(root, "ui", "index.html") == "<html>v4</html>" and
      json.load(open(os.path.join(root, "version.json")))["build"] == "v4", os.listdir(root))
check("no leftovers after rollback", not [n for n in os.listdir(root) if n.endswith((".old-update", ".new"))], os.listdir(root))
RELEASES.pop(0)

# whole-package release, no app zip
full = {"GromaCAD/" + k: v for k, v in [("version.json", json.dumps({"build": "v8", "runtimes": {PLAT: "fc-d"}})),
                                         ("engine/server.py", "engine v8"), ("ui/index.html", "v8")]}
full.update({"GromaCAD/freecad/bin/" + ("python.exe" if hostos.WINDOWS else "python3"): "", "GromaCAD/freecad/id.txt": "fc-d"})
release("v8", {"GromaCAD-v8-%s.%s" % (PLAT, "zip" if hostos.WINDOWS else "tar.gz"): zbytes(full) if hostos.WINDOWS else tgz(
    {k: v.encode() for k, v in full.items()})})
r = updater.apply(root)
check("whole-package release", r["updated"] and read(root, "engine", "server.py") == "engine v8" and
      read(root, "freecad", "id.txt") == "fc-d", r)

# updated by a version from before plugins, which leaves the plugins folder out: the copy inside engine/ takes its place
import plugins  # noqa: E402
pre = os.path.join(root, "pre-plugins")
os.makedirs(os.path.join(pre, "engine"))
with zipfile.ZipFile(os.path.join(pre, "engine", "bundled-plugins.zip"), "w") as z:
    z.writestr("demo/plugin.json", "{}")
check("missing plugins folder restored", plugins.restore_bundled(pre) and os.path.isfile(os.path.join(pre, "plugins", "demo", "plugin.json")))
check("an existing plugins folder is left alone", not plugins.restore_bundled(pre))

# develop builds (-dev.<n>) are never offered or installed; a release is offered only when it is newer
check("is_dev", updater.is_dev("v0.29-dev.1") and updater.is_dev("v1-dev2") and not updater.is_dev("v0.28")
      and not updater.is_dev("v3-beta"))
check("newer: release after its dev builds", updater.newer("v0.29", "v0.29-dev.3") and updater.newer("v0.29-dev.2", "v0.29-dev.1"))
check("newer: an older release is not offered to a dev build", not updater.newer("v0.28", "v0.29-dev.1"))
check("previews with their own number (v0.30-dev)", updater.is_dev("v0.30-dev") and not updater.newer("v0.28", "v0.30-dev")
      and not updater.newer("v0.29", "v0.30-dev") and updater.newer("v0.31", "v0.30-dev") and updater.newer("v0.30-dev", "v0.29-dev.2")
      and updater.newer("v0.31-dev", "v0.30-dev") and not updater.newer("v0.30-dev", "v0.30-dev"))
check("newer: same version, v0.28.0 = v0.28", not updater.newer("v0.28.0", "v0.28") and not updater.newer("v0.28", "v0.28"))
check("newer: v0.28.1 after v0.28, v0.30 after v0.4", updater.newer("v0.28.1", "v0.28") and updater.newer("v0.30", "v0.4"))
check("newer: other tag forms fall back to 'different'", updater.newer("v3-beta", "v1b") and not updater.newer("", "v1"))
release("v8.1-dev.1", {"GromaCAD-app-v8.1-dev.1.zip": app_zip("v8.1-dev.1", "fc-d", "dev engine")})
updater.PRERELEASES = True
st = updater.check(root)
check("dev release skipped by check", st["latest"] == "v8" and not st["available"], st)
check("dev release not installed", updater.apply(root)["updated"] is False and read(root, "engine", "server.py") == "engine v8")
devinst = make_install("v8.1-dev.1", "fc-d")
st = updater.check(devinst)
check("dev install: older release not offered", st["latest"] == "v8" and not st["available"], st)
RELEASES.pop(0)
updater.PRERELEASES = False

# finish: swaps in a staged runtime, downloads nothing
os.makedirs(os.path.join(root, "freecad.new"))
open(os.path.join(root, "freecad.new", "id.txt"), "w").write("fc-staged")
open(os.path.join(root, "freecad.new", ".complete"), "w").close()
SEEN.clear()
check("finish exits 0", updater.main(["--root", root, "finish"]) == 0)
if not hostos.WINDOWS:
    check("finish swapped the staged runtime", read(root, "freecad", "id.txt") == "fc-staged" and
          not os.path.exists(os.path.join(root, "freecad.new")))
check("finish: no network", not SEEN, SEEN)

# a development checkout is never touched
dev = make_install("dev", "fc-a")
os.makedirs(os.path.join(dev, ".git"))
check("dev checkout skipped", updater.apply(dev)["updated"] is False and read(dev, "engine", "server.py") == "old engine")
check("dev checkout: check says why", updater.check(dev).get("disabled") == "development checkout")

# no release (or a private repo without a key) answers 404 -> a clear message
os.remove(os.path.join(hostos.config_dir(), "update-token.txt"))
RELEASES.clear()
st = updater.check(root)
check("no release -> message, no crash", "error" in st and not st["available"], st)

# the switch off (as shipped): no check, no install, nothing sent
if not updater.UPDATES_ENABLED:
    del os.environ["GROMA_UPDATES"]
    release("v9", {"GromaCAD-app-v9.zip": app_zip("v9", "fc-a", "v9 engine")})
    SEEN.clear()
    st = updater.check(root)
    check("switch off: check says so", st.get("disabled") == "updates are off" and not st["available"], st)
    check("switch off: install does nothing", updater.apply(root) == {"updated": False, "reason": "updates are off"})
    check("switch off: no network", not SEEN, SEEN)
    os.environ["GROMA_UPDATES"] = "1"

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
