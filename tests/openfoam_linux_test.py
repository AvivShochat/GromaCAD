"""OpenFOAM on Linux / macOS without installing it: a fake OpenFOAM (etc/bashrc + a stand-in blockMesh) checks
detection, the bash command, running a program on a case and the setup plan. Nothing is installed.
    python tests/openfoam_linux_test.py
"""
import os, shutil, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import hostos  # noqa: E402
if hostos.WINDOWS:
    raise SystemExit("Linux / macOS only")

TMP = tempfile.mkdtemp(prefix="groma-foam-test-")
os.environ["HOME"] = TMP
import sim  # noqa: E402
# look only in the (fake) home folder: a real OpenFOAM in /usr/lib or /opt on this computer would be found first
sim.FOAM_BASHRCS = [p for p in sim.FOAM_BASHRCS if p.startswith("~")]

fails = []
def check(name, cond, info=""):
    print(("ok   " if cond else "FAIL ") + name + ("  " + str(info) if info else ""))
    if not cond:
        fails.append(name)

def fake_foam(root):
    os.makedirs(os.path.join(root, "etc"))
    os.makedirs(os.path.join(root, "bin"))
    with open(os.path.join(root, "etc", "bashrc"), "w") as f:
        # like OpenFOAM's own bashrc: KEY=VALUE arguments override its settings
        f.write('export WM_PROJECT_DIR="%s"\nexport PATH="%s/bin:$PATH"\nfor a in "$@"; do export "$a"; done\n' % (root, root))
    with open(os.path.join(root, "bin", "blockMesh"), "w") as f:
        f.write('#!/bin/sh\necho "blockMesh in $(pwd) mplib=$WM_MPLIB args:$*"\necho done > ran.txt\n')
    os.chmod(os.path.join(root, "bin", "blockMesh"), 0o755)
    return os.path.join(root, "etc", "bashrc")

# nothing installed in the fake home folder
check("none found", sim.find_posix_openfoam() is None)

old = fake_foam(os.path.join(TMP, "OpenFOAM", "OpenFOAM-v2312"))
new = fake_foam(os.path.join(TMP, "OpenFOAM", "OpenFOAM-v2606"))
inst = sim.find_posix_openfoam()
check("found in ~/OpenFOAM, newest first", inst and inst["bashrc"] == new and inst["version"] == "OpenFOAM-v2606", inst)
os.environ["GROMA_OPENFOAM_BASHRC"] = old
check("GROMA_OPENFOAM_BASHRC wins", sim.find_posix_openfoam()["bashrc"] == old)
del os.environ["GROMA_OPENFOAM_BASHRC"]
sim._FOAM_CACHE.update(t=0, v=None)
check("find_openfoam uses it", (sim.find_openfoam() or {}).get("kind") == "bash")

case = os.path.join(TMP, "case with 'quote' and space")
os.makedirs(case)
cmd = sim.foam_bash_command(new, case, "blockMesh", ["-dict", "system/x y"])
check("command quotes the case path", "'\"'\"'" in cmd and cmd.startswith("source "), cmd)

job = sim.Job("test") if hasattr(sim, "Job") else None
lines = []
if job is not None:
    f = sim.Foam(job, inst, case)
    f.run("blockMesh", ["-dict", "system/x y"], lambda l: lines.append(l))
    check("program ran in the case", os.path.exists(os.path.join(case, "ran.txt")), lines)
    check("serial (dummy MPI) and args kept", any("mplib=dummy" in l and "args:-dict system/x y" in l for l in lines), lines)
else:
    check("Job class available", False)

st = sim.openfoam_status()
check("status reports the bash install", st["found"] and st["kind"] == "bash", st)
os.environ["GROMA_OPENFOAM_HIDE"] = "1"
sim._FOAM_CACHE.update(t=0, v=None)
st = sim.openfoam_status()
plan = st.get("plan")
check("setup plan when missing", plan in ("apt", "manual"), st)
cmd = sim.posix_setup_command(True)
if plan == "apt":
    check("setup goes through pkexec + apt (simulated -s)", cmd[:3] == ["pkexec", "bash", "-c"] and "install -s" not in cmd[3]
          and "$APT -s install" in cmd[3] and "dl.openfoam.com" in cmd[3], cmd[:3])
else:
    check("no setup command off Debian/Ubuntu", cmd is None)

shutil.rmtree(TMP, ignore_errors=True)
print("\n%d failed" % len(fails) if fails else "\nall passed")
sys.exit(1 if fails else 0)
