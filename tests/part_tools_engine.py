"""Engine check for the everyday part tools: extrude end options, Hole, Draft, Rib and variable-radius fillets.
Volumes are compared with the ones worked out by hand. Run with FreeCAD's Python:
  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/part_tools_engine.py"""
import math
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import regen

FAIL = []
pi, tan = math.pi, lambda a: math.tan(math.radians(a))


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  (%s)" % (info,)))
    if not ok:
        FAIL.append(name)


def build(*feats):
    return regen.regenerate([dict(f) for f in feats])


def volume(name, feats, want, parts=1, tol=1e-3, faces=None):
    """The parts' total volume (and count, and faces of the first part) after building feats without errors."""
    r = build(*feats)
    v = sum(p["volume"] for p in r["parts"])
    nf = len(r["parts"][0]["faces"]) if r["parts"] else 0
    check(name, not r["errors"] and len(r["parts"]) == parts and abs(v - want) <= tol * max(1, abs(want)) and faces in (None, nf),
          "volume %s, expected %s; parts %d; faces %d; errors %s" % (v, round(want, 3), len(r["parts"]), nf, r["errors"]))
    return r


def fails(name, feats, text):
    e = " ".join(build(*feats)["errors"].values())
    check(name, text in e, e or "no error")


def sk(id, plane, *ents):
    return {"id": id, "type": "sketch", "plane": plane, "entities": [dict(e, id="%s%d" % (id, i)) for i, e in enumerate(ents)]}


rect = lambda x1, y1, x2, y2: {"type": "rect", "p1": [x1, y1], "p2": [x2, y2]}
circ = lambda x, y, r: {"type": "circle", "c": [x, y], "r": r}
line = lambda x1, y1, x2, y2: {"type": "line", "a": [x1, y1], "b": [x2, y2]}
point = lambda x, y: {"type": "point", "p": [x, y]}
at = lambda sid, x, y, z=0.0, **k: dict({"kind": "region", "sketch": sid, "c": [x, y, z]}, **k)
face = lambda part, c, n: {"kind": "face", "part": part, "c": c, "n": n}
edge = lambda part, c: {"kind": "edge", "part": part, "c": c}
pt = lambda sid, i: {"kind": "skpoint", "sketch": sid, "entity": "%s%d" % (sid, i)}
cv = lambda sid, i: {"kind": "skcurve", "sketch": sid, "entity": "%s%d" % (sid, i)}
off = lambda id, z, base="Top": {"id": id, "type": "plane", "planeType": "offset", "ref": base, "offset": z}
ex = lambda id, regs, **k: dict({"id": id, "type": "extrude", "regions": regs, "depth": 10, "op": "new"}, **k)

# ------------------------------------------------------------------ extrude end options
S = sk("S", "Top", rect(0, 0, 20, 10))
R = [at("S", 10, 5)]
volume("blind", [S, ex("E", R)], 2000)
volume("symmetric", [S, ex("E", R, endType="symmetric")], 2000)
r = volume("two directions", [S, ex("E", R, second=True, depth2=5)], 3000, faces=6)
check("two directions go both ways", abs(r["parts"][0]["bbox"][2] + 5) < 1e-6 and abs(r["parts"][0]["bbox"][5] - 10) < 1e-6)
r = volume("start offset", [S, ex("E", R, offsetStart=True, startOffset=4)], 2000)
check("start offset moves the start", abs(r["parts"][0]["bbox"][2] - 4) < 1e-6)
r = build(S, ex("E", R, offsetStart=True, startOffset=4, flip=True))
check("start offset follows the flip", abs(r["parts"][0]["bbox"][5] + 4) < 1e-6)

