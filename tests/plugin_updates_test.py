"""Official plugin updates (engine/pluginupdates.py, engine/ed25519.py, scripts/packaging/make_plugin_index.py) and the
plugin part of the app update check, against a local folder feed signed with a throwaway test key. No FreeCAD, no
network. Usage: python tests/plugin_updates_test.py      Exits 1 on a failed check.
"""
import json
import os
import shutil
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "engine"))
sys.path.insert(0, os.path.join(ROOT, "scripts", "packaging"))
TMP = tempfile.mkdtemp(prefix="groma-plugin-updates-")
SECRET = bytes(range(1, 33))           # a throwaway test key, never the official one
os.environ.update(GROMA_DEV="1", GROMA_PLUGIN_HOME=os.path.join(TMP, "home"), GROMA_BUNDLED_PLUGINS=os.path.join(TMP, "bundled"),
                  GROMA_PLUGIN_FEED=os.path.join(TMP, "feed"), GROMA_PLUGIN_DIR=os.path.join(TMP, "user"))
os.environ.pop("GROMA_PLUGIN_UPDATES", None)

import ed25519  # noqa: E402
os.environ["GROMA_PLUGIN_TEST_KEY"] = ed25519.public_key(SECRET).hex()
import plugins  # noqa: E402
import pluginupdates as pu  # noqa: E402
import make_plugin_index as mpi  # noqa: E402

fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if info and not ok else ""))
    if not ok:
        fails.append(name)


def make_plugin(base, pid, version, api="^1.0", note=""):
    d = os.path.join(base, pid)
    os.makedirs(os.path.join(d, "engine"), exist_ok=True)
    with open(os.path.join(d, "plugin.json"), "w") as fh:
        json.dump({"id": pid, "name": pid.title(), "version": version, "api": api}, fh)
    with open(os.path.join(d, "engine", "__init__.py"), "w") as fh:
        fh.write("VERSION = %r\n\ndef register(groma):\n    pass\n" % version)
    with open(os.path.join(d, "CHANGELOG.md"), "w") as fh:
        fh.write("# %s\n\n## %s\n- %s\n\n## 1.0.0\n- first\n" % (pid, version, note or "changes in " + version))
    return d


def publish(entries):
    """Zip + sign plugin folders into the feed: entries = [(pid, version, api)]."""
    feed = os.environ["GROMA_PLUGIN_FEED"]
    src = os.path.join(TMP, "src")
    shutil.rmtree(src, ignore_errors=True)
    shutil.rmtree(feed, ignore_errors=True)
    allidx = []
    for pid, version, api in entries:
        s = os.path.join(src, pid + "-" + version)
        make_plugin(s, pid, version, api)
        allidx += mpi.build(s, feed, SECRET, "v9.9")["plugins"]
    idx = {"format": 1, "app": "v9.9", "plugin_api": plugins.PLUGIN_API_VERSION, "plugins": allidx}
    with open(os.path.join(feed, "plugins.json"), "w") as fh:
        json.dump(idx, fh)
    return idx


def row(st, pid):
    return next((p for p in st["plugins"] if p["id"] == pid), None)


def versions():
    return {i.id: (i.version, i.source) for i in plugins.discover() if not i.error}


