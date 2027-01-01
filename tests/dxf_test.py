"""Reading DXF drawings into sketches (engine/dxf.py), without FreeCAD or a server.
Usage: python tests/dxf_test.py      The drawings are written here as text, so every odd case is visible."""
import math, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import dxf
from splinemath import spline_derivs
from usererror import UserError

fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  " + str(info) if info != "" and not ok else ""))
    if not ok:
        fails.append(name)


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def g(*pairs):
    return "".join("%s\n%s\n" % (pairs[i], pairs[i + 1]) for i in range(0, len(pairs), 2))


def drawing(entities, blocks="", tables="", units=4, head=""):
    return (g(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1027", 9, "$INSUNITS", 70, units) + head + g(0, "ENDSEC")
            + (g(0, "SECTION", 2, "TABLES") + tables + g(0, "ENDSEC") if tables else "")
            + (g(0, "SECTION", 2, "BLOCKS") + blocks + g(0, "ENDSEC") if blocks else "")
            + g(0, "SECTION", 2, "ENTITIES") + entities + g(0, "ENDSEC", 0, "EOF")).encode()


def line(x0, y0, x1, y1, layer="0", *more):
    return g(0, "LINE", 8, layer, 10, x0, 20, y0, 11, x1, 21, y1, *more)


def circle(x, y, r, layer="0", *more):
    return g(0, "CIRCLE", 8, layer, 10, x, 20, y, 40, r, *more)


def refused(data):
    try:
        dxf.read(data)
        return None
    except UserError as e:
        return str(e)


def kinds(out):
    return sorted(c["type"] for c in out["sketch"]["curves"])


def xy(out, pid):
    p = out["sketch"]["points"][pid]
    return p["x"], p["y"]


# ---- a plate: lines that nearly meet, drawn twice in part, a hole
plate = line(0, 0, 100, 0) + line(100.004, 0, 100, 50) + line(100, 50, 0, 50) + line(0, 50, 0, 0) + line(100, 0, 0, 0) + circle(50, 25, 5)
d = dxf.read(drawing(plate))
o = d.sketch()
check("five curves, one line drawn twice", len(o["sketch"]["curves"]) == 5 and o["doubles"] == 1, o)
check("ends that nearly meet are one point", len([p for p in o["sketch"]["points"]]) == 5, len(o["sketch"]["points"]))
check("no loose ends", not o["loose"], o["loose"])
check("level lines stay level", sorted(k["type"] for k in o["sketch"]["cons"]) == ["horizontal"] * 2 + ["vertical"] * 2, o["sketch"]["cons"])
check("without them when asked", not d.sketch(level=False)["sketch"]["cons"])
check("size in mm", near(o["size"][0], 100.004) and near(o["size"][1], 50), o["size"])
check("inches from the file", near(dxf.read(drawing(plate, units=1)).sketch()["size"][1], 1270))
check("another unit when asked", near(d.sketch(units="cm")["size"][1], 500))
o = d.sketch(place="corner", x=10, y=20, angle=90)
c = next(c for c in o["sketch"]["curves"] if c["type"] == "circle")
check("placed by its corner, turned and moved", near(xy(o, c["c"])[0], 10 - 25) and near(xy(o, c["c"])[1], 20 + 50), xy(o, c["c"]))
check("near the origin: as drawn", d.about()["place"] == "file")
far = dxf.read(drawing(line(900000, 400000, 900100, 400000)))
o = far.sketch()
check("far from the origin: centered", far.about()["place"] == "center" and max(abs(p["x"]) for p in o["sketch"]["points"].values()) < 50.1)
o = dxf.read(drawing(line(0, 0, 10, 0) + line(10, 0, 10, 10) + line(5, 0, 5, 7))).sketch()
check("loose ends found, an end on another line is not one", len(o["loose"]) == 3, o["loose"])

# ---- layers
tab = g(0, "TABLE", 2, "LTYPE", 0, "LTYPE", 2, "Continuous", 73, 0, 0, "LTYPE", 2, "ACHSE", 73, 4, 0, "ENDTAB",
        0, "TABLE", 2, "LAYER", 0, "LAYER", 2, "Cut", 70, 0, 62, 1, 6, "Continuous", 0, "LAYER", 2, "Hidden notes", 70, 0, 62, -3, 6, "Continuous",
        0, "LAYER", 2, "Axes", 70, 0, 62, 2, 6, "ACHSE", 0, "ENDTAB")
d = dxf.read(drawing(circle(0, 0, 5, "CUT") + line(-9, 0, 9, 0, "Axes") + line(0, 0, 1, 1, "Hidden notes") + line(0, 2, 3, 3, "Cut", 6, "achse")
                     + g(0, "TEXT", 8, "Cut", 10, 0, 20, 0, 1, "hi") + line(0, 0, 9, 9, "\\U+05E9"), tables=tab))
a = d.about()
check("layers by name, hidden ones marked", [(q["name"], q["shown"], q["count"]) for q in a["layers"]] == [("Cut", True, 2), ("Axes", True, 1), ("Hidden notes", False, 1), ("ש", True, 1)], a["layers"])
check("texts are counted", a["left_out"] == {"texts": 1})
o = d.sketch()
check("dashed lines are construction lines", sum(1 for c in o["sketch"]["curves"] if c.get("construction")) == 2 and o["count"] == 4, o["sketch"]["curves"])
check("or plain lines, or left out", not any(c.get("construction") for c in d.sketch(dashed="line")["sketch"]["curves"]) and d.sketch(dashed="leave out")["count"] == 2)
check("only the layers asked for", kinds(d.sketch(layers=[2])) == ["line"])

# ---- arcs, bulges, seen from behind
o = dxf.read(drawing(g(0, "LWPOLYLINE", 90, 4, 70, 1, 10, 0, 20, 0, 10, 40, 20, 0, 42, 1, 10, 40, 20, 20, 10, 0, 20, 20, 42, 1))).sketch(level=False)
check("a slot from a polyline", kinds(o) == ["arc", "arc", "line", "line"] and not o["loose"], kinds(o))
arcs = [c for c in o["sketch"]["curves"] if c["type"] == "arc"]
check("its arcs bulge outward", sorted(round(xy(o, c["c"])[0]) for c in arcs) == [0, 40] and all(
    math.atan2(xy(o, c["e"])[1] - 10, 1e-12) > 0 for c in arcs if xy(o, c["c"])[0] > 20), arcs)
o = dxf.read(drawing(g(0, "LWPOLYLINE", 70, 1, 10, -5, 20, 0, 42, 1, 10, 5, 20, 0, 42, 1))).sketch()
check("a ring of two arcs is a circle", kinds(o) == ["circle"] and near(o["sketch"]["curves"][0]["r"], 5))
o = dxf.read(drawing(g(0, "ARC", 10, 10, 20, 0, 40, 5, 50, 0, 51, 90, 210, 0, 220, 0, 230, -1))).sketch(place="file")
c = o["sketch"]["curves"][0]
check("an arc seen from behind", near(xy(o, c["c"])[0], -10) and near(xy(o, c["s"])[1], 5) and near(xy(o, c["e"])[0], -15), [xy(o, c[k]) for k in "cse"])
o = dxf.read(drawing(g(0, "POLYLINE", 66, 1, 70, 1) + "".join(g(0, "VERTEX", 10, x, 20, y) for x, y in ((0, 0), (9, 0), (9, 9))) + g(0, "SEQEND") + circle(3, 1, 1))).sketch()
check("an old polyline", kinds(o) == ["circle", "line", "line", "line"], kinds(o))
for turn in (0, 37.0):
    o = dxf.read(drawing(line(0, 10, 50.006, 10) + g(0, "ARC", 10, 50, 20, 5, 40, 5, 50, 270, 51, 90) + line(50, 0.003, 0, 0))).sketch(angle=turn)
    sk = o["sketch"]
    c = next(c for c in sk["curves"] if c["type"] == "arc")
    r = [math.dist(xy(o, c["c"]), xy(o, c[k])) for k in "se"]
    check("an arc joined to lines stays a true arc", len(sk["points"]) == 5 and near(r[0], r[1], 1e-9), (r, sk["points"]))

# ---- blocks
b = g(0, "BLOCK", 2, "HOLE", 10, 1, 20, 1) + circle(1, 1, 2) + line(1, 1, 3, 1, "Marks") + g(0, "ENDBLK", 0, "BLOCK", 2, "PAIR", 10, 0, 20, 0) \
    + g(0, "INSERT", 2, "HOLE", 8, "0", 10, 0, 20, 0, 0, "INSERT", 2, "hole", 8, "0", 10, 10, 20, 0, 50, 90) + g(0, "ENDBLK")
d = dxf.read(drawing(g(0, "INSERT", 2, "PAIR", 8, "Top", 10, 100, 20, 0, 41, 2, 42, 2, 43, 2), blocks=b))
o = d.sketch(place="file")
cs = [c for c in o["sketch"]["curves"] if c["type"] == "circle"]
check("blocks in blocks, scaled", sorted((round(xy(o, c["c"])[0]), c["r"]) for c in cs) == [(100, 4), (120, 4)], cs)
check("layer 0 in a block is the layer it is placed on", [q["name"] for q in d.layers] == ["Top", "Marks"], d.layers)
o = dxf.read(drawing(g(0, "INSERT", 2, "HOLE", 10, 0, 20, 0, 41, 2, 42, 1, 70, 3, 71, 2, 44, 20, 45, 10), blocks=b)).sketch(layers=[0])
check("a grid of blocks, squeezed circles become ellipses", kinds(o) == ["ellipse"] * 6 and near(o["sketch"]["curves"][0]["r"], 2), kinds(o))
loop = g(0, "BLOCK", 2, "A", 10, 0, 20, 0) + line(0, 0, 1, 0) + "".join(g(0, "INSERT", 2, "A", 10, i, 20, 1, 70, 90, 71, 90, 44, 1, 45, 1) for i in range(9)) + g(0, "ENDBLK")
t = time.time()
check("a block that holds itself is refused, quickly", "too" in (refused(drawing(g(0, "INSERT", 2, "A", 10, 0, 20, 0), blocks=loop)) or "") and time.time() - t < 20, time.time() - t)


# ---- curves a sketch has no shape for
def off(o, c, true):
    """how far the sketch spline is from the real curve, over true(t) for t in 0..1"""
    P = [xy(o, p) for p in c["pts"]]
    h, dv = spline_derivs(P, c["closed"])
    S = []
    for i in range(len(h)):
        a, b, da, db = P[i], P[(i + 1) % len(P)], dv[i], dv[(i + 1) % len(P)]
        for k in range(60):
            t = k / 60
            S.append([(2 * t ** 3 - 3 * t * t + 1) * a[j] + (t ** 3 - 2 * t * t + t) * h[i] * da[j] + (3 * t * t - 2 * t ** 3) * b[j] + (t ** 3 - t * t) * h[i] * db[j] for j in (0, 1)])
    S.append(P[0] if c["closed"] else P[-1])
    return max(min(dxf._seg_dist(true(i / 80), S[k], S[k + 1]) for k in range(len(S) - 1)) for i in range(81))


o = dxf.read(drawing(g(0, "ELLIPSE", 10, 0, 20, 0, 11, 30, 21, 0, 40, 0.4, 41, 0, 42, 2))).sketch(place="file")
c = o["sketch"]["curves"][0]
e = off(o, c, lambda s: (30 * math.cos(2 * s), 12 * math.sin(2 * s)))
check("part of an ellipse as a spline, within 0.002 mm", c["type"] == "spline" and e < 0.002 and len(c["pts"]) < 40, (e, len(c.get("pts", []))))
o = dxf.read(drawing(g(0, "ELLIPSE", 10, 1, 20, 2, 11, 0, 21, 30, 40, 0.5, 41, 0, 42, 2 * math.pi))).sketch(place="file")
c = o["sketch"]["curves"][0]
check("a whole ellipse", c["type"] == "ellipse" and near(c["r"], 15) and near(xy(o, c["a"])[1], 32), c)


def nurbs(P, K, p, w=None, flags=8):
    return g(0, "SPLINE", 70, flags, 71, p, 72, len(K), 73, len(P)) + "".join(g(40, k) for k in K) + "".join(g(41, v) for v in w or []) + "".join(g(10, x, 20, y, 30, 0) for x, y in P)


P = [(0, 0), (10, 30), (40, 30), (50, 0)]
o = dxf.read(drawing(nurbs(P, [0] * 4 + [1] * 4, 3))).sketch(place="file")
bez = lambda t: tuple(sum(math.comb(3, i) * t ** i * (1 - t) ** (3 - i) * P[i][j] for i in range(4)) for j in (0, 1))
e = off(o, o["sketch"]["curves"][0], bez)
check("a Bezier curve within 0.002 mm", e < 0.002 and len(o["sketch"]["curves"][0]["pts"]) < 40, (e, len(o["sketch"]["curves"][0]["pts"])))
o = dxf.read(drawing(nurbs([(0, 0), (1, 5), (4, 9), (5, 5), (9, 9), (12, 1), (15, 0)], [0] * 4 + [1] * 3 + [2] * 4, 3))).sketch()
check("a spline with a corner is cut there", kinds(o) == ["spline", "spline"] and not [p for p in o["loose"][2:]], kinds(o))
h = math.sqrt(0.5)
ring = [(5, 0), (5, 5), (0, 5), (-5, 5), (-5, 0), (-5, -5), (0, -5), (5, -5), (5, 0)]
o = dxf.read(drawing(nurbs(ring, [0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 4], 2, [1, h] * 4 + [1], 12))).sketch()
check("a circle saved as a spline is a circle", kinds(o) == ["circle"] and near(o["sketch"]["curves"][0]["r"], 5), kinds(o))
o = dxf.read(drawing(nurbs([(0, 0), (1, 1), (2, 2), (5, 5)], [0] * 4 + [1] * 4, 3))).sketch()
check("a straight spline is a line", kinds(o) == ["line"])
blob = [(0, 0), (10, -4), (20, 3), (22, 15), (8, 20), (-3, 12)]
o = dxf.read(drawing(nurbs(blob + blob[:3], list(range(13)), 3, flags=3))).sketch()
c = o["sketch"]["curves"][0]
check("a smooth closed spline stays closed", kinds(o) == ["spline"] and c["closed"] and not o["loose"], c)
o = dxf.read(drawing(g(0, "SPLINE", 70, 8, 71, 3, 74, 3, 11, 0, 21, 0, 31, 0, 11, 5, 21, 5, 31, 0, 11, 10, 21, 0, 31, 0))).sketch()
check("a spline given by its points", len(o["sketch"]["curves"][0]["pts"]) == 3)
d = dxf.read(drawing(nurbs(P, [0] * 3 + [1] * 4, 3) + line(0, 0, 1, 0)))
check("a damaged spline is counted, the rest comes in", d.damaged == 1 and len(d.curves) == 1)

# ---- files that are something else
check("not a DXF", "not a DXF" in refused(b"%PDF-1.4 ...") and "not a DXF" in refused(b"solid cube"))
check("a DWG", "DWG" in refused(b"AC1027\x00\x00\x00"))
check("a binary DXF", "binary" in refused(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\0" * 50))
check("an empty drawing", "no lines" in refused(drawing("")) and "texts" in refused(drawing(g(0, "TEXT", 1, "a"))))
check("damaged: no number, out of range", "damaged" in refused(drawing(line("x", 0, 1, 1))) and "damaged" in refused(drawing(line("nan", 0, 1, 1))) and "damaged" in refused(drawing(line("1e99", 0, 1, 1))))
check("damaged: no group code", "damaged" in refused(drawing(plate).replace(b"LINE\n8", b"LINE\nq", 1)))
check("cut off in the middle still reads what is there", len(dxf.read(drawing(plate)[:-60]).curves) >= 4)
check("a file with Windows or old Mac line ends", all(len(dxf.read(drawing(plate).replace(b"\n", e)).curves) == 6 for e in (b"\r\n", b"\r")))
many = drawing("".join(line(i, 0, i, 1) for i in range(dxf.MAX_SKETCH + 5)))
d = dxf.read(many)
try:
    d.sketch(); check("too many for a sketch", False)
except UserError as e:
    check("too many for a sketch", "layers" in str(e))
t = time.time()
n = 60000
dxf.read(drawing("".join(line(i, 0, i, 1) for i in range(n))))
check("60,000 lines are read in seconds", time.time() - t < 15, time.time() - t)
k, d = dxf.keep(drawing(plate))
check("kept for the next question", dxf.kept(k) is d and dxf.kept("x") is None)

print("%d failed" % len(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
