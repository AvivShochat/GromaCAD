"""The agent tools for advanced shapes (3D curves, guided lofts, twisted sweeps, patterns of features, move face, thread,
wrap), end to end against a running server with the FreeCAD engine. With the mock engine it only checks that the tools exist.
Usage: python tests/advanced_shapes_agent.py   (GROMA_URL or GROMA_PORT pick the server, default port 8765)"""
import json, math, os, sys, time, urllib.error, urllib.request

URL = os.environ.get("GROMA_URL") or f"http://127.0.0.1:{os.environ.get('GROMA_PORT', '8765')}/"
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + (f"  ({info})" if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def raw(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=300))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **args):
    r = raw(tool, **args)
    if not r.get("ok"):
        raise SystemExit("%s failed: %s" % (tool, r.get("error")))
    return r["result"]



status = json.load(urllib.request.urlopen(URL + "api/status", timeout=30))
if "mock" in str(status.get("engine", "")).lower() or status.get("mock"):
    for t in ("curve_through_points", "project_curve", "intersection_curve", "curve_pattern", "sketch_pattern", "fill_pattern", "move_face", "thread", "wrap"):
        e = raw(t).get("error", "")
        check("tool " + t, "nknown tool" not in e, e)
    sys.exit(1 if fails else 0)

DOC = "Advanced shapes %d" % int(time.time())
call("create_document", name=DOC)



def faces(part="last"):
    return call("get_part_geometry", part=part)["faces"]


def holes(part="last"):
    return sum(1 for f in faces(part) if not f["planar"])


# plate with a hole feature patterned as a grid with one left out
call("create_sketch", plane="Top", name="Plate", entities=[{"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}])
call("extrude", sketch="Plate", depth=5, name="Plate body")
call("create_sketch", plane="Top", name="Dot", entities=[{"type": "circle", "cx": 10, "cy": 10, "r": 2}])
call("extrude", sketch="Dot", end="through_all", operation="remove", reverse=False, name="Hole cut")
call("linear_pattern", features=["Hole cut"], direction="x", spacing=20, count=5, direction2="y", spacing2=20, count2=3, skip="8", name="Grid")
check("grid of a cut, one skipped", holes() == 14, holes())
call("mirror", features=["Hole cut"], plane={"part": "last", "face": "top"}, name="Mirrored")
call("delete_feature", feature="Mirrored")
call("move_face", faces="top", distance=3, name="Taller")
top = max(f["center"][2] for f in faces())
check("move_face offsets the top", abs(top - 8) < 1e-6, top)
r = raw("linear_pattern", direction="x", spacing=20, count=5)
check("a pattern of nothing is refused", not r.get("ok") and "features" in r["error"], r)
call("create_sketch", plane="Top", name="Spots", entities=[{"type": "point", "x": 20, "y": 20}, {"type": "point", "x": 40, "y": 40}, {"type": "point", "x": 60, "y": 20}])
call("sketch_pattern", features=["Hole cut"], sketch="Spots", name="On spots")
check("sketch_pattern", holes() == 17, holes())

# a Hole and a Rib repeat like any cut or boss
call("create_sketch", plane="Top", name="Base", entities=[{"type": "rect", "x": 0, "y": -100, "w": 100, "h": 40}])
call("extrude", sketch="Base", depth=10, name="Base body")
call("create_sketch", plane={"part": "last", "face": "top"}, name="Screw spot", entities=[{"type": "point", "x": 20, "y": -80}])
call("hole", sketch="Screw spot", size="M4", style="counterbore", name="Screw hole")
one = holes()
call("linear_pattern", features=["Screw hole"], direction="x", spacing=20, count=2, name="Screw holes")
check("a counterbored hole repeats", one >= 2 and holes() == 2 * one, (one, holes()))

# curves, a twisted sweep along one, copies along one
call("curve_through_points", points=[[0, 100, 0], [0, 120, 30], [0, 100, 60]], start_direction="z", name="Bow")
call("create_sketch", plane="Top", name="Square", entities=[{"type": "rect", "cx": 0, "cy": 100, "w": 8, "h": 8}])
call("sweep", profile_sketch="Square", path_sketch="Bow", twist=90, scale=0.5, name="Twisted")
f = faces()
check("sweep twists and tapers along a 3D curve", min(x["area"] for x in f if x["planar"]) < 17, [x["area"] for x in f if x["planar"]])
call("create_sketch", plane="Top", name="Bead", entities=[{"type": "circle", "cx": 0, "cy": 200, "r": 2}])
call("extrude", sketch="Bead", depth=4, name="Bead body")
call("curve_through_points", points=[[0, 200, 0], [50, 220, 0], [100, 200, 0]], name="Trail")
r = call("curve_pattern", parts=["last"], path="Trail", count=4, name="Beads")

# thread and wrap on a rod
call("create_sketch", plane="Top", name="Rod", entities=[{"type": "circle", "cx": 200, "cy": 0, "r": 4}])
call("extrude", sketch="Rod", depth=12, name="Rod body")
side = next(x["index"] for x in faces() if not x["planar"])
call("thread", face={"index": side}, size="M8", length=5, name="Screw")
check("thread cuts the rod", len(faces()) > 6, len(faces()))
call("create_sketch", plane="Top", name="Can", entities=[{"type": "circle", "cx": 300, "cy": 0, "r": 15}])
call("extrude", sketch="Can", depth=40, name="Can body")
call("create_sketch", plane="Front", name="Label", entities=[{"type": "rect", "cx": 300, "cy": 20, "w": 20, "h": 10}])
side = next(x["index"] for x in faces() if not x["planar"])
call("wrap", sketch="Label", face={"index": side}, depth=1, name="Raised label")
check("wrap raises the label", len(faces()) == 8, len(faces()))
call("project_curve", curves="Label", faces={"index": side}, name="Outline")
call("intersection_curve", a="last", b="Front", name="Cut line")

# loft with a guide
call("create_plane", type="offset", offset=40, name="High", **{"from": "Top"})
call("create_sketch", plane="Top", name="L1", entities=[{"type": "circle", "cx": 0, "cy": 300, "r": 10}])
call("create_sketch", plane="High", name="L2", entities=[{"type": "circle", "cx": 0, "cy": 300, "r": 10}])
call("curve_through_points", points=[[10, 300, 0], [18, 300, 20], [10, 300, 40]], name="Belly")
call("loft", profiles=[{"sketch": "L1"}, {"sketch": "L2"}], guides="Belly", name="Vase")
bulge = max(x["center"][0] for x in faces())
check("loft follows its guide", bulge > 0.5, bulge)
print("FAILED: " + ", ".join(fails) if fails else "all passed")
sys.exit(1 if fails else 0)
