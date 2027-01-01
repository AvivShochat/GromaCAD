"""CI only: can people on an older release update to this one, and do their designs still open?

    python .github/scripts/update_check.py --old v0.28 --old-package <GromaCAD-v0.28-<platform>.zip|.tar.gz>
        --build v0.31 --files <folder with the new app zip and this system's new runtime> --work <empty folder>

Installs the old package, makes designs in it (solids, surfaces, sheet metal, variables, an assembly, a library part, a drawing),
then does what the window's update button does (POST /api/update/apply) against a local copy of the release page, starts
GromaCAD again and compares: every part's volume and box, the assembly, the plugins, and new edits. Then it runs
engine_exercise.py on the updated copy. Standard library only.
"""
import argparse
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "engine"))
import hostos  # noqa: E402
import updater  # noqa: E402

WIN = os.name == "nt"
ap = argparse.ArgumentParser()
for n in ("old", "old-package", "build", "files", "work"):
    ap.add_argument("--" + n, required=True)
ap.add_argument("--port", type=int, default=8791)
ap.add_argument("--no-exercise", action="store_true")
A = ap.parse_args()
WORK, FILES = os.path.abspath(A.work), os.path.abspath(A.files)
ROOT = os.path.join(WORK, "GromaCAD")
URL = "http://127.0.0.1:%d/" % A.port
FEED = A.port + 1
FAILS = []


def check(name, ok, info=""):
    print("%-4s %s  %s" % ("ok" if ok else "FAIL", name, "" if ok and not info else str(info)[:600]), flush=True)
    if not ok:
        FAILS.append(name)


