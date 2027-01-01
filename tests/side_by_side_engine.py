"""An AI agent's long step holds up nobody else: the user's edit in another project and another agent in a third one are
built meanwhile (engine/builder.py, Lane), and two agents in one project still take turns. Starts its own engine on port
8786; run with FreeCAD's Python like chamfer_smoke.py."""
import json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("SIDE_PORT", "8786"))
URL = "http://127.0.0.1:%d/" % PORT
N = 12
root = tempfile.mkdtemp(prefix="groma-side-")
os.makedirs(os.path.join(root, "documents"))
for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
    os.symlink(os.path.join(REPO, x), os.path.join(root, x))
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if info != "" else ""), flush=True)
    if not ok:
        fails.append(name)


def post(path, body, headers=None):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), dict({"Content-Type": "application/json"}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=170) as r:
        return r.headers, json.load(r)


class Agent:
    def __init__(self):
        self.id = None
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "clientInfo": {"name": "test"}})

    def rpc(self, method, params):
        h, d = post("mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, {"Mcp-Session-Id": self.id} if self.id else {})
        self.id = h.get("Mcp-Session-Id") or self.id
        return d["result"]

    def __call__(self, tool, **args):
        r = self.rpc("tools/call", {"name": tool, "arguments": args})
        if r.get("isError"):
            raise RuntimeError("%s: %s" % (tool, r["content"][0]["text"]))
        return r["structuredContent"]


def timed(f, *a):
    t = time.time()
    f(*a)
    return time.time() - t


def user_edit():
    w = 20 + (time.time() * 1000 % 997) / 100
    F = [{"id": "US", "type": "sketch", "plane": "Top", "entities": [{"id": "r", "type": "rect", "p1": [0, 0], "p2": [w, w]}]},
         {"id": "UP", "type": "extrude", "op": "new", "endType": "blind", "depth": 10, "regions": [{"kind": "region", "sketch": "US", "c": [w / 2, w / 2, 0], "a": w * w}]}]
    r = post("api/regen", {"features": F, "detail": "coarse"})[1]
    assert r["parts"] and not r["errors"], r["errors"]


def box(agent, w):
    s = agent("create_sketch", plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": w, "h": 20}])["feature"]
    agent("extrude", sketch=s["name"] if isinstance(s, dict) else s, regions="all", depth=5)


env = dict(os.environ, GROMA_ROOT=root, GROMA_DEV="1", GROMA_PORT=str(PORT), GROMA_BUILDER_SPARES="2")
eng = subprocess.Popen([sys.executable, os.path.join(root, "engine", "server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, env=env)
try:
    for _ in range(120):
        try:
            urllib.request.urlopen(URL + "api/status", timeout=5).read()
            break
        except OSError:
            time.sleep(0.5)
    big, small, third = Agent(), Agent(), Agent()
    big("create_document", name="Big")
    small("create_document", name="Small")
    s = big("create_sketch", plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": N * 10 + 10, "h": N * 10 + 10}] + [
        {"type": "circle", "cx": (i - N / 2 + .5) * 10, "cy": (j - N / 2 + .5) * 10, "r": 3} for i in range(N) for j in range(N)])["feature"]
    big("extrude", sketch=s["name"] if isinstance(s, dict) else s, regions="largest", depth=10)
    box(small, 20)
    user_edit()
    took, waits = [], {"user": [], "agent": []}
    heavy = threading.Thread(target=lambda: took.append(timed(lambda: big("fillet", edges="all", radius=0.5))))
    heavy.start()
    time.sleep(0.5)

    def again(k, f):
        while not took and len(waits[k]) < 100:
            waits[k].append(timed(f))
    ts = [threading.Thread(target=again, args=a) for a in (("user", user_edit), ("agent", lambda: box(small, 21)))]
    [t.start() for t in ts]
    [t.join() for t in ts + [heavy]]
    for k, who in (("user", "the user's edit in another project"), ("agent", "another agent in its own project")):
        w = waits[k]
        check("%s does not wait for the long step" % who, len(w) > 2 and max(w) < took[0] / 2, "%d times, slowest %.2f s, while a step of %.1f s ran" % (len(w), max(w or [0]), took[0]) if took else "the long step failed")
    # two agents in one project: each has its own sketch, none has the name of another
    errs = []

    def same(a, w):
        try:
            for i in range(4):
                s = a("create_sketch", document="Small", plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": w + i, "h": 20}])["feature"]
                a("extrude", document="Small", sketch=s["name"] if isinstance(s, dict) else s, regions="all", depth=5)
        except Exception as e:
            errs.append(str(e))
    before = len(json.load(urllib.request.urlopen(URL + "api/doc?name=Small"))["tabs"][0]["features"])
    ts = [threading.Thread(target=same, args=a) for a in ((small, 30), (third, 60))]
    [t.start() for t in ts]
    [t.join() for t in ts]
    F = json.load(urllib.request.urlopen(URL + "api/doc?name=Small"))["tabs"][0]["features"]
    names = [f["name"] for f in F]
    check("two agents in one project: all is there, every name once", not errs and len(F) == before + 16 and len(set(names)) == len(names), errs or len(F) - before)
finally:
    eng.terminate()
    eng.wait(20)
    shutil.rmtree(root, ignore_errors=True)
print("FAILED: %s" % fails if fails else "all passed")
sys.exit(1 if fails else 0)
