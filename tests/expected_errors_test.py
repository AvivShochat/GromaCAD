"""Expected problems (a missing OpenFOAM, a missing support, a cancelled run) never count as engine errors,
so the window doesn't offer an error report for them; real failures still do. No FreeCAD needed.
    python tests/expected_errors_test.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import logs  # noqa: E402
import sim  # noqa: E402
from usererror import BadInput, UserError  # noqa: E402

logs.setup(tempfile.mkdtemp(), 18999)


def run(fn, cancel=False):
    job = sim.start("test", fn)
    if cancel:
        time.sleep(0.05)
        job.cancel()
    for _ in range(200):
        if job.state != "running":
            break
        time.sleep(0.02)
    time.sleep(0.05)
    return job


def needs_user(job):
    raise UserError(sim.openfoam_missing_message())


def cancelled_solver(job):      # a solver killed by Cancel exits non-zero
    time.sleep(0.2)
    raise RuntimeError("ccx failed (exit -9): killed")


def cancelled_proc(job):        # run_proc itself: the killed program's exit code must read as a cancel
    job.run_proc([sys.executable, "-c", "import time; time.sleep(5)"], tempfile.gettempdir())


def bug(job):
    return {}["missing"]


n0 = logs.error_count()
j = run(needs_user)
assert j.state == "error" and "OpenFOAM isn't installed" in j.error, j.status()
assert "for Windows" not in j.error or sys.platform == "win32", j.error
assert logs.error_count() == n0, "a UserError counted as an engine error"

j = run(cancelled_solver, cancel=True)
assert j.state == "cancelled", j.status()
assert logs.error_count() == n0, "a cancelled run counted as an engine error"

j = run(cancelled_proc, cancel=True)
assert j.state == "cancelled", j.status()
assert logs.error_count() == n0, "a cancelled program counted as an engine error"

j = run(bug)
assert j.state == "error", j.status()
assert logs.error_count() == n0 + 1, "a real bug was not counted"

assert isinstance(BadInput("x"), ValueError) and isinstance(BadInput("x"), UserError)
print("expected errors test: ok")