def http_json(path, data=None, timeout=300):
    req = urllib.request.Request(URL + path, None if data is None else json.dumps(data).encode(), {"Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=timeout))
    except urllib.error.HTTPError as e:
        return json.load(e)


def call(tool, **args):
    if tool not in ("create_document", "list_documents"):
        args.setdefault("document", "Update check")
    r = http_json("api/agent/call", {"tool": tool, "arguments": args})
    if not r.get("ok"):
        raise RuntimeError("%s: %s" % (tool, r.get("error")))
    return r["result"]


# ---- the release page: one release, this build
class Feed(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/asset/"):
            p = os.path.join(FILES, os.path.basename(path))
            self.send_response(200)
            self.send_header("Content-Length", str(os.path.getsize(p)))
            self.end_headers()
            with open(p, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile)
            return
        body = json.dumps([{"tag_name": A.build, "draft": False, "prerelease": True, "assets": [
            {"name": n, "url": "http://127.0.0.1:%d/asset/%s" % (FEED, n)} for n in sorted(os.listdir(FILES))]}]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


threading.Thread(target=http.server.ThreadingHTTPServer(("127.0.0.1", FEED), Feed).serve_forever, daemon=True).start()

# GROMA_ALLOW_AGENT_ACTIONS_WITHOUT_WINDOW: CI only. engine_exercise.py below drives this engine with no GromaCAD
# window and import_model reaches a local file; let that through here. A normal install never sets it.
ENV = dict(os.environ, GROMA_UPDATE_API="http://127.0.0.1:%d" % FEED, GROMA_PORT=str(A.port), GROMA_ROOT=ROOT,
           GROMA_PLUGIN_HOME=os.path.join(WORK, "config"), FREECAD_DIR=os.path.join(ROOT, "freecad"),
           GROMA_ALLOW_AGENT_ACTIONS_WITHOUT_WINDOW="1")
for k in ("PYTHONPATH", "PYTHONHOME", "GROMA_DEV"):
    ENV.pop(k, None)


def up(seconds=90):
    end = time.time() + seconds
    while time.time() < end:
        try:
            return http_json("api/status", timeout=5)
        except (OSError, ValueError):
            time.sleep(0.5)
    raise SystemExit("the engine did not answer; engine log:\n" + open(os.path.join(WORK, "engine.out")).read()[-3000:])


def start():
    out = open(os.path.join(WORK, "engine.out"), "a")
    subprocess.Popen([hostos.freecad_python_in(os.path.join(ROOT, "freecad")), os.path.join(ROOT, "engine", "server.py")], cwd=ROOT, env=ENV,
                     stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **hostos.detached())
    return up()


def stop():
    for pid in hostos.listening_pids(A.port):
        if WIN:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        else:
            os.kill(int(pid), 9)
    updater.wait_port_free(A.port, 20)


def version():
    return json.load(open(os.path.join(ROOT, "version.json"), encoding="utf-8-sig"))


# ---- 1. the old version, with designs
updater.unpack(os.path.abspath(A.old_package), WORK)        # the package is one GromaCAD folder
os.makedirs(os.path.join(ROOT, "documents"), exist_ok=True)
check("old version", version()["build"] == A.old, version()["build"])
start()


def rect(name, plane="Top", cx=0, cy=0, w=20, h=20, **k):
    call("create_sketch", plane=plane, name=name, entities=[{"type": "rect", "cx": cx, "cy": cy, "w": w, "h": h}], **k)


def circle(name, plane="Top", cx=0, cy=0, r=5):
    call("create_sketch", plane=plane, name=name, entities=[{"type": "circle", "cx": cx, "cy": cy, "r": r}])


def solids():
    call("create_document", name="Update check")
    call("set_variable", name="t", value=8)
    rect("Plate", w=60, h=40)
    call("extrude", sketch="Plate", depth=8, name="Plate body")
    call("update_feature", feature="Plate body", changes={"depth": "=t"})
    circle("Bore", cx=10, r=6)
    call("extrude", sketch="Bore", depth=8, operation="remove", name="Bore cut")
    call("fillet", edges="vertical", radius=4)
    call("chamfer", edges="top", distance=0.8)


def more_solids():
    circle("Tube", cx=80, r=6)
    call("extrude", sketch="Tube", depth=20, name="Tube body")
    call("shell", part="last", thickness=1, faces="top")
    call("linear_pattern", parts=["Part 2"], direction="y", spacing=25, count=3)
    call("mirror", parts=["Part 2"], plane="Right")


def loft_sweep():
    call("create_plane", type="offset", **{"from": "Top"}, offset=30, name="Up")
    rect("L1", cx=0, cy=100, w=30, h=30)
    circle("L2", plane="Up", cx=0, cy=100, r=8)
    call("loft", profiles=[{"sketch": "L1"}, {"sketch": "L2"}], name="Loft")
    call("create_sketch", plane="Top", name="Path", entities=[{"type": "polyline", "points": [[0, 160], [40, 160]]}])
    circle("Prof", plane="Right", cx=160, cy=0, r=3)
    call("sweep", profile_sketch="Prof", path_sketch="Path", name="Rod")


def spring():
    call("helix", around="z", radius=12, pitch=6, turns=3, name="Coil")
    circle("Wire", plane="Front", cx=12, cy=0, r=1)
    call("sweep", profile_sketch="Wire", path_sketch="Coil", name="Spring", operation="new")


def sheet():
    call("create_tab", type="part_studio", name="Bracket")
    rect("Sheet", w=50, h=30, part_studio="Bracket")
    call("sheet_metal_base", sketch="Sheet", thickness=1.5, part_studio="Bracket")
    call("edge_flange", edges=[[25, 0, 1.5]], length=15, part_studio="Bracket")


def assembly():
    for _ in range(3):
        call("add_instance", part="Part 1", part_studio="Part Design 1")
    call("add_mate", type="fastened", first={"instance": "Part 1 <1>", "face": "top"}, second={"instance": "Part 1 <2>", "face": "bottom"})
    call("add_mate", type="revolute", first={"instance": "Part 1 <2>", "face": "top"}, second={"instance": "Part 1 <3>", "face": "bottom"},
         value=30, min=0, max=90)


def library():
    call("create_library_item", standard="socket_screw", name="Screw")
    call("add_instance", library_item="Screw", parameters={"size": "M3", "length": 12}, position=[0, 0, 60])


def drawing():
    call("create_drawing", model="Part Design 1", name="Sheet 1")      # its views fail in v0.28, the tab is saved


made = []
for fn in (solids, more_solids, loft_sweep, spring, sheet, assembly, library, drawing):
    try:
        fn()
        made.append(fn.__name__)
    except RuntimeError as e:
        print("note: %s could not be made in %s: %s" % (fn.__name__, A.old, e), flush=True)
check("designs made in the old version", {"solids", "more_solids", "sheet", "assembly", "library", "drawing"} <= set(made), made)


def state():
    """Volumes and boxes of every Part Design, the assembly's instance positions."""
    s = {}
    for tab in ("Part Design 1", "Bracket"):
        r = call("get_document", part_studio=tab)
        s[tab] = {"parts": [(p["name"], p["volume_mm3"], p["bbox_min"], p["bbox_max"]) for p in r["parts"]],
                  "errors": r.get("feature_errors") or {}, "features": [(f["name"], f["type"]) for f in r["features"]]}
    a = call("get_assembly")
    s["assembly"] = {"instances": [(i["name"], i.get("position"), i.get("bbox_min"), i.get("bbox_max")) for i in a["instances"]],
                     "mates": [(m["name"], m["type"]) for m in a.get("mates", [])]}
    return s


def differences(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(set(a) | set(b)) for d in differences(a.get(k), b.get(k), path + "/" + str(k))]
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, "%s/%d" % (path, i))]
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return [] if abs(a - b) <= max(0.02, 1e-3 * abs(a)) else ["%s: %s -> %s" % (path, a, b)]
    return [] if a == b else ["%s: %s -> %s" % (path, a, b)]


before = state()
print(json.dumps(before)[:1500], flush=True)
time.sleep(3)           # the document is saved a moment after the last edit
check("designs are on disk", any("Update check" in n for n in os.listdir(os.path.join(ROOT, "documents"))), os.listdir(os.path.join(ROOT, "documents")))

# ---- 2. the update, as the window's button does it
st = http_json("api/update/check", {})
check("the old version offers the new one", st.get("available") and st.get("latest") == A.build, st)
http_json("api/update/apply", {})
end = time.time() + 240
while time.time() < end and version()["build"] != A.build:
    time.sleep(1)
check("updated", version()["build"] == A.build, version()["build"])
time.sleep(2)
up()
http_json("api/plugins")
# close and reopen: on Windows the new FreeCAD goes in place now (Groma.vbs runs update.ps1 first)
stop()
if WIN:
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(ROOT, "scripts", "update.ps1"), "-Root", ROOT], check=True)
check("no update left half done", not [n for n in os.listdir(ROOT) if n.endswith((".new", ".old", ".old-update"))], os.listdir(ROOT))
start()

# ---- 3. the new version
want = {n for n in os.listdir(os.path.join(REPO, "plugins")) if os.path.isfile(os.path.join(REPO, "plugins", n, "plugin.json"))}
pl = http_json("api/plugins")["plugins"]
check("all plugins are there and loaded", {p["id"] for p in pl if not p.get("error")} >= want, [(p["id"], p.get("error")) for p in pl])
docs = call("list_documents")
check("the design is listed", "Update check" in json.dumps(docs), docs)
after = state()
d = differences(before, after)
check("designs are unchanged", not d, d)
call("set_variable", name="t", value=12)
top = max(p["bbox_max"][2] for p in call("get_document", part_studio="Part Design 1")["parts"] if p["name"] == "Part 1")
check("the old design can be edited", abs(top - 12) < 0.01, top)
if not A.no_exercise:
    r = subprocess.run([sys.executable, os.path.join(HERE, "engine_exercise.py"), "--no-generative"], env=dict(os.environ, GROMA_URL=URL))
    check("everything works on the updated copy (engine_exercise.py)", r.returncode == 0, r.returncode)
stop()
print("%d failed: %s" % (len(FAILS), ", ".join(FAILS)) if FAILS else "all passed")
sys.exit(1 if FAILS else 0)
