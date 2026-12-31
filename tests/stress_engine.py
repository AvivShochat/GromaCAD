#!/usr/bin/env python3
"""Stress test for a GromaCAD dev engine: many concurrent edits, rebuilds, documents and agent calls.

Run it against a dev engine with its own documents folder, never the user's engine:
  mkdir -p /tmp/gs/documents && for x in engine ui docs mcp licenses CHANGELOG.md; do ln -s "$PWD/$x" /tmp/gs/$x; done
  GROMA_ROOT=/tmp/gs GROMA_DEV=1 GROMA_PORT=8767 PYTHONFAULTHANDLER=1 <FreeCAD python> /tmp/gs/engine/server.py
  python3 tests/stress_engine.py --docs 4 --setup-only            # builds "zz stress 0..3" through the agent API
  python3 tests/stress_engine.py --no-setup --mix agent,ui,check,heavy --workers 24 --seconds 240 --pid <engine pid>
Groups: agent (edits), ui (window-style rebuild bursts + autosave + poll), check (check/measure/export/max size),
heavy (new docs, motion check, STL import, simulations), big (needs a big doc copied in as "zz copy overlap").
Prints a summary; per-request errors go to $TMPDIR/groma-stress-errors.log (capped).
"""
import argparse, json, os, random, threading, time, urllib.request, urllib.error, collections, traceback

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8767)
ap.add_argument("--docs", type=int, default=4)
ap.add_argument("--workers", type=int, default=12)
ap.add_argument("--seconds", type=int, default=120)
ap.add_argument("--pid", type=int, default=0)
ap.add_argument("--mix", default="all")
ap.add_argument("--prefix", default="zz stress")
ap.add_argument("--setup-only", action="store_true")
ap.add_argument("--no-setup", action="store_true")
a = ap.parse_args()
BASE = "http://127.0.0.1:%d" % a.port
HERE = os.path.dirname(os.path.abspath(__file__))
ERRLOG = open(os.path.join(os.environ.get("TMPDIR", "/tmp"), "groma-stress-errors.log"), "a")
ERR_LINES = [0]
LOCK = threading.Lock()
STATS = collections.defaultdict(lambda: [0, 0, 0.0, 0.0])   # op -> [ok, fail, total s, max s]
FAILS = collections.Counter()
DEAD = threading.Event()


def http(method, path, body=None, timeout=300):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:300]


def call(tool, **args):
    return http("POST", "/api/agent/call", {"tool": tool, "arguments": args})


def record(op, t0, ok, detail=None):
    dt = time.time() - t0
    with LOCK:
        s = STATS[op]
        s[0 if ok else 1] += 1
        s[2] += dt
        s[3] = max(s[3], dt)
        if not ok:
            key = "%s: %s" % (op, str(detail)[:160])
            FAILS[key] += 1
            if FAILS[key] <= 2 and ERR_LINES[0] < 400:
                ERR_LINES[0] += 1
                ERRLOG.write("%s %s %s\n" % (time.strftime("%H:%M:%S"), op, str(detail)[:1500]))
                ERRLOG.flush()


def run(op, fn):
    t0 = time.time()
    try:
        ok, detail = fn()
    except (ConnectionError, urllib.error.URLError, OSError) as e:
        ok, detail = False, "CONNECTION %s: %s" % (type(e).__name__, e)
        if not alive():
            DEAD.set()
    except Exception as e:
        ok, detail = False, "CLIENT %s" % traceback.format_exc(limit=2)
    record(op, t0, ok, detail)
    return ok


def alive():
    if a.pid:
        try:
            os.kill(a.pid, 0)
        except OSError:
            return False
    try:
        return http("GET", "/api/status", timeout=10)[0] == 200
    except Exception:
        return bool(a.pid)   # busy but process is there


def rss_mb(pid):
    try:
        with open("/proc/%d/status" % pid) as fh:
            for l in fh:
                if l.startswith("VmRSS"):
                    return int(l.split()[1]) // 1024
    except OSError:
        return -1