roof = [off("P", 30), sk("U", {"kind": "datum", "id": "P"}, rect(-50, -50, 50, 50)), ex("B", [at("U", 0, 0, 30)], depth=5)]
volume("up to next stops at the next part", roof + [S, ex("E", R, endType="upToNext", op="new")], 50000 + 20 * 10 * 30, parts=2)
volume("up to next, added", roof + [S, ex("E", R, endType="upToNext", op="add")], 50000 + 6000)
fails("up to next with nothing there", roof + [S, ex("E", R, endType="upToNext", flip=True)], "no face covers")
half = [off("P", 30), sk("U", {"kind": "datum", "id": "P"}, rect(-50, -50, 10, 50)), ex("B", [at("U", -20, 0, 30)], depth=5)]
fails("up to next half covered", half + [S, ex("E", R, endType="upToNext")], "no face covers")
volume("up to a face", roof + [S, ex("E", R, endType="upToFace", endRef=face("B.0", [0, 0, 35], [0, 0, 1]))], 50000 + 7000, parts=2)
volume("up to a face, 2 mm short", roof + [S, ex("E", R, endType="upToFace", endOffset=2, endRef=face("B.0", [0, 0, 30], [0, 0, -1]))], 55600, parts=2)
volume("up to a plane", [off("P", 12), S, ex("E", R, endType="upToFace", endRef={"kind": "plane", "datum": "P"})], 2400)
fails("up to a plane behind", [off("P", 12), S, ex("E", R, endType="upToFace", flip=True, endRef={"kind": "plane", "datum": "P"})], "flip the direction")
volume("up to a tilted plane", [
    {"id": "P", "type": "plane", "planeType": "lineAngle", "line": {"kind": "axis", "o": [0, 0, 5], "d": [0, 1, 0]}, "ref": {"kind": "plane", "name": "Top"}, "angle": 45, "flip": True},
    S, ex("E", R, endType="upToFace", endRef={"kind": "plane", "datum": "P"})], 200 * 15)
tube = [sk("T", "Front", circ(0, 30, 10)), ex("C", [at("T", 0, 0, 30)], depth=40, endType="symmetric")]
q = sk("Q", "Top", rect(-3, -4, 3, 4))
under = 8 * (6 * 30 - 2 * (0.5 * 3 * math.sqrt(100 - 9) + 50 * math.asin(0.3)))     # below the round face
cyl = pi * 100 * 40
volume("up to a round face", tube + [q, ex("E", [at("Q", 0, 0)], endType="upToFace", endRef=face("C.0", [0, 0, 30], None))], cyl + under, parts=2)
volume("up to next round part, added", tube + [q, ex("E", [at("Q", 0, 0)], endType="upToNext", op="add")], cyl + under)
box = [sk("S", "Top", rect(0, 0, 40, 40)), ex("E", [at("S", 20, 20)], depth=20)]
hollow = box + [{"id": "H", "type": "shell", "faces": [face("E.0", [20, 0, 10], [0, -1, 0])], "thickness": 4}]
top = sk("K", face("E.0", [20, 20, 20], [0, 0, 1]), circ(20, 20, 5))
hv = 64000 / 2 - 32 * 36 * 12
volume("remove up to next goes through one wall", hollow + [top, ex("X", [at("K", 20, 20, 20)], op="remove", flip=True, endType="upToNext")], hv - pi * 25 * 4)
volume("remove through all goes through both", hollow + [top, ex("X", [at("K", 20, 20, 20)], op="remove", flip=True, endType="throughAll")], hv - pi * 25 * 8)

frustum = lambda a, b, h, s: h / 3 * (a * b + (a - 2 * s) * (b - 2 * s) + math.sqrt(a * b * (a - 2 * s) * (b - 2 * s)))
prism = lambda a, b, h, t: a * b * h - (a + b) * t * h * h + 4 * t * t * h ** 3 / 3        # walls leaning in by t per mm
volume("draft narrows", [S, ex("E", R, draft=True, draftAngle=5)], prism(20, 10, 10, tan(5)), faces=6)
volume("draft widens", [S, ex("E", R, draft=True, draftAngle=5, draftFlip=True)], prism(20, 10, 10, -tan(5)), faces=6)
volume("draft both ways from the middle", [S, ex("E", R, draft=True, draftAngle=5, endType="symmetric")], 2 * prism(20, 10, 5, tan(5)))
cone = lambda r, h, t: pi * h * (r * r + r * (r - t * h) + (r - t * h) ** 2) / 3
O = sk("O", "Top", circ(0, 0, 10), circ(0, 0, 4))
volume("draft on a ring: the hole widens", [O, ex("E", [at("O", 0, 0, 0, a=pi * 84)], draft=True, draftAngle=3)], cone(10, 10, tan(3)) - cone(4, 10, -tan(3)))
fails("draft too steep", [S, ex("E", R, draft=True, draftAngle=40)], "smaller angle")
volume("draft up to a face", roof + [S, ex("E", R, draft=True, draftAngle=3, endType="upToFace", endRef=face("B.0", [0, 0, 30], [0, 0, -1]))],
       50000 + prism(20, 10, 30, tan(3)), parts=2)
