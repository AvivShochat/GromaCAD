"""sculpt: "Edit organically" for AI agents. The strokes are worked out in brushes.py and stored as the window stores them."""
from groma_sdk import PART, AgentError, Session, next_name, uid

DETAIL = {"low": 32, "medium": 64, "high": 128, "very high": 160, "ultra": 320}
MAX_TOUCHES = 20000


def _vec(v, what):
    try:
        x = [float(q) for q in v]
    except (TypeError, ValueError):
        x = []
    if len(x) != 3:
        raise AgentError("%s must be [x, y, z] in mm" % what)
    return x


class Skin:
    """The part as it is before the sculpt, to find which face a place is on."""

    def __init__(self, np, p):
        self.np, self.faces = np, p["faces"]
        X = np.array(p["verts"], float).reshape(-1, 3)[np.array(p["idx"], int).reshape(-1, 3)]
        self.a, self.ab, self.ac = X[:, 0], X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]
        self.X, self.face = X, np.zeros(len(X), int)
        for start, count, fi in p["groups"]:
            self.face[start:start + count] = fi
        n = np.cross(self.ab, self.ac)
        self.n = n / np.maximum(np.linalg.norm(n, axis=1), 1e-30)[:, None]
        self.size = float((X.max((0, 1)) - X.min((0, 1))).max())
        self.middle = (X.max((0, 1)) + X.min((0, 1))) / 2

    def distances(self, q):
        """(distance to each triangle, the nearest place on each)"""
        np, ab, ac, ap = self.np, self.ab, self.ac, q - self.a
        dot = lambda x, y: (x * y).sum(1)
        d00, d01, d11, d20, d21 = dot(ab, ab), dot(ab, ac), dot(ac, ac), dot(ap, ab), dot(ap, ac)
        den = np.maximum(d00 * d11 - d01 * d01, 1e-30)
        v, w = (d11 * d20 - d01 * d21) / den, (d00 * d21 - d01 * d20) / den
        best = self.a + v[:, None] * ab + w[:, None] * ac
        far = np.where((v >= 0) & (w >= 0) & (v + w <= 1), dot(best - q, best - q), np.inf)
        for i in range(3):
            o, e = self.X[:, i], self.X[:, (i + 1) % 3] - self.X[:, i]
            t = np.clip(dot(q - o, e) / np.maximum(dot(e, e), 1e-30), 0, 1)
            c = o + t[:, None] * e
            d = dot(c - q, c - q)
            best, far = np.where((d < far)[:, None], c, best), np.minimum(d, far)
        return np.sqrt(far), best

    def ref(self, part, i):
        f = self.faces[i]
        return {"kind": "face", "part": part, "c": f["c"], "n": f["n"], "planar": bool(f.get("planar"))}

    def triangle(self, i, area):
        """Could this be one of a mesh's triangles? They come as one region, so one of them is enough."""
        f = self.faces[i]
        return bool(f.get("planar")) and len(self.faces) > 40 and f.get("area", 0) < 0.03 * area


def _strokes(a):
    from . import brushes
    out = []
    for k, st in enumerate(a["strokes"] or []):
        at = "Stroke %d: " % (k + 1)
        if not isinstance(st, dict) or st.get("brush") not in brushes.BRUSHES:
            raise AgentError(at + "brush must be one of " + ", ".join(brushes.BRUSHES))
        path = st.get("path") or []
        path = [path] if path and not isinstance(path[0], (list, tuple)) else path
        if not path:
            raise AgentError(at + "path needs at least one point [x, y, z] on the part")
        r = float(st.get("radius") or 0)
        if r <= 0:
            raise AgentError(at + "radius must be more than 0 mm")
        grab = st["brush"] == "grab"
        if grab and not st.get("move"):
            raise AgentError(at + "grab needs move [dx, dy, dz]: how far to drag what is at the first point of path")
        height = st["brush"] in ("clay", "inflate", "crease")
        out.append({"brush": st["brush"], "path": [_vec(p, at + "each point of path") for p in path][:1 if grab else None], "r": r,
                    "move": _vec(st["move"], at + "move") if grab else None,
                    "depth": float(st["depth"]) if height and st.get("depth") is not None else r / 4,
                    "strength": min(1.0, max(0.0, float(st.get("strength") or 0.5))), "times": min(50, max(1, int(st.get("times") or 1)))})
    if not out:
        raise AgentError("strokes is empty")
    return out


