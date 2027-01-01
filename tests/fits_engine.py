"""Parts fitted to their neighbours in an assembly (Edit in place, engine/incontext.py), through the agent tools of a running
engine with FreeCAD. Usage: python tests/fits_engine.py --port 8767"""
import json
import sys
import time
import urllib.error
import urllib.request

PORT = sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else "8765"
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def raw(tool, **args):
    req = urllib.request.Request("http://127.0.0.1:%s/api/agent/call" % PORT, json.dumps({"tool": tool, "arguments": args}).encode(),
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


def box(st, part="last"):
    g = call("get_part_geometry", part_studio=st, part=part)
    pts = [p for e in g["edges"] if "start" in e for p in (e["start"], e["end"])]
    return [round(f(p[k] for p in pts), 2) for f in (min, max) for k in range(3)]


def near(a, b):
    return all(abs(x - y) < 0.02 for x, y in zip(a, b))


name = "Fits %d" % int(time.time())
call("create_document", name=name)
call("create_tab", type="part_studio", name="Plate")
call("create_tab", type="part_studio", name="Post")
call("create_sketch", part_studio="Plate", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 100, "h": 60}])
call("extrude", part_studio="Plate", sketch="Sketch 1", depth=10)
call("create_sketch", part_studio="Plate", plane="Top", entities=[{"type": "circle", "cx": 80, "cy": 30, "r": 8}])
call("extrude", part_studio="Plate", sketch="Sketch 2", depth=10, operation="remove")
call("create_sketch", part_studio="Post", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": 20, "h": 20}])
call("extrude", part_studio="Post", sketch="Sketch 1", depth=5)
call("create_tab", type="assembly", name="Frame")
call("add_instance", assembly="Frame", part_studio="Post", name="Post 1")
call("add_instance", assembly="Frame", part_studio="Plate", name="Lid", position=[-40, -20, 50])

r = call("edit_in_place", assembly="Frame", instance="Post 1")
check("the neighbour is listed where it sits", [(x["part"], x["bbox_min"], x["bbox_max"]) for x in r["around"]] == [("around:Lid", [-40, -20, 50], [60, 40, 60])], r)
# up to the face of a neighbour
call("create_sketch", part_studio="Post", plane={"part": "last", "face": "top"}, entities=[{"type": "rect", "x": 2, "y": 2, "w": 10, "h": 10}])
call("extrude", part_studio="Post", sketch="Sketch 2", end="up_to_face", up_to={"part": "around:Lid", "face": "bottom"}, operation="add")
check("extrude reaches the neighbour's face", near(box("Post"), [0, 0, 0, 20, 20, 50]), box("Post"))
# a sketch on a neighbour's face, with its hole projected
g = call("get_part_geometry", part_studio="Post", part="around:Lid")
rim = next(x["index"] for x in g["edges"] if x["kind"] == "circle" and x["center"][2] > 59)
call("create_sketch", part_studio="Post", plane={"part": "around:Lid", "face": "top"}, entities=[{"type": "use", "part": "around:Lid", "edges": {"index": rim}}])
e = call("extrude", part_studio="Post", sketch="Sketch 3", depth=4, operation="new")
g = call("get_part_geometry", part_studio="Post")
circ = [x for x in g["edges"] if x["kind"] == "circle"]
check("projected hole becomes a plug of its size", len(circ) == 2 and all(abs(x["radius"] - 8) < 1e-3 and near(x["center"][:2], [40, 10]) for x in circ), circ)
check("the neighbour itself can't be changed", not raw("fillet", part_studio="Post", part="around:Lid", edges="all", radius=1).get("ok"))
err = raw("fillet", part_studio="Post", part="around:Lid", edges="all", radius=1)
check("and the message says why", "assembly" in json.dumps(err), err)

# moving the assembly does not change the part
call("transform_instance", assembly="Frame", instance="Lid", position=[-40, -20, 70])
check("moving the neighbour leaves the part as it was", near(box("Post", 0), [0, 0, 0, 20, 20, 50]), box("Post", 0))
r = call("edit_in_place", assembly="Frame", instance="Post 1")
check("the move is reported", r["around"][0].get("moved_since") is True, r)
r = call("edit_in_place", assembly="Frame", instance="Post 1", update_positions=True)
check("update positions refits it", near(box("Post", 0), [0, 0, 0, 20, 20, 70]) and "feature_errors" not in r, (box("Post", 0), r))

# a change to the neighbour's shape is followed
call("update_sketch", part_studio="Plate", sketch="Sketch 2", entities=[{"type": "circle", "cx": 76, "cy": 30, "r": 6}])
g = call("get_part_geometry", part_studio="Post")
circ = [x for x in g["edges"] if x["kind"] == "circle"]
check("the plug follows the changed hole", len(circ) == 2 and all(abs(x["radius"] - 6) < 1e-3 and near(x["center"][:2], [36, 10]) for x in circ), circ)

# no circles, copies and a deleted neighbour
err = raw("create_sketch", part_studio="Plate", plane={"part": "around:Post 1", "face": "top"}, entities=[{"type": "circle", "cx": 0, "cy": 0, "r": 2}])
check("two parts can't be fitted to each other", not err.get("ok") and "fitted" in err["error"], err)
call("edit_tab", tab="Post", action="duplicate", name="Post copy")
check("a copy keeps its own fit", near(box("Post copy", 0), [0, 0, 0, 20, 20, 70]), box("Post copy", 0))
call("edit_assembly", assembly="Frame", instance="Lid", delete=True)
check("a neighbour taken out of the assembly is remembered", near(box("Post", 0), [0, 0, 0, 20, 20, 70]), box("Post", 0))
call("edit_tab", tab="Plate", action="delete")
s = raw("check_design", part_studio="Post")
check("a deleted Part Design is named in the error", "Lid" in json.dumps(s, ensure_ascii=False), s)
print("%d failed" % len(fails) if fails else "all passed")
sys.exit(bool(fails))