spl = sk("S", "Top", {"type": "spline", "closed": True, "pts": [[0, 0], [20, 2], [22, 14], [3, 12]]})
r = build(spl, ex("E", [at("S", 11, 7)], draft=True, draftAngle=4))
v0 = build(spl, ex("E", [at("S", 11, 7)]))["parts"][0]["volume"]
check("draft on a spline profile", not r["errors"] and 0.8 * v0 < r["parts"][0]["volume"] < 0.97 * v0, r["errors"])

# ------------------------------------------------------------------ hole
plate = [sk("S", "Top", rect(0, 0, 60, 40)), ex("E", [at("S", 30, 20)], depth=20)]
V0 = 48000
P2 = sk("H", face("E.0", [30, 20, 20], [0, 0, 1]), point(15, 20), point(45, 20))
hole = lambda **k: dict({"id": "X", "type": "hole", "locations": [pt("H", 0)], "style": "simple", "sizing": "custom", "diameter": 6,
                         "endType": "blind", "depth": 10}, **k)
tip = lambda d, a=118: pi * (d / 2) ** 2 * (d / 2 / tan(a / 2)) / 3
volume("hole, drill tip", plate + [P2, hole()], V0 - pi * 90 - tip(6))
volume("hole, flat bottom", plate + [P2, hole(flatBottom=True)], V0 - pi * 90)
volume("hole through, two points", plate + [P2, hole(locations=[pt("H", 0), pt("H", 1)], endType="throughAll")], V0 - 2 * pi * 180)
volume("clearance hole M5", plate + [P2, hole(sizing="clearance", size="M5", endType="throughAll")], V0 - pi * 2.75 ** 2 * 20)
volume("clearance hole M5 close", plate + [P2, hole(sizing="clearance", size="M5", fit="close", endType="throughAll")], V0 - pi * 2.65 ** 2 * 20)
volume("tapped hole M6", plate + [P2, hole(sizing="tapped", size="M6", depth=12)], V0 - pi * 6.25 * 12 - tip(5))
volume("counterbore M5", plate + [P2, hole(style="counterbore", sizing="clearance", size="M5", endType="throughAll")],
       V0 - pi * 25 * 5.4 - pi * 2.75 ** 2 * 14.6)
volume("own counterbore", plate + [P2, hole(style="counterbore", sizing="clearance", size="M5", endType="throughAll", customHead=True, cbDiameter=12, cbDepth=3)],
       V0 - pi * 36 * 3 - pi * 2.75 ** 2 * 17)
h = 11.2 / 2 - 2.75
volume("countersink M5", plate + [P2, hole(style="countersink", sizing="clearance", size="M5", endType="throughAll")],
       V0 - pi * h * (5.6 ** 2 + 5.6 * 2.75 + 2.75 ** 2) / 3 - pi * 2.75 ** 2 * (20 - h))
volume("hole from a plane above starts at the part", plate + [off("P", 50), sk("H", {"kind": "datum", "id": "P"}, point(15, 20)), hole(flatBottom=True)], V0 - pi * 90)
volume("hole from a sketch under the part turns to it", plate + [sk("H", "Top", point(15, 20)), hole(flatBottom=True)], V0 - pi * 90)
volume("holes at sketch circles", plate + [sk("H", face("E.0", [30, 20, 20], [0, 0, 1]), circ(15, 20, 1)), hole(locations=[cv("H", 0)], flatBottom=True)], V0 - pi * 90)
volume("hole up to next in a hollow box", hollow + [sk("H", face("E.0", [20, 20, 20], [0, 0, 1]), point(20, 20)), hole(endType="upToNext")], hv - pi * 9 * 4)
r = build(*plate, sk("H", face("E.0", [30, 20, 20], [0, 0, 1]), point(15, 20), point(90, 20)), hole(locations=[pt("H", 0), pt("H", 1)]))
check("a hole that misses is a note", not r["errors"] and "1 of 2" in str(r["notes"]), (r["errors"], r["notes"]))
fails("only a miss", plate + [sk("H", face("E.0", [30, 20, 20], [0, 0, 1]), point(90, 20)), hole()], "misses the part")
fails("counterbore smaller than the hole", plate + [P2, hole(style="counterbore", cbDiameter=5, cbDepth=3)], "wider")
tall = [sk("T", "Front", circ(0, 30, 10)), ex("C", [at("T", 0, 0, 30)], depth=40, endType="symmetric"), off("P", 60), sk("H", {"kind": "datum", "id": "P"}, point(0, 0))]
r = build(*tall, hole(endType="throughAll"))
check("hole across a round bar", not r["errors"] and len(r["parts"]) == 1 and len(r["parts"][0]["faces"]) == 4, r["errors"])

