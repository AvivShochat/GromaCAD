"""Tangent mates and mates that follow their parts, through the agent API of a running engine with FreeCAD.
Usage: python tests/tangent_engine.py --port 8767"""
import json
import math
import sys
import time
import urllib.error
import urllib.request

PORT = sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else "8765"
A = {"assembly": "Cam drive"}


def call(tool, expect_error=False, **args):
    req = urllib.request.Request("http://127.0.0.1:%s/api/agent/call" % PORT, json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=120))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if expect_error:
        assert not r.get("ok"), "%s should have failed" % tool
        return r["error"]
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


def part(name, entities, depth, **inst):
    call("create_tab", type="part_studio", name=name)
    call("create_sketch", part_studio=name, plane="Top", entities=entities)
    call("extrude", part_studio=name, sketch="Sketch 1", depth=depth)
    call("add_instance", part_studio=name, name=name, **dict(A, **inst))


def where(res, name):
    return next(i for i in res["instances"] if i["name"] == name)


def flags(res):
    return [f for f in res.get("flags", []) if "hold" in f]


call("create_document", name="Tangent %d" % int(time.time()))
call("create_tab", type="assembly", name="Cam drive")
part("Base", [{"type": "rect", "cx": 0, "cy": 0, "w": 160, "h": 160}], 5)
# an eccentric round cam: centre 8 mm off the shaft, radius 20 -> the roller's height is known exactly
part("Cam", [{"type": "circle", "cx": 8, "cy": 0, "r": 20}, {"type": "circle", "cx": 0, "cy": 0, "r": 3}], 6, position=[0, 0, 5])
part("Roller", [{"type": "circle", "cx": 0, "cy": 0, "r": 6}], 6, position=[0, 60, 5])
O = lambda inst, x, y, z, d=(0, 0, 1): {"instance": inst, "origin": [x, y, z], "z": list(d)}
call("add_mate", type="revolute", first=O("Base", 0, 0, 5), second=O("Cam", 0, 0, 0), flip=True, min=0, max=360, name="Shaft", **A)
call("add_mate", type="slider", first=O("Base", 0, 0, 5, (0, 1, 0)), second=O("Roller", 0, 0, 0, (0, 1, 0)), flip=True, value=60, name="Guide", **A)
r = call("add_mate", type="tangent", first={"instance": "Cam", "face": [8, 0, 3]}, second={"instance": "Roller", "face": [0, 0, 3]}, name="Contact", **A)
assert not flags(r), r["flags"]
for deg in (0, 90, 200, 270):
    r = call("edit_assembly", mate="Shaft", changes={"value": deg}, **A)
    a = math.radians(deg)
    x, y = 8 * math.cos(a), 8 * math.sin(a)
    want = y + math.sqrt(26 ** 2 - x ** 2)
    assert abs(where(r, "Roller")["position"][1] - want) < 1e-3, (deg, where(r, "Roller")["position"], want)
r = call("check_design", assembly="Cam drive", overlaps=True, motion=True)
assert not [f for f in r["flags"] if f["code"] in ("motion_collision", "motion_blocked", "mate_not_satisfied")
            and set((f.get("a_name"), f.get("b_name"))) == {"Cam", "Roller"}], r["flags"]

# the roller grows: its connector stays on the round face and the contact is kept
call("update_sketch", part_studio="Roller", sketch="Sketch 1", entities=[{"type": "circle", "cx": 0, "cy": 0, "r": 9}])
r = call("edit_assembly", mate="Shaft", changes={"value": 90}, **A)
assert abs(where(r, "Roller")["position"][1] - (8 + 20 + 9)) < 1e-3, where(r, "Roller")

# a real cam: tangent arcs and lines, picked by one of its faces; the roller rides over the small nose
b = math.asin((20 - 8) / 25.0)
pt = lambda rad, cy, s: [s * rad * math.cos(b), cy + rad * math.sin(b)]
arc = lambda cy, rad, a0, a1: {"type": "arc", "cx": 0, "cy": cy, "r": rad, "start": a0, "end": a1}
line = lambda p, q: {"type": "line", "x1": p[0], "y1": p[1], "x2": q[0], "y2": q[1]}
bd = math.degrees(b)
egg = [arc(0, 20, 180 - bd, 360 + bd), line(pt(20, 0, -1), pt(8, 25, -1)), arc(25, 8, bd, 180 - bd), line(pt(8, 25, 1), pt(20, 0, 1))]
part("Egg", egg, 6, position=[0, 0, 5])
call("edit_assembly", instance="Cam", delete=True, **A)
call("add_mate", type="revolute", first=O("Base", 0, 0, 5), second=O("Egg", 0, 0, 0), flip=True, value=180, name="Egg shaft", **A)
r = call("add_mate", type="tangent", first={"instance": "Egg", "face": [0, -13, 3]}, second={"instance": "Roller", "face": [0, 0, 3]}, name="Egg contact", **A)
assert abs(where(r, "Roller")["position"][1] - 29) < 1e-3, where(r, "Roller")
r = call("edit_assembly", mate="Egg shaft", changes={"value": 0}, **A)
assert abs(where(r, "Roller")["position"][1] - 42) < 1e-3, where(r, "Roller")       # nose 33 + roller 9
# the plate gets thicker: a mate on its top face goes up with it
call("add_instance", part_studio="Roller", name="Peg", **A)
r = call("add_mate", type="fastened", first={"instance": "Base", "face": "top"}, second={"instance": "Peg", "face": "bottom"}, name="On top", **A)
assert abs(where(r, "Peg")["position"][2] - 5) < 1e-6, where(r, "Peg")
call("update_feature", part_studio="Base", feature="Extrude 1", changes={"depth": 12})
r = call("get_assembly", **A)
assert abs(where(r, "Peg")["position"][2] - 12) < 1e-6, where(r, "Peg")
# a ball-like contact with nothing else: the roller on edge lies down on the plate's top
e = call("add_mate", expect_error=True, type="tangent", first={"instance": "Base", "origin": [0, 0, 5]}, second={"instance": "Peg", "face": "top"}, **A)
assert "needs a face" in e, e
print("tangent mates ok")