def thread_count(pid):
    try:
        return len(os.listdir("/proc/%d/task" % pid))
    except OSError:
        return -1


# ---------------------------------------------------------------- setup
def docname(i):
    return "%s %d" % (a.prefix, i)


def ok_of(r):
    st, body = r
    return st == 200 and isinstance(body, dict) and body.get("ok") is not False, body


def setup_doc(i):
    d = docname(i)
    steps = [
        ("create_document", dict(name=d)),
        ("set_variable", dict(document=d, name="W", value=100)),
        ("create_sketch", dict(document=d, plane="Top", name="Plate", entities=[
            {"type": "rect", "cx": 0, "cy": 0, "w": "W", "h": 60}] +
            [{"type": "circle", "cx": x, "cy": y, "r": 4} for x in (-40, 40) for y in (-20, 20)])),
        ("extrude", dict(document=d, sketch="Plate", regions=[[0, 0]], depth=8, name="Base")),
        ("fillet", dict(document=d, edges="vertical", radius=5, name="Round")),
        ("create_sketch", dict(document=d, plane={"part": "last", "face": "top"}, name="Boss", entities=[
            {"type": "circle", "cx": 0, "cy": 0, "r": 12}])),
        ("extrude", dict(document=d, sketch="Boss", regions=[[0, 0]], depth=15, name="BossX")),
        ("chamfer", dict(document=d, edges="circular", distance=0.5, name="Cham")),
        ("create_sketch", dict(document=d, plane="Front", name="Rev", entities=[
            {"type": "polyline", "closed": True, "points": [[60, 0], [75, 0], [75, 5], [68, 5], [68, 30], [60, 30]]}])),
        ("revolve", dict(document=d, sketch="Rev", regions="all", axis=[[60, 0], [60, 10]], angle=360, operation="new", name="Knob")),
        ("circular_pattern", dict(document=d, parts="last", axis="z", count=4, angle=360, operation="new", name="Pat")),
    ]
    for tool, args in steps:
        ok, body = ok_of(call(tool, **args))
        if not ok:
            print("setup %s %s failed: %s" % (d, tool, str(body)[:300]))
    # an assembly with two instances and a revolute mate
    ok, body = ok_of(call("create_tab", document=d, type="assembly", name="Asm"))
    if not ok:
        print("setup assembly failed:", str(body)[:300])
    for pos in ([0, 0, 0], [0, 0, 30]):
        ok, body = ok_of(call("add_instance", document=d, assembly="Asm", part="Part 1", position=pos, fixed=pos == [0, 0, 0]))
        if not ok:
            print("setup add_instance failed:", str(body)[:300])


# ---------------------------------------------------------------- operations
def doc_any():
    return docname(random.randrange(a.docs))


def op_update_extrude():
    d = doc_any()
    return ok_of(call("update_feature", document=d, feature="Base", changes={"depth": random.choice([6, 8, 10, 12])}))


def op_update_fillet():
    d = doc_any()
    return ok_of(call("update_feature", document=d, feature="Round", changes={"radius": random.choice([2, 3, 5, 8])}))


def op_set_var():
    d = doc_any()
    return ok_of(call("set_variable", document=d, name="W", value=random.choice([90, 100, 110, 120])))


def op_update_sketch():
    d = doc_any()
    r = random.choice([3, 4, 5])
    return ok_of(call("update_sketch", document=d, sketch="Plate", entities=[
        {"type": "rect", "cx": 0, "cy": 0, "w": "W", "h": 60}] +
        [{"type": "circle", "cx": x, "cy": y, "r": r} for x in (-40, 40) for y in (-20, 20)]))


