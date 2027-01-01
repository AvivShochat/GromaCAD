"""Groma Script (custom features) tests: parser, interpreter, units, budgets and hostile scripts.

Language parts run on any Python:          python tests/custom_features_smoke.py
Geometry parts need FreeCAD's Python:      "C:\\Program Files\\FreeCAD 1.1\\bin\\python.exe" tests/custom_features_smoke.py
"""
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "engine"))
import featlang as F  # noqa: E402

FAILS = []


def ok(cond, what):
    print(("  ok   " if cond else "  FAIL ") + what)
    if not cond:
        FAILS.append(what)


def run(src, label="a", values=None, **limits):
    return F.run_script_only(src, label, values, limits or None)


def err_of(src, label="a", **limits):
    """the message a script stops with (compile or run), or None if it ran"""
    d = F.describe(src)
    if not d["ok"]:
        return "compile: " + d["errors"][0]["message"]
    try:
        run(src, label, **limits)
    except (F.ScriptError, F.FeatureFailed) as e:
        return str(e)
    return None


def feat(body, params=""):
    return 'feature "a" {\n%s\nbuild {\n%s\n}\n}' % (params, body)


# ---------------------------------------------------------------- language
print("Language")
BOLT = '''
# a comment
define fact(n) {
    if n <= 1 { return 1 }
    return n * fact(n - 1)
}
feature "Bolt circle" icon holes {
    target: face    "Face to drill"
    count:  integer "Count" = 6, min 2, max 64
    pitch:  length  "Pitch diameter" = 40 mm
    tilt:   angle   "Tilt" = 15 deg
    ends:   choice  "End" = "Through all" | "Blind"
    depth:  length  "Depth" = 10 mm, shown if ends == "Blind", help "How deep"
    build { print(fact(5)) }
}
'''
d = F.describe(BOLT)
ok(d["ok"], "describe parses a full feature")
ps = {p["key"]: p for p in d["features"][0]["params"]}
ok(d["features"][0]["label"] == "Bolt circle" and d["features"][0]["icon"] == "holes", "label and icon")
ok(ps["count"]["min"] == 2 and ps["count"]["max"] == 64 and ps["count"]["default"] == 6, "integer min/max/default")
ok(ps["pitch"]["default"] == 40 and ps["pitch"]["unit"] == "mm", "length default in mm")
ok(abs(ps["tilt"]["default"] - 15) < 1e-9 and ps["tilt"]["unit"] == "deg", "angle default in degrees")
ok(ps["ends"]["options"] == ["Through all", "Blind"], "choice options")
ok(ps["depth"]["shownIf"] == {"key": "ends", "op": "==", "value": "Blind"} and ps["depth"]["help"] == "How deep", "shown if / help")
ok(F.describe('feature "a" { w: length "W" = 2 in\n build { } }')["features"][0]["params"][0]["default"] == 50.8, "inch default")

log = run(feat('''
let xs = []
for i in 0 ..< 4 { xs.add(polar(10 mm, i * 90 deg)) }
print(len(xs), xs[1], 2 in + 1 mm, sin(30 deg), 7 % 3, 1 ..< 3, [1, 2] + [3])
let r = {a: 1, b: "x"}
r.a += 2
r["c"] = true
print(r, 3 > 2 ? "yes" : "no", not false and true, round(2.345 mm, 0.01 mm))
let i = 0
while i < 10 { i += 1
  if i == 3 { continue }
  if i == 5 { break } }
print(i, sqrt(9), min(3, 1, 2), max([4, 9]), abs(-2 mm), text(5 mm) + "!", contains([1, 2], 2))
'''))["log"]
ok(log[0] == "4 vec(0, 10, 0) 51.8 mm 0.5 1 <a range> [1, 2, 3]", "loops, lists, units, maths: " + log[0])
ok(log[1] == "{a: 3, b: x, c: true} yes true 2.35 mm", "records, ternary, logic, round: " + log[1])
ok(log[2] == "5 3 1 9 2 mm 5 mm! true", "while/break/continue, builtins: " + log[2])

ok(run(feat("print(w * 2)", 'w: length "W" = 5 mm'), values={"w": 7})["log"] == ["14 mm"], "parameter values from the dialog")
ok(err_of(feat("", 'n: integer "N" = 3, min 2')) is None, "defaults pass min")
try:
    run(feat("", 'n: integer "N" = 3, min 2'), values={"n": 1})
    ok(False, "min is enforced")
except F.FeatureFailed as e:
    ok("at least 2" in str(e), "min is enforced: " + str(e))

