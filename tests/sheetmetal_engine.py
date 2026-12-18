# Engine check for sheet metal and foam board features (the Sheet metal plugin): run with FreeCAD's python.
#   ~/Applications/freecad-1.1.4/squashfs-root/usr/bin/python tests/sheetmetal_engine.py
import os, sys, math
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
import regen, plugins
plugins.load_all(ROOT)
assert plugins.PLUGINS["sheetmetal"].loaded, plugins.PLUGINS["sheetmetal"].status_text()
from groma_plugin_sheetmetal import sheetmetal

FAIL = []
def sk(id, plane, ents): return {"id": id, "type": "sketch", "plane": plane, "entities": ents}
R = lambda sid, c: {"kind": "region", "sketch": sid, "c": c}
L = lambda sid, e: {"kind": "skline", "sketch": sid, "entity": e}
def check(name, cond, info=""):
    print(("ok  " if cond else "FAIL"), name, info)
    if not cond: FAIL.append(name)
def run(name, feats, expect_err=False):
    r = regen.regenerate(feats)
    errs = r["errors"]
    print("==", name, "errors:", errs, "notes:", r["notes"])
    for p in r["parts"]:
        print("   part", p["id"], "vol", round(p["volume"], 2), "bbox", [round(x, 2) for x in p["bbox"]], p.get("sheet"))
    if not expect_err: check(name + " no errors", not errs)
    return r
def flat(feats, pid, fmt="json"): return regen.flat_pattern(feats, pid, fmt)

plate = sk("S1", "Top", [{"id": "r1", "type": "rect", "p1": [0, 0], "p2": [100, 60]}])
base = {"id": "B1", "type": "sheetBase", "regions": [R("S1", [50, 30, 0])], "thickness": 1, "radius": 1, "kFactor": 0.5}
r = run("plate", [plate, base])
check("plate volume", abs(r["parts"][0]["volume"] - 6000) < 1, r["parts"][0]["volume"])
# edge flange on the top edge at y=60 (midpoint at z=1)
fl = {"id": "F1", "type": "sheetFlange", "edges": [{"kind": "edge", "part": "B1.0", "c": [50, 60, 1]}], "length": 20, "angle": 90}
feats = [plate, base, fl]
r = run("edge flange", feats)
bb = r["parts"][0]["bbox"]
check("flange height to outside sharp = 20", abs(bb[5] - bb[2] - 20) < 1e-3, bb)
d = flat(feats, "B1.0")
# flat length = 60 + (20 - (r+t)) + BA ; BA = pi/2*(1 + 0.5*1)
exp = 60 + (20 - 2) + math.pi / 2 * 1.5
check("flat length metal", abs(d["size"][1] - exp) < 1e-3, (d["size"], exp))
check("one bend line", len([m for m in d["marks"] if m["kind"] == "bend"]) == 1)
# flush flange + offsets with reliefs
fl2 = dict(fl, id="F2", edges=[{"kind": "edge", "part": "B1.0", "c": [100, 30, 1]}], position="flush", startOffset=10, endOffset=10, relief="round")
feats2 = feats + [fl2]
r = run("flush flange with relief", feats2)
bb = r["parts"][0]["bbox"]
check("flush keeps outer x = 100", abs(bb[3] - 100) < 1e-3, bb)
d = flat(feats2, "B1.0")
print("   flat", d["size"], len(d["cut"]), "cut items")
# hole through the flat plate and through a bend
hole = sk("S2", "Top", [{"id": "c1", "type": "circle", "c": [30, 30], "r": 5}])
cut = {"id": "X1", "type": "extrude", "regions": [R("S2", [30, 30, 0])], "depth": 50, "endType": "symmetric", "op": "remove"}
feats3 = feats + [hole, cut]
r = run("hole", feats3)
check("hole volume", abs(r["parts"][0]["volume"] - (6000 + 18*100 + math.pi/2*(2*2-1)/2*100*1 - math.pi*25)) < 2, r["parts"][0]["volume"])
d = flat(feats3, "B1.0")
check("hole is in the flat", any(c["type"] == "circle" for c in d["cut"]), [c["type"] for c in d["cut"]])
side = sk("S3", "Front", [{"id": "c1", "type": "circle", "c": [50, 1], "r": 3}])   # through the bend region (y ~ 60..62, z~0..2)
cut2 = {"id": "X2", "type": "extrude", "regions": [R("S3", [50, 0, 1])], "depth": 200, "endType": "symmetric", "op": "remove"}
feats4 = feats + [{"id": "S3", "type": "sketch", "plane": "Right", "entities": [{"id": "c1", "type": "circle", "c": [61.5, 0.5], "r": 2}]},
                  dict(cut2, regions=[R("S3", [0, 61.5, 0.5])])]
