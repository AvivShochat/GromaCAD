"""python tests/units_test.py — units / expressions in engine/mathx.py against tests/units_cases.json"""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "engine"))
import mathx  # noqa: E402

T = json.load(open(os.path.join(os.path.dirname(__file__), "units_cases.json"), encoding="utf-8"))
env = {k: (mathx.Q(*v) if isinstance(v, list) else v) for k, v in T["env"].items()}
bad = 0


def close(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    return abs(a - b) <= 1e-9 * max(1, abs(b))


for x, want in T["cases"]:
    got = err = None
    try:
        v = mathx.evaluate_q(x, env)
        got = [v.v, v.units()] if mathx.is_q(v) else [v, ""]
    except mathx.MathError as e:
        err = str(e)
    ok = (err is not None and want["error"] in err) if isinstance(want, dict) else (err is None and close(got[0], want[0]) and got[1] == want[1])
    if not ok:
        bad += 1
        print("FAIL", json.dumps(x, ensure_ascii=False), "got", err if err is not None else got, "want", want)
for x, kind, want in T["fields"]:
    got = err = None
    try:
        got = mathx.field_number(mathx.evaluate_q(x, env), kind)
    except mathx.MathError as e:
        err = str(e)
    ok = (err is not None and want["error"] in err) if isinstance(want, dict) else (err is None and close(got, want))
    if not ok:
        bad += 1
        print("FAIL field", json.dumps(x, ensure_ascii=False), kind, "got", err if err is not None else got, "want", want)
n = len(T["cases"]) + len(T["fields"])
print("%d failed" % bad if bad else "all %d passed" % n)
sys.exit(1 if bad else 0)