def sculpt(host, a):
    try:
        import numpy as np
    except ImportError:
        raise AgentError("Sculpting needs the FreeCAD engine")
    from . import brushes
    s, strokes = Session(host, a), _strokes(a)
    flips = [{"x": 0, "y": 1, "z": 2}.get(m, -1) for m in a.get("mirror") or []]
    if -1 in flips:
        raise AgentError("mirror is a list of 'x', 'y' and 'z'")
    feats, rb = s.studio["features"], s.studio.get("rollback")
    old = s.find_feature(a["feature"]) if a.get("feature") else None
    if old:
        if old["type"] != "organic" or not old.get("faces"):
            raise AgentError("%s is not a sculpt" % old["name"])
        before, f = feats[:feats.index(old)], dict(old, faces=list(old["faces"]), patches=list(old.get("patches") or []))
        pid = f["faces"][0]["part"]
    else:
        before = feats if rb is None else feats[:rb]
        pid = s.find_part(a.get("part"))["id"]
        f = {"id": uid("F"), "type": "organic", "name": a.get("name") or next_name(s.studio, "Organic"), "faces": [], "patches": [],
             "cells": 64, "flatRim": False, "softEdges": False}
    if a.get("detail"):
        if a["detail"] not in DETAIL:
            raise AgentError("detail must be one of " + ", ".join(DETAIL))
        if old and DETAIL[a["detail"]] != old.get("cells") and any(p.get("grid") for p in f["patches"]):
            raise AgentError("The detail of a sculpt that is already there can't be changed here. Make a new one, or change it in the window")
        f["cells"] = DETAIL[a["detail"]]
    if a.get("move_edges") is not None:
        f["softEdges"] = bool(a["move_edges"])

    def probe():
        res = host.regen(before + [dict(f, live={"have": []})], None)
        err = (res.get("errors") or {}).get(f["id"])
        if err:
            raise AgentError("This can't be sculpted: %s" % err)
        lay = (res.get("patterns") or {}).get(f["id"])
        if lay is None:
            raise AgentError("Sculpting needs the FreeCAD engine")
        return res, lay

    res, lay = probe()
    part = next((p for p in res["parts"] if p["id"] == pid), None)
    if not part or not part["groups"]:
        raise AgentError("The sculpted part is no longer there")
    skin = Skin(np, part)
    area = sum(x.get("area", 0) for x in part["faces"])

    # every touch: where it is, and on which face
    touches, wanted = [], {}
    for k, st in enumerate(strokes):
        pts, adds = brushes.along(st["path"], st["r"])
        st["passes"] = brushes.passes(st["brush"], st["depth"], st["r"], adds) if st["brush"] in ("clay", "inflate", "crease") else (st["times"], st["strength"])
        images = [[]]
        for x in sorted(set(flips)):
            images += [i + [x] for i in images]
        rows = []
        for q in pts:
            row = []
            for flip in images:
                p, sign = q.copy(), np.ones(3)
                p[flip], sign[flip] = 2 * skin.middle[flip] - p[flip], -1
                far, near = skin.distances(p)
                t = int(far.argmin())
                if not old and far[t] > st["r"] and not flip and any(np.allclose(p, x) for x in st["path"]):
                    raise AgentError("Stroke %d: %s is %.1f mm away from the part. Points must be on its surface (get_part_geometry, or "
                                     "screenshot, shows where that is)" % (k + 1, [round(float(x), 2) for x in p], far[t]))
                wanted[int(skin.face[t])] = True
                if f["softEdges"]:
                    for i in np.unique(skin.face[(far < st["r"]) & (skin.n @ skin.n[t] > -0.3)]):
                        wanted[int(i)] = True
                # a path's straight line may cut through a bend: back to the surface. Points that were given stay.
                row.append((p if old else near[t], int(skin.face[t]), sign))
            rows.append(row)
        touches.append(rows)
    if sum(len(r) * len(r[0]) * st["passes"][0] for r, st in zip(touches, strokes)) > MAX_TOUCHES:
        raise AgentError("That is too much for one call: use fewer strokes, a larger radius or less depth")

    # the faces they are on get a grid each; the triangles of a figure or a scan one for all
    while True:
        on = {}
        for k, p in enumerate(lay["patches"]):
            if p.get("error"):
                raise AgentError("This can't be sculpted: %s" % p["error"])
            net = p.get("same", k)
            if p.get("own"):
                on.update((int(i), net) for i in brushes._raw(p["own"], "<u4"))
            c = np.array(f["faces"][k]["c"])
            on[min(range(len(skin.faces)), key=lambda i: float(((np.array(skin.faces[i]["c"]) - c) ** 2).sum()))] = net
        more = [i for i in wanted if i not in on]
        if not more:
            break
        small = [i for i in more if skin.triangle(i, area)]
        for i in [i for i in more if i not in small] + small[:1]:
            f["faces"].append(skin.ref(pid, i))
            f["patches"].append({})
        _, lay = probe()

    nets, number = [], {}
    for k, p in enumerate(lay["patches"]):
        if "same" not in p:
            number[k] = len(nets)
            nets.append(brushes.Net(p, f["patches"][k] if k < len(f["patches"]) else None))
    body = brushes.Body(nets, [[number[x], sx, number[y], sy, rev] for x, sx, y, sy, rev in lay.get("links") or []])
    told = []
    for st, rows in zip(strokes, touches):
        was, hit = body.P.copy(), 0
        place = lambda p, face: body.on_surface(p, number[on[face]])
        if st["brush"] == "grab":
            hit = body.grab([(*place(p, face), np.array(st["move"]) * sign) for p, face, sign in rows[0]], st["r"])
        else:
            n, strength = st["passes"]
            for _ in range(n):
                for row in rows:
                    for p, face, _sign in row:
                        c, normal = place(p, face)
                        hit += body.dab(st["brush"], c, st["r"], strength, -1 if st["depth"] < 0 else 1, normal)
        moved = float(np.linalg.norm(body.P - was, axis=1).max())
        told.append({"brush": st["brush"], "moved_up_to_mm": round(moved, 3)})
        if not hit:
            told[-1]["note"] = "Nothing moved: the radius is smaller than the grid (use a higher detail or a larger radius), or all of it is at an edge, which holds still"
    done = body.patches()
    keep = [k for k in number if done[number[k]].get("disp")]
    if not keep:
        raise AgentError("The strokes moved nothing. " + next((t["note"] for t in told if t.get("note")), "Use more strength or depth"))
    f["faces"], f["patches"] = [f["faces"][k] for k in keep], [done[number[k]] for k in keep]
    try:
        if old:
            now = dict(old)
            old.update(f)
            res = s.result(refresh=True)
            if f["id"] in res.get("errors", {}):
                old.clear()
                old.update(now)
                raise AgentError("%s failed: %s" % (f["name"], res["errors"][f["id"]]))
            s.save()
            out = s.summary(feature=old)
        else:
            out = s.add_feature(f)
    except AgentError as e:
        raise AgentError("%s. Nothing was changed: try less depth, a smaller radius next to edges, or a smooth stroke at the end" % str(e).rstrip("."))
    out["strokes"] = told
    return out


