"""sculpt through the agent API: a box, a cylinder, a loft's edge and an imported figure, what comes after, and what is refused.
Start the server first (the real engine):  python tests/organic_agent.py"""
import base64
import json
import math
import os
import time
import urllib.error
import urllib.request

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:%s/" % os.environ.get("GROMA_PORT", "8765"))
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info != "" else ""), flush=True)
    if not ok:
        fails.append(name)


def post(path, body):
    req = urllib.request.Request(URL + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=300).read()


def raw(tool, **args):
    try:
        return json.loads(post("api/agent/call", {"tool": tool, "arguments": args}))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **args):
    r = raw(tool, **args)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


def part(r):
    return r["parts"][0]


doc = "Organic agent %d" % time.time()
call("create_document", name=doc)
D = {"document": doc}


def design(name):
    call("create_tab", type="part_studio", name=name, **D)
    return dict(D, part_studio=name)


K = design("Box")
call("create_sketch", plane="Top", name="S", entities=[{"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}], **K)
v0 = part(call("extrude", sketch="S", depth=20, name="E", **K))["volume_mm3"]
r = call("sculpt", strokes=[{"brush": "clay", "path": [[30, 30, 20], [70, 30, 20]], "radius": 15, "depth": 6}], **K)
check("clay on a box reaches about the depth asked for", 24.5 < part(r)["bbox_max"][2] < 27.5, part(r)["bbox_max"])
name = r["feature"]["name"]
v1 = part(r)["volume_mm3"]
r = call("sculpt", feature=name, strokes=[{"brush": "inflate", "path": [[25, 12, 20]], "radius": 8, "depth": -2}], mirror=["x", "y"], **K)
v2 = part(r)["volume_mm3"]
r1 = call("get_feature", feature=name, **K)
check("more strokes go onto the same sculpt, mirrored ones too", v2 < v1 - 4 * 50 and len(call("get_document", **D)["tabs"]) and isinstance(r1["patches"], str), (v1, v2))
call("create_sketch", plane="Top", name="H", entities=[{"type": "circle", "cx": 50, "cy": 30, "r": 6}], **K)
r = call("extrude", sketch="H", end="through_all", operation="remove", name="Hole", **K)
g = call("get_part_geometry", **K)
check("a hole after it is a true cylinder", part(r)["volume_mm3"] < v2 - 2000 and sum(not f["planar"] for f in g["faces"]) == 2 and any(e.get("radius") == 6 or e.get("r") == 6 for e in g["edges"]),
      (g["faces"], g["edges"][-3:]))
r = raw("sculpt", strokes=[{"brush": "clay", "path": [[500, 0, 0]], "radius": 5}], **K)
check("a point away from the part is refused", not r["ok"] and "away from the part" in r["error"], r)
r = raw("sculpt", strokes=[{"brush": "clay", "path": [[20, 45, 20]], "radius": 12, "depth": -30}], **K)
check("a dent through the bottom is refused, with advice", not r["ok"] and "less depth" in r["error"], r)
r = raw("sculpt", strokes=[{"brush": "grab", "path": [[20, 45, 20]], "radius": 12}], **K)
check("grab without move says what is missing", not r["ok"] and "move" in r["error"], r)

K = design("Rod")
call("create_sketch", plane="Top", name="S", entities=[{"type": "circle", "cx": 0, "cy": 0, "r": 15}], **K)
v0 = part(call("extrude", sketch="S", depth=80, name="E", **K))["volume_mm3"]
ring = [[15 * math.cos(a / 12 * math.pi), 15 * math.sin(a / 12 * math.pi), 40] for a in range(0, 25, 4)]
r = call("sculpt", strokes=[{"brush": "inflate", "path": ring, "radius": 9, "depth": 3}, {"brush": "smooth", "path": ring, "radius": 12}], **K)
check("a ring around a cylinder, straight lines are laid onto it", part(r)["volume_mm3"] > v0 + 1500 and 16.5 < part(r)["bbox_max"][0] < 19.5 and part(r)["bbox_max"][2] == 80, part(r))

K = design("Soft")
call("create_sketch", plane="Top", name="S", entities=[{"type": "rect", "x": 0, "y": 0, "w": 60, "h": 40}], **K)
call("extrude", sketch="S", depth=30, name="E", **K)
r = call("sculpt", strokes=[{"brush": "smooth", "path": [[10, 0, 30], [50, 0, 30]], "radius": 8, "strength": 0.8, "times": 6}], move_edges=True, **K)
check("with move_edges an edge is rounded", part(r)["volume_mm3"] < 72000 - 50 and not any("note" in s for s in r["strokes"]), (part(r)["volume_mm3"], r["strokes"]))

# a figure: a lumpy ball of triangles
m, k, T = 36, 24, []
P = lambda i, j: [(20 + 2 * math.sin(3 * u) * math.sin(w) ** 2) * x for u, w in [(2 * math.pi * (i % m) / m, math.pi * j / k)]
                  for x in (math.sin(w) * math.cos(u), math.sin(w) * math.sin(u), math.cos(w))]
for i in range(m):
    for j in range(k):
        a, b, c, d = P(i, j), P(i, j + 1), P(i + 1, j + 1), P(i + 1, j)
        T += ([[a, b, c]] if j < k - 1 else []) + ([[a, c, d]] if j else [])
stl = "solid a\n" + "".join("facet normal 0 0 0\nouter loop\n%sendloop\nendfacet\n" % "".join("vertex %.6f %.6f %.6f\n" % tuple(p) for p in t) for t in T) + "endsolid a\n"
K = design("Figure")
v0 = part(call("import_model", data_base64=base64.b64encode(stl.encode()).decode(), filename="figure.stl", faces="triangles", **K))["volume_mm3"]
r = call("sculpt", strokes=[{"brush": "clay", "path": [[20, 0, 0], [17, 0, 10]], "radius": 8, "depth": 4}, {"brush": "grab", "path": [[0, 0, 20]], "radius": 9, "move": [0, 0, 6]}], **K)
check("a figure made of triangles is sculpted", part(r)["volume_mm3"] > v0 + 300 and part(r)["bbox_max"][2] > 24, (v0, part(r)))
r = call("sculpt", feature=r["feature"]["name"], strokes=[{"brush": "smooth", "path": [[0, 0, 26]], "radius": 10}], **K)
check("  and gone on with", part(r)["volume_mm3"] < v0 * 1.2, part(r))

print("\n%d failed: %s" % (len(fails), fails) if fails else "\nall passed")
raise SystemExit(1 if fails else 0)
