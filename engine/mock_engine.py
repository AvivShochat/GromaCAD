"""Stand-in engine for UI development without FreeCAD.

Same request/response shape as regen.regenerate, but geometry is approximate:
rectangles and circles become prisms, 'add' merges meshes without a boolean,
'remove'/'intersect'/fillet/chamfer are reported as unsupported in mock mode.
"""
import json
import math
import os

import mathx
import plugins
import sketchsolve
import textoutline

DOC_DIR = None


def sketch_to_entities(sk):
    pts = sk.get("points", {})
    P = lambda i: [pts.get(i, {}).get("x", 0.0), pts.get(i, {}).get("y", 0.0)]
    out = []
    for c in sk.get("curves", []):
        base = {"id": c["id"], "construction": bool(c.get("construction"))}
        t = c["type"]
        if t == "line":
            out.append(dict(base, type="line", a=P(c["p1"]), b=P(c["p2"])))
        elif t == "circle":
            out.append(dict(base, type="circle", c=P(c["c"]), r=c["r"]))
        elif t == "ellipse":
            out.append(dict(base, type="ellipse", c=P(c["c"]), a=P(c["a"]), r=c["r"]))
        elif t == "spline":
            out.append(dict(base, type="spline", pts=[P(i) for i in c["pts"]], closed=bool(c.get("closed"))))
        elif t == "text":
            e = textoutline.entity(c, P)
            if e:
                out.append(dict(base, **e))
        elif t == "arc":
            C, S, E = P(c["c"]), P(c["s"]), P(c["e"])
            a0 = math.atan2(S[1] - C[1], S[0] - C[0])
            a1 = math.atan2(E[1] - C[1], E[0] - C[0])
            while a1 <= a0:
                a1 += 2 * math.pi
            out.append(dict(base, type="arc", c=C, r=math.hypot(S[0] - C[0], S[1] - C[1]), a0=a0, a1=a1))
    for pid, p in pts.items():      # points drawn on their own (hole positions, pattern points)
        if p.get("standalone"):
            out.append({"id": pid, "type": "point", "p": [p.get("x", 0.0), p.get("y", 0.0)]})
    return out


def sketches_to_entities(features):
    features = sketchsolve.followed(features)
    return [dict(f, entities=sketch_to_entities(f["sketch"])) if f.get("type") == "sketch" and "sketch" in f else f for f in features]


def load_studio_features(doc, tab):
    if not doc or not tab:
        return None
    path = os.path.join(DOC_DIR or "", doc + ".json")
    if not DOC_DIR or not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    for t in d.get("tabs", []):
        if t.get("id") == tab and t.get("type") == "partStudio":
            return sketches_to_entities(t.get("features", []))
    return None


PLANES = {
    "Top": ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "Front": ((0, 0, 0), (1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "Right": ((0, 0, 0), (0, 1, 0), (0, 0, 1), (1, 0, 0)),
}


def add(a, b): return tuple(x + y for x, y in zip(a, b))
def mul(a, s): return tuple(x * s for x in a)
def sub(a, b): return tuple(x - y for x, y in zip(a, b))
def r4(v): return [round(x, 4) for x in v]


def to_world(fr, p):
    o, x, y, _ = fr
    return add(o, add(mul(x, p[0]), mul(y, p[1])))


def loop_points(e, fr):
    if e["type"] == "rect":
        (x1, y1), (x2, y2) = e["p1"], e["p2"]
        pts = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
        # keep CCW in sketch coords
        area = sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4))
        if area < 0:
            pts.reverse()
        return [to_world(fr, p) for p in pts], abs(area) / 2
    if e["type"] == "circle":
        cx, cy = e["c"]
        r = e["r"]
        n = 48
        return [to_world(fr, (cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)))
                for i in range(n)], math.pi * r * r
    if e["type"] == "ellipse":
        cx, cy = e["c"]
        u = (e["a"][0] - cx, e["a"][1] - cy)
        L = math.hypot(*u) or 1
        w = (-u[1] / L * e["r"], u[0] / L * e["r"])
        n = 48
        pts = [to_world(fr, (cx + u[0] * math.cos(2 * math.pi * i / n) + w[0] * math.sin(2 * math.pi * i / n),
                             cy + u[1] * math.cos(2 * math.pi * i / n) + w[1] * math.sin(2 * math.pi * i / n))) for i in range(n)]
        return pts, math.pi * L * e["r"]
    if e["type"] == "spline" and e.get("closed"):
        return [to_world(fr, p) for p in e["pts"]], abs(poly_area([tuple(p) for p in e["pts"]]))
    return None, 0


