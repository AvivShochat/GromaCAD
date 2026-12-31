"""Saved models (engine/savedmodels.py) and build helpers (engine/buildpool.py): a Part Design built once is answered from disk by a new engine, exactly the
same, and anything that could change the result misses. Starts its own engine on port 8781 with its own documents
folder; run with FreeCAD's Python like chamfer_smoke.py. Exits 1 on a failed check."""
import concurrent.futures, json, os, shutil, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PORT = int(os.environ.get("SAVED_MODELS_PORT", "8781"))
URL = "http://127.0.0.1:%d" % PORT
root = tempfile.mkdtemp(prefix="groma-saved-")
os.makedirs(os.path.join(root, "documents"))
for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
    os.symlink(os.path.join(REPO, x), os.path.join(root, x))
BUILT = os.path.join(root, "documents", "_built")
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


def stop(p):
    p.terminate()
    p.wait(20)


def post(path, body, headers=None):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), dict({"Content-Type": "application/json"}, **(headers or {})))
    r = urllib.request.urlopen(req, timeout=60)
    return r.read(), r.headers


def regen(F, detail="fine", **k):
    return json.loads(post("/api/regen", dict({"features": F, "detail": detail}, **k))[0])


def entries():
    return sum(f.endswith(".json.gz") for _, _, fs in os.walk(BUILT) for f in fs)


def wait_entries(n):
    for _ in range(40):
        if entries() >= n:
            break
        time.sleep(0.1)
    return entries()


def model(depth=5, r=1):
    return [{"id": "S", "type": "sketch", "plane": "Top", "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]},
            {"id": "B", "type": "extrude", "op": "new", "endType": "blind", "depth": depth, "regions": [{"kind": "region", "sketch": "S", "c": [10, 5, 0]}]},
            {"id": "F", "type": "fillet", "radius": r, "edges": [{"kind": "edge", "part": "B.0", "c": [0, 0, depth / 2]}]}]


plain = lambda r: {k: v for k, v in r.items() if k not in ("saved", "timings", "buildTime", "totalTime", "reused", "skipped")}
eng = None
try:
    eng = start()
    a = regen(model())
    check("the first time it is built", not a.get("saved") and a["parts"], a.get("errors"))
    check("and kept", wait_entries(1) == 1, entries())
    regen(model(6), key="w|st:p", seq=1)
    regen(model(5, 50))                        # a fillet that can't be made
    regen(model() + [{"id": "D", "type": "derived", "doc": "x", "tab": "y", "parts": ["B.0"]}])
    time.sleep(0.5)
    check("previews, errors and derived parts are not kept", entries() == 1, entries())
    stop(eng)
    eng = start()
    b = regen(model(), "coarse")
    check("a new engine answers from disk, in full detail", b.get("saved") and b["detail"] == "fine", b.get("detail"))
    check("with the same model", plain(a) == plain(b))
    raw, h = post("/api/regen", {"features": model()}, {"Accept-Encoding": "gzip"})
    check("sent compressed when the window can read that", h.get("Content-Encoding") == "gzip" and raw[:2] == b"\x1f\x8b")
    check("another depth is built", not regen(model(7)).get("saved"))
    check("another rollback is built", not regen(model(), rollback=2).get("saved"))
    check("the shapes can be built ahead of the first edit", json.loads(post("/api/regen/warm", {"features": model()})[0]).get("ok"))
    c = regen(model(5, 2))
    check("so an edit rebuilds only what changed", c["reused"] == 2, c["reused"])
    wait_entries(4)
    stop(eng)
    eng = None
    # several Part Designs at once, in helper processes
    eng = start(GROMA_SAVED_MODELS="0", GROMA_BUILD_WORKERS="2")
    many = [model(3 + k) for k in range(6)] + [model(5, 50)]
    with concurrent.futures.ThreadPoolExecutor(6) as ex:
        side = list(ex.map(lambda f: regen(f, missing=7), many))
    check("helpers build in full detail", all(r.get("saved") and r["detail"] == "fine" for r in side))
    check("exactly what the engine builds", all(plain(r) == plain(regen(f)) for r, f in zip(side, many)))
    check("errors come back too", list(side[-1]["errors"]) == ["F"], side[-1]["errors"])
    r = regen(model(12), background=True)
    check("a tab nobody looks at is built in a helper", r.get("saved") and r["parts"])
    s = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/status" % PORT).read())
    check("the window is told how many to ask for", s["build"]["front"] == 2 and s["build"]["back"] >= 1, s.get("build"))
    stop(eng)
    eng = start(GROMA_SAVED_MODELS="0", GROMA_BUILD_WORKERS="2", GROMA_BUILD_WORKER_BREAK="1")
    r = regen(model(), missing=7)
    check("a helper that dies: the engine builds it itself", r["parts"] and not r.get("saved"))
    stop(eng)
    eng = None
    # the limit
    sys.path.insert(0, os.path.join(REPO, "engine"))
    import buildpool, savedmodels
    os.environ.pop("GROMA_BUILD_WORKERS", None)
    n = [tuple(buildpool.slots(c, m).values()) for c, m in ((2, 8000), (2, 1700), (4, 8000), (16, 16000))]
    check("two cores: one helper for the background; too little memory: none", n == [(1, 1), (1, 0), (3, 1), (3, 3)], n)
    n = [buildpool.how_many(c, m) for c, m in ((2, 8000), (4, 1800), (4, 2400), (4, 8000), (16, 16000))]
    check("fewer helpers on weaker computers", n == [0, 0, 2, 3, 6], n)
    savedmodels.DIR = BUILT
    n = entries()
    savedmodels.prune()
    check("tidying keeps entries within the limit", entries() == n and n >= 4, (n, entries()))
    old = next(os.path.join(d, f) for d, _, fs in os.walk(BUILT) for f in fs)
    os.utime(old, (time.time() - 90 * 86400,) * 2)
    savedmodels.prune()
    check("and drops one not used for 90 days", entries() == n - 1 and not os.path.exists(old), entries())
    savedmodels.prune(0)
    check("and all of them at a limit of 0", entries() == 0, entries())
    eng = start(GROMA_SAVED_MODELS="0")
    regen(model())
    time.sleep(0.5)
    check("GROMA_SAVED_MODELS=0 keeps nothing", entries() == 0, entries())
finally:
    if eng:
        stop(eng)
    shutil.rmtree(root, ignore_errors=True)
sys.exit(1 if fails else 0)
