"""Closed loops of mates and tangent contacts in the engine's solver (engine/matesolver.py), against the same cases as
the window's solver (mates.test.mjs): both must land in the same pose. No FreeCAD needed; the comparison needs node."""
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "engine"))
import matesolver  # noqa: E402

bad = []
cases = json.load(open(os.path.join(HERE, "mates_cases.json"), encoding="utf-8"))
mine = []
t0 = time.time()
for c in cases:
    r = matesolver.solve_mechanism(c["sys"], search=c["search"])
    if r["ok"] != c["ok"]:
        bad.append("%s: ok = %s, errors %s" % (c["name"], r["ok"], r["err"]))
    if c["ok"] and any(e >= matesolver.HOLDS for e in r["err"].values()):
        bad.append("%s: %s" % (c["name"], r["err"]))
    w = c["want"]
    if "tz" in w and abs(r["q"][w["mate"]]["tz"] - w["tz"]) > 1e-4:
        bad.append("%s: lift %s, expected %s" % (c["name"], r["q"][w["mate"]]["tz"], w["tz"]))
    mine.append(r["bodies"])
took = time.time() - t0
node = shutil.which("node")
if node:
    js = json.loads(subprocess.run([node, os.path.join(HERE, "mates.test.mjs"), "--poses"], capture_output=True, text=True, check=True).stdout)
    for c, a, b in zip(cases, mine, js):
        for i in a:
            d = max(abs(x - y) for x, y in zip(a[i], b[i]))
            if d > 1e-4:
                bad.append("%s: %s differs from the window's solver by %.3g" % (c["name"], i, d))
else:
    print("node not found: the comparison with the window's solver was skipped")
print("\n".join("FAIL " + b for b in bad) or "mates: %d cases OK in %.2f s, same poses as the window" % (len(cases), took))
sys.exit(1 if bad else 0)
