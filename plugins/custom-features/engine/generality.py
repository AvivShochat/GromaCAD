"""Is a new feature a tool, or one shape dressed up as a tool? Every input is changed in turn and the model has to follow.

An agent that adds a feature has to add something people can use again. So: it has inputs, each of them does something,
it shows its build steps, and it does not carry a long table of fixed numbers unless it says why."""
import re
import time

SELECTIONS = {"face", "faces", "edge", "edges", "part", "parts", "region", "regions", "plane", "axis"}
NUMBERS = {"length", "angle", "number", "integer"}
MAX_LIST, MAX_NUMBERS = 40, 150      # plain numbers in one [ ] list / in the whole build
SECONDS = 90.0


def fixed_numbers(code):
    """(longest run of plain numbers inside one [ ] list, all plain numbers), comments and texts left out"""
    code = re.sub(r'"(?:[^"\\\n]|\\.)*"|#[^\n]*|//[^\n]*', " ", code)
    stack, longest, total = [], 0, 0
    for m in re.finditer(r"\[|\]|[A-Za-z_]\w*|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", code):
        t = m.group()
        if t == "[":
            stack.append(0)
        elif t == "]":
            if stack:
                n = stack.pop()
                longest = max(longest, n)
                if stack:
                    stack[-1] += n
        elif t[0].isdigit():
            total += 1
            if stack:
                stack[-1] += 1
    return longest, total


def signature(res):
    """What can be seen of a model, as something to compare"""
    return [(p["id"], p.get("defaultName"), p.get("volume"), tuple(p.get("bbox") or ()), len(p.get("faces") or ()),
             tuple(tuple(f.get("c") or ()) + (f.get("area"),) for f in (p.get("faces") or ())[:200])) for p in res.get("parts", [])]


def other_values(p, v):
    """Values to try for an input instead of v"""
    t = p["type"]
    if t == "boolean":
        return [not v]
    if t == "choice":
        return [o for o in p["options"] if o != v]
    if t == "text":
        return [str(v or "") + "B"]
    if t not in NUMBERS or not isinstance(v, (int, float)):
        return []
    lo, hi = p.get("min", float("-inf")), p.get("max", float("inf"))
    step = 1 if t == "integer" else 10.0 if v == 0 and t == "angle" else 1.0 if v == 0 else abs(v) * 0.15
    tries = [v + step, v - step] + ([max(v // 2, lo) if t == "integer" else v / 2] if v else [])
    return [x for x in tries if lo <= x <= hi and x != v]


def condition(p, params, vals):
    """The values with which an input is shown ('shown if'), from vals"""
    si = p.get("shownIf")
    if not si:
        return vals
    q = next((x for x in params if x["key"] == si["key"]), None)
    if q is None:
        return vals
    if si["op"] == "==":
        return dict(vals, **{q["key"]: si["value"]})
    if vals.get(q["key"]) == si["value"]:
        alt = other_values(q, si["value"])
        return dict(vals, **{q["key"]: alt[0]}) if alt else vals
    return vals


def examine(build, params, vals, report=lambda done, total, text: None):
    """build(values) -> (model result, error text or None). Returns {"changed": [...], "dead": [...], "failed": {...}}."""
    t0 = time.time()
    own = [p for p in params if p["type"] not in SELECTIONS]
    sigs = {}

    def run(v):
        k = repr(sorted(v.items(), key=lambda kv: kv[0]))
        if k not in sigs:
            res, err = build(v)
            sigs[k] = (None if err else signature(res), err)
        return sigs[k]

    # an input may only matter together with others (the camber position of an airfoil without camber): so it is also
    # tried with all numbers changed, with all of them halved (a depth may go right through the test model), and with every switch and choice the other way
    bases = [vals]
    moved = dict(vals)
    for p in own:
        if p["type"] in NUMBERS:
            alt = other_values(p, vals.get(p["key"]))
            if alt:
                moved[p["key"]] = alt[0]
    small = {k: v for k, v in vals.items()}
    for p in own:
        v = vals.get(p["key"])
        if p["type"] in NUMBERS and isinstance(v, (int, float)) and v / 2 >= p.get("min", float("-inf")):
            small[p["key"]] = v // 2 if p["type"] == "integer" and v > 1 else v if p["type"] == "integer" else v / 2
    bases += [moved, small]
    for p in own:
        if p["type"] in ("boolean", "choice"):
            bases += [dict(vals, **{p["key"]: o}) for o in other_values(p, vals.get(p["key"]))]
    out = {"changed": [], "dead": [], "failed": {}, "untested": []}
    for i, p in enumerate(own):
        report(i, len(own), "input")
        verdict, why = None, None
        for b in bases:
            if time.time() - t0 > SECONDS:
                break
            b = condition(p, params, b)
            s0, e0 = run(b)
            if e0:
                continue
            for v in other_values(p, b.get(p["key"])):
                s1, e1 = run(dict(b, **{p["key"]: v}))
                if e1:
                    why = why or "%s = %s: %s" % (p["label"], v, e1)
                elif s1 != s0:
                    verdict = "changed"
                    break
                else:
                    verdict = "dead"
            if verdict == "changed":
                break
        if verdict:
            out[verdict].append(p["key"])
        elif why is None:
            out["untested"].append(p["key"])
        if why:
            out["failed"][p["key"]] = why
    return out