def op_add_delete():
    d = doc_any()
    nm = "Tmp%d" % random.randrange(10 ** 6)
    ok, body = ok_of(call("create_sketch", document=d, plane="Top", name=nm,
                          entities=[{"type": "circle", "cx": random.uniform(-30, 30), "cy": 0, "r": 3}]))
    if not ok:
        return ok, body
    ok, body = ok_of(call("extrude", document=d, sketch=nm, regions="all", depth=4, reverse=True, name=nm + "E"))
    ok2, body2 = ok_of(call("delete_feature", document=d, feature=nm + "E"))
    ok3, body3 = ok_of(call("delete_feature", document=d, feature=nm))
    return ok and ok2 and ok3, (body if not ok else body2 if not ok2 else body3)


def op_get():
    d = doc_any()
    return ok_of(call(random.choice(["get_document", "get_part_geometry"]), document=d))


def op_check():
    d = doc_any()
    if random.random() < 0.5:
        return ok_of(call("check_design", overlaps=True, document=d))
    return ok_of(call("check_design", overlaps=True, document=d, assembly="Asm"))


def op_measure():
    d = doc_any()
    return ok_of(call("measure", document=d, a="Part 1", b="last"))


def op_export():
    d = doc_any()
    return ok_of(call("export_part", document=d, part="Part 1", format=random.choice(["step", "stl"])))


def op_asm():
    d = doc_any()
    return ok_of(call("transform_instance", document=d, assembly="Asm", instance="Part 1 <2>",
                      position=[random.uniform(-5, 5), 0, 30]))


def op_max_edge():
    d = doc_any()
    return ok_of(call("max_edge_size", document=d, feature="Round"))


# UI-like: a window that reads the doc, rebuilds it many times quickly (a drag), saves it back, polls
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
from mock_engine import sketch_to_entities   # same as the window's toEngineEntities


def op_ui_drag():
    d = doc_any()
    st, doc = http("GET", "/api/doc?name=" + urllib.request.quote(d))
    if st != 200 or not isinstance(doc, dict):
        return False, "GET doc %s %s" % (st, str(doc)[:200])
    tab = next((t for t in doc.get("tabs", []) if t.get("type") == "partStudio"), None)
    if not tab:
        return False, "no part studio"
    feats = [dict(f, entities=sketch_to_entities(f["sketch"])) if f.get("type") == "sketch" and "sketch" in f else f
             for f in tab["features"]]
    key = "stress-%s-%d" % (d, threading.get_ident())
    base = random.randrange(10 ** 9)
    oks = True
    detail = None
    # a burst of rebuilds as fast as the window sends them during a drag, each with a new seq
    threads = []
    results = []

    def one(seq, depth):
        ff = json.loads(json.dumps(feats))
        for f in ff:
            if f.get("name") == "Base":
                f["depth"] = depth
        results.append(http("POST", "/api/regen", {"features": ff, "rollback": tab.get("rollback"), "key": key, "seq": seq, "detail": "fine"}))

    for k in range(6):
        t = threading.Thread(target=one, args=(base + k, 6 + k))
        t.start()
        threads.append(t)
        time.sleep(0.02)
    for t in threads:
        t.join()
    for st, body in results:
        if st != 200 or not isinstance(body, dict) or body.get("error") or (not body.get("stale") and (body.get("errors") or not body.get("parts"))):
            oks, detail = False, "regen %s %s" % (st, {k: body.get(k) for k in ("error", "errors", "stale")} if isinstance(body, dict) else str(body)[:300])
    # save the doc back like the window's autosave (may conflict with agent writes: 409 is expected)
    rev = doc.pop("_rev", None)
    st, body = http("POST", "/api/doc?name=%s&client=stress%d%s" % (urllib.request.quote(d), threading.get_ident() % 1000,
                                                                     "&base=%s" % rev if rev is not None else ""), doc)
    if st not in (200, 409):
        oks, detail = False, "save %s %s" % (st, str(body)[:300])
    return oks, detail


