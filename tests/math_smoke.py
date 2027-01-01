"""Agent math + parity smoke test (mock server, no browser).
Start the server first:  python engine/server.py --mock   then:  python tests/math_smoke.py
Covers: compute, variables and =expressions, math sketch curves, propeller design, feature order,
rollback, versions, tabs, assemblies and mates, simulation settings/loads/results/staleness.
"""
import json
import os
import time
import urllib.error
import urllib.request

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")


def call(tool, expect_error=False, **args):
    req = urllib.request.Request(URL + "api/agent/call", json.dumps({"tool": tool, "arguments": args}).encode(),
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


def main():
    call("create_document", name="Math smoke %d" % int(time.time()))
    c = call("compute", program="R = 120\nc = [30*(1 - r/R) + 8 for r in linspace(20, R, 3)]\nf = lambda x: x*x - 2\nsolve(f, 0, 2)")
    assert abs(c["result"] - 2 ** 0.5) < 1e-6 and len(c["variables"]["c"]) == 3, c
    assert "Unknown name" in call("compute", expect_error=True, program="__import__('os')")
    assert call("set_variable", name="W", value=40)["variables"] == {"W": 40.0}
    assert call("set_variable", name="H", value="W/2")["variables"]["H"] == 20.0
    r = call("create_sketch", plane="Top", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": "W", "h": "H"}])
    assert r["regions"][0]["area"] == 800.0, r
    call("extrude", sketch="Sketch 1", depth=10)
    assert "Unknown name" in call("update_feature", expect_error=True, feature="Extrude 1", changes={"depth": "=nope"})
    call("update_feature", feature="Extrude 1", changes={"depth": "=H*1.5"})
    g = call("get_document")
    assert [v["name"] for v in g["variables"]] == ["W", "H"] and g["features"][0]["type"] == "variable", g
    r = call("create_sketch", plane="Front", name="Math", entities=[
        {"type": "airfoil", "naca": "2412", "chord": "W", "x": 0, "y": 30, "angle": 5},
        {"type": "parametric", "fx": "10*cos(t)", "fy": "50 + 5*sin(t)", "t0": 0, "t1": "2*pi", "samples": 30, "closed": True},
        {"type": "function", "f": "0.01*x**2", "x0": -30, "x1": 30}])
    assert len(r["regions"]) == 2, r
    d = call("design_propeller", diameter=254, rpm=8000, speed=15, thrust=8, blades=2, stations=6)
    assert 0.6 < d["efficiency"] < 0.85 and abs(d["thrust_N"] - 8) < 0.01 and len(d["stations"]) == 6, d
    n_before = len(call("get_document")["features"])
    call("build_blade", expect_error=True, stations=[{"offset": 20, "chord": 30, "pitch": 40}, {"offset": 60, "chord": 20, "pitch": 20}])
    assert len(call("get_document")["features"]) == n_before, "a failed composite tool must leave nothing behind"
    assert call("move_feature", feature="Math", before="Extrude 1")["order"][-1] == "Extrude 1"
    assert call("set_rollback", index=2)["rollback_index"] == 2
    assert call("set_rollback", end=True)["rollback_index"] is None
    call("versions", action="create", name="v1")
    call("update_feature", feature="Extrude 1", changes={"depth": 99})
    call("versions", action="restore", name="v1")
    assert call("get_feature", feature="Extrude 1")["depth"] == "=H*1.5"
    call("add_instance", part=0)
    call("add_instance", part=0)
    a = call("add_mate", type="fastened", first={"instance": "Part 1 <1>", "face": "top"}, second={"instance": "Part 1 <2>", "face": "bottom"})
    assert a["instances"][1]["position"][2] == 30.0, a
    a = call("edit_assembly", mate="Fastened 1", changes={"flip": True})
    assert abs(abs(a["instances"][1]["rotation_deg"][0]) - 180) < 1e-6, a
    call("create_tab", type="part_studio", name="Spare")
    call("edit_tab", tab="Spare", action="delete")
    n = len(call("get_document")["tabs"])
    for wrong in ("sketch", "drawing", ""):
        said = call("create_tab", expect_error=True, type=wrong, name="Nothing")
        assert all(t in said for t in ("part_studio", "assembly", "library")), said
    assert len(call("get_document")["tabs"]) == n, "a wrong type still made a tab"
    call("create_simulation", kind="structural", material="PETG")
    call("add_simulation_load", type="fixed", faces="bottom", part=0)
    call("add_simulation_load", type="force", faces="top", part=0, value=50, direction="-z")
    call("edit_simulation_load", load=1, changes={"value": 80})
    assert call("get_simulation")["loads"][1]["value"] == 80
    call("run_simulation")
    res = call("get_simulation_results", stats=True, hotspots=2, probe=[[0, 0, 15]])
    assert res["stale"] is False and "fos" in res["stats"] and len(res["hotspots"]["locations"]) == 2 and res["probe"][0]["surface"], res
    call("update_simulation", changes={"material": "PLA"})
    assert call("get_simulation")["last_run"]["stale"] is True
    assert call("list_materials")["materials"]
    print("math smoke OK")


if __name__ == "__main__":
    main()
