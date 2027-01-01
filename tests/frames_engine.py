# Engine check for the Frames plugin (beams from standard profiles): run with FreeCAD's python.
import math
import os
import sys
import time
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import plugins  # noqa: E402
import regen  # noqa: E402
plugins.load_all(ROOT)
assert plugins.PLUGINS["frames"].loaded, plugins.PLUGINS["frames"].status_text()
from groma_plugin_frames import cutlist, profiles  # noqa: E402

FAIL = []


def check(name, ok, info=""):
    print("ok  " if ok else "FAIL", name, "" if ok else info)
    if not ok:
        FAIL.append(name)


def near(a, b, tol=0.01):
    return abs(a - b) <= tol


def sk(sid, plane, *lines):
    ents = []
    for i, ln in enumerate(lines):
        if isinstance(ln, dict):
            ents.append(dict(ln, id="%s%d" % (sid, i)))
        else:
            ents.append({"id": "%s%d" % (sid, i), "type": "line", "a": ln[0], "b": ln[1]})
    return {"id": sid, "type": "sketch", "plane": plane, "entities": ents}


def L(sid, *ns):
    return [{"kind": "skline", "sketch": sid, "entity": "%s%d" % (sid, n)} for n in ns]


def frame(path, fid="F", **kw):
    return dict({"id": fid, "type": "beamFrame", "path": path}, **kw)


def run(name, feats, error=None):
    t = time.time()
    r = regen.regenerate(feats)
    print("== %s (%.2f s) %s %s" % (name, time.time() - t, r["errors"] or "", r["notes"] or ""))
    if error:
        check(name + ": says what is wrong", any(error in e for e in r["errors"].values()), r["errors"])
    else:
        check(name + ": builds", not r["errors"], r["errors"])
    return r


def beams(r):
    return [p["info"]["beam"] for p in r["parts"] if p.get("info")]


def volumes_apart(feats, want=0.0):
    """do the parts overlap anywhere? (sum of the pairs' common volume)"""
    st = regen.Studio(feats).run()
    s = [st.parts[p] for p in st.part_order]
    return sum(a.common(b).Volume for i, a in enumerate(s) for b in s[i + 1:] if a.BoundBox.intersect(b.BoundBox))


def area(size, kind="shs"):
    return profiles.area(profiles.resolve({"kind": kind, "size": size})["loops"])


RECT = sk("S", "Top", ((0, 0), (600, 0)), ((600, 0), (600, 400)), ((600, 400), (0, 400)), ((0, 400), (0, 0)))

# ---- a mitred rectangle
f = [RECT, frame(L("S", 0, 1, 2, 3))]
r = run("mitred rectangle", f)
b = beams(r)
check("four beams", len(b) == 4)
check("lengths are to the outside corners", [round(x["length"], 3) for x in b] == [640, 440, 640, 440], [x["length"] for x in b])
check("45 degrees at both ends", all(x["angles"] == [45, 45] for x in b), b)
check("volume is the profile along the middle line", near(sum(p["volume"] for p in r["parts"]), 2000 * area("40x40x3"), 1), sum(p["volume"] for p in r["parts"]))
check("weight", near(b[0]["mass"], 0.6 * b[0]["kgPerM"], 0.001), b[0])
check("nothing overlaps", volumes_apart(f) < 0.01)
bb = [min(p["bbox"][i] for p in r["parts"]) for i in range(3)] + [max(p["bbox"][i] for p in r["parts"]) for i in range(3, 6)]
check("outside size", all(near(x, y) for x, y in zip(bb, (-20, -20, -20, 620, 420, 20))), bb)
c = cutlist.make([{"name": p["defaultName"], "beam": p["info"]["beam"], "now": p["volume"]} for p in r["parts"]])
check("cut list: two kinds of piece, two of each", [(x["length"], x["qty"], x["ends"]) for x in c["rows"]] == [(640, 2, ["45°", "45°"]), (440, 2, ["45°", "45°"])], c["rows"])

# ---- one runs past the other, with a gap for the weld
for mode, want in (("butt", [640, 358, 640, 358]), ("buttAlt", [558, 440, 558, 440])):
    f = [RECT, frame(L("S", 0, 1, 2, 3), corner=mode, gap=1)]
    b = beams(run(mode, f))
    check(mode + ": lengths", [round(x["length"], 2) for x in b] == want, [x["length"] for x in b])
    check(mode + ": square cuts", all(x["angles"] == [0, 0] for x in b), b)
