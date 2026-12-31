"""The Mac side of Set up OpenFOAM, on any Linux or Mac, without a real OpenFOAM: which build a Mac gets, the download
(served from this computer), a damaged or cancelled one, finding the app, and running a program through its launcher.
The real thing is tested on GitHub's Macs: tests/openfoam_mac_real.py.
    python tests/openfoam_mac_test.py
"""
import functools
import hashlib
import http.server
import io
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import hostos  # noqa: E402
if hostos.WINDOWS:
    raise SystemExit("Linux / macOS only")
import openfoam_mac as om  # noqa: E402
import sim  # noqa: E402
from usererror import UserError  # noqa: E402

TMP = tempfile.mkdtemp(prefix="groma-foam-mac-")
APPS = os.path.join(TMP, "Applications")
fails = []


def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info and not cond else ""))
    if not cond:
        fails.append(name)


# ---- which build
check("Apple chip, macOS 15 and later", om.pick("arm64", "15.0")["version"] == "v2612" == om.pick("arm64", "27.1.2")["version"])
check("Apple chip, macOS 14", om.pick("arm64", "14.7.1")["version"] == "v2606")
check("Intel", om.pick("x86_64", "13.6")["version"] == "v2506" == om.pick("x86_64", "15.2")["version"])
check("too old, or unknown", not om.pick("arm64", "13.5") and not om.pick("x86_64", "12.7") and not om.pick("arm64", ""))
check("too old says what is needed", "macOS 14 or later on a Mac with an Apple chip" in om.unsupported_message("arm64", "13.5")
      and "13.5" in om.unsupported_message("arm64", "13.5"))

# ---- a pretend Mac
hostos.MAC = True
sim.FOAM_BASHRCS = []
os.environ.pop("GROMA_OPENFOAM_HIDE", None)
om.app_folders = lambda: [APPS, os.path.join(TMP, "system Applications")]
om.machine = lambda: ("arm64", "15.2")
om._unpack = lambda job, archive, folder: job.run_proc(["unzip", "-q", archive, "-d", folder], folder)

RAN = os.environ["GROMA_TEST_RAN"] = os.path.join(TMP, "ran.txt")
LAUNCH = '#!/bin/sh\necho "$*" >> "$GROMA_TEST_RAN"\necho "$1 in $(pwd) args:$*"\n[ "$2" = fail ] && { echo "FATAL ERROR bad mesh"; exit 1; }\n' \
         '[ "$2" = other ] && { echo "ERROR: A different volume is already mounted at /Volumes/x"; exit 1; }\nexit 0\n'


def app_zip(name, launcher=True):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, text, mode in ((om.LAUNCHER, LAUNCH, 0o755), ("Contents/Resources/x.dmg", "disk", 0o644)):
            if path == om.LAUNCHER and not launcher:
                continue
            zi = zipfile.ZipInfo(name + "/" + path)
            zi.create_system, zi.external_attr = 3, (0o100000 | mode) << 16
            z.writestr(zi, text)
    return buf.getvalue()


SERVED = os.path.join(TMP, "served")
os.makedirs(SERVED)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/slow.zip":         # never finishes: for Cancel
            self.send_response(200)
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b"x" * 1000)
                    time.sleep(0.02)
            except OSError:
                return
        super().do_GET()


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=SERVED))
threading.Thread(target=srv.serve_forever, daemon=True).start()


def serve(fname, data, **changes):
    with open(os.path.join(SERVED, fname), "wb") as f:
        f.write(data)
    b = dict(arch="arm64", macos=15, version="v2612", bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
             url="http://127.0.0.1:%d/%s" % (srv.server_port, fname))
    b.update(changes)
    om.BUILDS = [b]


def setup():
    job = sim.setup_openfoam()
    while job.state == "running":
        time.sleep(0.02)
    return job


def leftovers():
    return os.listdir(APPS) if os.path.isdir(APPS) else []


