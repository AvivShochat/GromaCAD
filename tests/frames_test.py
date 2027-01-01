"""Frames plugin without FreeCAD: profile weights against published tables, cut list and bars, CSV.
    python tests/frames_test.py"""
import importlib
import os
import sys
import types

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "engine"))
pkg = types.ModuleType("frames_engine_pkg")
pkg.__path__ = [os.path.join(ROOT, "plugins", "frames", "engine")]
sys.modules["frames_engine_pkg"] = pkg
P = importlib.import_module("frames_engine_pkg.profiles")
C = importlib.import_module("frames_engine_pkg.cutlist")
import sim  # noqa: E402

fails = []


def check(name, ok, got=""):
    print("ok  " if ok else "FAIL", name, "" if ok else got)
    if not ok:
        fails.append(name)


def kg(kind, size):
    return P.area(P.resolve({"kind": kind, "size": size})["loops"]) * P.DENSITY[P.KINDS[kind][2]] / 1000


# kg per metre as the steel tables print them (EN 10219, EN 10056, EN 10365)
for kind, size, want in [("shs", "40x40x3", 3.30), ("channel", "UPN 80", 8.65), ("channel", "UPE 100", 9.82), ("ibeam", "IPE 100", 8.10),
                         ("ibeam", "IPE 200", 22.4), ("ibeam", "HEA 100", 16.7), ("ibeam", "HEB 100", 20.4), ("angle", "40x40x4", 2.42),
                         ("angle", "50x50x5", 3.77), ("chs", "48.3x3", 3.35), ("flat", "40x5", 1.57), ("round", "20", 2.47)]:
    w = kg(kind, size)
    check("%s %s weighs %.2f kg/m" % (kind, size, want), abs(w - want) < 0.012 * want, w)
# slot profiles differ between makers: within the range of their catalogs, give or take a tenth
for size, lo, hi in [("20x20 slot 6", 0.40, 0.52), ("30x30 slot 8", 0.74, 1.05), ("40x40 slot 8", 1.37, 1.9)]:
    check("slot profile %s is a usual weight" % size, lo <= kg("tslot", size) <= hi, kg("tslot", size))
bad = [(k["kind"], s["id"]) for k in P.catalog() if k["kind"] != "sketch" for s in k["sizes"] if not kg(k["kind"], s["id"]) > 0]
check("every size has an area", not bad, bad)
check("materials are the app's own, with the same weights", all(abs(sim.MATERIALS[m]["rho"] - d) < 0.05 for m, d in P.DENSITY.items()),
      {m: sim.MATERIALS.get(m, {}).get("rho") for m in P.DENSITY})
try:
    P.resolve({"kind": "shs", "size": "custom", "b": 20, "t": 15})
    check("a wall thicker than the tube is refused", False)
except P.ProfileError:
    check("a wall thicker than the tube is refused", True)


def beam(name, length, angles=(45, 45), qty=1, **kw):
    b = dict(profile="Square tube 40 x 40 x 3", standard="EN 10219", kind="shs", material="STEEL", length=length, angles=list(angles), volume=1000.0 * length,
             mass=3.3 * length / 1000, kgPerM=3.3, stock=6000, shape="a")
    return dict({"name": name, "qty": qty, "now": b["volume"], "beam": b}, **kw)


r = C.make([beam("a", 1000), beam("b", 1000), beam("c", 1000, (0, 45)), beam("d", 500, qty=4), beam("=evil", 700)])
check("equal pieces are one row", [(x["length"], x["qty"], x["ends"]) for x in r["rows"]] ==
      [(1000, 2, ["45°", "45°"]), (1000, 1, ["square", "45°"]), (700, 1, ["45°", "45°"]), (500, 4, ["45°", "45°"])], r["rows"])
t = r["totals"][0]
check("total length and weight", t["pieces"] == 8 and abs(t["length"] - 5700) < 1e-6 and abs(t["mass"] - 3.3 * 5.7) < 0.01, t)
check("5.7 m and the cuts fit in one bar of 6 m", sum(b["count"] for b in t["bars"]) == 1, t["bars"])
t = C.make([beam("a", 1000, qty=6)])["totals"][0]
check("six pieces of 1 m need two bars, because the saw takes some", sum(b["count"] for b in t["bars"]) == 2, t["bars"])
t = C.make([beam("a", 1000, qty=6)], kerf=0)["totals"][0]
check("without a saw cut, one", sum(b["count"] for b in t["bars"]) == 1, t["bars"])
t = C.make([beam("a", 7000)])["totals"][0]
check("a piece longer than the bar is named", bool(t["tooLong"]), t)
r = C.make([beam("a", 1000, material="AL6061")])
check("the material typed for the part wins", r["rows"][0]["material"] == "AL6061" and abs(r["rows"][0]["mass"] - 3.3 * 2.7 / 7.85) < 0.01, r["rows"])
b = beam("joined", 1000)
b["now"] *= 1.5
r = C.make([b])
check("a beam joined with another part isn't a piece, and is named", not r["rows"] and "joined" in " ".join(r["notes"]), r)
r = C.make([beam("=evil", 700)])
text = C.csv(r["rows"], r["totals"])
check("CSV: no cell starts a formula, empty ones stay empty", "=evil" not in text.replace("'=evil", "") and ",'," not in text, text)

print("\n%s" % ("all passed" if not fails else "%d failed: %s" % (len(fails), fails)))
sys.exit(1 if fails else 0)