def op_poll():
    d = doc_any()
    st, body = http("GET", "/api/ui/poll?client=stresswin%d&doc=%s" % (random.randrange(3), urllib.request.quote(d)))
    return st == 200, body


BIG = os.environ.get("GROMA_STRESS_BIG", "zz copy overlap")


def op_big_edit():
    return ok_of(call("update_feature", document=BIG, part_studio="Part Studio 1", feature="B1 Servo tray",
                      changes={"depth": random.choice([2.5, 3, 3.5])}))


def op_big_check():
    if random.random() < 0.5:
        return ok_of(call("check_design", overlaps=True, document=BIG, part_studio="Part Studio 1"))
    return ok_of(call("check_design", overlaps=True, document=BIG, assembly="Assembly 1"))


def op_big_get():
    return ok_of(call(random.choice(["get_assembly", "get_document"]), document=BIG))


def op_big_ui():
    """The window on the big document: rebuild Part Studio 1 after an edit, then autosave all 13 MB."""
    st, doc = http("GET", "/api/doc?name=" + urllib.request.quote(BIG))
    if st != 200:
        return False, "GET big %s" % st
    tab = doc["tabs"][0]
    feats = [dict(f, entities=sketch_to_entities(f["sketch"])) if f.get("type") == "sketch" and "sketch" in f else f
             for f in tab["features"]]
    for f in feats:
        if f.get("name") == "B1 Servo tray":
            f["depth"] = random.choice([2.5, 3, 3.5, 4])
    st, body = http("POST", "/api/regen", {"features": feats, "rollback": tab.get("rollback"),
                                           "key": "big-%d" % threading.get_ident(), "seq": random.randrange(10**9)})
    if st != 200 or not isinstance(body, dict) or body.get("error"):
        return False, "big regen %s %s" % (st, str(body)[:300])
    rev = doc.pop("_rev", None)
    st, body = http("POST", "/api/doc?name=%s&client=bigwin%s" % (urllib.request.quote(BIG), "&base=%s" % rev if rev is not None else ""), doc)
    return st in (200, 409), "save %s %s" % (st, str(body)[:200])


def op_new_doc():
    d = "%s new %d" % (a.prefix, random.randrange(10**6))
    ok, body = ok_of(call("create_document", name=d))
    if not ok:
        return ok, body
    ok, body = ok_of(call("create_sketch", document=d, plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 20, "h": 20}]))
    if not ok:
        return ok, body
    return ok_of(call("extrude", document=d, sketch="last", regions="all", depth=5))


def op_motion():
    return ok_of(call("check_design", overlaps=True, document="zz copy crank", motion=True))


def _stl(n):
    import struct
    tris = []
    for i in range(n):
        x = i * 0.1
        tris.append(((0, 0, 1), (x, 0, 0), (x + 1, 0, 0), (x, 1, 0)))
    out = b"\0" * 80 + struct.pack("<I", len(tris))
    for nrm, a_, b_, c_ in tris:
        out += struct.pack("<12fH", *nrm, *a_, *b_, *c_, 0)
    return out


def op_import():
    import base64, struct
    # a closed cube as STL
    v = [(0,0,0),(10,0,0),(10,10,0),(0,10,0),(0,0,10),(10,0,10),(10,10,10),(0,10,10)]
    F = [(0,2,1),(0,3,2),(4,5,6),(4,6,7),(0,1,5),(0,5,4),(1,2,6),(1,6,5),(2,3,7),(2,7,6),(3,0,4),(3,4,7)]
    out = b"\0" * 80 + struct.pack("<I", len(F))
    s_ = random.uniform(0.5, 2)
    for f in F:
        out += struct.pack("<12fH", 0, 0, 0, *[c * s_ for i in f for c in v[i]], 0)
    d = doc_any()
    return ok_of(call("import_model", document=d, data_base64=base64.b64encode(out).decode(), filename="cube%d.stl" % random.randrange(5),
                      placement="center", position=[0, 80, 0]))


