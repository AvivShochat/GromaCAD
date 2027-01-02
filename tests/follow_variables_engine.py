"""What an AI agent makes with a variable goes on following it: sketches, new features, planes with negative offsets; and
drawing dimensions keep measuring the same points when the model changes, or say that they lost them. Real engine: starts its
own on port 8787; run with FreeCAD's Python like chamfer_smoke.py."""
import json, math, os, shutil, subprocess, sys, tempfile, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
URL, root = "http://127.0.0.1:8787", tempfile.mkdtemp(prefix="groma-follow-")
fails = []


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("  (%s)" % (info,) if not ok else ""), flush=True)
    if not ok:
        fails.append(name)


def ask(path, body=None):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=120).read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read())


def call(tool, **args):
    r = ask("/api/agent/call", {"tool": tool, "arguments": args})
    if not r.get("ok"):
        raise AssertionError("%s failed: %s" % (tool, r.get("error")))
    return r["result"]


def refused(tool, **args):
    try:
        call(tool, **args)
    except AssertionError as e:
        return str(e)
    return ""


def box(part="last"):
    """(x0, y0, z0, x1, y1, z1) of a part"""
    g = call("get_part_geometry", part=part)
    ps = [p for e in g["edges"] for p in ([e["start"], e["end"]] if "start" in e else [[c + s * e.get("radius", 0) * (1 - abs(a)) for c, a in zip(e["center"], e["axis"])] for s in (1, -1)] if "center" in e else [e["midpoint"]])]
    return [round(f(p[i] for p in ps), 2) for f in (min, max) for i in range(3)]


def sketches():
    call("create_document", name="Sketches")
    for n, v in (("W", 60), ("H", "W/2"), ("r", 4), ("t", 5)):
        call("set_variable", name=n, value=v)
    out = call("create_sketch", plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": "=W", "h": "=H"},
               {"type": "fillet", "at": [[30, 15], [-30, 15]], "r": "=r"}, {"type": "circle", "cx": "=W/2-10", "cy": 0, "d": "=2*r"}])
    check("a sketch made with variables says nothing is left behind", "does_not_follow" not in out, out.get("does_not_follow"))
    call("extrude", sketch="Sketch 1", regions="largest", depth="=t")
    check("extrude takes a variable for a new feature", call("get_feature", feature="Extrude 1")["depth"] == "=t")
    check("the plate has the variables' size", box() == [-30, -15, 0, 30, 15, 5], box())
    call("set_variable", name="W", value=100)
    call("set_variable", name="t", value=8)
    check("sketch and depth follow", box() == [-50, -25, 0, 50, 25, 8], box())
    holes = [e for e in call("get_part_geometry")["edges"] if e["kind"] == "circle" and abs(e["length"] - 8 * math.pi) < 0.01]
    check("the hole moved with the edge", holes and all(abs(e["center"][0] - 40) < 1e-3 for e in holes), holes)
    pts = call("get_feature", feature="Sketch 1")["sketch"]["points"]
    check("the saved sketch has the new positions", any(abs(p["x"] - 50) < 1e-6 or abs(p["x"] - 46) < 1e-6 for p in pts.values()), pts)
    out = call("create_sketch", plane="Top", entities=[{"type": "arc", "cx": 200, "cy": 0, "r": 5, "start": 0, "end": "=W"}])
    check("what can't follow is named", "arc 1" in out.get("does_not_follow", ""), out)
    out = call("set_variable", name="W", value=-5)
    check("a value the sketch can't take is reported", "solved" in json.dumps(out), out)


def features():
    call("create_document", name="Features")
    for n, v in (("L", 40), ("t", 5), ("n", 3), ("a", 90), ("off", 0)):
        call("set_variable", name=n, value=v)
    call("create_sketch", plane="Top", entities=[{"type": "rect", "x": 10, "y": 0, "w": 20, "h": 10}])
    call("extrude", sketch="Sketch 1", depth="=L/2")
    call("shell", faces="bottom", thickness="=t/2")
    call("fillet", edges="vertical", radius="=t/5")
    call("chamfer", edges="top", distance="=t/10")
    call("linear_pattern", parts=["last"], direction="y", spacing="=L", count="=n")
    doc = call("get_document")
    check("fillet, chamfer, shell and pattern take variables", "3" in str(call("get_feature", feature="Linear pattern 1")["count"]) or call("get_feature", feature="Linear pattern 1")["count"] == "=n", doc)
    call("set_variable", name="n", value=5)
    call("set_variable", name="L", value=60)
    b = [box(i) for i in range(5)]
    check("the pattern has five now, twice as far apart as before", b[4][1] == 240 and b[0][5] == 30, b)
    call("revolve", sketch="Sketch 1", axis=[[0, 0], [0, 10]], angle="=a")
    call("set_variable", name="a", value=180)
    check("a revolve angle follows", box("last")[0] < -29.9, box("last"))
    call("extrude", sketch="Sketch 1", depth=5, start_offset="=off", name="Late")
    call("set_variable", name="off", value=50)
    check("a variable that was 0 is kept", box("last")[2] == 50, box("last"))
    why = refused("extrude", sketch="Sketch 1", depth="=nothing")
    check("an unknown name is explained", "nothing" in why, why)
    why = refused("import_dxf", plane="Top", data_base64="", x="=L")
    check("a field that can't follow says so", "can't follow a variable" in why, why)
    call("create_document", name="Axis")
    call("set_variable", name="R", value=20)
    call("create_sketch", plane="Front", entities=[{"type": "line", "x1": "=-R", "y1": 0, "x2": "=-R", "y2": 10, "construction": True}, {"type": "rect", "x": 0, "y": 0, "w": 5, "h": 10}])
    call("revolve", sketch="Sketch 1", axis=[[-20, 0], [-20, 10]])
    call("set_variable", name="R", value=30)
    check("the axis of a revolve moves with its line", box() [0] == -65 and box()[3] == 5, box())