# ------------------------------------------------------------------ draft
B = [sk("S", "Top", rect(0, 0, 40, 40)), ex("E", [at("S", 20, 20)], depth=20)]
sides = [face("E.0", [20, 0, 10], [0, -1, 0]), face("E.0", [20, 40, 10], [0, 1, 0]), face("E.0", [0, 20, 10], [-1, 0, 0]), face("E.0", [40, 20, 10], [1, 0, 0])]
bottom, topf = face("E.0", [20, 20, 0], [0, 0, -1]), face("E.0", [20, 20, 20], [0, 0, 1])
top_pl = {"kind": "plane", "name": "Top"}
draft = lambda faces, neutral, **k: dict({"id": "D", "type": "draft", "faces": faces, "neutral": neutral, "angle": 5}, **k)
t5 = tan(5)
volume("draft one side", B + [draft(sides[:1], top_pl)], 32000 - 40 * 0.5 * 20 * 20 * t5, faces=6)
volume("draft all sides in", B + [draft(sides, top_pl)], prism(40, 40, 20, t5), faces=6)
volume("draft all sides out", B + [draft(sides, top_pl, flip=True)], prism(40, 40, 20, -t5), faces=6)
volume("draft about the top face", B + [draft(sides, topf)], prism(40, 40, 20, -t5), faces=6)
volume("draft about a middle plane", B + [off("P", 10), draft(sides, {"kind": "plane", "datum": "P"})], prism(40, 40, 10, t5) + prism(40, 40, 10, -t5), faces=6)
r = volume("drafted twice stays at the angle", B + [draft(sides[:1], top_pl), dict(draft([face("E.0", [20, 0.9, 10], [0, -1, 0.087])], top_pl), id="D2")],
           32000 - 40 * 0.5 * 400 * t5)
F = {"id": "F", "type": "fillet", "edges": [edge("E.0", [x, y, 10]) for x in (0, 40) for y in (0, 40)], "radius": 5}
rnd = lambda s, rr, z: (s - 2 * z) ** 2 - (4 - pi) * (rr - z) ** 2
simpson = lambda g, h: h / 6 * (g(0) + 4 * g(h / 2) + g(h))
volume("round corners lean with the walls", B + [F, draft(sides[:1], top_pl, angle=3)], simpson(lambda z: rnd(40, 5, z * tan(3)), 20), faces=10)
volume("round corners, outwards", B + [F, draft(sides[:1], top_pl, angle=3, flip=True)], simpson(lambda z: rnd(40, 5, -z * tan(3)), 20), faces=10)
drill = [sk("K", topf, circ(20, 20, 6)), ex("X", [at("K", 20, 20, 20)], op="remove", flip=True, endType="throughAll")]
wall = face("E.0", [20, 20, 10], None)
volume("draft the wall of a hole", B + drill + [draft([wall], top_pl)], 32000 - pi * simpson(lambda z: (6 + z * t5) ** 2, 20), faces=7)
boss = B + [sk("K", topf, rect(10, 10, 30, 30)), ex("X", [at("K", 20, 20, 20)], op="add", depth=15)]
bs = [face("E.0", c, n) for c, n in (([20, 10, 27.5], [0, -1, 0]), ([20, 30, 27.5], [0, 1, 0]), ([10, 20, 27.5], [-1, 0, 0]), ([30, 20, 27.5], [1, 0, 0]))]
volume("draft a boss on a plate", boss + [draft(bs, face("E.0", [20, 20, 20], [0, 0, 1]))], 32000 + prism(20, 20, 15, t5), faces=11)
hexa = [sk("S", "Top", *[line(20 * math.cos(pi / 3 * i), 20 * math.sin(pi / 3 * i), 20 * math.cos(pi / 3 * (i + 1)), 20 * math.sin(pi / 3 * (i + 1))) for i in range(6)]),
        ex("E", [at("S", 0, 0)], depth=20)]