def poly_area(pts):
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
               for i in range(len(pts))) / 2.0


def chain_loops(ents):
    """Join line/arc pieces end-to-end into closed polygons (sketch coords)."""
    pieces = []
    for e in ents:
        if e["type"] == "line":
            pieces.append([tuple(e["a"]), tuple(e["b"])])
        elif e["type"] == "spline" and not e.get("closed"):
            pieces.append([tuple(p) for p in e["pts"]])
        elif e["type"] == "arc":
            n = 24
            pieces.append([(e["c"][0] + e["r"] * math.cos(e["a0"] + (e["a1"] - e["a0"]) * i / n),
                            e["c"][1] + e["r"] * math.sin(e["a0"] + (e["a1"] - e["a0"]) * i / n)) for i in range(n + 1)])
    key = lambda p: (round(p[0], 5), round(p[1], 5))
    loops = []
    used = [False] * len(pieces)
    for i in range(len(pieces)):
        if used[i]:
            continue
        used[i] = True
        chain = list(pieces[i])
        progressed = True
        while progressed and key(chain[0]) != key(chain[-1]):
            progressed = False
            for j in range(len(pieces)):
                if used[j]:
                    continue
                pj = pieces[j]
                if key(pj[0]) == key(chain[-1]):
                    chain += pj[1:]
                elif key(pj[-1]) == key(chain[-1]):
                    chain += list(reversed(pj))[1:]
                else:
                    continue
                used[j] = True
                progressed = True
                break
        if len(chain) > 3 and key(chain[0]) == key(chain[-1]):
            loops.append(chain[:-1])
    return loops


def prism(loop, d):
    """Fan-triangulated convex prism. Returns verts, idx, groups, faces, edges."""
    n = len(loop)
    top = [add(p, d) for p in loop]
    verts, idx, groups, faces, edges = [], [], [], [], []

    def face(poly_pts, tris, normal):
        base = len(verts) // 3
        for p in poly_pts:
            verts.extend(r4(p))
        start = len(idx) // 3
        for t in tris:
            idx.extend((base + t[0], base + t[1], base + t[2]))
        groups.append([start, len(tris), len(faces)])
        c = mul(tuple(map(sum, zip(*poly_pts))), 1.0 / len(poly_pts))
        faces.append({"c": r4(c), "n": r4(normal), "planar": True})

    dl = math.sqrt(sum(x * x for x in d)) or 1
    nd = mul(d, 1 / dl)
    face(list(reversed(loop)), [(0, i, i + 1) for i in range(1, n - 1)], mul(nd, -1))
    face(top, [(0, i, i + 1) for i in range(1, n - 1)], nd)
    smooth = n > 8
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        at, bt = top[i], top[(i + 1) % n]
        e = sub(b, a)
        nrm = (e[1] * nd[2] - e[2] * nd[1], e[2] * nd[0] - e[0] * nd[2], e[0] * nd[1] - e[1] * nd[0])
        ln = math.sqrt(sum(x * x for x in nrm)) or 1
        face([a, b, bt, at], [(0, 1, 2), (0, 2, 3)], mul(nrm, 1 / ln))
        if not smooth:
            edges.append({"p": r4(a) + r4(at), "c": r4(mul(add(a, at), 0.5)), "kind": "line", "a": r4(a), "b": r4(at)})
    for ring in (loop, top):
        if smooth:  # treat many-sided loops as circles (mock circles are 48-gons)
            c = mul(tuple(map(sum, zip(*ring))), 1.0 / n)
            rr = math.sqrt(sum((x - y) ** 2 for x, y in zip(ring[0], c)))
            pts = []
            for p in ring + [ring[0]]:
                pts.extend(r4(p))
            edges.append({"p": pts, "c": r4(ring[0]), "kind": "circle", "center": r4(c), "axis": r4(nd), "r": round(rr, 4),
                          "len": round(2 * math.pi * rr, 4)})
            continue
        for i in range(n):
            a, b = ring[i], ring[(i + 1) % n]
            edges.append({"p": r4(a) + r4(b), "c": r4(mul(add(a, b), 0.5)), "kind": "line", "a": r4(a), "b": r4(b),
                          "len": round(math.dist(a, b), 4)})
    return verts, idx, groups, faces, edges