b = beams(run("one corner changed", [RECT, frame(L("S", 0, 1, 2, 3), cornerEdits=[{"p": [600, 0, 0], "type": "run", "d": [0, 1, 0]}])]))
check("one corner changed: the others stay mitred", [x["length"] for x in b] == [600, 440, 640, 440] and b[0]["angles"] == [45, 0], [(x["length"], x["angles"]) for x in b])
b = beams(run("left square", [RECT, frame(L("S", 0, 1, 2, 3), corner="none")]))
check("left square: lengths as drawn", [x["length"] for x in b] == [600, 400, 600, 400])

# ---- every profile makes valid mitred corners that meet exactly
TRI = sk("S", "Top", ((0, 0), (900, 0)), ((900, 0), (300, 700)), ((300, 700), (0, 0)))
for kind, (label, _, _, size, _, _) in profiles.KINDS.items():
    if kind == "sketch":
        continue
    for anchor, turn, mirror in (("mc", 0, False), ("bl", 90, True), ("tr", 30, False)):
        f = [TRI, frame(L("S", 0, 1, 2), kind=kind, size=size, anchor=anchor, angle=turn, mirror=mirror)]
        r = regen.regenerate(f)
        st = regen.Studio(f).run()
        ok = not r["errors"] and len(st.parts) == 3 and all(s.isValid() and len(s.Solids) == 1 for s in st.parts.values())
        check("%s %s, %s, %d deg%s: valid" % (label, size, anchor, turn, ", mirrored" if mirror else ""), ok, r["errors"])
        if not ok:
            continue
        ps = list(st.parts.values())
        # the two cut faces of a corner are the same face: then they share its whole area
        cut = [[fc for fc in s.Faces if fc.Surface.TypeId == "Part::GeomPlane" and abs(fc.normalAt(0, 0).z) < 1e-6
                and not any(abs(fc.normalAt(0, 0).dot(regen.V(*d))) < 1e-6 for d in [((900, 0, 0), (-600, 700, 0), (300, 700, 0))[i]])] for i, s in enumerate(ps)]
        bad = []
        for i in range(3):
            k = (i + 1) % 3
            shared = max((a.common(b).Area / max(a.Area, b.Area) for a in cut[i] for b in cut[k] if a.BoundBox.intersect(b.BoundBox)), default=0)
            if shared < 0.999:
                bad.append(round(shared, 4))
        check("   its corners match", not bad, bad)
        check("   nothing overlaps", volumes_apart(f) < 0.5, volumes_apart(f))

# ---- a table: legs under a mitred top, and legs that run up instead
top = sk("T", "Top", ((0, 0), (800, 0)), ((800, 0), (800, 500)), ((800, 500), (0, 500)), ((0, 500), (0, 0)))
legs = [sk("A", "Front", ((0, 0), (0, -700)), ((800, 0), (800, -700)))]
plane2 = {"id": "P2", "type": "plane", "planeType": "offset", "ref": "Front", "offset": -500}
legs2 = dict(sk("B", "Front", ((0, 0), (0, -700)), ((800, 0), (800, -700))), plane={"kind": "datum", "id": "P2"})
table = [top, legs[0], plane2, legs2]
path = L("T", 0, 1, 2, 3) + L("A", 0, 1) + L("B", 0, 1)
r = run("table", table + [frame(path)])
b = beams(r)
check("table: top mitred, legs end under it", [x["length"] for x in b] == [840, 540, 840, 540] + [680] * 4, [x["length"] for x in b])
check("table: nothing overlaps", volumes_apart(table + [frame(path)]) < 0.01)
r = run("table, legs run up", table + [frame(path, many="upright")])
b = beams(r)
check("legs run to the top, rails between them", [x["length"] for x in b] == [760, 460, 760, 460] + [720] * 4, [x["length"] for x in b])
check("legs run up: nothing overlaps", volumes_apart(table + [frame(path, many="upright")]) < 0.01)
r = run("table of round tube", table + [frame(path, kind="chs", size="42.4x3")])
b = beams(r)
check("round: legs are shaped to fit", all(x["angles"][0] is None or x["angles"][1] is None for x in b[4:]), b[4:])
check("round: nothing overlaps", volumes_apart(table + [frame(path, kind="chs", size="42.4x3")]) < 0.5)

