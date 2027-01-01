"""Imported meshes are converted beside the engine (engine/meshjobs.py, mesh_worker.py): meanwhile other Part Designs are
rebuilt, the window can see how far it is, and triangles can be kept instead. Starts its own engine on port 8783 with its
own documents folder; run with FreeCAD's Python like saved_models_engine.py. Exits 1 on a failed check."""
import json, os, shutil, struct, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

import FreeCAD  # noqa: F401
import numpy as np
import Part

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("MESH_LIVE_PORT", "8783"))
URL = "http://127.0.0.1:%d" % PORT
root = tempfile.mkdtemp(prefix="groma-meshlive-")
FILES = os.path.join(root, "documents", "_files")
os.makedirs(FILES)
for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
    os.symlink(os.path.join(REPO, x), os.path.join(root, x))
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def start(**env):
    p = subprocess.Popen([sys.executable, os.path.join(root, "engine", "server.py")], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                         env=dict(os.environ, GROMA_ROOT=root, GROMA_DEV="1", GROMA_PORT=str(PORT), **env))
    for _ in range(120):
        try:
            urllib.request.urlopen(URL + "/api/status", timeout=2).read()
            return p
        except OSError:
            time.sleep(0.25)
    raise SystemExit("the engine did not start")


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


def get(path):
    return urllib.request.urlopen(URL + path, timeout=30).read()


def live(key):
    return json.loads(get("/api/mesh/live?key=" + urllib.request.quote(key)))["jobs"]


def write_stl(name, P, T):
    r = np.zeros(len(T), np.dtype([("n", "<f4", 3), ("p", "<f4", (3, 3)), ("a", "<u2")]))
    r["p"] = P[T]
    with open(os.path.join(FILES, name), "wb") as fh:
        fh.write(b" " * 80 + struct.pack("<I", len(T)) + r.tobytes())


def sculpt(n):
    """a lumpy ball of 2 n (n - 1) triangles"""
    a, b = np.meshgrid(np.arange(n) * 2 * np.pi / n, np.arange(1, n) * np.pi / n)
    r = 40 + 4 * np.sin(3 * a + 1) * np.sin(b) ** 3 + 3 * np.cos(4 * b) + 1.5 * np.sin(5 * a) * np.sin(b) ** 5 * np.sin(7 * b)
    P = np.stack((r * np.sin(b) * np.cos(a), r * np.sin(b) * np.sin(a), r * np.cos(b)), -1).reshape(-1, 3)
    P = np.vstack((P, [[0, 0, r[0].mean()], [0, 0, -r[-1].mean()]]))
    i, j = np.meshgrid(np.arange(n), np.arange(n - 2))
    q = lambda y, x: (y * n + x % n).ravel()
    T = [np.stack((q(j, i), q(j + 1, i), q(j + 1, i + 1)), 1), np.stack((q(j, i), q(j + 1, i + 1), q(j, i + 1)), 1)]
    k, top, end = np.arange(n), len(P) - 2, (n - 2) * n
    T += [np.stack((np.full(n, top), k, (k + 1) % n), 1), np.stack((np.full(n, top + 1), end + (k + 1) % n, end + k), 1)]
    return P, np.concatenate(T)


def imported(file, find=True, **k):
    return [dict({"id": "I", "type": "import", "file": file, "label": file, "units": "mm", "placement": "file",
                  "meshFaces": "find" if find else "triangles", "maxTriangles": 60000}, **k)]


class Ask(threading.Thread):
    def __init__(self, key, seq, features):
        super().__init__(daemon=True)
        self.body, self.res = {"key": key, "seq": seq, "features": features, "detail": "coarse"}, None
        self.t0 = time.time()
        self.start()

    def run(self):
        self.res = post("/api/regen", self.body)
        self.took = time.time() - self.t0