r = run("hole across bend", feats4)
d = flat(feats4, "B1.0")
print("   cut items", [c["type"] for c in d["cut"]])
# a hole drilled square through the middle of the bend (direct model call)
import Part, FreeCAD as App
st = regen.Studio(feats).run()
m = st.sheets["B1.0"]
dr = App.Vector(0, 1, -1); dr.normalize()
pt = App.Vector(50, 60 + 1.5 * math.sqrt(0.5), 2 - 1.5 * math.sqrt(0.5))
m2 = sheetmetal.cut(m, Part.makeCylinder(0.8, 10, pt - dr * 5, dr))
d = sheetmetal.flat_data(m2)
holes = [c for c in d["cut"] if c["type"] == "poly" or c["type"] == "line"]
bandarea = sum(f.Area for f in m2["bends"][0]["band"].Faces)
check("bend hole unfolds", abs(bandarea - (100 * m["bends"][0]["ba"] - math.pi * 0.8 ** 2)) < 0.1, (bandarea, 100 * m["bends"][0]["ba"]))
check("bend hole cut in 3D", sheetmetal.build3d(m2).Volume < sheetmetal.build3d(m).Volume - 2)
# a slanted trim across the bend (a swept wing tip): the bent strip in 3D loses the same corner as the flat band
wedge = Part.Face(Part.makePolygon([App.Vector(-10, -10, -10), App.Vector(-10, 130, -10), App.Vector(90, 130, -10), App.Vector(-10, -10, -10)])).extrude(App.Vector(0, 0, 60))
m3 = sheetmetal.cut(m, wedge)
b3 = m3["bends"][0]
full = sheetmetal.bend_solid(m, m["bends"][0]).Volume
check("slanted trim cuts the band", b3["band"].Area < 100 * m["bends"][0]["ba"] - 1, b3["band"].Area)
check("slanted trim cuts the 3D bend", sheetmetal.bend_solid(m3, b3).Volume < full * b3["band"].Area / (100 * m["bends"][0]["ba"]) + 1,
      (sheetmetal.bend_solid(m3, b3).Volume, full))
# the same trim across square foam folds (bfold, vgroove, afold, cfold)
for sty in ("bfold", "vgroove", "afold", "cfold"):
    stf = regen.Studio([plate, dict(base, material="foam", thickness=5, radius=0, foldStyle=sty), dict(fl, length=40, edges=[{"kind": "edge", "part": "B1.0", "c": [50, 60, 5]}])]).run()
    mf = stf.sheets.get("B1.0")
    if mf is None or not mf["bends"]:
        check("foam trim " + sty + " model", False, stf.errors)
        continue
    bf = mf["bends"][0]
    mf3 = sheetmetal.cut(mf, wedge)
    v0 = sheetmetal.build3d(mf).Volume
    v1 = sheetmetal.build3d(mf3).Volume
    full_b = sheetmetal.bend_solid(mf, bf).Volume
    cut_b = sheetmetal.bend_solid(mf3, mf3["bends"][0]).Volume
    check("foam trim " + sty + " cuts the 3D fold", cut_b < full_b * 0.8 if full_b > 1 else True, (cut_b, full_b))
    if sty == "bfold":
        # the fold marks run the full length of what is left of the fold, even when the cut took the end near its origin
        bb3 = mf3["bends"][0]["band"].BoundBox
        mk = [k for k in sheetmetal.flat_data(mf3)["marks"] if k["bend"] == 0]
        span = max(abs(k["a"][0] - k["b"][0]) + abs(k["a"][1] - k["b"][1]) for k in mk) if mk else 0
        check("foam trim marks span the fold", span > max(bb3.XLength, bb3.YLength) - 25, (span, bb3))
    if bf["ba"] > 1e-6:
        check("foam trim " + sty + " cuts the fold band", mf3["bends"][0]["band"].Area < bf["band"].Area - 1, (mf3["bends"][0]["band"].Area, bf["band"].Area))