def planes():
    call("create_document", name="Planes")
    call("set_variable", name="d", value=10)
    call("create_plane", **{"from": "Top", "offset": "=d", "name": "P"})
    call("create_plane", **{"from": "Top", "offset": -12, "name": "Q"})
    for n, k in (("A", "P"), ("B", "Q")):
        call("create_sketch", plane=k, name=n, entities=[{"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10}])
        call("extrude", sketch=n, depth=1, operation="new")
    check("planes are where they were asked for", [box(0)[2], box(1)[2]] == [10, -12], [box(0), box(1)])
    call("set_variable", name="d", value=-15)
    call("update_feature", feature="Q", changes={"offset": "=d-5"})
    check("negative values go to the negative side", [box(0)[2], box(1)[2]] == [-15, -20], [box(0), box(1)])


def drawings():
    call("create_document", name="Drawings")
    for n, v in (("W", 60), ("s", 20), ("d", 6)):
        call("set_variable", name=n, value=v)
    call("create_sketch", plane="Top", entities=[{"type": "rect", "x": 0, "y": 0, "w": "=W", "h": 30},
         {"type": "circle", "cx": "=W/2-s/2", "cy": 15, "d": "=d"}, {"type": "circle", "cx": "=W/2+s/2", "cy": 15, "d": "=d"}])
    call("extrude", sketch="Sketch 1", regions="largest", depth=10)
    dr = call("create_drawing", orientation="top", projected_views=True)
    v = dr["views"][0]["id"]
    add = lambda **k: call("add_drawing_dimension", view=v, **k)
    ids = [add(kind="width")["added"], add(kind="h", a=[20, 15], b=[40, 15])["added"], add(kind="h", a=[0, 0], b=[20, 15])["added"], add(kind="diameter", a=[40, 15])["added"]]
    values = lambda r: [round(next(x["value"] for x in r["dimensions"] if x["id"] == i), 3) for i in ids]
    r = call("get_drawing")
    check("dimensions show the model's sizes", values(r) == [60, 20, 20, 6] and not r["problems"], (values(r), r["problems"]))
    for n, x in (("W", 90), ("s", 36), ("d", 9)):
        call("set_variable", name=n, value=x)
    r = call("get_drawing")
    check("they measure the same points after a big change", values(r) == [90, 36, 27, 9] and not r["problems"], (values(r), r["problems"]))
    why = refused("add_drawing_dimension", view=v, kind="h", a=[0, 0], b=[45, 24])
    check("a point that isn't there is refused", "near b" in why, why)
    # the second hole goes: nothing may look right that isn't
    call("update_sketch", sketch="Sketch 1", entities=[{"type": "rect", "x": 0, "y": 0, "w": "=W", "h": 30}, {"type": "circle", "cx": 22, "cy": 15, "d": 9}])
    r = call("get_drawing")
    check("a dimension that lost its hole says so", sum("lost its point" in p for p in r["problems"]) >= 2, r["problems"])
    call("move_drawing_item", id=ids[2], confirm=True)
    r2 = call("get_drawing")
    check("confirm keeps one", len(r2["problems"]) == len(r["problems"]) - 1, (r["problems"], r2["problems"]))
    path = call("export_drawing", format="svg")["path"]
    check("the sheet shows it in red", "#c62828" in open(path, encoding="utf-8").read())


if __name__ == "__main__":
    for x in ("engine", "ui", "docs", "mcp", "licenses", "plugins", "CHANGELOG.md"):
        os.symlink(os.path.join(REPO, x), os.path.join(root, x))
    os.makedirs(os.path.join(root, "documents"))
    log = open(os.path.join(root, "out.txt"), "w")
    eng = subprocess.Popen([sys.executable, os.path.join(root, "engine", "server.py")], stdout=log, stderr=subprocess.STDOUT,
                           env=dict(os.environ, GROMA_ROOT=root, GROMA_DEV="1", GROMA_PORT="8787"))
    try:
        for _ in range(120):
            try:
                ask("/api/status")
                break
            except OSError:
                time.sleep(0.25)
        for part in (sketches, features, planes, drawings):
            if len(sys.argv) < 2 or part.__name__ in sys.argv[1:]:
                try:
                    part()
                except Exception as e:
                    check(part.__name__ + " ran to its end", False, "%s: %s" % (type(e).__name__, e))
    finally:
        eng.terminate()
        eng.wait(20)
        shutil.rmtree(root, ignore_errors=True)
    print("%d failed" % len(fails) if fails else "all passed")
    sys.exit(1 if fails else 0)