box = [{"id": "S", "type": "sketch", "plane": "Top", "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]},
       {"id": "B", "type": "extrude", "op": "new", "endType": "blind", "depth": 5, "regions": [{"kind": "region", "sketch": "S", "c": [10, 5, 0]}]}]
plate = Part.makeBox(60, 40, 8)
for i in range(5):
    for j in range(3):
        plate = plate.cut(Part.makeCylinder(3, 8, FreeCAD.Vector(8 + 11 * i, 8 + 12 * j, 0)))
P, T = plate.tessellate(0.02)
write_stl("plate.stl", np.array([tuple(p) for p in P]), np.array(T))
write_stl("ball.stl", *sculpt(170))
write_stl("big.stl", *sculpt(500))

eng = None
try:
    eng = start()
    a = Ask("w|a", 1, imported("big.stl"))
    seen, slow, kinds, other = [], 0.0, b"", None
    while a.is_alive():
        t = time.time()
        jobs = live("w|a")
        get("/api/status")
        slow = max(slow, time.time() - t)
        if jobs:
            j = jobs[0]
            seen.append(j)
            if j["mesh"] and not kinds and j["kinds"]:
                raw = get("/api/mesh/data?job=%d&name=mesh%d" % (j["job"], j["mesh"]))
                n, m = struct.unpack("<II", raw[:8])
                check("the mesh it works on can be drawn", len(raw) == 8 + 12 * n + 12 * m and j["tris"] == m, (len(raw), n, m))
                kinds = get("/api/mesh/data?job=%d&name=kinds" % j["job"])
                check("and what each triangle became", len(kinds) in (m, 60000), len(kinds))
            if other is None and j["mesh"]:
                other = Ask("w|b", 2, box)
        time.sleep(0.1)
    stages = {j["stage"] for j in seen}
    check("a mesh of %d triangles comes in" % (2 * 500 * 499), a.res["parts"] and not a.res["errors"], a.res["errors"])
    check("its steps were told", {"simplify", "find", "write"} <= stages and len(seen) > 10, stages)
    check("another Part Design was rebuilt meanwhile", other is not None and other.res and other.res["parts"] and other.took < 6 and other.took < a.took / 2,
          other and (getattr(other, "took", None), a.took))
    check("nobody else sees it", not live("w|b"))
    check("the note says that it is sculpted", "sculpted" in a.res["notes"].get("I", ""), a.res["notes"])
    print("     %.1f s, the slowest answer meanwhile %.1f s" % (a.took, slow), flush=True)

    # a part with real faces, then the same again from disk
    b = Ask("w|c", 3, imported("plate.stl"))
    b.join()
    check("the faces are found", len(b.res["parts"]) == 1 and len(b.res["parts"][0]["faces"]) == 21, [len(p["faces"]) for p in b.res["parts"]])
    c = Ask("w|d", 4, imported("plate.stl", position=[1, 0, 0]))
    c.join()
    check("moving it does not search again", c.took < 2 and len(c.res["parts"][0]["faces"]) == 21, c.took)

    # triangles after all: the search is given up
    d = Ask("w|e:p", 5, imported("ball.stl", maxTriangles=59000))
    while not live("w|e") and d.is_alive():
        time.sleep(0.05)
    check("a preview is told too", bool(live("w|e")))
    e = Ask("w|e:p", 6, imported("ball.stl", find=False, maxTriangles=59000))
    d.join(20)
    check("the search stops when triangles are kept", d.res and d.res.get("stale"), d.res and list(d.res))
    e.join()
    check("and they arrive", e.res["parts"] and not e.res["errors"], e.res["errors"])

    # a dialog that was closed
    f = Ask("w|f:p", 7, imported("ball.stl", maxTriangles=58000))
    while not live("w|f") and f.is_alive():
        time.sleep(0.05)
    post("/api/regen/drop", {"key": "w|f:p", "seq": 7.7})
    f.join(20)
    check("closing the dialog ends it", f.res and f.res.get("stale") and not live("w|f"))
    with open(os.path.join(FILES, "none.stl"), "wb") as fh:
        fh.write(b" " * 80 + struct.pack("<I", 0))
    g = Ask("w|g", 9, imported("none.stl"))
    g.join()
    check("an empty file is an error of the feature", g.res["errors"].get("I"), g.res["errors"])
    eng.terminate(); eng.wait(20)

    # the kernel takes the helper down
    shutil.rmtree(os.path.join(root, "documents", "_built"), ignore_errors=True)
    eng = start(GROMA_MESH_WORKER_BREAK="1")
    h = Ask("w|a", 1, imported("plate.stl", units="cm"))
    h.join()
    bb = h.res["parts"][0]["bbox"] if h.res["parts"] else None
    check("after a crash the triangles are kept", bb and abs(bb[3] - 600) < 1 and "broke off" in h.res["notes"].get("I", ""), (h.res["errors"], h.res["notes"], bb))
finally:
    if eng:
        eng.terminate()
        try:
            eng.wait(20)
        except subprocess.TimeoutExpired:
            eng.kill()
    shutil.rmtree(root, ignore_errors=True)
print("%d failed" % len(fails) if fails else "all ok")
sys.exit(1 if fails else 0)
