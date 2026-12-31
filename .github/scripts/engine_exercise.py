"""CI only: drive a running GromaCAD engine through its agent API so a runtime trace covers the common paths:
Part Design features, export / import, design checks, a technical drawing, an assembly with mates (and a motion check), a Library
part, a structural simulation (gmsh + CalculiX) and a coarse Generative Part.

    GROMA_URL=http://127.0.0.1:8799/ python .github/scripts/engine_exercise.py [--no-generative]

Every step runs even when an earlier one failed; the exit code is the number of failed steps.
Standard library only.
"""
import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.request

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")
FAILS = []


def call(tool, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=600))
    except urllib.error.HTTPError as e:
        r = json.load(e)
    if not r.get("ok"):
        raise RuntimeError("%s: %s" % (tool, r.get("error")))
    return r["result"]


def step(name, fn):
    t = time.time()
    try:
        info = fn()
        print("ok   %-28s %5.1fs  %s" % (name, time.time() - t, "" if info is None else str(info)[:160]), flush=True)
    except Exception as e:  # noqa: BLE001
        FAILS.append(name)
        print("FAIL %-28s %5.1fs  %s" % (name, time.time() - t, e), flush=True)
        if not isinstance(e, RuntimeError):
            traceback.print_exc()


def main():
    S = {}
    step("create_document", lambda: call("create_document", name="CI exercise %d" % int(time.time())))
    step("sketch + extrude", lambda: (call("create_sketch", plane="Top", name="Base",
                                           entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 40, "h": 20},
                                                     {"type": "circle", "cx": 10, "cy": 0, "r": 4}]),
                                      call("extrude", sketch="Base", depth=10, regions="largest", name="Block"))[1].get("parts"))
    step("fillet", lambda: call("fillet", edges="vertical", radius=2))
    step("chamfer", lambda: call("chamfer", edges="top", distance=0.5))
    step("fillet max", lambda: call("fillet", edges="bottom", radius="max"))
    step("revolve", lambda: (call("create_sketch", plane="Front", name="Prof",
                                  entities=[{"type": "polyline", "closed": True,
                                             "points": [[0, 20], [8, 20], [8, 24], [4, 24], [4, 40], [0, 40]]}]),
                             call("revolve", sketch="Prof", axis=[[0, 0], [0, 1]], name="Spindle"))[1].get("parts"))
    step("shell", lambda: (call("create_sketch", plane="Top", name="Cup",
                                entities=[{"type": "rect", "cx": 60, "cy": 0, "w": 20, "h": 20}]),
                           call("extrude", sketch="Cup", depth=15, name="CupBody"),
                           call("shell", faces="top", thickness=1.5))[2].get("parts"))
    step("circular pattern", lambda: (call("create_sketch", plane="Top", name="Peg",
                                           entities=[{"type": "circle", "cx": 0, "cy": 60, "r": 3}]),
                                      call("extrude", sketch="Peg", depth=5, name="PegBody"),
                                      call("circular_pattern", parts=["last"], axis="z", count=4))[2].get("parts"))
    step("mirror", lambda: call("mirror", parts=["Part 3"], plane="Right"))

    def export_import():
        p = call("export_part", part=0, format="step")
        path = p.get("path") if isinstance(p, dict) else p
        call("export_part", part=0, format="stl")
        S["step"] = path
        return call("import_model", path=path, placement="floor", position=[0, -80, 0]).get("parts")
    step("export + import STEP", export_import)
    step("check_design (part)", lambda: call("check_design"))
    step("measure", lambda: call("measure", a="Part 1", b="Part 2"))

    def drawing():
        d = call("create_drawing", name="CI drawing")
        bad = [v for v in d.get("views", []) if v.get("error")]
        if bad:
            raise RuntimeError("drawing views failed: %s" % [v["error"] for v in bad])
        call("add_drawing_view", kind="section", parent=d["views"][0]["id"], cut_from=[-30, 0], cut_to=[30, 0])
        for fmt in ("pdf", "dxf", "svg"):
            call("export_drawing", format=fmt)
        return [v.get("kind") for v in d.get("views", [])]
    step("technical drawing (TechDraw projection, PDF / DXF / SVG)", drawing)

    def assembly():
        call("add_instance", part=0)
        call("add_instance", part=0)
        call("add_instance", part=0)
        call("add_mate", type="fastened", first={"instance": "Part 1 <1>", "face": "top"},
             second={"instance": "Part 1 <2>", "face": "bottom"})
        call("add_mate", type="revolute", first={"instance": "Part 1 <2>", "face": "top"},
             second={"instance": "Part 1 <3>", "face": "bottom"}, value=10, min=0, max=90)
        return [i.get("name") for i in call("get_assembly")["instances"]]
    step("assembly + mates", assembly)
    step("check_design (assembly)", lambda: call("check_design", assembly="", motion=True))

    def library():
        kinds = call("list_library")
        call("create_library_item", standard="socket_screw", name="Screw")
        call("add_instance", library_item="Screw", parameters={"size": "M3", "length": 12}, position=[0, 0, 60])
        return str(kinds)[:80]
    step("library part", library)

    def simulation():
        call("create_simulation", kind="structural", material="PETG", mesh="coarse", parts=["Part 1"])
        call("add_simulation_load", type="fixed", faces="bottom", part="Part 1")
        call("add_simulation_load", type="force", faces="top", part="Part 1", value=50, direction="-z")
        r = call("run_simulation")
        res = call("get_simulation_results", stats=True)
        return {"run": str(r)[:80], "stats": res.get("stats")}
    step("structural simulation", simulation)

    if "--no-generative" not in sys.argv:
        def generative():
            g = call("create_generative_part", name="Gen")
            tab = g.get("parts_tab")
            call("create_sketch", plane="Top", part_studio=tab, name="Space",
                 entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 30, "h": 10}])
            call("extrude", sketch="Space", depth=10, part_studio=tab, name="Space")
            call("create_sketch", plane="Top", part_studio=tab, name="Pad",
                 entities=[{"type": "rect", "cx": -17.5, "cy": 0, "w": 5, "h": 10}])
            call("extrude", sketch="Pad", depth=10, part_studio=tab, name="Pad")
            call("create_sketch", plane="Top", part_studio=tab, name="Tip",
                 entities=[{"type": "rect", "cx": 17.5, "cy": 0, "w": 5, "h": 10}])
            call("extrude", sketch="Tip", depth=10, part_studio=tab, name="Tip")
            call("set_generative_part", roles={"Part 1": "design", "Part 2": "keep", "Part 3": "keep"},
                 changes={"resolution": "coarse", "fill_percent": 30, "material": "PETG"})
            call("add_generative_load", type="fixed", part="Part 2", faces="left")
            call("add_generative_load", type="force", part="Part 3", faces="top", value=20, direction="-z")
            # a full coarse run takes ~5 min: start it and follow it for a while, enough to load its solver
            # (scipy sparse / ndimage); the engine is stopped later with the job still running
            call("run_generative_part", wait=False, check_strength=False)
            end = time.time() + float(os.environ.get("GROMA_GEN_SECONDS", "45"))
            g = {}
            while time.time() < end:
                g = call("get_generative_part")
                run = g.get("last_run") or g.get("run") or {}
                if run.get("state") in ("done", "error", "failed"):
                    break
                time.sleep(3)
            return str(g.get("last_run") or g)[:160]
        step("generative part", generative)

    print("\n%d failed: %s" % (len(FAILS), ", ".join(FAILS) or "-"))
    sys.exit(len(FAILS))


if __name__ == "__main__":
    main()
