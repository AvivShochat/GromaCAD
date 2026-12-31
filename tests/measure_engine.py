"""Measure on the real engine: POST /api/measure gives the exact min distance between faces, edges, vertices
and parts (also moved by an assembly matrix), and /api/regen tells the Measure panel a cylinder's radius.
Needs a running FreeCAD engine (not --mock).  Usage: python tests/measure_engine.py [--port 8765]
Exits 1 on a failed check."""
import json, math, sys, urllib.request

PORT = sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else "8765"
URL = "http://127.0.0.1:%s" % PORT
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % info if info and not ok else ""))
    if not ok:
        fails.append(name)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=120))


# a 20 x 10 x 5 box at the origin (part B.0) and a d10 x 10 cylinder at (50, 0) (part C.0)
F = [
    {"id": "S", "type": "sketch", "plane": "Top", "entities": [{"type": "rect", "p1": [0, 0], "p2": [20, 10]}]},
    {"id": "B", "type": "extrude", "op": "new", "endType": "blind", "depth": 5,
     "regions": [{"kind": "region", "sketch": "S", "c": [10, 5, 0]}]},
    {"id": "S2", "type": "sketch", "plane": "Top", "entities": [{"type": "circle", "c": [50, 0], "r": 5}]},
    {"id": "C", "type": "extrude", "op": "new", "endType": "blind", "depth": 10,
     "regions": [{"kind": "region", "sketch": "S2", "c": [50, 0, 0]}]},
]
res = post("/api/regen", {"features": F})
check("engine is FreeCAD", res.get("engine") not in (None, "mock"), res.get("engine"))
parts = {p["id"]: p for p in res["parts"]}
box, cyl = parts.get("B.0"), parts.get("C.0")
check("both parts built", box and cyl, list(parts))
if not (box and cyl):
    sys.exit(1)

side = next((i for i, f in enumerate(cyl["faces"]) if f.get("surf") == "cylinder"), None)
check("cylinder face carries its radius", side is not None and abs(cyl["faces"][side]["r"] - 5) < 1e-6, cyl["faces"])
px = next(i for i, f in enumerate(box["faces"]) if f["planar"] and f["n"][0] > 0.99)       # the box's +X face (x = 20)
top = next(i for i, f in enumerate(box["faces"]) if f["planar"] and f["n"][2] > 0.99)      # its top (z = 5)
circ = next(i for i, e in enumerate(cyl["edges"]) if e.get("kind") == "circle" and e["c"][2] > 9)   # top circle

face = lambda part, i, area: {"features": F, "part": part, "kind": "face", "index": i, "area": area}
ident = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
moved = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, 0, 3, 1]      # three.js column-major: +10 in X, +3 in Z

r = post("/api/measure", {"items": [face("B.0", px, box["faces"][px]["area"]), face("C.0", side, cyl["faces"][side]["area"])]})
check("box face to cylinder: exactly 25", abs(r.get("min", -1) - 25) < 1e-6, r)
check("closest points on x = 20 and x = 45", r.get("a") and abs(r["a"][0] - 20) < 1e-6 and abs(r["b"][0] - 45) < 1e-6, r)

r = post("/api/measure", {"items": [dict(face("B.0", px, None), matrix=ident),
                                    dict(face("C.0", side, None), matrix=moved)]})
check("an assembly matrix moves the cylinder: 35", abs(r.get("min", -1) - 35) < 1e-6, r)

r = post("/api/measure", {"items": [{"features": F, "part": "B.0", "kind": "vertex", "point": [20, 10, 5]},
                                    {"features": F, "part": "C.0", "kind": "edge", "index": circ, "len": cyl["edges"][circ]["len"]}]})
want = math.hypot(math.hypot(30, 10) - 5, 5)
check("vertex to circle edge: %.4f" % want, abs(r.get("min", -1) - want) < 1e-6, r)

r = post("/api/measure", {"items": [{"features": F, "part": "B.0", "kind": "part"}, {"features": F, "part": "C.0", "kind": "part"}]})
check("part to part: 25", abs(r.get("min", -1) - 25) < 1e-6, r)

r = post("/api/measure", {"items": [face("B.0", top, 999.0), face("C.0", side, None)]})
check("a face that changed is refused, not mismeasured", "error" in r, r)

print("FAILED: " + ", ".join(fails) if fails else "all engine measure checks passed")
sys.exit(1 if fails else 0)