N, P3 = {"type": "number"}, {"type": "array", "items": {"type": "number"}}
TOOLS = [(
    "sculpt",
    "Sculpt a part with brushes, like clay (experimental): grips, housings, faces, figures. Works on any solid part, also on imported "
    "figures and scans made of triangles. Only what the strokes touch changes; holes and edges hold still, and holes, fillets and "
    "other exact features work afterwards. It becomes one feature; give feature to add strokes to a sculpt that is already there. "
    "Strokes happen in order, each {brush, path, radius, ...}: path is one point or several [x,y,z] on the surface (straight lines "
    "between them are laid onto the surface). Brushes: clay (build up), inflate (swell outwards), crease (sharp ridge) take depth, the "
    "height in mm it should reach about, negative pushes in; smooth, flatten, erase (back to the original) take strength 0..1 and times; "
    "grab drags what is at the first point by move [dx,dy,dz]. Begin with a large radius for the big shapes, then smaller ones, and "
    "end with smooth. Keep depth below about the radius, and below the wall thickness when pushing in. A sculpt that would run "
    "through itself is refused and nothing changes. Check the result with screenshot.",
    {"part": PART, "feature": {"type": "string", "description": "An existing sculpt to go on with"},
     "strokes": {"type": "array", "items": {"type": "object", "properties": {
         "brush": {"type": "string", "enum": ["clay", "inflate", "crease", "smooth", "flatten", "erase", "grab"]},
         "path": {"type": "array", "items": P3, "description": "[[x,y,z], ...] on the surface, mm"},
         "radius": {"type": "number", "description": "Of the brush, mm; it fades out towards its rim"},
         "depth": {"type": "number", "description": "clay, inflate, crease: height in mm (default a quarter of the radius), negative: inwards"},
         "strength": {"type": "number", "description": "smooth, flatten, erase: 0..1, default 0.5"},
         "times": {"type": "integer", "description": "smooth, flatten, erase: how often to go over the path, default 1"},
         "move": dict(P3, description="grab: [dx,dy,dz] mm")}, "required": ["brush", "path", "radius"]}},
     "mirror": {"type": "array", "items": {"type": "string", "enum": ["x", "y", "z"]},
                "description": "Repeat each stroke on the other side of the part's middle along these axes"},
     "detail": {"type": "string", "enum": list(DETAIL), "description": "Of a new sculpt: points along the longer side, 32 to 320 (default medium, 64). "
                                                                         "Finer is slower"},
     "move_edges": {"type": "boolean", "description": "Let edges between two flat or lofted sides move (only edges that run along a whole side of both)"},
     "name": {"type": "string"}},
    ["strokes"], sculpt)]
