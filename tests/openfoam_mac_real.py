"""Set up OpenFOAM and run airflow simulations on a real Mac, against a running GromaCAD engine with FreeCAD. It really
downloads OpenFOAM (270 MB) into ~/Applications, so it runs on GitHub's Macs (.github/workflows/mac-openfoam.yml).
    GROMA_URL=http://127.0.0.1:8797/ python tests/openfoam_mac_real.py
Standard library only.
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.request

URL = os.environ.get("GROMA_URL", "http://127.0.0.1:8765/")


def api(path, data=None):
    req = urllib.request.Request(URL + path, None if data is None else json.dumps(data).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=1500))
    except urllib.error.HTTPError as e:
        raise SystemExit("%s: %s %s" % (path, e.code, e.read()[:600]))


def call(tool, **args):
    r = api("api/agent/call", {"tool": tool, "arguments": args})
    assert r.get("ok"), (tool, r.get("error"))
    return r["result"]


def wait(job, limit):
    t, stage = time.time(), None
    while job["state"] == "running" and time.time() - t < limit:
        time.sleep(1)
        job = api("api/sim/job?id=" + job["id"])
        if job["stage"].split(":")[0] != stage:
            stage = job["stage"].split(":")[0]
            print("  %5.0fs %3d%% %s" % (time.time() - t, 100 * job["progress"], job["stage"]), flush=True)
    return job


st = api("api/sim/openfoam")
print("before:", st, flush=True)
assert not st["found"] and st["plan"] == "macapp", st

# Cancel in the middle of the download, then set it up for real
job = api("api/sim/openfoam/setup", {})
time.sleep(1.5)
api("api/sim/cancel?id=" + job["id"], {})
job = wait(job, 60)
print("cancelled setup:", job["state"], flush=True)
apps = os.path.expanduser("~/Applications")
assert job["state"] == "cancelled" and not [f for f in os.listdir(apps) if "openfoam" in f.lower()], (job, os.listdir(apps))

job = wait(api("api/sim/openfoam/setup", {}), 1200)
assert job["state"] == "done", job
st = api("api/sim/openfoam")
print("after:", st, flush=True)
assert st["found"] and st["kind"] == "macapp", st

call("create_document", name="Mac airflow %d" % int(time.time()))
call("create_sketch", plane="Top", name="Base", entities=[{"type": "rect", "cx": 0, "cy": 0, "w": 40, "h": 40}])
call("extrude", sketch="Base", depth=40, name="Cube")
SPEED, SIDE, RHO = 10.0, 0.04, 1.204


def airflow():
    call("create_simulation", kind="fluid", name="Wind", fluid={"speed": SPEED, "quality": "coarse", "iterations": 150})
    return call("run_simulation", simulation="Wind")


out = airflow()
print("airflow:", json.dumps(out)[:1500], flush=True)
assert out["state"] == "done", out
drag = float(out["summary"]["drag"])
cd = drag / (0.5 * RHO * SPEED ** 2 * SIDE ** 2)
print("drag %.4g N, drag coefficient of a cube %.2f (wind tunnels: about 1.05)" % (drag, cd), flush=True)
assert 0.7 < cd < 1.5, cd

# ejected disk (a restart of the Mac does the same): the next run brings it back
volume = "/Volumes/" + st["version"]
assert os.path.isdir(volume), os.listdir("/Volumes")
subprocess.run(["diskutil", "eject", volume], check=True)
assert not os.path.isdir(volume)
job = call("run_simulation", simulation="Wind", wait=False)
print("second run:", json.dumps(job)[:300], flush=True)
jid = job["id"]
t = time.time()
while time.time() - t < 300 and "Solving flow" not in api("api/sim/job?id=" + jid)["stage"]:
    time.sleep(0.5)
assert os.path.isdir(volume), "the disk was not mounted again"
api("api/sim/cancel?id=" + jid, {})
job = wait({"id": jid, "state": "running"}, 30)
time.sleep(1)
left = subprocess.run(["pgrep", "-fl", "simpleFoam|snappyHexMesh"], capture_output=True, text=True).stdout
print("cancelled run:", job["state"], "| still running:", left or "nothing", flush=True)
assert job["state"] == "cancelled" and not left, (job, left)
print("Mac OpenFOAM test: ok")
