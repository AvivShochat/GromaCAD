"""Every field of a feature that the window lets refer to a neighbour in the assembly (FIELDS in ui/js/fits.js) builds with one.
Run with FreeCAD's Python: PYTHONPATH=<freecad>/lib <freecad>/bin/python tests/fits_fields_engine.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD  # noqa: F401,E402
import incontext  # noqa: E402
import regen  # noqa: E402

N = "A1^I2"
UP = [1, 0, 0, -20, 0, 1, 0, -10, 0, 0, 1, 40]            # the lid floats 40 above, shifted
rect = lambda x, y, w, h: [{"id": "r%d" % i, "type": "line", "a": a, "b": b} for i, (a, b) in enumerate([
    ([x, y], [x + w, y]), ([x + w, y], [x + w, y + h]), ([x + w, y + h], [x, y + h]), ([x, y + h], [x, y])])]
circ = lambda x, y, r: [{"id": "o", "type": "circle", "c": [x, y], "r": r}]
box = lambda i, w, h, d: [{"id": i + "s", "type": "sketch", "name": "s", "plane": "Top", "entities": rect(0, 0, w, h)},
                          {"id": i, "type": "extrude", "name": "e", "op": "new", "endType": "blind", "depth": d, "regions": [{"kind": "region", "sketch": i + "s", "c": [w / 2, h / 2, 0], "a": w * h}]}]
bore_in = lambda i, x, y, r, d: [{"id": i + "s", "type": "sketch", "name": "h", "plane": "Top", "entities": circ(x, y, r)},
                                 {"id": i, "type": "extrude", "name": "h", "op": "remove", "endType": "blind", "depth": d, "regions": [{"kind": "region", "sketch": i + "s", "c": [x, y, 0], "a": 3.14159 * r * r}]}]
lid = box("L", 80, 60, 10) + bore_in("H", 40, 30, 6, 10)
base = box("B", 40, 40, 10) + bore_in("C", 10, 10, 3, 10)
doc = {"tabs": [{"id": "T1", "type": "partStudio", "features": base, "fits": [{"id": "A1", "asm": "S", "inst": "I1", "poses": {"I2": UP}, "parts": {}}]},
                {"id": "T2", "type": "partStudio", "features": lid},
                {"id": "S", "type": "assembly", "instances": [{"id": "I1", "studio": "T1", "part": "B.0"}, {"id": "I2", "studio": "T2", "part": "L.0", "name": "Lid"}]}]}
face = lambda p, c, n, planar=True: {"kind": "face", "part": p, "c": c, "n": n, "planar": planar}
edge = lambda p, c: {"kind": "edge", "part": p, "c": c}
under, side = face(N, [20, 20, 40], [0, 0, -1]), face(N, [-20, 20, 45], [-1, 0, 0])
long_edge, hole = edge(N, [20, -10, 40]), edge(N, [14, 20, 40])
bore = face(N, [20, 20, 45], [1, 0, 0], False)
mine = {"kind": "part", "part": "B.0"}
own_top, own_side = face("B.0", [20, 20, 10], [0, 0, 1]), face("B.0", [40, 20, 5], [1, 0, 0])
region = {"kind": "region", "sketch": "Bs", "c": [20, 20, 0], "a": 1600}
pat = {"what": "part", "parts": [mine], "features": [], "op": "new", "count": 3, "distance": 50}
CASES = [
    ("sketch", "planeRef", {"plane": {k: under[k] for k in ("kind", "part", "c", "n")}, "entities": circ(0, 0, 4)}),
    ("extrude", "regions", {"op": "new", "endType": "blind", "depth": 5, "regions": [under]}),
    ("extrude", "direction", {"bodyType": "surface", "endType": "blind", "depth": 5, "regions": [region], "direction": edge(N, [-20, -10, 45])}),
    ("extrude", "endRef", {"op": "new", "endType": "upToFace", "depth": 5, "regions": [region], "endRef": under}),
    ("extrude", "endRef2", {"op": "new", "endType": "blind", "depth": 5, "regions": [region], "flip": True, "second": True, "endType2": "upToFace", "endRef2": under}),
    ("plane", "ref", {"ref": under, "offset": 3}),
    ("plane", "ref2", {"planeType": "midPlane", "ref": own_top, "ref2": under}),
    ("plane", "point", {"planeType": "planePoint", "ref": {"kind": "plane", "name": "Top"}, "point": {"kind": "vertex", "part": N, "p": [-20, -10, 40]}}),
    ("plane", "line", {"planeType": "lineAngle", "line": long_edge, "angle": 20}),
    ("plane", "points", {"planeType": "threePoint", "points": [hole, {"kind": "vertex", "part": N, "p": [-20, -10, 50]}, {"kind": "vertex", "part": N, "p": [60, 50, 50]}]}),
    ("mirror", "plane", {"mirrorType": "part", "parts": [mine], "features": [], "plane": under, "op": "new"}),
    ("linearPattern", "direction", dict(pat, direction=long_edge)),
    ("linearPattern", "direction2", dict(pat, direction=long_edge, second=True, direction2=edge(N, [-20, -10, 45]), distance2=20, count2=2)),
    ("circularPattern", "axis", dict(pat, axis=bore, angle=360, count=4)),
    ("curvePattern", "path", dict(pat, path=[long_edge], spacing="equal", orient="follow")),
    ("fillPattern", "area", dict(pat, what="feature", parts=[], features=[{"kind": "feature", "id": "C"}], area=under, layout="square", distance=12, margin=0, angle=0)),
    ("transform", "direction", {"transformType": "translate", "parts": [mine], "direction": long_edge, "distance": 5}),
    ("transform", "axis", {"transformType": "rotate", "parts": [mine], "axis": bore, "angle": 30}),
    ("draft", "neutral", {"neutral": under, "faces": [own_side], "angle": 3}),
    ("hole", "locations", {"style": "simple", "diameter": 5, "locations": [hole], "endType": "throughAll", "depth": 10, "mergeAll": True}),
    ("helix", "base", {"base": bore, "pitch": 3, "turns": 4, "height": 12, "helixType": "pitchTurns"}),
    ("curvePoints", "points", {"curveKind": "smooth", "points": [hole, {"kind": "vertex", "part": N, "p": [-20, -10, 40]}, {"kind": "vertex", "part": "B.0", "p": [0, 0, 10]}]}),
    ("projectCurve", "curves", {"mode": "face", "curves": [hole], "faces": [own_top], "direction": {"kind": "plane", "name": "Top"}}),
    ("projectCurve", "faces", {"mode": "face", "curves": [edge("B.0", [20, 0, 10])], "faces": [under], "direction": {"kind": "plane", "name": "Top"}}),
    ("intersectCurve", "a", {"a": under, "b": {"kind": "plane", "name": "Right"}}),
    ("sweep", "path", {"op": "new", "regions": [region], "path": [edge(N, [-20, -10, 45])]}),
    ("loft", "profiles", {"op": "new", "profiles": [own_top, side], "guides": []}),
    ("split", "tool", {"parts": [mine], "tool": face(N, [20, 20, 5], [0, 0, -1])}),
    ("offsetSurface", "surfaces", {"surfaces": [under], "distance": 2}),
    ("thicken", "surfaces", {"op": "new", "surfaces": [under], "thickness": 2}),
    ("fillSurface", "edges", {"edges": [hole]}),
    ("moveFace", "direction", {"moveType": "translate", "faces": [own_side], "distance": 4, "direction": long_edge}),
    ("moveFace", "axis", {"moveType": "rotate", "faces": [face("B.0", [10, 10, 5], [1, 0, 0], False)], "axis": edge(N, [-20, -10, 45]), "angle": 2}),
]
bad = 0
for typ, key, f in CASES:
    feat = dict(f, id="X", type=typ, name=typ)
    if (typ, key) == ("split", "tool"):        # the lid sits where its underside cuts the part
        doc["tabs"][0]["fits"][0]["poses"]["I2"] = UP[:11] + [5]
    res = regen.Studio(incontext.expand(base + [feat], None, doc)).run()
    doc["tabs"][0]["fits"][0]["poses"]["I2"] = UP
    err = res.errors.get("X")
    print("%s %s.%s%s" % ("FAIL" if err else "ok  ", typ, key, ": " + err if err else ""))
    bad += bool(err)
print("%d failed" % bad if bad else "all passed")
sys.exit(bool(bad))