# errors with line numbers
CASES = [
    (feat("let x = 1 mm + 2"), "Can't add a length and a plain number"),
    (feat("let x = 5 mm\nlet y = x + 1 deg"), "Can't add a length and an angle"),
    (feat("foo()"), "Unknown function 'foo'"),
    (feat("print(y)"), "Unknown name 'y'"),
    (feat("y = 2"), "isn't defined yet"),
    (feat("let l = [1]\nprint(l[3])"), "outside the list"),
    (feat("print(1 / 0)"), "Division by zero"),
    (feat("check 1 > 2, \"one is not more than two\""), "one is not more than two"),
    (feat("fail(\"custom stop\")"), "custom stop"),
    (feat("let v = vec(1, 2)\nprint(v.nope)"), "has no 'nope'"),
    (feat("box(1, 2)"), "takes 3 argument"),
    (feat("let sin = 3"), "built-in name"),
    ('feature "a" { build { } } feature "a" { build { } }', "Two features"),
    ('feature "a" { x: length "X"\nx: length "Y"\nbuild { } }', "declared twice"),
    ('feature "a" { x: wibble "X"\nbuild { } }', "Unknown parameter type"),
    ('feature "a" { }', "needs a build"),
    ('feature "a" { build { let x = "open } }', "closing"),
]
for src, want in CASES:
    m = err_of(src) or "(ran)"
    ok(want in m, "error '%s' -> %s" % (want, m))
m = err_of(feat("\n\nprint(nope)"))
ok(m.startswith("compile") or "Line" in m, "errors carry lines")
d = F.describe(feat("\n\nprint(nope)"))
ok(d["errors"][0]["line"] == 6, "compile error line number is right (%s)" % d["errors"][0]["line"])
try:
    run(feat("let a = 1\n\nlet b = a + 1 mm"))
except F.ScriptError as e:
    ok(e.line == 6, "runtime error line number is right (%s)" % e.line)

# ---------------------------------------------------------------- hostile scripts
print("Hostile scripts")
HOSTILE = [
    ("dunder attribute", feat("let x = (1).__class__")),
    ("dunder name", feat("print(__import__)")),
    ("import", feat("import os")),
    ("python eval", feat("eval(\"1\")")),
    ("exec", feat("exec(\"x\")")),
    ("open file", feat("open(\"C:/Windows/win.ini\")")),
    ("getattr", feat("getattr(vec(1,2), \"x\")")),
    ("member chain", feat("print(vec(1,2).fc)")),
    ("python method on list", feat("let l = [1]\nl.append(2)")),
    ("python method on text", feat("print(\"a\".upper())")),
    ("function internals", feat("print(box.fn)")),
    ("builtin overwrite", feat("box = 3")),
    ("dict keys", feat("let r = {a: 1}\nprint(r.keys())")),
    ("os via member", feat("print(top.o.fc)")),
    ("lambda", feat("let f = lambda: 1")),
    ("unicode name", feat("let \u0430 = 1")),
    ("backslash escape", feat("print(\"\\x41\")")),
]
for what, src in HOSTILE:
    m = err_of(src)
    ok(m is not None, "%s is refused: %s" % (what, m))

t0 = time.time()
BUDGET = [
    ("endless loop", feat("while true { }"), "too long"),
    ("runaway recursion", 'define f(n) { return f(n + 1) }\nfeature "a" { build { f(1) } }', "nested calls"),
    ("huge range", feat("for i in 0 ..< 100000000 { }"), "too long"),
    ("list bomb", feat("let a = [1]\nwhile true { a = a + a }"), "List too long"),
    ("text bomb", feat("let s = \"aaaaaaaaaa\"\nwhile true { s = s + s }"), "Text too long"),
    ("memory bomb", feat("let a = [1]\nfor i in 0 ..< 15 { a = a + a }\nlet b = []\nwhile true { b.add(a + a) }"), "memory"),
    ("big power", feat("print(pow(10, 1000))"), "too big"),
    ("deep nesting", feat("let x = " + "(" * 500 + "1" + ")" * 500), "nested"),
    ("deep not", feat("let x = " + "not " * 2000 + "true"), "nested"),
    ("long number", feat("let x = " + "9" * 100), "too long"),
]
for what, src, want in BUDGET:
    m = err_of(src) or "(ran)"
    ok(want.lower() in m.lower(), "%s is stopped: %s" % (what, m))
m = err_of(feat("while true { }"), steps=10_000_000_000, seconds=1.0) or "(ran)"
ok("longer than" in m, "wall-clock limit: " + m)
ok(time.time() - t0 < 30, "budget tests finish quickly (%.1f s)" % (time.time() - t0))
ok(err_of("x" * (F.LIMITS["source"] + 1)) is not None, "source size limit")

# parser fuzz: random token soup must only ever raise ScriptError
random.seed(7)
WORDS = ["feature", "\"a\"", "{", "}", "(", ")", "[", "]", "build", "let", "x", "=", "1", "mm", "+", "-", "*", "/",
         "if", "else", "for", "in", "..<", "while", "return", ",", ":", ".", "\n", "define", "f", "?", "not", "and",
         "check", "\"t\"", "length", "|", "shown", "true", "none", "%", "==", "box", "#c\n", "deg", "1.5e3"]
bad = 0
for n in range(3000):
    src = " ".join(random.choice(WORDS) for _ in range(random.randint(1, 40)))
    if n % 3 == 0:
        src = 'feature "a" { build { ' + src + " } }"
    try:
        d = F.describe(src)
        if d["ok"] and d["features"]:
            try:
                run(src, d["features"][0]["label"], steps=20000)
            except (F.ScriptError, F.FeatureFailed):
                pass
    except Exception as e:          # anything else is a bug in the language
        bad += 1
        if bad < 4:
            print("    fuzz crash:", type(e).__name__, e, repr(src[:120]))
