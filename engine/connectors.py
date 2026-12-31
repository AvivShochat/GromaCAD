"""Mate connectors: where a mate sits on a part, read from a face or edge record of a rebuilt part, and kept on that
face or edge when the part changes size. Twin of ui/js/connectors.js (the notes are there). Works on the tessellated
part records ({"faces": [...], "edges": [...]}), so it needs no FreeCAD."""
import math


def _sub(a, b):
    return [a[k] - b[k] for k in range(3)]


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a) or 1.0
    return [x / n for x in a]


def type_of(kind, e):
    if kind == "edge":
        return e.get("kind") or "curve"
    return "plane" if e.get("planar") else e.get("surf") or "free"


def frame_of(kind, e):
    """{o, z, label} of a face or edge record, or None where a mate can't sit"""
    if kind == "edge":
        if e.get("kind") == "circle":
            return {"o": e["center"], "z": e["axis"], "label": "Circular edge"}
        if e.get("kind") == "line" and e.get("a") and e.get("b"):
            return {"o": [(x + y) / 2 for x, y in zip(e["a"], e["b"])], "z": _unit(_sub(e["b"], e["a"])), "label": "Edge midpoint"}
        return None
    if not e.get("c") or not e.get("n"):
        return None
    if e.get("planar"):
        return {"o": e["c"], "z": e["n"], "label": "Face center"}
    if e.get("axis") and e.get("axisPt"):
        t = _dot(_sub(e["c"], e["axisPt"]), e["axis"])
        return {"o": [x + t * a for x, a in zip(e["axisPt"], e["axis"])], "z": e["axis"], "label": "Cylinder axis"}
    if e.get("surf") == "sphere" and e.get("center"):
        return {"o": e["center"], "z": e["n"], "label": "Ball center"}
    return {"o": e["c"], "z": e["n"], "label": "Face"}


def touch_of(kind, e):
    """the same for a tangent mate, with surf (None: only its outline can touch), or None"""
    f = frame_of(kind, e)
    if f is None:
        return None
    if kind == "edge":
        return dict(f, label="Straight edge", surf={"t": "cyl", "r": 0}) if e.get("kind") == "line" else None
    r = -e["r"] if e.get("inner") and e.get("r") is not None else e.get("r")
    if e.get("planar"):
        return dict(f, label="Flat face", surf={"t": "plane"})
    if e.get("surf") == "cylinder":
        return dict(f, label="Round face", surf={"t": "cyl", "r": r})
    if e.get("surf") == "sphere":
        return dict(f, label="Ball face", surf={"t": "sph", "r": r})
    if e.get("surf") == "cone":
        s = -1 if _dot(_sub(e["c"], e["axisPt"]), e["axis"]) < 0 else 1
        return {"o": e["axisPt"], "z": [s * x for x in _unit(e["axis"])], "label": "Cone", "surf": {"t": "cone", "a": math.radians(abs(e["angle"]))}}
    return dict(f, surf=None)


def ref_of(kind, e):
    out = {"k": kind, "t": type_of(kind, e), "c": frame_of(kind, e)["o"] if kind == "edge" else e["c"]}
    if kind == "face":
        out["n"] = e["n"]
    if e.get("r") is not None:
        out["r"] = e["r"]
    return out


def _same(r, q):
    return (q["t"] == r["t"] and _norm(_sub(q["c"], r["c"])) < 2e-3 and (not r.get("n") or _dot(q["n"], r["n"]) > 0.9999)
            and abs((q.get("r") or 0) - (r.get("r") or 0)) < 2e-3)


def find(part, r):
    """(index, record, exact) the signature means in this part: itself, else the nearest of its kind facing the same way"""
    best, bd = None, float("inf")
    for i, e in enumerate(part.get("edges" if r["k"] == "edge" else "faces") or []):
        if type_of(r["k"], e) != r["t"] or frame_of(r["k"], e) is None:
            continue
        q = ref_of(r["k"], e)
        if _same(r, q):
            return i, e, True
        if r["t"] == "plane" and _dot(e["n"], r["n"]) < 0.99:
            continue
        d = _norm(_sub(q["c"], r["c"])) + abs((q.get("r") or 0) - (r.get("r") or 0))
        if d < bd:
            best, bd = (i, e, False), d
    return best


def guess(part, c):
    """signature of a connector made before they were kept, while it still sits exactly on something"""
    kind = {"Face center": "face", "Circular edge": "edge", "Edge midpoint": "edge"}.get(c.get("label"))
    for e in (part.get("edges" if kind == "edge" else "faces") or []) if kind else []:
        f = frame_of(kind, e)
        if f and f["label"] == c["label"] and _norm(_sub(f["o"], c["o"])) < 2e-3 and _dot(_unit(f["z"]), _unit(c["z"])) > 0.9999:
            return ref_of(kind, e)
    return None


def stamp(part):
    return "%s|%s" % (_js(part.get("volume")), ",".join("%.4f" % x for x in part.get("bbox") or []))


def _js(v):
    """a number as JavaScript writes it, so the window and the engine agree on a stamp"""
    return "undefined" if v is None else str(int(v)) if float(v).is_integer() else repr(float(v))


def follow(mate, c, part, outline):
    """Put one connector back on its face or edge. outline(index) -> the face's outline or None. True when it moved."""
    if not c.get("ref"):
        r = guess(part, c)
        if r:
            c["ref"] = r
        return False
    hit = find(part, c["ref"])
    if hit is None:
        return False
    i, e, exact = hit
    kind, moved = c["ref"]["k"], False
    prof = (c.get("surf") or {}).get("t") == "prof"
    if not exact:
        f = touch_of(kind, e) if mate["type"] == "tangent" else frame_of(kind, e)
        c["ref"] = ref_of(kind, e)
        moved = True
        if not prof and f and f.get("surf", True) is not None:
            if c["ref"]["t"] != "plane" and (f.get("surf") or {}).get("t") != "cone" and _dot(f["z"], c["z"]) < 0:
                f = dict(f, z=[-x for x in f["z"]])         # axes and edges keep their direction
            c.update(f)
    if prof and c.get("stamp") != stamp(part):
        o = outline(i)
        c["stamp"] = stamp(part)
        if o:
            c.update(o=o["o"], z=o["z"], surf=o["surf"])
            moved = True
    return moved