class MockContext:
    """What a plugin's mock builder gets: add parts as meshes (add_box for a quick stand-in)."""

    def __init__(self, parts, order, counter):
        self.parts, self.order, self.counter = parts, order, counter

    def add_part(self, pid, mesh):
        if pid not in self.parts:
            self.order.append(pid)
            self.counter[0] += 1
        self.parts[pid] = dict(mesh, id=pid, defaultName=mesh.get("defaultName") or "Part %d" % self.counter[0])

    def add_picture(self, fid, pid, pic):
        """a picture shown on a part (plugins/photos)"""
        self.parts[pid] = dict(self.parts[pid], pictures=[q for q in self.parts[pid].get("pictures", []) if q["id"] != fid] + [dict(pic, id=fid)])

    def add_box(self, pid, lo, hi):
        loop = [(lo[0], lo[1], lo[2]), (hi[0], lo[1], lo[2]), (hi[0], hi[1], lo[2]), (lo[0], hi[1], lo[2])]
        verts, idx, groups, faces, edges = prism(loop, (0, 0, hi[2] - lo[2]))
        self.add_part(pid, {"verts": verts, "idx": idx, "groups": groups, "faces": faces, "edges": edges, "volume": 0})


def regenerate(features, rollback=None, detail="fine"):
    rollback = len(features) if rollback is None else rollback
    features = mathx.resolve_features(features)
    parts, order, sketches, errors, datums = {}, [], {}, {}, {}
    counter = [0]
    blocked = None
    for i, f in enumerate(features):
        if i >= rollback or f.get("suppressed"):
            continue
        t = f["type"]
        if blocked:          # an earlier feature's plugin is missing: the rest waits (see regen.Studio.run)
            errors[f["id"]] = "Not rebuilt: %s above %s" % (blocked[0], blocked[1][0].lower() + blocked[1][1:])
            continue
        if not plugins.known_feature(t):
            errors[f["id"]] = plugins.missing_feature_message(t)
            blocked = ("“%s”" % (f.get("name") or t), errors[f["id"]])
            continue
        entry = plugins.feature_entry(t)
        if entry and entry.get("plugin"):     # a plugin's feature: its mock stand-in, if it has one
            if not entry.get("mock"):
                errors[f["id"]] = "Mock engine: %s needs the FreeCAD engine" % t
                continue
            ctx = MockContext(parts, order, counter)
            try:
                entry["mock"](ctx, f)
            except plugins.FeatureError as e:
                errors[f["id"]] = str(e)
            except Exception as e:
                errors[f["id"]] = "Regeneration failed: %s" % e
            continue
        if f.get("__exprError"):
            errors[f["id"]] = "Expression error: " + f["__exprError"]
            continue
        if t in ("variable", "configuration"):
            continue
        if f.get("__deferred"):     # picked edges: the mock has no exact geometry, use the values seen at pick time
            try:
                f = mathx.resolve_deferred(f, lambda ref: (float(ref.get("len") or 0), ref.get("r")))
            except mathx.MathError as e:
                errors[f["id"]] = "Expression error: %s" % e
                continue
        if t == "sketch":
            plane = f.get("plane")
            if isinstance(plane, dict) and plane.get("kind") == "plane":
                plane = {"kind": "datum", "id": plane["datum"]} if plane.get("datum") else plane.get("name")
            if isinstance(plane, dict) and plane.get("kind") == "face":
                fr = (tuple(plane.get("c", (0, 0, 0))), (1, 0, 0), (0, 1, 0), tuple(plane.get("n", (0, 0, 1))))
                n = fr[3]
                ref = (1, 0, 0) if abs(n[0]) < 0.9 else (0, 1, 0)
                dot = sum(a * b for a, b in zip(ref, n))
                x = sub(ref, mul(n, dot))
                lx = math.sqrt(sum(v * v for v in x))
                x = mul(x, 1 / lx)
                y = (n[1] * x[2] - n[2] * x[1], n[2] * x[0] - n[0] * x[2], n[0] * x[1] - n[1] * x[0])
                o = mul(n, sum(a * b for a, b in zip(fr[0], n)))
                fr = (o, x, y, n)
            elif isinstance(plane, dict) and plane.get("kind") == "datum":
                fr = datums.get(plane.get("id"), PLANES["Top"])
            else:
                fr = PLANES.get(plane or "Top")
            regs = []
            ents = [e for e in f.get("entities", []) if not e.get("construction")]
            for loop2d in chain_loops(ents):
                pts = [to_world(fr, p) for p in loop2d]
                area = poly_area(loop2d)
                if area < 0:
                    pts.reverse()
                c = mul(tuple(map(sum, zip(*pts))), 1.0 / len(pts))
                verts = []
                for p in pts:
                    verts.extend(r4(p))
                idx = []
                for k in range(1, len(pts) - 1):
                    idx.extend((0, k, k + 1))
                regs.append({"c": r4(c), "a": round(abs(area), 4), "verts": verts, "idx": idx, "_loop": pts})
            for e in ents:
                pts, area = loop_points(e, fr)
                if pts:
                    c = mul(tuple(map(sum, zip(*pts))), 1.0 / len(pts))
                    verts = []
                    for p in pts:
                        verts.extend(r4(p))
                    idx = []
                    for k in range(1, len(pts) - 1):
                        idx.extend((0, k, k + 1))
                    regs.append({"c": r4(c), "a": round(area, 4), "verts": verts, "idx": idx, "_loop": pts})
            for e in ents:                   # sketch text: one region for the whole text (letters drawn without their holes)
                if e["type"] != "text":
                    continue
                loops = [[to_world(fr, p) for p in c] for c in textoutline.polylines(e)]
                verts, idx, area = [], [], 0
                for c2, loop in zip(textoutline.polylines(e), loops):
                    k0 = len(verts) // 3
                    for p in loop:
                        verts.extend(r4(p))
                    for k in range(1, len(loop) - 1):
                        idx.extend((k0, k0 + k, k0 + k + 1))
                    area += abs(poly_area(c2))
                every = [p for loop in loops for p in loop]
                regs.append({"c": r4(mul(tuple(map(sum, zip(*every))), 1.0 / len(every))), "a": round(area, 4), "verts": verts, "idx": idx,
                             "_loop": max(loops, key=len)})
            sketches[f["id"]] = {"id": f["id"], "frame": {"o": r4(fr[0]), "x": r4(fr[1]), "y": r4(fr[2]),
                                                          "n": r4(fr[3])}, "regions": regs}
        elif t == "extrude":
            op = f.get("op", "new")
            if op not in ("new", "add"):
                errors[f["id"]] = "Mock engine: '%s' needs the FreeCAD engine" % op
                continue
            sel = f.get("regions") or []
            if not sel:
                errors[f["id"]] = "Select faces or sketch regions to extrude"
                continue
            depth = 2000.0 if f.get("endType") == "throughAll" else float(f.get("depth", 25))
            for k, ref in enumerate(sel):
                sk = sketches.get(ref.get("sketch"))
                if not sk or not sk["regions"]:
                    errors[f["id"]] = "Mock engine: only sketch regions can be extruded"
                    continue
                c = ref["c"]
                ra = ref.get("a")
                reg = min(sk["regions"], key=lambda r: math.sqrt(sum((a - b) ** 2 for a, b in zip(r["c"], c)))
                          + (abs(math.sqrt(r["a"]) - math.sqrt(ra)) if ra is not None else 0))
                n = sk["frame"]["n"]
                d = mul(n, depth * (-1 if f.get("flip") else 1))
                loop = reg["_loop"]
                if f.get("endType") == "symmetric":
                    loop = [add(p, mul(d, -0.5)) for p in loop]
                v, ix, g, fa, ed = prism(loop, d)
                pid = "%s.%d" % (f["id"], k)
                counter[0] += 1
                parts[pid] = {"id": pid, "defaultName": "Part %d" % counter[0], "verts": v, "idx": ix,
                              "groups": g, "faces": fa, "edges": ed, "volume": 0}
                order.append(pid)
        elif t == "plane":
            if f.get("planeType", "offset") != "offset":
                errors[f["id"]] = "This plane type needs the FreeCAD engine"
                continue
            base = f.get("ref")
            name = base if isinstance(base, str) else (base or {}).get("name")
            did = isinstance(base, dict) and (base.get("datum") or (base.get("kind") == "datum" and base.get("id")))
            if did:
                fr0 = datums.get(did)
            else:
                fr0 = PLANES.get(name)
            if not fr0:
                errors[f["id"]] = "Mock engine: plane on faces needs the FreeCAD engine"
                continue
            o, x, y, n = fr0
            dd = float(f.get("offset", 0)) * (-1 if f.get("flip") else 1)
            datums[f["id"]] = (add(o, mul(n, dd)), x, y, n)
        elif t in ("linearPattern", "mirror", "circularPattern"):
            ids = [r if isinstance(r, str) else r.get("part") for r in f.get("parts") or []]
            ids = [i for i in ids if i in parts]
            if not ids and not (f.get("what") == "feature" or f.get("mirrorType") == "feature"):
                errors[f["id"]] = "Select parts"
                continue
            if f.get("what") == "feature" or f.get("mirrorType") == "feature" or f.get("second"):
                errors[f["id"]] = "Mock engine: this pattern needs the FreeCAD engine"
                continue
            xforms = []
            if t == "linearPattern":
                dref = f.get("direction") or {}
                if dref.get("kind") == "axis":
                    d = tuple(dref["d"])
                elif dref.get("kind") == "edge" and dref.get("a") and dref.get("b"):
                    d = sub(dref["b"], dref["a"])
                else:
                    d = tuple(dref.get("n") or (1, 0, 0))
                ln = math.sqrt(sum(v * v for v in d)) or 1
                d = mul(d, (-1 if f.get("flip") else 1) / ln)
                for k in range(1, int(f.get("count", 2))):
                    off = mul(d, float(f.get("distance", 10)) * k)
                    xforms.append(lambda p, off=off: add(p, off))
            elif t == "mirror":
                pl = f.get("plane")
                name = pl if isinstance(pl, str) else (pl or {}).get("name")
                fr0 = PLANES.get(name) or (datums.get(pl.get("datum") or pl.get("id")) if isinstance(pl, dict) else None)
                if not fr0:
                    errors[f["id"]] = "Mock engine: mirror about faces needs the FreeCAD engine"
                    continue
                o, _, _, n = fr0
                def refl(p, o=o, n=n):
                    dd = sum((a - b) * c for a, b, c in zip(p, o, n))
                    return sub(p, mul(n, 2 * dd))
                xforms.append(refl)
            else:
                errors[f["id"]] = "Mock engine: circular pattern needs the FreeCAD engine"
                continue
            for k, xf in enumerate(xforms):
                for pid in ids:
                    src = parts[pid]
                    v = src["verts"]
                    nv = []
                    for i in range(0, len(v), 3):
                        nv.extend(r4(xf((v[i], v[i + 1], v[i + 2]))))
                    nid = "%s.%d" % (f["id"], len(order))
                    counter[0] += 1
                    flipw = t == "mirror"
                    idx = src["idx"]
                    if flipw:
                        idx = [idx[i + j] for i in range(0, len(idx), 3) for j in (0, 2, 1)]
                    faces = [{"c": r4(xf(tuple(fc["c"]))), "n": fc["n"], "planar": True} for fc in src["faces"]]
                    edges = [{"p": [c for i in range(0, len(e["p"]), 3) for c in r4(xf(tuple(e["p"][i:i + 3])))],
                              "c": r4(xf(tuple(e["c"])))} for e in src["edges"]]
                    parts[nid] = {"id": nid, "defaultName": "Part %d" % counter[0], "verts": nv, "idx": idx,
                                  "groups": src["groups"], "faces": faces, "edges": edges, "volume": 0}
                    order.append(nid)
        elif t == "transform":
            ids = [r if isinstance(r, str) else r.get("part") for r in f.get("parts") or []]
            ids = [i for i in ids if i in parts]
            if not ids:
                errors[f["id"]] = "Select parts to transform"
                continue
            tt = f.get("transformType", "translate")
            if tt == "translateXYZ":
                off = (float(f.get("dx", 0)), float(f.get("dy", 0)), float(f.get("dz", 0)))
            elif tt == "translate":
                dref = f.get("direction") or {}
                if dref.get("kind") == "plane":
                    d = PLANES.get(dref.get("name"), PLANES["Top"])[3]
                elif dref.get("kind") == "edge" and dref.get("a") and dref.get("b"):
                    d = sub(dref["b"], dref["a"])
                elif dref.get("n"):
                    d = tuple(dref["n"])
                else:
                    errors[f["id"]] = "Select a direction (edge, planar face or plane)"
                    continue
                ln = math.sqrt(sum(v * v for v in d)) or 1
                off = mul(d, float(f.get("distance", 0)) * (-1 if f.get("flip") else 1) / ln)
            else:
                errors[f["id"]] = "Mock engine: rotate needs the FreeCAD engine"
                continue
            for k, pid in enumerate(ids):
                src = parts[pid]
                v = src["verts"]
                nv = []
                for i in range(0, len(v), 3):
                    nv.extend(r4(add((v[i], v[i + 1], v[i + 2]), off)))
                faces = [dict(fc, c=r4(add(tuple(fc["c"]), off))) for fc in src["faces"]]
                edges = [{"p": [c for i in range(0, len(e["p"]), 3) for c in r4(add(tuple(e["p"][i:i + 3]), off))],
                          "c": r4(add(tuple(e["c"]), off))} for e in src["edges"]]
                moved = dict(src, verts=nv, faces=faces, edges=edges)
                if f.get("copy"):
                    nid = "%s.%d" % (f["id"], k)
                    counter[0] += 1
                    parts[nid] = dict(moved, id=nid, defaultName="Part %d" % counter[0])
                    order.append(nid)
                else:
                    parts[pid] = moved
        elif t == "derived":
            src = load_studio_features(f.get("doc"), f.get("tab"))
            if src is None:
                errors[f["id"]] = "Source document or Part Design not found"
                continue
            res = regenerate(src)
            byid = {p["id"]: p for p in res["parts"]}
            for k, pid in enumerate(f.get("parts") or []):
                if pid not in byid:
                    errors[f["id"]] = "Some derived parts no longer exist in the source"
                    continue
                nid = "%s.%d" % (f["id"], k)
                counter[0] += 1
                parts[nid] = dict(byid[pid], id=nid, defaultName=(f.get("names") or {}).get(pid) or byid[pid]["defaultName"])
                order.append(nid)
        else:
            errors[f["id"]] = "Mock engine: %s needs the FreeCAD engine" % t
    out_sk = []
    for s in sketches.values():
        out_sk.append({"id": s["id"], "frame": s["frame"],
                       "regions": [{k: v for k, v in r.items() if k != "_loop"} for r in s["regions"]]})
    planes = [{"id": k, "frame": {"o": r4(o), "x": r4(x), "y": r4(y), "n": r4(n)}} for k, (o, x, y, n) in datums.items()]
    return {"parts": [parts[p] for p in order], "sketches": out_sk, "planes": planes, "errors": errors}