# ---- a beam that ends along another one, square and at an angle
TEE = sk("S", "Top", ((0, 0), (600, 0)), ((300, 0), (300, 300)), ((100, 0), (300, 200)))
b = beams(run("ends on a beam", [TEE, frame(L("S", 0, 1))]))
check("ends on the face of the other", [x["length"] for x in b] == [600, 280], [x["length"] for x in b])
b = beams(run("angled end", [TEE, frame(L("S", 0, 2))]))
check("angled end: 45 degrees", b[1]["angles"] == [45, 0], b[1])
f = [TEE, frame(L("S", 0, 1), kind="chs", size="42.4x3")]
r = run("round on round", f)
b = beams(r)
# the longest line of the tube reaches the height where the tubes' sides are level: R - sqrt(R^2 - R^2) = the middle
check("round on round: shaped, and as long as its longest side", b[1]["angles"] == [None, 0] and near(b[1]["length"], 300, 0.05), b[1])
check("round on round: nothing overlaps", volumes_apart(f) < 0.5)
b = beams(run("round, flat ends asked for", [TEE, frame(L("S", 0, 1), kind="chs", size="42.4x3", fit="flat")]))
check("flat end on round tube", near(b[1]["length"], 300 - 21.2, 0.01), b[1])
f = [TEE, frame(L("S", 0, 1), kind="ibeam", size="IPE 100", fit="shaped")]
run("I-beam shaped to fit", f)
check("I-beam shaped: nothing overlaps", volumes_apart(f) < 0.5)

# ---- bent beams
U = sk("S", "Front", ((0, 300), (0, 50)), {"type": "arc", "c": [50, 50], "r": 50, "a0": math.pi, "a1": 1.5 * math.pi}, ((50, 0), (400, 0)), ((400, 0), (400, 300)))
path = [{"kind": "skline" if i != 1 else "skcurve", "sketch": "S", "entity": "S%d" % i} for i in range(4)]
r = run("bent tube", [U, frame(path, kind="chs", size="26.9x2")])
b = beams(r)
check("line, arc and line are one beam", len(b) == 2 and b[0]["bent"], len(b))
check("bent: length along the middle", near(b[0]["length"], 250 + 25 * math.pi + 350 + 13.45, 0.1), b[0]["length"])
check("bent: volume", near(r["parts"][0]["volume"], (250 + 25 * math.pi + 350) * area("26.9x2", "chs"), 60), (r["parts"][0]["volume"], (250 + 25 * math.pi + 350) * area("26.9x2", "chs")))
run("bent rectangular tube", [U, frame(path, kind="rhs", size="40x20x2")])

