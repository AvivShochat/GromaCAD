"""The engine always answers, says how far it is, shows the model on the way and can be stopped (engine/builder.py, later.py,
progress.py, modeloutline.py). Starts its own engine on port 8783; run with FreeCAD's Python like chamfer_smoke.py."""
import json, os, shutil, subprocess, sys, tempfile, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "engine"))
PORT = int(os.environ.get("ANSWERS_PORT", "8783"))
URL = "http://127.0.0.1:%d" % PORT
root = tempfile.mkdtemp(prefix="groma-answers-")
os.makedirs(os.path.join(root, "documents"))
for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
    os.symlink(os.path.join(REPO, x), os.path.join(root, x))
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def ask(path, body=None, headers=None, raw=False):
    req = urllib.request.Request(URL + path, None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode(), headers or {})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
        return (r.status, data) if raw else json.loads(data)


def plate(n, radius):
    """n x n holes with every edge rounded: seconds inside the kernel"""
    w = 11 * n + 4
    F = [{"id": "S", "type": "sketch", "plane": "Top", "entities": [{"id": "r", "type": "rect", "p1": [0, 0], "p2": [w, w]}] + [
        {"id": "c%d_%d" % (i, j), "type": "circle", "c": [7.5 + 11 * i, 7.5 + 11 * j], "r": 2.5} for i in range(n) for j in range(n)]},
         {"id": "P", "type": "extrude", "op": "new", "endType": "blind", "depth": 10,
          "regions": [{"kind": "region", "sketch": "S", "c": [w / 2, w / 2, 0], "a": w * w - n * n * 19.635}]}]
    made = ask("/api/regen", {"features": F, "detail": "coarse"})["parts"][0]["edges"]
    edges = [{"kind": "edge", "part": "P.0", "c": e["c"]} for e in made if e.get("kind") == "circle"]
    assert len(edges) == 2 * n * n
    return F + [{"id": "R", "type": "fillet", "radius": radius, "edges": edges}]


def follow(F, key, seq, act=None, **more):
    """a rebuild, asked about all the time -> its answer, what was said, the slowest answer of the engine"""
    got, said, slow, t0, acted = [], [], 0, time.time(), False
    th = threading.Thread(target=lambda: got.append(ask("/api/regen", dict({"features": F, "detail": "coarse", "key": key, "seq": seq}, **more))))
    th.start()
    rev = 0
    while th.is_alive():
        t = time.time()
        p = ask("/api/regen/progress?key=%s&rev=%d" % (key.replace("|", "%7C"), rev))
        ask("/api/docs")
        slow = max(slow, time.time() - t)
        rev = p.get("rev", rev)
        said.append(p)
        if act and not acted and p.get("feature") == "R" and time.time() - t0 > 1:
            acted = True
            act()
        time.sleep(0.05)
    return got[0], said, slow, time.time() - t0


