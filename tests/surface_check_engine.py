"""Engine check for Check surfaces: wall thickness, draft and smoothness of shapes whose answers are known.
Run with FreeCAD's Python:  PYTHONPATH=<FreeCAD>/lib <FreeCAD>/bin/python tests/surface_check_engine.py"""
import math
import os
import sys
import time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import FreeCAD
import Part
import surfacecheck as sc

V = FreeCAD.Vector
FAIL = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else "  (%s)" % (info,)))
    if not ok:
        FAIL.append(name)


near = lambda a, b, tol: a is not None and abs(a - b) <= tol
brief = lambda r: {k: v for k, v in r.items() if k != "mesh"}

# ---- thickness
box = Part.makeBox(40, 30, 20)
r = sc.thickness(box, 0.8)
check("a solid block has no thin walls", not r["walls"] and near(r["thinnest_mm"], 20, 1e-3), brief(r))

cup = box.cut(Part.makeBox(38.8, 28, 20, V(0.6, 1, 2)))          # side walls 0.6 (two) and 1, floor 2
r = sc.thickness(cup, 0.8)
check("a tray's two 0.6 mm walls are found, each once", len(r["walls"]) == 2 and all(near(w["min_mm"], 0.6, 1e-3) for w in r["walls"]), brief(r))
check("  with both sides of the wall", all(near(w["area_mm2"], 2 * 28 * 18, 90) for w in r["walls"]), brief(r))
check("  exactly as thick as asked for is enough", not sc.thickness(cup, 0.6)["walls"], brief(sc.thickness(cup, 0.6)))
check("  a larger minimum finds the 1 mm walls too", near(sc.thickness(cup, 1.2)["thin_area_mm2"], 2 * 2 * 30 * 18 + 2 * 2 * 40 * 18, 300), brief(sc.thickness(cup, 1.2)))

tube = Part.makeCylinder(150, 100).cut(Part.makeCylinder(148.8, 100))
r = sc.thickness(tube, 1.2)
check("a wide 1.2 mm tube passes 1.2", not r["walls"] and near(r["thinnest_mm"], 1.2, 0.06), brief(r))
check("  and fails 1.3", len(sc.thickness(tube, 1.3)["walls"]) == 1, brief(sc.thickness(tube, 1.3)))

lean = Part.makeLoft([Part.makePolygon([V(x, y, z) for x, y in ((-a, -a), (a, -a), (a, a), (-a, a), (-a, -a))]) for a, z in ((20, 0), (17, 30))], True)
r = sc.thickness(lean, 2)
check("leaning sides make no thin place at the corners", not r["walls"], brief(r))

wedge = Part.Face(Part.makePolygon([V(0, 0, 0), V(60, 0, 0), V(0, 0, 8), V(0, 0, 0)])).extrude(V(0, 40, 0))
r = sc.thickness(wedge, 0.8)
check("a wedge like a wing's trailing edge is one thin place that tapers", len(r["walls"]) == 1 and r["walls"][0].get("tapers"), brief(r))
check("  as wide as it is too thin", near(r["walls"][0]["region_min"][0], 54, 1.5), brief(r))

blind = Part.makeBox(200, 200, 10).cut(Part.makeCylinder(2, 9.7, V(100, 100, 0.3)))
r = sc.thickness(blind, 0.8)
check("the thin floor of one small hole in a large plate", len(r["walls"]) == 1 and near(r["walls"][0]["min_mm"], 0.3, 1e-3), brief(r))
pic = sc.thickness(blind, 0.8, True)["mesh"]
check("  a value for every point of the picture", len(pic["t"]) * 3 == len(pic["verts"]) and max(pic["idx"]) < len(pic["t"]) and all(math.isfinite(x) for x in pic["t"]))
try:
    sc.thickness(Part.makePlane(10, 10))
    check("an open surface says it has no thickness", False)
except sc.NoSolid:
    check("an open surface says it has no thickness", True)

# ---- draft
r = sc.draft(box, (0, 0, 1), 1)
check("a block's four upright sides have no draft", len(r["faces"]) == 4 and near(r["steep_area_mm2"], 2 * 20 * 70, 0.1) and near(r["out_area_mm2"], 1200, 0.1), r)
a = math.degrees(math.atan(3 / 30))
check("sides leaning 5.7 deg pass 5 and fail 6", not sc.draft(lean, (0, 0, 1), 5)["faces"] and len(sc.draft(lean, (0, 0, 1), 6)["faces"]) == 4, a)
check("  and say by how much", near(sc.draft(lean, (0, 0, 1), 6)["faces"][0]["angle_min"], a, 0.06), sc.draft(lean, (0, 0, 1), 6)["faces"])
r = sc.draft(Part.makeSphere(10), (1, 0, 0), 5)
check("a ball is too steep only around its middle", len(r["faces"]) == 1 and r["faces"][0]["part_of_face"] and near(r["steep_area_mm2"] / (400 * math.pi), math.sin(math.radians(5)), 0.03), r)

# ---- smoothness
round_ = box.makeFillet(3, [e for e in box.Edges if abs(e.tangentAt(e.FirstParameter).z) > 0.9])
r = sc.smoothness(round_, True)
check("3 mm fillets: the tightest bulge, smooth edges beside them", near(r["tightest_bulge_mm"], 3, 1e-3) and r["tightest_hollow_mm"] is None and r["edges"] == {"smooth": 8, "sharp": 16} and not r["kinks"], brief(r))
hole = box.cut(Part.makeCylinder(4, 20, V(20, 15, 0)))
check("a hole is a hollow of its radius", near(sc.smoothness(hole)["tightest_hollow_mm"], 4, 1e-3), brief(sc.smoothness(hole)))
torus = sc.smoothness(Part.makeTorus(10, 3), True)
check("a ring bends like its tube", near(torus["tightest_bulge_mm"], 3, 0.01), brief(torus))
bent = Part.Face(Part.makePolygon([V(0, 0, 0), V(40, 0, 0), V(40, 0, 10), V(20, 0, 10.7), V(0, 0, 10), V(0, 0, 0)])).extrude(V(0, 25, 0))
r = sc.smoothness(bent)
check("a 4 deg bend between two flat faces is almost smooth", len(r["kinks"]) == 1 and near(r["kinks"][0]["angle_deg"], 2 * math.degrees(math.atan(0.7 / 20)), 0.01) and near(r["kinks"][0]["length_mm"], 25, 1e-6), r)

t0 = time.time()
many = Part.makeBox(120, 80, 6).cut(Part.makeCompound([Part.makeCylinder(1.5, 6, V(5 + 5 * i, 5 + 5 * j, 0)) for i in range(22) for j in range(14)]))
sc._measured(many)
print("     308 holes: %.1f s, %d rays" % (time.time() - t0, len(sc._RAYS[-1][1]["t"])))
print("FAILED: %d" % len(FAIL) if FAIL else "all ok")
sys.exit(1 if FAIL else 0)