ap = 20 * math.cos(pi / 6)
hexf = [face("E.0", [ap * math.cos(pi / 3 * (i + .5)), ap * math.sin(pi / 3 * (i + .5)), 10], [math.cos(pi / 3 * (i + .5)), math.sin(pi / 3 * (i + .5)), 0]) for i in range(6)]
volume("draft a hexagon", hexa + [draft(hexf, top_pl)], simpson(lambda z: 2 * math.sqrt(3) * (ap - z * t5) ** 2, 20), faces=8)
one = simpson(lambda z: 2 * math.sqrt(3) * ap ** 2 - (20 * z * t5 + (z * t5) ** 2 * tan(30)), 20)
volume("draft one side of a hexagon", hexa + [draft(hexf[:1], top_pl)], one, faces=8)
fails("draft the top face", B + [draft([topf], top_pl)], "pick the side faces")
fails("draft without a plane", B + [draft(sides, None)], "neutral plane")

# ------------------------------------------------------------------ rib
L = [sk("S", "Front", line(0, 0, 40, 0), line(40, 0, 40, 5), line(40, 5, 5, 5), line(5, 5, 5, 40), line(5, 40, 0, 40), line(0, 40, 0, 0)),
     ex("E", [at("S", 3, 0, 3)], depth=30, endType="symmetric")]
LV = (40 * 5 + 35 * 5) * 30
rib = lambda refs, **k: dict({"id": "X", "type": "rib", "profile": refs, "thickness": 4, "direction": "sketch"}, **k)
G = sk("G", "Front", line(5, 25, 25, 5))
volume("rib in a corner", L + [G, rib([cv("G", 0)])], LV + 200 * 4)
volume("rib, either direction finds the corner", L + [G, rib([cv("G", 0)], flip=True)], LV + 200 * 4)
volume("short rib profile runs on to the walls", L + [sk("G", "Front", line(10, 20, 20, 10)), rib([cv("G", 0)])], LV + 200 * 4)
bent = sk("G", "Front", line(5, 25, 15, 20), line(15, 20, 25, 5))
volume("bent rib", L + [bent, rib([cv("G", 0), cv("G", 1)])], LV + 4 * (10 * 17.5 + 10 * 7.5))
fails("rib with nothing to meet", L + [sk("G", "Front", line(50, 50, 60, 50)), rib([cv("G", 0)])], "close off")
tray = [sk("S", "Top", rect(0, 0, 40, 40)), ex("E", [at("S", 20, 20)], depth=20), {"id": "H", "type": "shell", "faces": [topf], "thickness": 4}]
TV = 32000 - 32 * 32 * 16
web = [off("P", 15), sk("G", {"kind": "datum", "id": "P"}, line(10, 20, 30, 20), line(20, 10, 20, 30))]
volume("web across a tray", tray + web + [rib([cv("G", 0)], direction="normal")], TV + 32 * 4 * 11)
volume("crossing webs", tray + web + [rib([cv("G", 0), cv("G", 1)], direction="normal")], TV + (2 * 32 * 4 - 16) * 11)

# ------------------------------------------------------------------ variable-radius fillet
vf = lambda e, a, b, **k: dict({"id": "V", "type": "fillet", "edges": e, "variable": True, "radius": a, "radius2": b}, **k)
r = build(*B, vf([edge("E.0", [20, 0, 20])], 2, 6))
v = 32000 - r["parts"][0]["volume"]
ends = lambda r, x: sorted(round(c["p"][2], 2) for e in r["parts"][0]["edges"] for c in [{"p": e["p"][:3]}, {"p": e["p"][-3:]}] if abs(c["p"][0] - x) < 1e-3 and abs(c["p"][1]) < 1e-3)
k = (1 - pi / 4) * 40
check("variable fillet takes between the two radii", not r["errors"] and k * 4 < v < k * 36, (v, r["errors"]))
check("start radius at the low end, end radius at the other", 18.0 in ends(r, 0) and 14.0 in ends(r, 40), (ends(r, 0), ends(r, 40)))
r = build(*B, vf([edge("E.0", [20, 0, 20])], 2, 6, flip=True))
check("swapped ends", 14.0 in ends(r, 0) and 18.0 in ends(r, 40), (ends(r, 0), ends(r, 40)))
r = build(*B, vf([edge("E.0", [20, 0, 20]), edge("E.0", [20, 40, 20]), edge("E.0", [20, 0, 0])], 2, 5))
check("three variable edges", not r["errors"], r["errors"])
volume("equal radii match a plain fillet", B + [vf([edge("E.0", [20, 0, 20])], 3, 3)], 32000 - (1 - pi / 4) * 9 * 40)
fails("variable fillet too large", B + [vf([edge("E.0", [20, 0, 20])], 2, 60)], "too large")

print("%d failed" % len(FAIL) if FAIL else "all part tool checks passed")
sys.exit(1 if FAIL else 0)