eng = subprocess.Popen([sys.executable, os.path.join(root, "engine", "server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                       env=dict(os.environ, GROMA_ROOT=root, GROMA_DEV="1", GROMA_PORT=str(PORT)))
try:
    for _ in range(120):
        try:
            ask("/api/status")
            break
        except OSError:
            time.sleep(0.25)
    F = plate(13, 0.4)
    res, said, slow, took = follow(F, "w|a", 1, grow=True)
    check("a heavy fillet builds", not res["errors"] and len(res["parts"]) == 1, res["errors"])
    check("the engine answers while it builds", slow < 0.5, "%.2f s" % slow)
    edges = [p["at"][0] for p in said if p.get("feature") == "R" and p.get("at") and p["at"][2] == "edge"]
    check("it says how many edges are done", len(set(edges)) >= 3 and edges == sorted(edges), edges)
    looks = [p["parts"] for p in said if p.get("parts")]
    check("the model shows while it is built", looks and looks[0][0]["id"] == "P.0", len(looks))

    # all edges at once and some at a time are the same solid
    import FreeCAD, Part, regen, modeloutline  # noqa: E401,E402   after the engine: this process needs the kernel only here
    a = regen.Studio(F).run().parts["P.0"]
    many, regen.EDGE_GROUP = regen.EDGE_GROUP, 10 ** 9
    regen._FEAT.clear()
    regen._PREFIX.clear()
    b = regen.Studio(F).run().parts["P.0"]
    regen.EDGE_GROUP = many
    check("edges in groups give the same solid", a.isValid() and len(a.Faces) == len(b.Faces) and abs(a.Volume - b.Volume) < 1e-6 * b.Volume, (a.Volume, b.Volume))

    slowF = json.loads(json.dumps(F))
    slowF[2]["radius"] = 0.55
    t = []
    res, said, slow, took = follow(slowF, "w|a", 2, act=lambda: (t.append(time.time()), ask("/api/stop?id=w%7Ca", {})))
    took = time.time() - t[0] if t else 99
    check("Stop ends it", "R" in res["errors"] and "Stopped" in res["errors"]["R"], res["errors"])
    check("soon", took < 4, "%.1f s" % took)
    check("with everything before it", len(res["parts"]) == 1)
    res = ask("/api/regen", {"features": slowF, "detail": "coarse", "key": "w|a", "seq": 3})
    check("it stays stopped until asked again", "R" in res["errors"])
    ask("/api/regen/again", {"features": slowF})
    res = ask("/api/regen", {"features": slowF, "detail": "coarse", "key": "w|a", "seq": 4})
    check("Build again builds it", not res["errors"], res["errors"])

    # Stop while the view is made, when no feature is being built: the window hears that it was stopped, not replaced
    bare = plate(21, 1)[:2]
    bare[1]["depth"] = 11
    got = []
    th = threading.Thread(target=lambda: got.append(ask("/api/regen", {"features": bare, "detail": "coarse", "key": "w|v", "seq": 1, "grow": True})))
    th.start()
    hit = False
    while th.is_alive():
        p = ask("/api/regen/progress?key=w%7Cv&rev=0")
        if not hit and p.get("n") and p["i"] >= p["n"]:
            hit = ask("/api/stop?id=w%7Cv", {})["ok"]
        time.sleep(0.02)
    check("Stop while the view is made is told as stopped", hit and got[0].get("stopped") is True and not got[0]["parts"], (hit, got[0].get("stopped"), got[0]["errors"]))
    res = ask("/api/regen", {"features": bare, "detail": "coarse", "key": "w|v", "seq": 2})
    check("and it is built when asked again", len(res["parts"]) == 1 and not res["errors"], res["errors"])

    # another document opens: what the one before asked for ends (ui/js/later.js, leaveBuilds)
    other = json.loads(json.dumps(F))
    other[2]["radius"] = 0.65
    got = []
    th = threading.Thread(target=lambda: got.append(ask("/api/regen", {"features": other, "detail": "coarse", "key": "w|l", "seq": 1}, {"X-Later": "win0-7"}, raw=True)))
    th.start()
    time.sleep(1.2)
    ask("/api/bye?ids=win0-7,win0-8", {})
    t0 = time.time()
    quick = ask("/api/regen", {"features": bare[:1], "detail": "coarse", "key": "w|m", "seq": 1})
    check("a document that was left doesn't hold up the next one", got[0][0] == 202 and time.time() - t0 < 3.5 and not quick["errors"], "%.1f s" % (time.time() - t0))

    # an answer that takes long holds no connection
    slowF[2]["radius"] = 0.6
    t0 = time.time()
    code, body = ask("/api/regen", {"features": slowF, "detail": "coarse", "key": "w|b", "seq": 1}, {"X-Later": "win1-1"}, raw=True)
    check("a slow request is answered with later", code == 202 and time.time() - t0 < 1.5, (code, time.time() - t0))
    while not ask("/api/later?ids=win1-1")["ready"]:
        time.sleep(0.1)
    check("and its answer is there when it is done", len(ask("/api/later?take=win1-1")["parts"]) == 1)
    check("an unknown one is said to be gone", ask("/api/later?ids=win1-77")["gone"] == ["win1-77"])
    slowF[2]["radius"] = 0.65
    ask("/api/regen", {"features": slowF, "detail": "coarse", "key": "w|b", "seq": 2}, {"X-Later": "win2-1"}, raw=True)
    ask("/api/bye?window=win2", {})
    t0 = time.time()
    while ask("/api/status")["busy"] and time.time() - t0 < 20:
        time.sleep(0.05)
    check("a window that closed frees the engine", time.time() - t0 < 5, "%.1f s" % (time.time() - t0))

    # a STEP file: its edges first, in the right place
    path = os.path.join(root, "two.step")
    c = a.copy()
    c.rotate(FreeCAD.Vector(), FreeCAD.Vector(1, 2, 3), 40)
    c.translate(FreeCAD.Vector(300, 50, -20))
    Part.makeCompound([a, c]).exportStep(path)
    import numpy as np
    p = np.concatenate(list(modeloutline.read(path)))
    bb = Part.makeCompound([a, c]).optimalBoundingBox(False, False)
    off = max(abs(p.min(0) - (bb.XMin, bb.YMin, bb.ZMin)).max(), abs(p.max(0) - (bb.XMax, bb.YMax, bb.ZMax)).max())
    check("the outline of a STEP file is where the model is", off < 0.2, off)
    with open(path, "rb") as fh:
        up = ask("/api/import/upload?name=two.step", fh.read())
    I = [{"id": "I", "type": "import", "file": up["file"], "units": "mm", "placement": "center", "bodies": "separate"}]
    res, said, slow, took = follow(I, "w|c", 1)
    looks = [x for q in said for x in q.get("parts") or []]
    check("an import shows its edges before the part is there", any(x.get("lines") for x in looks), len(looks))
    check("then its finished faces", any(x.get("solid") for x in looks))
    check("the import is right", len(res["parts"]) == 2 and not res["errors"], res["errors"])
finally:
    eng.terminate()
    eng.wait(20)
    shutil.rmtree(root, ignore_errors=True)
print("all passed" if not fails else "FAILED: " + ", ".join(fails))
sys.exit(1 if fails else 0)
