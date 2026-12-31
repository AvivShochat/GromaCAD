#!/usr/bin/env python3
"""Fresh shapes every round: agent edit -> simulation starts (fuses/exports the shapes outside ENGINE_LOCK) while the
window's coarse+fine rebuilds tessellate the very same cached shapes. usage: race2.py PORT PID SECONDS"""
import json, os, random, sys, threading, time, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine"))
from mock_engine import sketch_to_entities

PORT, PID, SECS = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
B = "http://127.0.0.1:%d" % PORT
DOC = "zz stress 1"


def post(path, body, t=600):
    r = urllib.request.Request(B + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=t) as f:
            return json.load(f)
    except urllib.error.HTTPError as e:
        return {"http": e.code, "body": e.read()[:300]}


def alive():
    try:
        os.kill(PID, 0)
        return True
    except OSError:
        return False


def call(tool, **a):
    return post("/api/agent/call", {"tool": tool, "arguments": dict(a, document=DOC)})


r = call("create_simulation", kind="structural", name="Sim", parts=["Part 1"])
call("add_simulation_load", simulation="Sim", type="fixed", part="Part 1", faces="bottom")
call("add_simulation_load", simulation="Sim", type="force", part="Part 1", faces="top", value=100, direction="-z")
stop = time.time() + SECS
rounds = 0
bad = []
while time.time() < stop and alive():
    depth = round(random.uniform(5, 14), 3)
    w = round(random.uniform(90, 120), 3)
    r1 = call("set_variable", name="W", value=w)
    r2 = call("update_feature", feature="Base", changes={"depth": depth})
    doc = json.load(urllib.request.urlopen(B + "/api/doc?name=" + urllib.request.quote(DOC)))
    tab = next(t for t in doc["tabs"] if t["type"] == "partStudio")
    feats = [dict(f, entities=sketch_to_entities(f["sketch"])) if f.get("type") == "sketch" and "sketch" in f else f for f in tab["features"]]
    out = []
    ts = [threading.Thread(target=lambda: out.append(call("run_simulation", simulation="Sim", wait=False)))]
    for det in ("coarse", "fine", "coarse", "fine"):
        ts.append(threading.Thread(target=lambda d=det: out.append(post("/api/regen", {"features": feats, "detail": d}))))
    ts.append(threading.Thread(target=lambda: out.append(call("check_design", overlaps=True))))
    ts.append(threading.Thread(target=lambda: out.append(call("export_part", part="Part 1", format="stl"))))
    for t in ts:
        t.start()
        time.sleep(0.01)
    for t in ts:
        t.join()
    rounds += 1
    for o in out:
        if isinstance(o, dict) and (o.get("http") or o.get("ok") is False):
            bad.append(str(o)[:200])
    if rounds % 10 == 0:
        print("round %d rss=%sMB bad=%d" % (rounds, int(os.popen("ps -o rss= -p %d" % PID).read() or 0) // 1024, len(bad)), flush=True)
print("ALIVE" if alive() else "!!! ENGINE DIED", "rounds", rounds)
for b in sorted(set(bad))[:10]:
    print("  ", b)