# then a feature after a hole still works
run("flange after hole", feats3 + [dict(fl, id="F3", edges=[{"kind": "edge", "part": "B1.0", "c": [0, 30, 1]}])])
# open profile: U channel
prof = sk("S4", "Front", [{"id": "l1", "type": "line", "a": [0, 30], "b": [0, 0]}, {"id": "l2", "type": "line", "a": [0, 0], "b": [50, 0]},
                          {"id": "l3", "type": "line", "a": [50, 0], "b": [50, 30]}])
u = {"id": "B2", "type": "sheetBase", "regions": [L("S4", "l1"), L("S4", "l2"), L("S4", "l3")], "depth": 40, "thickness": 2, "radius": 2, "kFactor": 0.4}
r = run("U channel", [prof, u])
bb = r["parts"][0]["bbox"]
check("U outer width", abs((bb[3] - bb[0]) - 52) < 1e-3 or abs((bb[3]-bb[0]) - 50) < 1e-3 or abs((bb[3]-bb[0]) - 54) < 1e-3, bb)
d = flat([prof, u], "B2.0")
print("   U flat", d["size"], d["bends"])
r = run("U channel flipped", [prof, dict(u, flip=True)])
# sketched bend on a flat plate
fold = sk("S5", "Top", [{"id": "l1", "type": "line", "a": [70, -5], "b": [70, 65]}])
sb = {"id": "SB", "type": "sheetBend", "line": L("S5", "l1"), "angle": 90}
feats5 = [plate, base, fold, sb]
r = run("sketched bend", feats5)
d = flat(feats5, "B1.0")
check("sketched bend keeps flat size", abs(d["size"][0] - 100) < 1e-3 and abs(d["size"][1] - 60) < 1e-3, d["size"])
# foam board: B-fold box tray
fplate = sk("S6", "Top", [{"id": "r1", "type": "rect", "p1": [0, 0], "p2": [200, 100]}])
fbase = {"id": "FB", "type": "sheetBase", "regions": [R("S6", [100, 50, 0])], "foam": True, "thickness": 5}
fe = lambda id, c, style: {"id": id, "type": "sheetFlange", "edges": [{"kind": "edge", "part": "FB.0", "c": c}], "length": 50, "angle": 90, "foldStyle": style}
ff = [fplate, fbase, fe("E1", [100, 100, 5], "bfold"), fe("E2", [100, 0, 5], "vgroove"), fe("E3", [0, 50, 5], "afold"), fe("E4", [200, 50, 0], "round")]
r = run("foam tray", ff)
bb = r["parts"][0]["bbox"]
check("foam wall height 50 (up) and 45 below (down, picked on the bottom face)", abs(bb[5] - 50) < 1e-3 and abs(bb[2] + 45) < 1e-3, bb)
d = flat(ff, "FB.0")
print("   foam flat", d["size"], [(b["style"], b["allowance"], b["side"]) for b in d["bends"]])
check("foam flat length = sum of outside dims (110 + 50 + 50)", abs(d["size"][1] - 210) < 1e-3, d["size"])
check("foam flat outline is one closed loop of 12 lines (no seams)", len(d["cut"]) == 12, len(d["cut"]))
print("   marks", sorted({m["kind"] for m in d["marks"]}), "grooves", len(d["grooves"]))
c180 = [fplate, fbase, {"id": "E5", "type": "sheetFlange", "edges": [{"kind": "edge", "part": "FB.0", "c": [100, 100, 5]}], "length": 30, "angle": 180, "foldStyle": "cfold", "lengthType": "tangent"}]
run("foam C-fold", c180)
fp = ff + [{"id": "FP", "type": "flatPattern"}]
r = run("flat pattern feature", fp)
check("flat pattern is flat", abs(r["parts"][0]["bbox"][5] - r["parts"][0]["bbox"][2] - 5) < 1e-3, r["parts"][0]["bbox"])
run("flange after flat pattern fails", fp + [fe("E6", [0, 50, 5], "bfold")], expect_err=True)
out = "/tmp/claude-1000/s/970724690846/scratchpad"
if os.path.isdir(out):
    open(out + "/foam.svg", "w").write(flat(ff, "FB.0", "svg"))
    open(out + "/foam.dxf", "w").write(flat(ff, "FB.0", "dxf"))
    open(out + "/metal.svg", "w").write(flat(feats3, "B1.0", "svg"))
print("FAILED:" if FAIL else "ALL OK", FAIL)
sys.exit(1 if FAIL else 0)