serve("good.zip", app_zip("OpenFOAM-v2612.app"))
st = sim.openfoam_status()
check("status offers the app", not st["found"] and st["plan"] == "macapp" and st["os"] == "macOS 15.2", st)
check("missing message points to the button", "Press Set up OpenFOAM" in sim.openfoam_missing_message())

quiet = sys.stderr
sys.stderr = io.StringIO()       # a refused download prints a traceback, as it should
serve("bad.zip", app_zip("OpenFOAM-v2612.app"), sha256="0" * 64)
j = setup()
sys.stderr = quiet
check("a changed download is refused", j.state == "error" and "not installed" in j.error and not leftovers(), (j.error, leftovers()))
serve("short.zip", b"half", bytes=1000)
j = setup()
check("a short download is refused", j.state == "error" and "cut short" in j.error and not leftovers(), (j.error, leftovers()))
serve("gone.zip", b"", bytes=5, url="http://127.0.0.1:%d/nothing-here.zip" % srv.server_port)
j = setup()
check("no download: a plain message", j.state == "error" and "internet connection" in j.error, j.error)
serve("s.zip", b"", bytes=10 ** 9, url="http://127.0.0.1:%d/slow.zip" % srv.server_port)
j = sim.setup_openfoam()
time.sleep(0.3)
j.cancel()
for _ in range(200):
    if j.state != "running":
        break
    time.sleep(0.05)
check("Cancel stops the download and leaves nothing", j.state == "cancelled" and not leftovers(), (j.state, leftovers()))

serve("good.zip", app_zip("OpenFOAM-v2612.app"))
j = setup()
check("setup installs the app", j.state == "done" and leftovers() == ["OpenFOAM-v2612.app"], (j.state, j.error, leftovers()))
check("setup started OpenFOAM once", open(RAN).read() == "simpleFoam -help\n")
st = sim.openfoam_status()
check("found afterwards", st["found"] and st["kind"] == "macapp" and st["version"] == "OpenFOAM-v2612", st)

# ---- running, with spaces and quotes in the case path
case = os.path.join(TMP, "case with 'quote' and space")
os.makedirs(case)
lines = []
job = sim.Job("test")
foam = sim.Foam(job, sim.find_openfoam(), case)
foam.run("blockMesh", ["-dict", "system/x y"], lines.append)
check("program ran in the case with its arguments", lines == ["blockMesh in %s args:blockMesh -dict system/x y" % os.path.realpath(case)], lines)
try:
    foam.run("snappyHexMesh", ["fail"])
    err = None
except RuntimeError as e:
    err = str(e)
check("a failure names the program", err and err.startswith("snappyHexMesh failed") and "bad mesh" in err, err)
try:
    foam.run("snappyHexMesh", ["other"])
    err = None
except UserError as e:
    err = str(e)
check("another mounted copy: what to do", err and "Eject its disk" in err, err)

# ---- other copies
newer = os.path.join(TMP, "system Applications", "OpenFOAM-v2706.app")
shutil.copytree(os.path.join(APPS, "OpenFOAM-v2612.app"), newer)
check("the newest app wins, wherever it is", om.find()["app"] == newer, om.find())
os.remove(os.path.join(newer, "Contents/Resources/x.dmg"))
check("an incomplete app is ignored", om.find()["version"] == "OpenFOAM-v2612")
shutil.rmtree(newer)
os.remove(os.path.join(APPS, "OpenFOAM-v2612.app", "Contents/Resources/x.dmg"))
j = setup()
check("an incomplete app isn't overwritten", j.state == "error" and "Move it to the Trash" in j.error, j.error)

om.machine = lambda: ("x86_64", "12.6")
sim._FOAM_CACHE.update(t=0, v=None)
shutil.rmtree(APPS)
st = sim.openfoam_status()
check("too old a Mac: no button, and why", st["plan"] == "unsupported" and "macOS 13 or later on an Intel Mac" in st["why"], st)
check("the missing message says it too", sim.openfoam_missing_message() == st["why"])

srv.shutdown()
shutil.rmtree(TMP, ignore_errors=True)
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