def op_sim():
    d = doc_any()
    st, body = call("get_document", document=d)
    sims = [t for t in (body.get("result") or {}).get("tabs", []) if t.get("type") == "simulation"] if isinstance(body, dict) else []
    if not sims:
        ok, body = ok_of(call("create_simulation", document=d, kind="structural", name="Sim", parts=["Part 1"]))
        if not ok:
            return ok, body
        ok, body = ok_of(call("add_simulation_load", document=d, simulation="Sim", type="fixed", part="Part 1", faces="bottom"))
        ok, body = ok_of(call("add_simulation_load", document=d, simulation="Sim", type="force", part="Part 1", faces="top", value=100, direction="-z"))
    return ok_of(call("run_simulation", document=d, simulation="Sim", wait=False))


OPS = {
    "big": [(op_big_edit, 2), (op_big_check, 1), (op_big_get, 2), (op_big_ui, 2)],
    "heavy": [(op_new_doc, 2), (op_motion, 1), (op_import, 2), (op_sim, 1)],
    "agent": [(op_update_extrude, 3), (op_update_fillet, 3), (op_set_var, 2), (op_update_sketch, 2), (op_add_delete, 2),
              (op_get, 3), (op_asm, 1)],
    "ui": [(op_ui_drag, 3), (op_poll, 4)],
    "check": [(op_check, 2), (op_measure, 1), (op_export, 1), (op_max_edge, 1)],
}


def pick_ops():
    groups = list(OPS) if a.mix == "all" else a.mix.split(",")
    lst = [x for g in groups for x in OPS[g]]
    return [f for f, w in lst for _ in range(w)]


def worker(ops, stop):
    while time.time() < stop and not DEAD.is_set():
        fn = random.choice(ops)
        run(fn.__name__, fn)


def monitor(stop, out):
    peak = 0
    while time.time() < stop and not DEAD.is_set():
        if a.pid:
            m = rss_mb(a.pid)
            if m < 0:
                DEAD.set()
                break
            peak = max(peak, m)
            out.append((round(time.time() - T0), m, thread_count(a.pid)))
        time.sleep(5)
    out.append(("peak", peak))


T0 = time.time()
if not a.no_setup:
    print("setup %d documents..." % a.docs, flush=True)
    for i in range(a.docs):
        setup_doc(i)
    print("setup done in %.1fs" % (time.time() - T0), flush=True)
if a.setup_only:
    raise SystemExit
ops = pick_ops()
T0 = time.time()
stop = T0 + a.seconds
mem = []
ts = [threading.Thread(target=worker, args=(ops, stop), daemon=True) for _ in range(a.workers)]
mt = threading.Thread(target=monitor, args=(stop, mem), daemon=True)
mt.start()
for t in ts:
    t.start()
last = time.time()
while any(t.is_alive() for t in ts):
    time.sleep(1)
    if time.time() - last > 15:
        last = time.time()
        with LOCK:
            n = sum(s[0] + s[1] for s in STATS.values())
            f = sum(s[1] for s in STATS.values())
        print("  t=%3ds calls=%d fails=%d rss=%s" % (time.time() - T0, n, f, mem[-1][1:] if mem else "?"), flush=True)
    if DEAD.is_set():
        print("!!! ENGINE DIED at t=%.1fs" % (time.time() - T0), flush=True)
        break
mt.join(timeout=6)
print("\n%-20s %6s %6s %8s %8s" % ("op", "ok", "fail", "avg s", "max s"))
for op, (o, f, tot, mx) in sorted(STATS.items()):
    print("%-20s %6d %6d %8.2f %8.2f" % (op, o, f, tot / max(1, o + f), mx))
print("\nmemory (t, rss MB, threads):", mem[::max(1, len(mem) // 12)], mem[-1:] if mem else "")
print("\ntop failures:")
for k, n in FAILS.most_common(15):
    print("%5d  %s" % (n, k))
print("engine alive:", alive())
