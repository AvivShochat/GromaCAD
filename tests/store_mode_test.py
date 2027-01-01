"""The Microsoft Store copy (store.json next to engine/): what it writes, its port, what AI apps are told, updates.
Runs the real server with the mock engine from a read-only-style copy. No FreeCAD, no Windows.
    python tests/store_mode_test.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = tempfile.mkdtemp(prefix="groma-store-")
APP, HOME = os.path.join(TMP, "app"), os.path.join(TMP, "user", "GromaCAD")
fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print("%-5s %s" % ("ok" if ok else "FAIL", name))


for d in ("engine", "ui", "plugins", "mcp", "docs"):
    shutil.copytree(os.path.join(REPO, d), os.path.join(APP, d), ignore=shutil.ignore_patterns("__pycache__"))
shutil.copy(os.path.join(REPO, "CHANGELOG.md"), APP)
with open(os.path.join(APP, "store.json"), "w") as fh:
    fh.write("{}")
with open(os.path.join(APP, "update.json"), "w") as fh:      # even with one, this copy never updates itself
    fh.write('{"repo": "a/b"}')
before = sorted(os.path.join(r, f) for r, _, fs in os.walk(APP) for f in fs)
env = {k: v for k, v in os.environ.items() if not k.startswith("GROMA_")}
env.update(GROMA_STORE_HOME=HOME, LOCALAPPDATA=os.path.join(TMP, "user", "local"), HOME=os.path.join(TMP, "user"), PYTHONDONTWRITEBYTECODE="1")
p = subprocess.Popen([sys.executable, os.path.join(APP, "engine", "server.py"), "--mock"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
URL = "http://127.0.0.1:8775"


def call(path, body=None):
    r = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=10).read())


try:
    up = None
    for _ in range(60):
        try:
            up = call("/api/status")
            break
        except OSError:
            time.sleep(0.25)
    check("it answers on its own port", bool(up))
    s = call("/api/agent/setup")
    check("AI apps get the command without a path into the program folder",
          s["python"].endswith("gromacad-agent.exe") and s["args"] == [] and APP not in json.dumps(s))
    check("the updater is off", "Store" in (call("/api/update/check", {}).get("disabled") or ""))
    check("the plugin updater says so too", "Store" in json.dumps(call("/api/plugin-updates/check", {})))
    r = subprocess.run([sys.executable, os.path.join(APP, "mcp", "groma_mcp.py")], env=env, capture_output=True, text=True, timeout=30,
                       input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n')
    check("the bridge finds this engine", len(json.loads(r.stdout)["result"]["tools"]) > 20)
    check("its log is in the user's folder", os.path.exists(os.path.join(HOME, "logs")))
finally:
    p.terminate()
    p.wait(20)
after = sorted(os.path.join(r, f) for r, _, fs in os.walk(APP) for f in fs)
check("nothing is written in the program folder %s" % sorted(set(after) - set(before))[:5], after == before)

# the launcher copies the normal copy's designs once, without the links to project files
old = os.path.join(TMP, "user", "local", "GromaCAD", "documents")
os.makedirs(old)
for n in ("Wing.json", "_links.json"):
    with open(os.path.join(old, n), "w") as fh:
        fh.write("{}")
run = [sys.executable, "-c", "import sys; sys.path.insert(0, %r); import storeapp; storeapp.offer_designs()" % os.path.join(APP, "engine")]
shutil.rmtree(os.path.join(HOME, "documents"), ignore_errors=True)
subprocess.run(run, env=dict(env, GROMA_COPY_DESIGNS="1"), check=True)
docs = os.path.join(HOME, "documents")
check("designs are copied, links are not", os.listdir(docs) == ["Wing.json"] and os.path.exists(os.path.join(old, "Wing.json")))
os.remove(os.path.join(docs, "Wing.json"))
subprocess.run(run, env=dict(env, GROMA_COPY_DESIGNS="1"), check=True)
check("only once: deleted designs don't come back", os.listdir(docs) == [])
shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if fails else 0)