# ---- against parts made before, edges of a solid, a profile of one's own
block = {"id": "X", "type": "extrude", "regions": [{"kind": "region", "sketch": "Q", "c": [300, 0, 0]}], "depth": 60, "op": "new"}
Q = sk("Q", "Top", {"type": "rect", "p1": [200, -20], "p2": [400, 20]})
up = sk("S", "Front", ((300, 30), (300, 400)))
r = run("trimmed to a block", [Q, block, up, frame(L("S", 0), trimTo=[{"kind": "part", "part": "X.0"}])])
b = beams(r)
check("ends on top of the block", near(b[0]["length"], 340), b[0])
first = frame(L("S", 0), fid="F1", kind="tslot", size="40x40 slot 8")
second = frame(L("S", 1), fid="F2", kind="tslot", size="20x20 slot 6", trimTo=[{"kind": "part", "part": "%s"}])
pid = regen.regenerate([TEE, first])["parts"][0]["id"]
second["trimTo"][0]["part"] = pid
b = beams(run("slot profile on slot profile", [TEE, first, second]))
check("ends on its outside, not in the slot", near(b[1]["length"], 280), b[1])
rails = frame(L("S", 0, 1, 2, 3), fid="F1", size="50x50x3")
ids = [p["id"] for p in regen.regenerate([RECT, rails])["parts"]]
leg = sk("A", "Front", ((0, 0), (0, -600)))
b = beams(run("leg under a mitred corner of another frame", [RECT, leg, rails, frame(L("A", 0), fid="F2", trimTo=[{"kind": "part", "part": p} for p in ids])]))
check("its end is flat", near(b[-1]["length"], 575) and b[-1]["angles"] == [0, 0], b[-1])
Q2 = sk("Q", "Top", {"type": "rect", "p1": [0, 0], "p2": [500, 300]})
box = dict(block, regions=[{"kind": "region", "sketch": "Q", "c": [250, 150, 0]}], depth=400)
r0 = regen.regenerate([Q2, box])
edges = [{"kind": "edge", "part": "X.0", "c": e["c"]} for e in r0["parts"][0]["edges"]]
t0 = time.time()
r = run("the twelve edges of a box", [Q2, box, frame(edges, size="30x30x2")])
b = beams(r)
check("twelve beams", len(b) == 12 and sorted(x["length"] for x in b) == [330] * 4 + [370] * 4 + [530] * 4, sorted(x["length"] for x in b))
own = sk("O", "Top", {"type": "rect", "p1": [0, 0], "p2": [30, 10]}, {"type": "circle", "c": [15, 5], "r": 3})
b = beams(run("own profile", [RECT, own, frame(L("S", 0, 1), kind="sketch", profile={"kind": "region", "sketch": "O", "c": [15, 5, 0]}, profileName="Strip")]))
check("own profile: name and weight", b[0]["profile"] == "Strip" and near(b[0]["kgPerM"], (300 - 9 * math.pi) * 7.85e-3, 1e-3), b[0])

# ---- what is known about a beam goes along with copies, and through later features
f = [TEE, frame(L("S", 0))]
pid = regen.regenerate(f)["parts"][0]["id"]
pat = {"id": "LP", "type": "linearPattern", "parts": [{"kind": "part", "part": pid}], "direction": {"kind": "axis", "d": [0, 1, 0]}, "distance": 100, "count": 3}
r = run("copies", f + [pat])
c = cutlist.make([{"name": p["defaultName"], "beam": p["info"]["beam"], "now": p["volume"]} for p in r["parts"] if p.get("info")])
check("copies are in the cut list", len(c["rows"]) == 1 and c["rows"][0]["qty"] == 3, c["rows"])

# ---- part ids stay when other lines go, and problems are said in words
one = {p["id"] for p in regen.regenerate([RECT, frame(L("S", 0, 1, 2, 3))])["parts"]}
two = {p["id"] for p in regen.regenerate([RECT, frame(L("S", 1, 2, 3))])["parts"]}
check("a beam keeps its id when another one is taken away", two < one, (one, two))
run("too short", [sk("S", "Top", ((0, 0), (20, 0)), ((20, 0), (20, 300)), ((0, 0), (0, 300))), frame(L("S", 0, 1, 2), corner="buttAlt", size="60x60x3")], error="too short")
run("same line twice", [sk("S", "Top", ((0, 0), (200, 0)), ((0, 0), (300, 0))), frame(L("S", 0, 1))], error="on top of each other")
run("wall too thick", [RECT, frame(L("S", 0), size="custom", b=20, t=12)], error="too thick")
run("sharp corner", [sk("S", "Top", ((0, 0), (600, 0)), ((0, 0), (600, 20))), frame(L("S", 0, 1))], error="too sharp")
r = run("crossing beams", [sk("S", "Top", ((0, 0), (600, 0)), ((300, -200), (300, 200))), frame(L("S", 0, 1))])
check("crossing beams are pointed out", "cross" in " ".join(r["notes"].values()), r["notes"])

# ---- a big one: 10 x 10 bays
lines = [((i * 500, j * 500), ((i + 1) * 500, j * 500)) for i in range(10) for j in range(11)] + [((i * 500, j * 500), (i * 500, (j + 1) * 500)) for i in range(11) for j in range(10)]
t0 = time.time()
r = run("220 beams", [sk("S", "Top", *lines), frame(L("S", *range(len(lines))))])
check("220 beams in reasonable time", len(beams(r)) == 220 and time.time() - t0 < 60, time.time() - t0)

print("\n%d failed: %s" % (len(FAIL), FAIL) if FAIL else "\nall passed")
sys.exit(1 if FAIL else 0)