# ---- Ed25519 (RFC 8032 section 7.1, tests 1 and 2)
sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
check("ed25519 public key", ed25519.public_key(sk).hex() == "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
sig = ed25519.sign(sk, b"")
check("ed25519 signature", sig.hex() == "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
check("ed25519 verifies", ed25519.verify(ed25519.public_key(sk), b"", sig))
check("ed25519 refuses another message", not ed25519.verify(ed25519.public_key(sk), b"x", sig))
check("ed25519 refuses a changed signature", not ed25519.verify(ed25519.public_key(sk), b"", sig[:-1] + bytes([sig[-1] ^ 1])))
sk2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
check("ed25519 test 2", ed25519.sign(sk2, b"\x72").hex().startswith("92a009a9f0d4cab8720e820b5f642540"))
check("ed25519 never raises on junk", ed25519.verify(b"x", b"", b"y") is False)
check("the official key is a real key", len(bytes.fromhex(pu.OFFICIAL_KEY)) == 32)
os.environ.pop("GROMA_DEV")
check("the test key only counts in a development engine", pu._key().hex() == pu.OFFICIAL_KEY)
os.environ["GROMA_DEV"] = "1"

# ---- the feed: demo 1.1.0 (update), 1.2.0-dev.1 (development), extra (new), future (needs API 2)
make_plugin(os.environ["GROMA_BUNDLED_PLUGINS"], "demo", "1.0.0")
idx = publish([("demo", "1.1.0", "^1.0"), ("demo", "1.2.0-dev.1", "^1.0"), ("extra", "1.0.0", "^1.0"), ("future", "1.0.0", "^2.0")])
check("index lists four signed entries", len(idx["plugins"]) == 4 and all(e.get("sig") for e in idx["plugins"]))
st = pu.check(ROOT)
d = row(st, "demo")
check("demo 1.0.0 -> 1.1.0 offered", d and d["installed"] == "1.0.0" and d["latest"] == "1.1.0" and d["available"] and d["compatible"], d)
check("development build hidden by default", d and not d["dev"])
check("changelog comes from the plugin's CHANGELOG.md", d and "changes in 1.1.0" in d["changelog"], d and d["changelog"])
e = row(st, "extra")
check("a new official plugin is offered", e and e["new"] and e["available"], e)
f = row(st, "future")
check("a plugin for another API is not installable", f and not f["compatible"] and "plugin API ^2.0" in f["reason"], f)
pu.set_settings(dev=True)
d = row(pu.check(ROOT), "demo")
check("development builds show when opted in", d and d["latest"] == "1.2.0-dev.1" and d["dev"], d)
pu.set_settings(dev=False)

# ---- refused: a changed entry, a changed zip, an API outside the range
feed = os.environ["GROMA_PLUGIN_FEED"]
with open(os.path.join(feed, "plugins.json")) as fh:
    raw = json.load(fh)
bad = json.loads(json.dumps(raw))
bad["plugins"][0]["api"] = "^1.0 || ^2.0"       # widened after signing
with open(os.path.join(feed, "plugins.json"), "w") as fh:
    json.dump(bad, fh)
st = pu.check(ROOT)
check("an entry changed after signing is refused", "demo" in st.get("refused", []) and (row(st, "demo") or {}).get("latest") != "1.1.0", st.get("refused"))
with open(os.path.join(feed, "plugins.json"), "w") as fh:
    json.dump(raw, fh)
z = os.path.join(feed, "groma-plugin-demo-1.1.0.zip")
keep = open(z, "rb").read()
with zipfile.ZipFile(z, "a") as zz:
    zz.writestr("engine/evil.py", "print('not signed')\n")
try:
    pu.install(ROOT, "demo", "1.1.0")
    check("a changed zip is refused", False, "installed")
except pu.PluginUpdateError as ex:
    check("a changed zip is refused", "sha256" in str(ex), ex)
check("nothing is staged after a refused download", not pu.pending() and not os.path.exists(os.path.join(pu.home(), ".staging", "demo")))
open(z, "wb").write(keep)
try:
    pu.install(ROOT, "future")
    check("a plugin for another API is not installed", False)
except pu.PluginUpdateError as ex:
    check("a plugin for another API is not installed", "plugin API" in str(ex), ex)
try:
    pu.install(ROOT, "demo", "1.2.0-dev.1")
    check("a hidden development build is not installed", False)
except pu.PluginUpdateError:
    check("a hidden development build is not installed", True)

# ---- install, swap on restart, rollback, back to the bundled copy
r = pu.install(ROOT, "demo", "1.1.0")
check("install stages the update", r.get("restart") and pu.pending().get("demo", {}).get("version") == "1.1.0", r)
check("staged, not yet used", versions().get("demo") == ("1.0.0", "bundled"), versions())
row_p = row(pu.check(ROOT), "demo")
check("the page shows it waiting for a restart", row_p and row_p.get("pending", {}).get("action") == "install")
done = pu.apply_pending()
check("the engine start swaps it in", done == [("demo", "install", True, "1.1.0")] and versions().get("demo") == ("1.1.0", "update"), (done, versions()))
info = next(i for i in plugins.discover() if i.id == "demo")
check("an installed official update counts as official", info.official and info.bundled_version == "1.0.0")
pu.set_settings(dev=True)
pu.install(ROOT, "demo", "1.2.0-dev.1")
pu.apply_pending()
check("a newer build replaces it", versions().get("demo") == ("1.2.0-dev.1", "update"), versions())
check("the version before is kept for rollback", (row(pu.check(ROOT), "demo") or {}).get("previous") == "1.1.0")
pu.rollback("demo")
pu.apply_pending()
check("rollback goes back to 1.1.0", versions().get("demo") == ("1.1.0", "update"), versions())
pu.remove("demo")
pu.apply_pending()
check("Use bundled goes back to the bundled 1.0.0", versions().get("demo") == ("1.0.0", "bundled"), versions())
pu.install(ROOT, "demo", "1.1.0")
pu.cancel("demo")
check("cancel drops a staged update", not pu.pending())
pu.set_settings(dev=False)

# ---- an update that no longer fits gives way to the bundled copy
make_plugin(pu.home(), "demo", "3.0.0", api="^2.0")
info = next(i for i in plugins.discover() if i.id == "demo")
check("an update for another API is skipped, the bundled copy loads", info.version == "1.0.0" and "plugin API ^2.0" in (getattr(info, "update_skipped", "") or ""),
      (info.version, getattr(info, "update_skipped", None)))
shutil.rmtree(os.path.join(pu.home(), "demo"))
r = pu.install(ROOT, "extra")
pu.apply_pending()
check("a new official plugin installs as official", versions().get("extra") == ("1.0.0", "update") and
      next(i for i in plugins.discover() if i.id == "extra").official)
loaded = {i.id: i for i in plugins.load_all(ROOT)}
check("the installed plugins load", loaded["extra"].loaded and loaded["demo"].loaded, {k: v.status_text() for k, v in loaded.items()})

# ---- index builder: reproducible zips, refuses a key that is not the official one
a = mpi.build(os.environ["GROMA_BUNDLED_PLUGINS"], os.path.join(TMP, "out1"), SECRET)
b = mpi.build(os.environ["GROMA_BUNDLED_PLUGINS"], os.path.join(TMP, "out2"), SECRET)
check("plugin zips are reproducible", [e["sha256"] for e in a["plugins"]] == [e["sha256"] for e in b["plugins"]])
kf = os.path.join(TMP, "key.txt")
open(kf, "w").write(SECRET.hex())
try:
    mpi.main(["--out", os.path.join(TMP, "out3"), "--plugins", os.environ["GROMA_BUNDLED_PLUGINS"], "--key-file", kf])
    check("the index builder refuses a key that is not the official one", False)
except SystemExit as ex:
    check("the index builder refuses a key that is not the official one", "does not match" in str(ex), ex)
check("the real plugins zip", len(mpi.build(os.path.join(ROOT, "plugins"), os.path.join(TMP, "real"), SECRET)["plugins"]) >= 3)

# ---- the app update check names the plugins a new version would turn off
import updater  # noqa: E402
app = os.path.join(TMP, "app")
os.makedirs(app)
rel = os.path.join(TMP, "release")
os.makedirs(rel)
json.dump({"build": "v9.9", "app_zip": "GromaCAD-app-v9.9.zip", "plugin_api": "2.0.0"}, open(os.path.join(rel, "release.json"), "w"))
json.dump({"folder": rel}, open(os.path.join(app, "update.json"), "w"))
json.dump({"build": "v0.1"}, open(os.path.join(app, "version.json"), "w"))
make_plugin(os.environ["GROMA_PLUGIN_DIR"], "thirdparty", "1.0.0", api="^1.0")
os.environ["GROMA_UPDATES"] = "1"
c = updater.check(app)
check("app update found", c.get("available") and c.get("latest") == "v9.9", c)
check("the update prompt names the plugin it turns off", [x["id"] for x in c.get("breaks", [])] == ["thirdparty"] and c.get("plugin_api") == "2.0.0", c)
json.dump({"build": "v9.9", "app_zip": "GromaCAD-app-v9.9.zip", "plugin_api": "1.3.0"}, open(os.path.join(rel, "release.json"), "w"))
check("a compatible update turns nothing off", updater.check(app).get("breaks") == [])

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