ok(bad == 0, "parser/interpreter fuzz: %d crashes in 3000 programs" % bad)

# ---------------------------------------------------------------- geometry
if F.Part is None:
    print("Geometry tests skipped (run with FreeCAD's Python)")
else:
    print("Geometry")
    out = run('''
feature "Plate" icon box {
    w: length "Width" = 80 mm
    count: integer "Holes" = 6
    build {
        let plate = new_part(box(w, w, 10 mm), "Plate")
        let fr = top.offset(10 mm)
        let holes = []
        for i in 0 ..< count {
            holes.add(cylinder(fr.point(polar(25 mm, i * 360 deg / count)) - 20 * Z, Z, 3 mm, 40 mm))
        }
        subtract(plate, holes)
        let p = profile(top.offset(10 mm))
        p.move(vec(-10, -10)).line(vec(10, -10)).arc(vec(14, 0), vec(10, 10)).line(vec(-10, 10)).close()
        add(plate, extrude(p, 5 mm))
        fillet(edges_of(plate, circle: true)[0], 0.5 mm)
        print(plate.bbox.size)
        new_part(revolve(profile(front).rect(vec(30, 0), vec(35, 10)), origin, Z), "Ring")
        new_part(sphere(vec(0, 0, 100), 5).moved(vec(10, 0, 0)))
    }
}''', "Plate")
    parts = out["parts"]
    ok(list(parts) == ["T.0", "T.1", "T.2"], "new_part makes parts with ids <feature>.<n>")
    ok(out["log"] == ["vec(80, 80, 15)"], "bbox after add: %s" % out["log"])
    import math
    hole = math.pi * 9 * 10
    ok(80 * 80 * 10 - 6 * hole + 2000 < parts["T.0"].Volume < 80 * 80 * 10 - 6 * hole + 2600, "plate volume %.0f" % parts["T.0"].Volume)
    ok(abs(parts["T.1"].Volume - math.pi * (35 ** 2 - 30 ** 2) * 10) < 1, "revolved ring volume")
    ok(abs(parts["T.2"].BoundBox.Center.x - 10) < 1e-6, "moved solid")
    coil = """
let c = helix(vec(5, 0, 0), X, 10 mm, 4 mm, 20 mm)
step("Line", c)
let s = sweep(profile(c.start_frame).circle(vec(0, 0), 1 mm), c)
step("Coil", s, [origin, X])
new_part(s)
new_part(sweep(profile(path([origin, vec(0, 0, 50)]).start_frame).circle(vec(0, 0), 5).circle(vec(0, 0), 4), path([origin, vec(0, 0, 50)])), "Tube")
let bend = path([origin, vec(0, 0, 30), vec(30, 0, 30)], smooth: false)
print(bend.length)
let p = profile(top)
p.move(vec(10, 0)).spline([vec(0, 10), vec(-10, 0)]).close()
new_part(extrude(p, 2 mm))"""
    out = run(feat(coil))
    ps = list(out["parts"].values())
    want = math.pi * math.hypot(20 * math.pi, 4) * 5
    ok(abs(ps[0].Volume - want) < want * 0.01 and ps[0].BoundBox.XMin < 5.1 and ps[0].BoundBox.XMax > 24.9, "helix and sweep: volume %.1f, by hand %.1f" % (ps[0].Volume, want))
    ok(abs(ps[1].Volume - math.pi * 9 * 50) < 1, "a swept profile keeps its hole: %.1f" % ps[1].Volume)
    ok(out["log"] == ["60 mm"] and ps[2].isValid() and ps[2].Volume > 200, "straight paths and spline outlines")
    ok(out["build_steps"] == ["Line", "Coil"], "build steps are named")
    for n, count in ((1, 1), (2, 2), (9, 3)):          # the line; the coil and its points; past the end: everything
        r2 = {}

        class St:
            parts, part_order, part_default_names = r2, [], {}

            def add_part(self, pid, shape):
                r2[pid] = shape
        F.run_feature(St(), {"id": "T", "code": feat(coil), "fn": "a", "showStep": n})
        ok(len(r2) == count and all(s.isValid() for s in r2.values()), "showStep %d shows %d" % (n, len(r2)))
    import progress
    seen = []
    with progress.listen(lambda *r: seen.append(r), lambda: len(seen) > 0):
        try:
            run(feat("for i in 1 .. 50 { new_part(box(i, 1, 1)) }"))
            ok(False, "Stop ends a build")
        except progress.Stopped:
            ok(True, "Stop ends a build, and it says how far it is: %s" % (seen[0],))
    m = err_of(feat("box(0, 1, 1)")) or ""
    ok("greater than zero" in m, "bad sizes are refused: " + m)
    m = err_of(feat("let b = box(1, 1, 1)\nwhile true { b = b.moved(vec(1, 0, 0)) }"), solids=200) or ""
    ok("too many solids" in m, "solid budget: " + m)

print()
if FAILS:
    print("%d FAILED" % len(FAILS))
    sys.exit(1)
print("All custom feature tests passed")
