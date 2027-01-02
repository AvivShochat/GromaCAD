"""Part Design regeneration on FreeCAD's OpenCASCADE kernel.

Input: a Part Design feature list (JSON, see docs/ARCHITECTURE.md).
Output: parts (tessellated), sketch regions, per-feature errors.

Stateless: every call rebuilds from scratch. References are geometric signatures
matched to the nearest entity, so editing an upstream sketch flows downstream.
"""
import math
import os
import re
import traceback

import FreeCAD as App
import Part

import areas
import mathx
import incontext
import plugins
import gridmesh
import textoutline
import progress
import sketchsolve
from elementnames import drop_names
from splinemath import spline_derivs

try:
    import MeshPart as _MeshPart
except Exception:   # pragma: no cover
    _MeshPart = None

import numpy as _np      # part of every FreeCAD; the display meshes are prepared with it

V = App.Vector

PLANES = {
    # name: (origin, xdir, ydir, normal) — Z-up
    "Top": (V(0, 0, 0), V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)),
    "Front": (V(0, 0, 0), V(1, 0, 0), V(0, 0, 1), V(0, -1, 0)),
    "Right": (V(0, 0, 0), V(0, 1, 0), V(0, 0, 1), V(1, 0, 0)),
}

THROUGH_ALL = 2000.0  # mm


FeatureError = plugins.FeatureError    # defined in plugins.py so plugins can raise it without importing FreeCAD


# ---------------------------------------------------------------- helpers

def vec(a):
    return V(float(a[0]), float(a[1]), float(a[2]))


def arr(v, nd=4):
    return [round(v.x, nd), round(v.y, nd), round(v.z, nd)]


def face_mid(face):
    u0, u1, v0, v1 = face.ParameterRange
    return (u0 + u1) / 2.0, (v0 + v1) / 2.0


def face_normal(face):
    u, v = face_mid(face)
    try:
        n = face.normalAt(u, v)
    except Exception:
        n = V(0, 0, 1)
    return n


def face_center(face):
    if face.ShapeType == "Compound":         # the letters of a sketch text
        a = sum(f.Area for f in face.Faces) or 1.0
        return sum((f.CenterOfMass * (f.Area / a) for f in face.Faces), V(0, 0, 0))
    try:
        return face.CenterOfMass
    except Exception:
        u, v = face_mid(face)
        return face.valueAt(u, v)


ROUND_SURFACES = ("Part::GeomCylinder", "Part::GeomCone", "Part::GeomSphere", "Part::GeomToroid")


def is_planar(face):
    """Is the face flat? Also when it isn't stored as a plane, like the sides of a loft between two squares (B-splines)."""
    try:
        t = face.Surface.TypeId
        return t == "Part::GeomPlane" or (t not in ROUND_SURFACES and face.findPlane(1e-5) is not None)
    except Exception:
        return False


def edge_mid(edge):
    return edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)


def plane_frame_from_face(face):
    """Sketch frame on a planar face: origin = world origin projected onto the plane."""
    n = face_normal(face)
    n.normalize()
    p = face_center(face)
    d = n.dot(p)
    origin = n * d
    ref = V(1, 0, 0) if abs(n.x) < 0.9 else V(0, 1, 0)
    x = ref - n * ref.dot(n)
    x.normalize()
    y = n.cross(x)
    return origin, x, y, n


def to_world(frame, p):
    o, x, y, _ = frame
    return o + x * float(p[0]) + y * float(p[1])


def solids_of(shape):
    return list(shape.Solids) if shape is not None else []


def make_compound(solids):
    if not solids:
        return None
    if len(solids) == 1:
        return solids[0]
    return Part.makeCompound(solids)


def shares_point(a, b):
    """True when a corner or the middle of solid a is in or on solid b: a quick yes for touches(), since the exact
    distance compares every face with every face. False only means that it didn't find such a point."""
    if not a.Solids or not b.Solids:
        return False
    bb = b.BoundBox
    bb.enlarge(1e-6)
    a = a.Solids[0]      # one solid of a row of holes that touches is enough
    pts = [v.Point for v in a.Vertexes[:4]]
    m = a.CenterOfMass
    if a.isInside(m, 1e-7, True):      # the middle of a ring is not in the ring
        pts.insert(0, m)
    return any(bb.isInside(p) and b.isInside(p, 1e-6, True) for p in pts)


def touches(a, b):
    try:
        bb = a.BoundBox
        bb.enlarge(1e-3)
        if not bb.intersect(b.BoundBox):
            return False
        if shares_point(a, b):
            return True
        return a.distToShape(b)[0] < 1e-5
    except Exception:
        return False


def is_surface(shape):
    """A surface body: faces but no solid (made by the surface features, Delete face or Trim)."""
    return shape is not None and not shape.Solids and bool(shape.Faces)


def solid_touches(tool, part):
    """Solid features merge only with solid parts: a surface body next to them is left alone."""
    return bool(part.Solids) and touches(tool, part)


def sew_faces(faces, tol=1e-3):
    """Faces joined into as few shells as they make (one shell when they share edges), else a compound."""
    faces = list(faces)
    if not faces:
        return None
    if len(faces) == 1:
        return faces[0]
    try:
        sh = Part.makeCompound(faces)
        sh = sh.copy()
        sh.sewShape(tol)
        shells = list(sh.Shells)
        loose = [x for x in sh.Faces if not any(x.isSame(y) for s2 in shells for y in s2.Faces)]
        if len(shells) == 1 and not loose:
            return shells[0]
        return Part.makeCompound(shells + loose)
    except Exception:
        return Part.makeCompound(faces)


def offset_thicken(shape, t):
    """A solid t thick grown from a surface (negative t grows to the other side). Tries the kernel's offset
    with rounded then sharp joins, then thickens face by face and fuses (sharp-cornered shells)."""
    errs = []
    for inter, join in ((False, 0), (True, 2)):
        try:
            res = shape.makeOffsetShape(t, 1e-6, inter, False, 0, join, True)
            if res.Solids and res.isValid():
                return res
        except Exception as e:
            errs.append(str(e))
    sols = []
    for fc in shape.Faces:
        r = fc.makeOffsetShape(t, 1e-6, False, False, 0, 0, True)
        if not r.Solids:
            raise FeatureError("Thicken failed on a face of the surface (a surface that closes to a point, such as a revolve touching its axis, cannot be thickened there)")
        sols.extend(r.Solids)
    return sols[0] if len(sols) == 1 else sols[0].fuse(sols[1:]).removeSplitter()


def make_spline(frame, pts2, closed):
    """The sketch spline as one smooth B-spline edge, exactly the curve the sketcher draws."""
    pts2 = [(float(p[0]), float(p[1])) for p in pts2]
    n = len(pts2)
    closed = bool(closed) and n >= 3
    h, d = spline_derivs(pts2, closed)
    m = n if closed else n - 1
    W = lambda q: to_world(frame, q)
    poles, knots = [], [0.0]
    for i in range(m):
        p0, p1 = pts2[i], pts2[(i + 1) % n]
        d0, d1 = d[i], d[(i + 1) % n]
        poles += [W(p0), W((p0[0] + d0[0] * h[i] / 3, p0[1] + d0[1] * h[i] / 3)),
                  W((p1[0] - d1[0] * h[i] / 3, p1[1] - d1[1] * h[i] / 3))]
        knots.append(knots[-1] + h[i])
    bs = Part.BSplineCurve()
    if closed:
        bs.buildFromPolesMultsKnots(poles, [3] * (m + 1), knots, True, 3)
    else:
        poles.append(W(pts2[-1]))
        bs.buildFromPolesMultsKnots(poles, [4] + [3] * (m - 1) + [4], knots, False, 3)
    # Bezier form -> proper C2 spline (the curve is C2, so the extra knots come out exactly)
    try:
        for i in range(len(bs.getKnots()) - 1, 0, -1):
            if closed or 1 < i + 1 < len(bs.getKnots()):
                try:
                    bs.removeKnot(i + 1, 1, 1e-7)
                except Exception:
                    pass
    except Exception:
        pass
    return bs


def _loop_edges(frame, loop):
    """Edges of one closed text contour (lines and quadratic curves)."""
    edges, p = [], to_world(frame, loop[0])
    for q in loop[1:] + [loop[0][:2]]:
        b = to_world(frame, q[-2:])
        if (b - p).Length < 1e-7:
            continue
        if len(q) == 4:
            bz = Part.BezierCurve()
            bz.setPoles([p, to_world(frame, q[:2]), b])
            edges.append(bz.toShape())
        else:
            edges.append(Part.LineSegment(p, b).toShape())
        p = b
    return edges


def text_face(frame, e):
    """A sketch text as one shape: the filled letters, with their holes (a compound when they don't touch)."""
    faces = []
    pl = Part.Plane(to_world(frame, (0, 0)), frame[3])
    for group in textoutline.groups(e):
        if group["clean"]:
            for outer, holes in group["letters"]:
                wires = [Part.Wire(es) for es in (_loop_edges(frame, l) for l in [outer] + holes) if len(es) > 1]
                if not wires:
                    continue
                fc = Part.Face(pl, wires[0])
                faces += (fc.cut([Part.Face(pl, w) for w in wires[1:]]) if len(wires) > 1 else fc).Faces
            continue
        # outlines that cross themselves or each other (script fonts, many variable fonts): cut the plane along
        # all of them and keep what lies inside, counting how often each outline goes round a piece
        pieces = sketch_regions(frame, [], [x for l in group["contours"] for x in _loop_edges(frame, l)])
        kept = []
        for f in pieces:
            u, v = _point_in_face(f)
            q = f.valueAt(u, v) - frame[0]
            if textoutline.winding((q.dot(frame[1]), q.dot(frame[2])), group["polys"]):
                kept.append(f)
        if len(kept) > 1:
            kept = kept[0].fuse(kept[1:]).removeSplitter().Faces
        faces += kept
    if not faces:
        raise FeatureError("The text has no outline to use")
    return faces[0] if len(faces) == 1 else Part.Compound(faces)


def _point_in_face(f):
    """Parameters of a point inside a planar face (its middle can lie in a hole)."""
    pts, tris = f.tessellate(0.01)
    a, b, c = max(tris, key=lambda t: (pts[t[1]] - pts[t[0]]).cross(pts[t[2]] - pts[t[0]]).Length)
    return f.Surface.parameter((pts[a] + pts[b] + pts[c]) * (1 / 3.0))


def regions_with_text(regions, texts):
    """Each text is one region. The areas it lies on lose the letters: a plate with text cut out of it, and the
    insides of letters such as O as small regions of their own."""
    for t in texts:
        out = []
        for r in regions:
            if r.BoundBox.intersect(t.BoundBox):
                c = r.cut(t)
                out.extend(c.Faces)
            else:
                out.append(r)
        regions = out
    return regions + texts


def entity_edge(frame, e):
    """One edge for a sketch entity (used as sweep paths)."""
    t = e["type"]
    if t == "line":
        a, b = to_world(frame, e["a"]), to_world(frame, e["b"])
        return Part.LineSegment(a, b).toShape() if (a - b).Length > 1e-9 else None
    if t == "circle":
        return Part.makeCircle(float(e["r"]), to_world(frame, e["c"]), frame[3])
    if t == "arc":
        c, r = e["c"], float(e["r"])
        pts = [to_world(frame, (c[0] + r * math.cos(u), c[1] + r * math.sin(u)))
               for u in (e["a0"], (e["a0"] + e["a1"]) / 2.0, e["a1"])]
        return Part.Arc(pts[0], pts[1], pts[2]).toShape()
    if t == "text":
        return Part.Compound(text_face(frame, e).Edges)
    if t == "spline":
        return make_spline(frame, e["pts"], e.get("closed")).toShape()
    if t == "ellipse":
        c2 = e["c"]
        u = (e["a"][0] - c2[0], e["a"][1] - c2[1])
        L = math.hypot(*u) or 1.0
        r = float(e["r"])
        w = (-u[1] / L * r, u[0] / L * r)
        cw, pu = to_world(frame, c2), to_world(frame, (c2[0] + u[0], c2[1] + u[1]))
        pw = to_world(frame, (c2[0] + w[0], c2[1] + w[1]))
        return (Part.Ellipse(pu, pw, cw) if L >= r else Part.Ellipse(pw, pu, cw)).toShape()
    return None


def sketch_to_entities(sk):
    """Python twin of ui/js/solver.js toEngineEntities (stored sketches keep solved positions)."""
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
            r = math.hypot(S[0] - C[0], S[1] - C[1])
            a0 = math.atan2(S[1] - C[1], S[0] - C[0])
            a1 = math.atan2(E[1] - C[1], E[0] - C[0])
            while a1 <= a0:
                a1 += 2 * math.pi
            out.append(dict(base, type="arc", c=C, r=r, a0=a0, a1=a1))
    for pid, p in pts.items():      # points drawn on their own (hole positions, pattern points)
        if p.get("standalone"):
            out.append({"id": pid, "type": "point", "p": [p.get("x", 0.0), p.get("y", 0.0)]})
    return out


DOC_DIR = None   # set by server.py
_doc_cache = {}


# ---------------------------------------------------------------- imported 3D models (STEP, IGES, BREP, STL, OBJ, 3MF, PLY)
IMPORT_FORMATS = {"step": "cad", "stp": "cad", "iges": "cad", "igs": "cad", "brep": "cad", "brp": "cad",
                  "stl": "mesh", "obj": "mesh", "3mf": "mesh", "ply": "mesh", "off": "mesh", "amf": "mesh"}
_import_cache = {}

# ---------------------------------------------------------------- STEP colours
# FreeCAD without its GUI drops the colours in a STEP file, so they are read here from the file itself:
# STYLED_ITEM -> ... -> COLOUR_RGB, for solids (MANIFOLD_SOLID_BREP) and single faces (ADVANCED_FACE).
# A styled entity is matched to the imported geometry by its vertices (count + bounding box) in its own
# coordinates, which OpenCASCADE reads unchanged.
_STEP_ENT = None
_PREDEF = {"red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1), "yellow": (1, 1, 0), "magenta": (1, 0, 1),
           "cyan": (0, 1, 1), "black": (0, 0, 0), "white": (1, 1, 1)}


def _step_entities(txt):
    import re
    i = txt.find("DATA;")
    body = txt[i + 5:] if i >= 0 else txt
    ents = {}
    for m in re.finditer(r"#(\d+)\s*=\s*((?:[^;']|'[^']*')*);", body):
        rhs = m.group(2).strip()
        if rhs.startswith("("):          # complex entity: keep the whole text, type is the first word inside
            mt = re.match(r"\(\s*([A-Z0-9_]+)", rhs)
            ents[int(m.group(1))] = (mt.group(1) if mt else "", rhs)
        else:
            k = rhs.find("(")
            ents[int(m.group(1))] = (rhs[:k].strip(), rhs[k:])
    return ents


def step_colours(path):
    """{"solid": {key: rgb}, "face": {key: rgb}} for the styled solids and faces in a STEP file."""
    import re
    try:
        with open(path, "r", errors="ignore") as fh:
            txt = fh.read()
    except Exception:
        return None
    if "STYLED_ITEM" not in txt:
        return None
    ents = _step_entities(txt)
    refs = lambda a: [int(x) for x in re.findall(r"#(\d+)", a)]
    # length unit of the file, to compare with FreeCAD's millimetres
    scale = 1.0
    for tp, a in ents.values():
        if "LENGTH_UNIT" in a:
            if ".MILLI." in a:
                scale = 1.0
            elif ".CENTI." in a:
                scale = 10.0
            elif "SI_UNIT($,.METRE.)" in a.replace(" ", "") or "SI_UNIT(*,$,.METRE.)" in a.replace(" ", ""):
                scale = 1000.0
            elif "INCH" in a.upper():
                scale = 25.4
            break
    memo = {}

    def colour(eid, depth=0):
        if depth > 10 or eid not in ents:
            return None
        if eid in memo:
            return memo[eid]
        tp, a = ents[eid]
        res = None
        if tp == "COLOUR_RGB":
            nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", a.split(",", 1)[1])
            if len(nums) >= 3:
                res = tuple(max(0.0, min(1.0, float(v))) for v in nums[:3])
        elif tp == "DRAUGHTING_PRE_DEFINED_COLOUR":
            mm = re.search(r"'([^']*)'", a)
            res = _PREDEF.get((mm.group(1) if mm else "").lower())
        elif tp not in ("CURVE_STYLE", "POINT_STYLE", "SURFACE_STYLE_TRANSPARENT"):
            for r in refs(a):
                res = colour(r, depth + 1)
                if res:
                    break
        memo[eid] = res
        return res

    def verts_of(eid):
        """unique vertex points under a solid or face"""
        seen, pts, stack = set(), [], [eid]
        while stack:
            e = stack.pop()
            if e in seen or e not in ents:
                continue
            seen.add(e)
            tp, a = ents[e]
            rr = refs(a)
            if tp == "VERTEX_POINT":
                cp = ents.get(rr[0]) if rr else None
                if cp:
                    nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", cp[1].split(",", 1)[1] if "," in cp[1] else "")
                    if len(nums) >= 3:
                        pts.append(tuple(float(v) * scale for v in nums[:3]))
            elif tp == "EDGE_CURVE":
                stack.extend(rr[:2])
            elif tp == "ADVANCED_FACE" or tp == "FACE_SURFACE":
                stack.extend(rr[:-1])
            elif tp in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "CLOSED_SHELL", "OPEN_SHELL", "ORIENTED_CLOSED_SHELL",
                        "FACE_BOUND", "FACE_OUTER_BOUND", "EDGE_LOOP", "ORIENTED_EDGE", "SHELL_BASED_SURFACE_MODEL",
                        "VERTEX_LOOP"):
                stack.extend(rr)
        return pts

    def items_of(eid, depth=0):
        """solids and faces a style applies to (a style on a representation covers all its items)"""
        if depth > 4 or eid not in ents:
            return []
        tp, a = ents[eid]
        if tp in ("MANIFOLD_SOLID_BREP", "BREP_WITH_VOIDS", "SHELL_BASED_SURFACE_MODEL"):
            return [("solid", eid)]
        if tp == "ADVANCED_FACE":
            return [("face", eid)]
        if "REPRESENTATION" in tp or tp == "MAPPED_ITEM":
            out = []
            for r in refs(a):
                out += items_of(r, depth + 1)
            return out
        return []

    solids, faces = {}, {}
    over = []
    for eid, (tp, a) in ents.items():
        if tp not in ("STYLED_ITEM", "OVER_RIDING_STYLED_ITEM"):
            continue
        rr = refs(a)
        if len(rr) < 2:
            continue
        item = rr[-1] if tp == "STYLED_ITEM" else rr[-2]
        col = None
        for r in rr[:-1] if tp == "STYLED_ITEM" else rr[:-2]:
            col = colour(r)
            if col:
                break
        if not col:
            continue
        for kind, e in items_of(item):
            key = vert_key(verts_of(e))
            if key:
                (solids if kind == "solid" else faces)[key] = col
    return {"solid": solids, "face": faces} if (solids or faces) else None


def vert_key(pts):
    if not pts:
        return None
    xs, ys, zs = zip(*pts)
    r = lambda v: round(v, 3)
    return (len(set(pts)), r(min(xs)), r(min(ys)), r(min(zs)), r(max(xs)), r(max(ys)), r(max(zs)))


def shape_vert_key(sh):
    return vert_key([(v.Point.x, v.Point.y, v.Point.z) for v in sh.Vertexes])


def rgb_int(c):
    return (int(round(c[0] * 255)) << 16) | (int(round(c[1] * 255)) << 8) | int(round(c[2] * 255))


def load_step_coloured(path, cols):
    """Solids from a STEP file with a colour (0xRRGGBB or None) for every face, using FreeCAD's document
    reader so each solid is still in its own coordinates when it is matched to the file's styles."""
    import Import
    try:
        doc = App.newDocument("groma_import", hidden=True)
    except TypeError:
        doc = App.newDocument("groma_import")
    out = []
    try:
        Import.insert(path, doc.Name)
        for o in doc.Objects:
            if o.TypeId != "Part::Feature" or o.Shape.isNull():
                continue
            local = o.Shape.copy()
            local.Placement = App.Placement()
            glob = o.getGlobalPlacement()
            for so in (local.Solids or local.Shells or []):
                sc = cols["solid"].get(shape_vert_key(so))
                fcols = []
                for fc in so.Faces:
                    c = cols["face"].get(shape_vert_key(fc)) if cols["face"] else None
                    c = c or sc
                    fcols.append(rgb_int(c) if c else None)
                g = so.copy()
                g.Placement = glob.multiply(g.Placement)
                if g.ShapeType != "Solid":
                    try:
                        g = Part.Solid(g)
                    except Exception:
                        pass
                out.append(("Solid %d" % (len(out) + 1), g, fcols))
    finally:
        App.closeDocument(doc.Name)
    return out


UNITS_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8}


def import_files_dir():
    import os
    return os.path.join(DOC_DIR, "_files") if DOC_DIR else None


files_dir = import_files_dir      # its name for plugins (groma_sdk)


SEPARATE_MAX = 12


def load_model(path, max_triangles=60000):
    """Solids from a model file, cached by file and size. CAD formats come in exactly; meshes (STL, OBJ, 3MF...)
    become solids made of their triangles (simplified first if they are very dense)."""
    import os
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    kind = IMPORT_FORMATS.get(ext)
    if not kind:
        raise FeatureError("Can't import .%s files. Use STEP, IGES, BREP, STL, OBJ, 3MF or PLY." % ext)
    key = (path, os.path.getmtime(path), max_triangles)
    if key in _import_cache:
        return _import_cache[key]
    notes = []
    out = []
    cols = step_colours(path) if ext in ("step", "stp") else None
    if cols:
        try:
            out = load_step_coloured(path, cols)
            n = sum(1 for b in out for c in b[2] if c is not None)
            if out and n:
                _import_cache[key] = (out, notes)
                return out, notes
            out = []
        except Exception as e:
            notes.append("Colours could not be read (%s)" % e)
            out = []
    if kind == "cad":
        shape = Part.Shape()
        shape.read(path)
        solids = list(shape.Solids)
        if not solids:
            for sh in shape.Shells:
                try:
                    so = Part.Solid(sh)
                    if so.isValid() and abs(so.Volume) > 1e-9:
                        solids.append(so)
                except Exception:
                    pass
        if solids:
            out = [("Solid %d" % (k + 1), so, None) for k, so in enumerate(solids)]
        elif shape.Faces:
            out = [("Surface", Part.makeCompound(shape.Faces), None)]
            notes.append("The file has surfaces but no closed solids; it came in as a surface body")
    else:
        return load_mesh_triangles(path, max_triangles)
    if not out:
        raise FeatureError("Nothing to import in that file")
    _import_cache[key] = (out, notes)
    return out, notes


MATCH_COLOURS = {"plane": 0x6FA8DC, "round": 0x7CC48D, "mesh": 0xE69F45}     # flat, round, still triangles
MESH_SEARCH_MAX = 400000        # triangles looked at for faces; a denser mesh is simplified to this first


def mesh_import(f):
    """What decides how the mesh file of an Import feature is converted: (file, scale, tolerance, most triangles, find faces),
    or None for a feature without one. The server converts it beforehand, outside the rebuild (engine/meshjobs.py)."""
    import os
    name = f.get("file")
    if f.get("type") != "import" or not name or IMPORT_FORMATS.get(os.path.splitext(name)[1].lower().lstrip(".")) != "mesh":
        return None
    scale = UNITS_MM.get(f.get("units") or "mm", 1.0)
    try:
        most = int(f.get("maxTriangles") or 60000)
        if f.get("meshFaces") == "find":
            return os.path.basename(name), scale, max(0.0, float(f.get("meshTolerance") or 0)), most, True
        return os.path.basename(name), 1.0, 0.0, most, False
    except (TypeError, ValueError):
        return None


def mesh_import_key(path, scale, tol, most, find):
    import os
    st = os.stat(path)
    return (path, st.st_mtime_ns, st.st_size, "faces" if find else "triangles", scale, tol, most)


def _load_converted(key, make):
    """What make() gives: ([(name, shape, None)], notes, [kind of each face] per shape). Kept in memory and on disk."""
    if key in _import_cache:
        return _import_cache[key]
    kept = _mesh_faces_file(key)
    got = _read_mesh_faces(kept)
    if got is None:
        got = make()
        _write_mesh_faces(kept, got)
    elif isinstance(got, str):
        raise FeatureError(got)
    _import_cache[key] = got
    return got


def load_mesh_faces(path, scale=1.0, tol=0.0, max_triangles=60000, watch=None):
    """load_model for a mesh whose flat and round faces are found again (engine/meshfaces.py), in mm. Returns
    ([(name, shape, None)], notes, [kind of each face] per shape). Kept in memory and, as it can take a while, on disk."""
    return _load_converted(mesh_import_key(path, scale, tol, max_triangles, True), lambda: _find_mesh_faces(path, scale, tol, max_triangles, watch))


def load_mesh_triangles(path, max_triangles=60000, watch=None):
    """load_model for a mesh that stays as it is: ([(name, shape, None)], notes)"""
    return _load_converted(mesh_import_key(path, 1.0, 0.0, max_triangles, False), lambda: _mesh_as_triangles(path, max_triangles, watch) + ([],))[:2]


def _mesh_arrays(m, scale=1.0):
    P, T = m.Topology
    P = _np.array([(p.x, p.y, p.z) for p in P]) * scale
    T = _np.array(T, dtype=int).reshape(-1, 3)
    return P, T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 2] != T[:, 0])]


def _mesh_as_triangles(path, max_triangles, watch=None):
    import Mesh
    import meshfaces
    watch = watch or meshfaces.Watch()
    watch.stage("read")
    notes, out = [], []
    m = Mesh.Mesh(path)
    n0 = m.CountFacets
    if n0 == 0:
        raise FeatureError("The file has no triangles")
    if n0 > max_triangles:
        watch.stage("simplify", before=n0, to=int(max_triangles))
        try:
            try:
                m.decimate(int(max_triangles))                       # target triangle count
            except TypeError:
                m.decimate(0.1, max(0.0, min(0.99, 1.0 - float(max_triangles) / n0)))
            notes.append("Simplified from %d to %d triangles" % (n0, m.CountFacets))
        except Exception:
            notes.append("%d triangles: heavy, consider simplifying it first" % n0)
    shapes = None
    if m.CountFacets > 6000:        # the kernel's own way takes minutes for big ones, and does not end for some
        for fix in ((), ("removeDuplicatedPoints", "removeDuplicatedFacets", "fixDegenerations", "removeNonManifolds", "harmonizeNormals")):
            for name in fix:
                try:
                    getattr(m, name)()
                except Exception:
                    pass
            try:
                P, T = _mesh_arrays(m)
                shapes = meshfaces.triangles(P, T, len(T) <= 20000, watch)
                break
            except meshfaces.MeshProblem:
                pass
        if not shapes:          # triangles that overlap or cross: each on its own
            P, T = _mesh_arrays(m)
            watch.pieces(P, [T])
            shapes = [meshfaces.loose_triangles(P, T)]
            notes.append("This mesh is damaged (triangles overlap or cross), so it came in as loose triangles")
    else:
        shapes = []
        watch.pieces(*(lambda P, T: (P, [T]))(*_mesh_arrays(m)))
        for cm in m.getSeparateComponents():
            if cm.CountFacets < 4:
                continue
            sh = Part.Shape()
            sh.makeShapeFromMesh(cm.Topology, 0.01, True)
            try:      # merge flat triangles into real faces (a meshed box becomes 6 faces again)
                sh = sh.removeSplitter()
            except Exception:
                pass
            body = sh
            try:
                shell = Part.Shell(sh.Faces)
                if shell.isClosed():
                    body = Part.Solid(shell)
                    if body.Volume < 0:
                        body.reverse()
            except Exception:
                pass
            shapes.append(body)
    out = [("Mesh %d" % (k + 1), body, None) for k, body in enumerate(shapes)]
    if not out:
        raise FeatureError("Nothing to import in that file")
    if not any(b[1].ShapeType == "Solid" for b in out):
        notes.append("The mesh is not closed (watertight), so it came in as a surface body")
    return out, notes


def _mesh_faces_file(key):
    import os
    if not DOC_DIR:
        return None
    import meshfaces
    with open(meshfaces.__file__, "rb") as fh:
        code = hashlib.sha1(fh.read()).hexdigest()
    name = hashlib.sha1(repr((os.path.basename(key[0]),) + key[1:] + (code, 1)).encode()).hexdigest()
    return os.path.join(DOC_DIR, "_built", "faces", name + ".json.gz")     # savedmodels.py tidies this folder


def _read_mesh_faces(path):
    import gzip, os
    if not path or not os.path.exists(path):
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            j = _json.load(fh)
        if j.get("failed"):
            return j["failed"]
        out = []
        for nm, text in j["shapes"]:
            sh = Part.Shape()
            sh.importBrepFromString(text)
            out.append((nm, sh, None))
        if any(len(k) != len(b[1].Faces) for k, b in zip(j["kinds"], out)):
            return None
        os.utime(path)
        return out, j["notes"], j["kinds"]
    except Exception:
        return None         # unreadable: find the faces again


def _write_mesh_faces(path, got):
    import gzip, os
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=3) as fh:
            _json.dump({"failed": got} if isinstance(got, str) else {"shapes": [(nm, sh.exportBrepToString()) for nm, sh, _ in got[0]], "notes": got[1], "kinds": got[2]}, fh)
        os.replace(tmp, path)
    except OSError:
        pass                # only a shortcut for next time


def _find_mesh_faces(path, scale, tol, max_triangles, watch=None):
    import Mesh
    import meshfaces
    watch = watch or meshfaces.Watch()
    watch.stage("read")
    m = Mesh.Mesh(path)
    n0 = m.CountFacets
    if n0 == 0:
        raise FeatureError("The file has no triangles")
    notes = []

    def simplify(target):
        watch.stage("simplify", before=n0, to=int(target))
        m.decimate(int(target))
        notes[:] = ["Simplified from %d to %d triangles" % (n0, m.CountFacets)]

    if n0 > MESH_SEARCH_MAX:
        simplify(MESH_SEARCH_MAX)
    found = None
    for turn in range(3):
        try:
            found = meshfaces.convert(*_mesh_arrays(m, scale), tol=tol, most=max_triangles, watch=watch)
            break
        except meshfaces.TooMany:
            simplify(max_triangles)
        except meshfaces.MeshProblem:
            if turn:
                break
            watch.stage("repair")
            # the usual flaws of downloaded meshes: doubled or flipped triangles, folds, small holes
            for fix, a in (("removeDuplicatedPoints", ()), ("removeDuplicatedFacets", ()), ("fixDegenerations", ()), ("removeNonManifolds", ()),
                           ("harmonizeNormals", ()), ("fillupHoles", (100,))):
                try:
                    getattr(m, fix)(*a)
                except Exception:
                    pass
            notes.append("The mesh had flaws, which were repaired first")
    if not found:
        out, more = load_mesh_triangles(path, max_triangles, watch)
        out = [(nm, sh.copy(), fc) for nm, sh, fc in out]
        if scale != 1.0:
            for _, sh, _ in out:
                sh.scale(scale)
        return out, list(more) + ["This mesh is damaged (triangles overlap or cross), so its faces could not be found: it stays triangles"], [["mesh"] * len(b[1].Faces) for b in out]
    tot = lambda k: sum(r[2][k] for r in found)
    flat, rnd, left = tot("flat"), tot("round"), tot("mesh")
    area = sum(x[2]["area"] * x[2]["size"] for x in found) / max(sum(x[2]["size"] for x in found), 1e-30)
    say = "Found %d flat and %d round faces" % (flat, rnd)
    if left:
        say += " (%s of the surface); %d small free-form triangles stay as they are" % ("%d%%" % min(99, int(area * 100)), left)
    sculpted = any(x[2]["sculpture"] for x in found)
    if sculpted and not flat + rnd:
        say = "This is a sculpted shape with next to no flat or round faces, so it stays triangles"
    notes.append(say)
    if sculpted and flat + rnd:
        notes.append("Most of it is a sculpted surface, so the search stopped early")
    if flat + rnd:
        gap = max(x[2]["gap"] for x in found)
        notes.append("The faces are within %s mm of the mesh's points" % ("%.3f" % gap if gap >= 0.0005 else "0.001"))
    if any(not x[2]["closed"] for x in found):
        notes.append("The mesh is not closed (watertight), so it came in as a surface body")
    return [("Mesh %d" % (k + 1), x[0], None) for k, x in enumerate(found)], notes, [x[1] for x in found]


def sketches_to_entities(features):
    features = sketchsolve.followed(features)
    return [dict(f, entities=sketch_to_entities(f["sketch"])) if f.get("type") == "sketch" and "sketch" in f else f for f in features]


def load_studio_features(doc, tab):
    import json, os
    if not DOC_DIR:
        return None
    path = os.path.join(DOC_DIR, doc + ".json")
    if not os.path.exists(path):
        return None
    mt = os.path.getmtime(path)
    hit = _doc_cache.get(path)
    if not hit or hit[0] != mt:
        with open(path, "r", encoding="utf-8") as fh:
            hit = (mt, json.load(fh))
        _doc_cache[path] = hit
    for t in hit[1].get("tabs", []):
        if t.get("id") == tab and t.get("type") == "partStudio":
            feats = sketches_to_entities(t.get("features", []))
            rb = t.get("rollback")
            return incontext.expand(feats if rb is None else feats[:rb], sketches_to_entities, hit[1])
    return None


# ---------------------------------------------------------------- regenerator

# ---------------------------------------------------------------- incremental rebuilds
# State after each feature, keyed by a hash of every feature up to and including it. Editing feature k
# (or previewing it in its dialog) then only rebuilds from k on: everything before comes from here.
import collections
import hashlib
import json as _json
import time as _time

_PREFIX = collections.OrderedDict()
_PREFIX_MAX = 160
_MESH = collections.OrderedDict()      # id(shape) -> (shape, tessellation) for unchanged parts
_FACE_COLOURS = collections.OrderedDict()   # id(shape) -> (shape, [0xRRGGBB or None per face]) from imported files


def move_picture(pic, move):
    """A picture on a part (Studio.pictures) after move(shape), which shifts or turns shapes in place."""
    e = Part.makeLine(V(0, 0, 0), V(1, 0, 0)), Part.makeLine(V(0, 0, 0), V(0, 1, 0)), Part.makeLine(V(0, 0, 0), V(0, 0, 1))
    for s in e:
        move(s)
    o = e[0].valueAt(0)
    ax = [s.valueAt(1) - o for s in e]
    out = dict(pic)
    for k in ("o", "tip", "x", "y", "n", "axis", "r0"):
        if k in pic:
            p = pic[k]
            out[k] = arr(ax[0] * p[0] + ax[1] * p[1] + ax[2] * p[2] + (o if k in ("o", "tip") else V(0, 0, 0)), 6)
    return out


def set_face_colours(shape, cols):
    _FACE_COLOURS[id(shape)] = (shape, cols)
    while len(_FACE_COLOURS) > 64:
        _FACE_COLOURS.popitem(last=False)


def face_colours(shape):
    hit = _FACE_COLOURS.get(id(shape))
    return hit[1] if hit is not None and hit[0] is shape else None
_MESH_MAX = 400
_FEAT = collections.OrderedDict()   # feature hash -> [(reads, delta, added part ids, counter step)], newest first
_FEAT_MAX = 600
ELSEWHERE = None       # builder.py in the engine: models are built in a process of their own, never in this one
CHECKPOINTS = None     # builder_process.py: (studio, keys) -> index of a feature whose state it loaded from a file
ON_IMPORT = None        # builder_process.py: a model file is about to be read: (path, feature)
EDGE_GROUP = 32         # fillet and chamfer: edges done at a time, see Studio._edges_in_groups
ON_FACES = None        # builder_process.py: shows the faces of the final view as they are ready
FEATURE_CACHE = os.environ.get("GROMA_FEATURE_CACHE", "1") != "0"   # 0: rebuild everything after an edit (to compare)
_MISSING = object()
_ALL = object()


def _same_value(a, b):
    """Equal plane frames (tuples of vectors) count as the same input even when rebuilt."""
    if isinstance(a, tuple) and isinstance(b, tuple) and len(a) == len(b) and a and all(isinstance(x, App.Vector) for x in a + b):
        return all(x.isEqual(y, 1e-12) for x, y in zip(a, b))
    return False


class _Reads:
    """What one feature looked at while it was built: (container, key) -> the value it had before the feature ran
    (or _MISSING), ("order", None) -> the part order, ("touch", pid) -> (shape, tool, touched)."""
    def __init__(self, st, before, order):
        self.st, self.before, self.order, self.reads, self.bad = st, before, order, {}, False

    def read(self, name, key):
        k = (name, key)
        if k not in self.reads:
            self.reads[k] = self.before[name].get(key, _MISSING)

    def read_all(self, name):
        if name == "order":
            self.reads[("order", None)] = tuple(self.order)
        else:
            self.reads[(name, _ALL)] = dict(self.before[name])

    def touch(self, pid, shape, tool, t):
        self.reads.setdefault(("touch", pid), (self.before["parts"].get(pid, shape), tool, t))


class _TDict(dict):
    """A Studio state dict that tells the feature being built (st._rec) which entries it reads."""
    __slots__ = ("_st", "_nm")

    def __init__(self, st, name, data):
        dict.__init__(self, data)
        self._st, self._nm = st, name

    def __setitem__(self, k, v):      # every part a feature or plugin makes comes through here
        dict.__setitem__(self, k, drop_names(v) if self._nm == "parts" else v)

    def _r(self, k):
        rec = self._st._rec
        if rec is not None:
            rec.read(self._nm, k)

    def _a(self):
        rec = self._st._rec
        if rec is not None:
            rec.read_all(self._nm)

    def __getitem__(self, k):
        self._r(k)
        return dict.__getitem__(self, k)

    def __missing__(self, k):
        if incontext.is_around(k):
            raise FeatureError("That is another part of the assembly: this feature can measure from it, but not change it")
        raise KeyError(k)

    def get(self, k, d=None):
        self._r(k)
        return dict.get(self, k, d)

    def __contains__(self, k):
        self._r(k)
        return dict.__contains__(self, k)

    def pop(self, k, *d):
        self._r(k)
        return dict.pop(self, k, *d)

    def setdefault(self, k, d=None):
        self._r(k)
        return dict.setdefault(self, k, d)

    def __iter__(self):
        self._a()
        return dict.__iter__(self)

    def __len__(self):
        self._a()
        return dict.__len__(self)

    def keys(self):
        self._a()
        return dict.keys(self)

    def values(self):
        self._a()
        return dict.values(self)

    def items(self):
        self._a()
        return dict.items(self)

    def copy(self):
        self._a()
        return dict.copy(self)


class _TList(list):
    """The part order; reading it in any way counts as depending on the whole order."""
    __slots__ = ("_st", "_nm")

    def __init__(self, st, name, data):
        list.__init__(self, data)
        self._st, self._nm = st, name

    def _a(self):
        rec = self._st._rec
        if rec is not None:
            rec.read_all("order")

    def __iter__(self):
        self._a()
        return list.__iter__(self)

    def __len__(self):
        self._a()
        return list.__len__(self)

    def __getitem__(self, i):
        self._a()
        return list.__getitem__(self, i)

    def __contains__(self, x):
        self._a()
        return list.__contains__(self, x)

    def __reversed__(self):
        self._a()
        return list.__reversed__(self)

    def index(self, *a):
        self._a()
        return list.index(self, *a)

    def count(self, x):
        self._a()
        return list.count(self, x)

    def copy(self):
        self._a()
        return list.copy(self)


def _feature_hash(prev, f):
    h = hashlib.sha1(prev.encode())
    h.update(_json.dumps(f, sort_keys=True, default=str).encode())
    return h.hexdigest()


def area_marks(regions, pieces, kinds, texts):
    """how each area is known again when the sketch changes (areas.py). pieces: {hash: [(edge, curve id)]}"""
    names = {id(t): i for t, i in texts}
    out = []
    for r in regions:
        if id(r) in names:
            out.append(areas.mark({(names[id(r)], "+")}, set(), kinds))
            continue
        outer, inner = set(), set()
        try:
            round_it = {e.hashCode() for e in r.OuterWire.Edges}
            for e in r.Edges:
                h = e.hashCode()
                for q, i in pieces.get(h, ()):
                    if q.isSame(e):
                        if h in round_it:
                            outer.add((i, "+" if e.Orientation == "Forward" else "-"))
                        else:
                            inner.add(i)
        except Exception:       # without a mark it is known by its place
            outer = set()
        out.append(areas.mark(outer, inner, kinds))
    return out


def sketch_regions(frame, loops, lines, ids=None, pieces=None):
    """Closed areas of a sketch: every non-construction curve splits the areas it crosses
    (a line across a circle gives two halves). The curves cut a big face around the sketch; the pieces that
    don't touch its border are the regions. ids: the curve of each of loops + lines; pieces gets what the curves were cut into."""
    edges = [e for w in loops for e in w.Edges] + [e for l in lines for e in l.Edges]
    owner = [i for w, i in zip(loops + lines, ids) for _ in w.Edges] if ids else []
    if not edges:
        return []
    o, xa, ya, n = frame[0], frame[1], frame[2], frame[3]
    uv = lambda p: ((p - o).dot(xa), (p - o).dot(ya))
    us, vs = [], []
    for e in edges:
        for p in e.discretize(24):
            u, v = uv(p)
            us.append(u)
            vs.append(v)
    span = max(max(us) - min(us), max(vs) - min(vs), 1.0)
    m = span * 0.25 + 1.0
    u0, u1, v0, v1 = min(us) - m, max(us) + m, min(vs) - m, max(vs) + m
    corners = [o + xa * u + ya * v for (u, v) in ((u0, v0), (u1, v0), (u1, v1), (u0, v1), (u0, v0))]
    try:
        big = Part.Face(Part.makePolygon(corners))
        res, cut = big.generalFuse(edges, 1e-7)
        for i, part in zip(owner, cut[1:]):
            for s in part:
                for e in s.Edges:
                    pieces.setdefault(e.hashCode(), []).append((e, i))
        tol = span * 1e-6 + 1e-7
        out = []
        for f in res.Faces:
            border = False
            for vx in f.Vertexes:
                u, v = uv(vx.Point)
                if min(abs(u - u0), abs(u - u1), abs(v - v0), abs(v - v1)) < tol:
                    border = True
                    break
            if not border:
                out.append(f)
        if out or not loops:
            return out
    except Exception:
        # handled: the fallback below finds the regions. A warning in the log, not an error to report
        try:
            import logs
            logs.warn("sketch regions: splitting the sketch failed, using its closed loops only\n%s",
                      traceback.format_exc().rstrip())
        except Exception:
            pass
    # fallback: the closed loops only (the old way)
    faces = []
    for w in loops:
        try:
            faces.append(Part.Face(w))
        except Exception:
            pass
    if len(faces) <= 1:
        return faces
    result, _ = faces[0].generalFuse(faces[1:], 1e-7)
    return list(result.Faces)


from advanced import AdvancedShapes, polyline    # noqa: E402  (needs the helpers above)


_AROUND = collections.OrderedDict()    # (hash of a neighbour's features, part, where it sits) -> its shape there (incontext.py)

_PLACES = collections.OrderedDict()    # (id of a shape, kind) -> (shape, its faces or edges, where they are, normals)


def _places(shape, kind):
    """The faces or edges of a shape with their centres (and normals) as arrays. Finding hundreds of references
    one by one through the kernel took half a minute on a plate with 400 holes."""
    k = (id(shape), kind)
    hit = _PLACES.get(k)
    if hit is None or hit[0] is not shape:
        normals = None
        if kind == "faces":
            items = shape.Faces
            at = [face_center(f) for f in items]
            normals = _np.array([tuple(face_normal(f)) for f in items]).reshape(-1, 3)
        else:
            items = shape.Edges
            at = [edge_mid(e) for e in items]
        hit = _PLACES[k] = (shape, items, _np.array([tuple(p) for p in at]).reshape(-1, 3), normals)
        while len(_PLACES) > 8:
            _PLACES.popitem(last=False)
    return hit[1:]


class Studio(AdvancedShapes):
    def __init__(self, features, rollback=None, depth=0):
        self.depth = depth
        self.asked = features
        self.features = mathx.resolve_features(features)
        self.keys = []
        self.rollback = len(features) if rollback is None else int(rollback)
        self.parts = {}        # partId -> shape (ordered by insertion)
        self.part_order = []
        self.part_counter = 0
        self.part_default_names = {}
        self.sketches = {}     # featureId -> {"frame":..., "regions":[(face, center, area)]}
        self.datums = {}       # featureId -> frame (construction planes)
        self.tools = {}        # featureId -> what it added or removed (advanced.py note_tool), for patterns of features
        self.sheets = {}       # partId -> sheet metal model (plugins/sheetmetal) of sheet metal / foam board parts
        self.pictures = {}     # featureId -> a picture shown on a part (plugins/photos), for the 3D view
        self.errors = {}
        self.notes = {}       # warnings that do not stop a feature (shown as a tooltip)
        self.custom_logs = {}
        self.timings = {}      # featureId -> seconds this rebuild spent on it (0 when it came from the cache)
        self.reused = 0        # how many leading features came from the cache
        self.skipped = 0       # later features whose inputs did not change, taken from the feature cache
        self._src = {}         # hash -> features of the Part Designs this one is fitted to (incontext.py)
        for f in features:
            self._src.update(f.get("__src") or {})
        self._around = {}      # neighbours the feature being built refers to
        self._rec = None       # _Reads of the feature being built (records what it looks at)
        self.restore(self.snapshot())

    def snapshot(self):
        return (dict.copy(self.parts), list.copy(self.part_order), self.part_counter, dict.copy(self.part_default_names),
                dict.copy(self.sketches), dict.copy(self.datums), dict.copy(self.errors), dict.copy(self.notes),
                dict.copy(self.custom_logs), dict.copy(self.sheets), dict.copy(self.tools), dict.copy(self.pictures))

    def restore(self, snap):
        (parts, order, counter, names, sketches, datums, errors, notes, logs, sheets, tools, pictures) = snap
        self.parts, self.part_order, self.part_counter = _TDict(self, "parts", parts), _TList(self, "order", order), counter
        self.part_default_names = _TDict(self, "names", names)
        self.sketches, self.datums = _TDict(self, "sketches", sketches), _TDict(self, "datums", datums)
        self.sheets = _TDict(self, "sheets", sheets)
        self.tools = _TDict(self, "tools", tools)
        self.errors, self.notes, self.custom_logs = dict(errors), dict(notes), dict(logs)
        self.pictures = dict(pictures)

    # -- part bookkeeping
    def add_part(self, pid, shape):
        if pid not in self.parts:
            list.append(self.part_order, pid)
            self.part_counter += 1
            self.part_default_names[pid] = "Part %d" % self.part_counter
        self.parts[pid] = shape

    def set_part_info(self, pid, info):
        """Facts a feature knows about a part ({"beam": {...}}): part["info"] in the result. Plain JSON values. Kept in
        tools under "@<part id>", so they go through the caches and the builder process with everything else."""
        self.tools["@" + pid] = dict(self.tools.get("@" + pid) or {}, **info)

    def get_part_info(self, pid):
        """What set_part_info noted about a part, {} when nothing (a feature that asks is rebuilt when it changes)"""
        return self.tools.get("@" + pid) or {}

    @property
    def part_info(self):
        """{part id: facts} of the parts there are now"""
        return {k[1:]: v for k, v in dict.items(self.tools) if k[0] == "@" and dict.__contains__(self.parts, k[1:])}

    def remove_part(self, pid):
        self.parts.pop(pid, None)
        if list.__contains__(self.part_order, pid):
            list.remove(self.part_order, pid)

    def set_part_result(self, pid, shape):
        solids = solids_of(shape)
        if not solids:
            self.remove_part(pid)
            return
        self.parts[pid] = solids[0]
        for k, s in enumerate(solids[1:], start=1):
            self.add_part("%s~%d" % (pid, k), s)

    # -- run
    def run(self, on_step=None):
        """on_step(studio, i, n): called before feature i is built, and once more at the end with i == n"""
        if ELSEWHERE and not self.depth and ELSEWHERE.available() and self._run_elsewhere():
            return self
        n = min(self.rollback, len(self.features))
        keys = []
        h = "studio"
        cacheable = True
        for i in range(n):
            f = self.features[i]
            if incontext.reads_documents(f):     # depends on another document: never reuse past it
                cacheable = False
            h = _feature_hash(h + plugins.builder_tag(f.get("type")), f)
            keys.append(h if cacheable else None)
        start = 0
        for i in range(n - 1, -1, -1):
            if keys[i] and keys[i] in _PREFIX:
                self.restore(_PREFIX[keys[i]])
                _PREFIX.move_to_end(keys[i])
                start = i + 1
                break
        self.keys = keys
        if CHECKPOINTS and start < n and not self.depth:
            at = CHECKPOINTS(self, keys[start:n])
            if at is not None:
                start += at + 1
                _PREFIX[keys[start - 1]] = self.snapshot()
        self.reused = start
        blocked = self._blocked_from(n)
        for i in range(start, n):
            f = self.features[i]
            if on_step:
                on_step(self, i, n)
            if blocked and i > blocked[0] and not f.get("suppressed"):
                # an earlier feature has no builder (its plugin is missing or off): later ones would build on a
                # model that is not what the user made, so they wait. Their data is untouched.
                self.errors[f["id"]] = "Not rebuilt: %s above %s" % (blocked[1], blocked[2][0].lower() + blocked[2][1:])
                self.timings[f["id"]] = 0
                continue
            t0 = _time.time()
            if not self._from_feature_cache(f):
                self._run_recorded(f)
                self.timings[f["id"]] = round(_time.time() - t0, 3)
            else:
                self.timings[f["id"]] = 0
                self.skipped += 1
            if keys[i]:
                _PREFIX[keys[i]] = self.snapshot()
                while len(_PREFIX) > _PREFIX_MAX:
                    _PREFIX.popitem(last=False)
        if on_step:
            on_step(self, n, n)
        return self

    def _run_elsewhere(self):
        """Have the builder process do it; a state this process already took over is used again."""
        h, key = "studio", None
        n = min(self.rollback, len(self.features))
        if not any(incontext.reads_documents(f) for f in self.features[:n]):
            for f in self.features[:n]:
                h = _feature_hash(h + plugins.builder_tag(f.get("type")), f)
            key = h
        if key in _PREFIX:
            self.restore(_PREFIX[key])
            _PREFIX.move_to_end(key)
            self.reused = n
            return True
        if not ELSEWHERE.run(self):
            return False
        if key and not self.errors:
            _PREFIX[key] = self.snapshot()
            while len(_PREFIX) > 24:          # whole models here, not one state per feature
                _PREFIX.popitem(last=False)
        return True

    def taken_over(self, colours):
        """After restore() from a file: the face colours, which are kept by shape."""
        for pid, cols in colours:
            set_face_colours(dict.__getitem__(self.parts, pid), cols)

    def _blocked_from(self, n):
        """(index, name, message) of the first feature, before n, whose type has no builder; None when all have one."""
        for i in range(n):
            f = self.features[i]
            t = f.get("type")
            if f.get("suppressed") or t in ("variable", "configuration") or plugins.feature_builder(t):
                continue
            return i, "“%s”" % (f.get("name") or t), plugins.missing_feature_message(t)
        return None

    def run_one(self, f):
        if f.get("suppressed") or f.get("type") in ("variable", "configuration") and not f.get("__exprError"):
            return
        self._around = f.get("__around") or {}
        try:
            if f.get("__halt"):           # stopped by the user, or it crashed the kernel (builder.py)
                raise FeatureError(f["__halt"])
            if f.get("__exprError"):
                raise FeatureError("Expression error: " + f["__exprError"])
            if f.get("__deferred"):
                try:
                    f = mathx.resolve_deferred(f, self.measure_link)
                except mathx.MathError as e:
                    raise FeatureError("Expression error: %s" % e)
            fn = plugins.feature_builder(f["type"])   # core f_<type> methods and plugin features, one registry
            if fn is None:
                raise FeatureError(plugins.missing_feature_message(f["type"]))
            fn(self, f)
        except FeatureError as e:
            self.errors[f["id"]] = str(e)
        except Exception as e:  # kernel failure
            self.errors[f["id"]] = "Regeneration failed: %s" % e

    def measure_link(self, ref):
        """(length, radius or None) of an edge picked into an expression field."""
        try:
            edges = [e for lst in self.resolve_edges([dict(ref, kind="edge")]).values() for e in lst]
        except FeatureError as e:
            raise mathx.MathError("%s (picked edge)" % e)
        e = edges[0]
        r = None
        try:
            if hasattr(e.Curve, "Radius"):
                r = float(e.Curve.Radius)
        except Exception:
            pass
        return float(e.Length), r

    # -- reference resolution
    def resolve_frame(self, plane):
        if isinstance(plane, str):
            if plane not in PLANES:
                raise FeatureError("Unknown plane " + plane)
            return PLANES[plane]
        if isinstance(plane, dict) and plane.get("kind") == "face":
            face = self.resolve_face(plane)
            if not is_planar(face):
                raise FeatureError("Sketch plane must be a planar face")
            return plane_frame_from_face(face)
        if isinstance(plane, dict) and plane.get("kind") == "plane":
            if plane.get("datum"):
                return self.resolve_frame({"kind": "datum", "id": plane["datum"]})
            return self.resolve_frame(plane.get("name"))
        if isinstance(plane, dict) and plane.get("kind") == "datum":
            fr = self.datums.get(plane.get("id"))
            if fr is None:
                raise FeatureError("Missing reference: plane")
            return fr
        raise FeatureError("Select a sketch plane")

    def resolve_direction(self, ref):
        """Direction (and a point on the axis) from an edge or planar face reference."""
        if ref.get("kind") == "axis":
            d = vec(ref["d"])
            d.normalize()
            return vec(ref.get("o", [0, 0, 0])), d
        if ref.get("kind") == "face":
            face = self.resolve_face(ref)
            n = face_normal(face)
            return face_center(face), V(n.x, n.y, n.z)
        edges = self.resolve_edges([ref])
        e = list(edges.values())[0][0]
        tid = e.Curve.TypeId
        if tid == "Part::GeomCircle":
            return V(e.Curve.Center), V(e.Curve.Axis)
        if tid in ("Part::GeomLine", "Part::GeomLineSegment"):
            a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
            d = b - a
            d.normalize()
            return a, d
        raise FeatureError("Select a straight or circular edge")

    def touching(self, tool):
        """Parts the tool touches. Recorded as 'touches or not' per part, so a part that changed somewhere else
        in the model doesn't make this feature rebuild unless it now touches the tool (or stops touching it)."""
        rec, self._rec = self._rec, None
        try:
            out = []
            for pid in self.part_order:
                sh = self.parts[pid]
                t = solid_touches(tool, sh)
                if rec is not None:
                    rec.touch(pid, sh, tool, t)
                if t:
                    out.append(pid)
        finally:
            self._rec = rec
        if rec is not None:
            rec.read_all("order")
        return out

    # -- per-feature cache: a feature whose inputs are the same objects as last time is not rebuilt
    def _state(self):
        return {"parts": dict.copy(self.parts), "names": dict.copy(self.part_default_names),
                "sketches": dict.copy(self.sketches), "datums": dict.copy(self.datums), "sheets": dict.copy(self.sheets), "tools": dict.copy(self.tools), "errors": dict(self.errors),
                "notes": dict(self.notes), "logs": dict(self.custom_logs), "pictures": dict(self.pictures)}

    def _feature_key(self, f):
        if not FEATURE_CACHE or f.get("type") in ("variable", "configuration") or f.get("suppressed") or incontext.reads_documents(f):
            return None
        return _feature_hash("feature%d|%s" % (self.depth, plugins.builder_tag(f.get("type"))), f)

    def _run_recorded(self, f):
        key = self._feature_key(f)
        if key is None:
            self.run_one(f)
            return
        before, order0, c0 = self._state(), list.copy(self.part_order), self.part_counter
        rec = _Reads(self, before, order0)
        self._rec = rec
        try:
            self.run_one(f)
        finally:
            self._rec = None
        if rec.bad:
            return
        after = self._state()
        delta = {}
        for name, b in before.items():
            a = after[name]
            sets = {k: v for k, v in a.items() if b.get(k, _MISSING) is not v}
            dels = [k for k in b if k not in a]
            if sets or dels:
                delta[name] = (sets, dels)
        order1 = list.copy(self.part_order)
        kept, olds = set(after["parts"]), set(order0)
        if [p for p in order0 if p in kept] + [p for p in order1 if p not in olds] != order1:
            return    # parts moved around in the order: not something a replay reproduces
        dc = self.part_counter - c0
        if "names" in delta:   # automatic names ("Part 7") are numbered again when the feature is replayed
            sets = {}
            for k, v in delta["names"][0].items():
                m = re.match(r"Part (\d+)$", v) if isinstance(v, str) else None
                sets[k] = ("auto", int(m.group(1)) - c0) if m and 0 < int(m.group(1)) - c0 <= dc else ("fixed", v)
            delta["names"] = (sets, delta["names"][1])
        lst = _FEAT.setdefault(key, [])
        lst.insert(0, (rec.reads, delta, [p for p in order1 if p not in olds], dc))
        del lst[3:]
        _FEAT.move_to_end(key)
        while len(_FEAT) > _FEAT_MAX:
            _FEAT.popitem(last=False)

    def _from_feature_cache(self, f):
        key = self._feature_key(f)
        lst = _FEAT.get(key) if key else None
        if not lst:
            return False
        for entry in lst:
            if self._reads_hold(entry[0]):
                self._replay(entry)
                _FEAT.move_to_end(key)
                return True
        return False

    def _reads_hold(self, reads):
        cont = {"parts": self.parts, "names": self.part_default_names, "sketches": self.sketches, "datums": self.datums,
                "sheets": self.sheets, "tools": self.tools}
        touch = []
        for (name, k), v in reads.items():
            if name == "order":
                if tuple(list.__iter__(self.part_order)) != v:
                    return False
            elif name == "touch":
                cur = dict.get(self.parts, k, _MISSING)
                if cur is _MISSING:
                    return False
                if cur is not v[0]:
                    touch.append((cur, v[1], v[2]))
            elif k is _ALL:
                d = cont[name]
                if dict.__len__(d) != len(v) or any(dict.get(d, kk, _MISSING) is not vv and not _same_value(dict.get(d, kk, _MISSING), vv) for kk, vv in v.items()):
                    return False
            else:
                cur = dict.get(cont[name], k, _MISSING)
                if cur is not v and not _same_value(cur, v):
                    return False
        # parts that changed elsewhere: does the feature's tool still touch them (or still not)? Cheap box test first.
        for cur, tool, t in touch:
            bb = tool.BoundBox
            bb.enlarge(1e-3)
            if not bb.intersect(cur.BoundBox):
                if t:
                    return False
                continue
            if solid_touches(tool, cur) != t:
                return False
        return True

    def _replay(self, entry):
        reads, delta, added, dc = entry
        cont = {"parts": self.parts, "names": self.part_default_names, "sketches": self.sketches, "datums": self.datums,
                "sheets": self.sheets, "tools": self.tools, "errors": self.errors, "notes": self.notes, "logs": self.custom_logs,
                "pictures": self.pictures}
        c0 = self.part_counter
        for name, (sets, dels) in delta.items():
            d = cont[name]
            for k in dels:
                dict.pop(d, k, None)
            for k, v in sets.items():
                if name == "names":
                    v = "Part %d" % (c0 + v[1]) if v[0] == "auto" else v[1]
                dict.__setitem__(d, k, v)
        kept = self.parts
        order = [p for p in list.__iter__(self.part_order) if dict.__contains__(kept, p)] + list(added)
        list.__init__(self.part_order, order)
        self.part_counter = c0 + dc

    def resolve_parts(self, refs):
        ids = []
        for r in refs or []:
            pid = r if isinstance(r, str) else r.get("part")
            if pid in self.parts and pid not in ids:
                ids.append(pid)
        return ids

    def ref_shape(self, pid):
        """The part a reference points at: one of this Part Design, or a neighbour from the assembly it is fitted to."""
        if not incontext.is_around(pid):
            return self.parts.get(pid)
        a = self._around.get(pid)
        if a is None:
            raise FeatureError("Missing reference: a part of the assembly")
        if a.get("lost"):
            raise FeatureError("“%s”, which this is fitted to, is no longer in the document" % a["lost"])
        key = (a["h"], a["part"], tuple(a["m"]))
        shape = None if a.get("live") else _AROUND.get(key)
        if shape is None:
            if self.depth > incontext.DEPTH:
                raise FeatureError("Too many parts are fitted to one another in a row")
            src = self._src.get(a["h"])
            if src is None:
                raise FeatureError("Missing reference: a part of the assembly")
            rec, self._rec = self._rec, None
            try:
                st = Studio(src, depth=self.depth + 1).run(lambda s, i, n: progress.report(i, n, "feature of a part it is fitted to"))
            finally:
                self._rec = rec
            shape = dict.get(st.parts, a["part"])
            if shape is None:
                raise FeatureError("The part this is fitted to no longer exists in its Part Design")
            shape = shape.copy()
            shape.Placement = App.Placement(App.Matrix(*a["m"], 0, 0, 0, 1)).multiply(shape.Placement)
            _AROUND[key] = shape
            while len(_AROUND) > 64:
                _AROUND.popitem(last=False)
        else:
            _AROUND.move_to_end(key)
        return shape

    def resolve_face(self, ref):
        shape = self.ref_shape(ref.get("part"))
        if shape is None:
            raise FeatureError("Missing reference: part was deleted")
        c = vec(ref["c"])
        n = vec(ref["n"]) if ref.get("n") else None
        best, best_d = None, 1e18
        faces, centers, normals = _places(shape, "faces")
        if faces:
            d = _np.linalg.norm(centers - (c.x, c.y, c.z), axis=1)
            if n is not None:
                d[normals @ (n.x, n.y, n.z) < 0.98] = 1e18
            i = int(d.argmin())
            if d[i] < 1e18:
                best, best_d = faces[i], float(d[i])
        if best is None or best_d > max(5.0, shape.BoundBox.DiagonalLength * 0.25):
            raise FeatureError("Missing reference: face not found")
        return best

    def resolve_edges(self, refs):
        """Returns {partId: [edges]} from edge/face refs."""
        out, had = {}, {}
        for ref in refs:
            pid = ref.get("part")
            shape = self.ref_shape(pid)
            if shape is None:
                raise FeatureError("Missing reference: part was deleted")
            if ref.get("kind") == "face":
                face = self.resolve_face(ref)
                edges = list(face.Edges)
            else:
                c = vec(ref["c"])
                best, best_d = None, 1e18
                all_edges, mids, _ = _places(shape, "edges")
                if all_edges:
                    d = _np.linalg.norm(mids - (c.x, c.y, c.z), axis=1)
                    i = int(d.argmin())
                    best, best_d = all_edges[i], float(d[i])
                if best is None or best_d > max(2.0, shape.BoundBox.DiagonalLength * 0.1):
                    raise FeatureError("Missing reference: edge not found")
                edges = [best]
            lst = out.setdefault(pid, [])
            for e in edges:
                twins = had.setdefault((pid, e.hashCode()), [])
                if not any(e.isSame(x) for x in twins):
                    twins.append(e)
                    lst.append(e)
        return out

    def resolve_region(self, ref):
        sk = self.sketches.get(ref.get("sketch"))
        if sk is None:
            raise FeatureError("Missing reference: sketch")
        regs = sk["regions"]
        i = areas.choose(ref, [(tuple(center), area, m) for (_, center, area), m in zip(regs, sk.get("marks") or [None] * len(regs))])
        if i is None:
            raise FeatureError("Missing reference: sketch region")
        return regs[i][0], sk["frame"][3]

    # -- features
    def f_sketch(self, f):
        frame = self.resolve_frame(f.get("plane"))
        loops = []
        lines = []
        last = ""
        texts, text_edges = [], {}
        loop_ids, line_ids, kinds = [], [], {}
        for e in f.get("entities", []):
            # whose curves the last one added
            loop_ids += [last] * (len(loops) - len(loop_ids))
            line_ids += [last] * (len(lines) - len(line_ids))
            last = str(e.get("id") or "")
            if e.get("construction"):
                continue
            t = e["type"]
            kinds[last] = t
            if t == "text":
                texts.append(text_face(frame, e))
                text_edges[e.get("id")] = Part.Compound(texts[-1].Edges)
                continue
            if t == "rect":
                (x1, y1), (x2, y2) = e["p1"], e["p2"]
                if abs(x2 - x1) < 1e-6 or abs(y2 - y1) < 1e-6:
                    continue
                pts = [to_world(frame, p) for p in [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]]
                loops.append(Part.makePolygon(pts))
            elif t == "circle":
                if float(e["r"]) <= 1e-6:
                    continue
                c = to_world(frame, e["c"])
                circ = Part.makeCircle(float(e["r"]), c, frame[3])
                loops.append(Part.Wire([circ]))
            elif t == "line":
                a, b = to_world(frame, e["a"]), to_world(frame, e["b"])
                if (a - b).Length > 1e-6:
                    lines.append(Part.LineSegment(a, b).toShape())
            elif t == "ellipse":
                c2 = e["c"]
                u = (e["a"][0] - c2[0], e["a"][1] - c2[1])
                L = math.hypot(*u) or 1.0
                r = float(e["r"])
                if L < 1e-6 or r < 1e-6:
                    continue
                w = (-u[1] / L * r, u[0] / L * r)
                cw = to_world(frame, c2)
                pu = to_world(frame, (c2[0] + u[0], c2[1] + u[1]))
                pw = to_world(frame, (c2[0] + w[0], c2[1] + w[1]))
                ell = Part.Ellipse(pu, pw, cw) if L >= r else Part.Ellipse(pw, pu, cw)
                loops.append(Part.Wire([ell.toShape()]))
            elif t == "spline":
                if len(e["pts"]) < 2:
                    continue
                bs = make_spline(frame, e["pts"], e.get("closed"))
                if e.get("closed") and len(e["pts"]) >= 3:
                    loops.append(Part.Wire([bs.toShape()]))
                else:
                    lines.append(bs.toShape())
            elif t == "arc":
                c = to_world(frame, e["c"])
                r = float(e["r"])
                a0, a1 = float(e["a0"]), float(e["a1"])
                # build from three points so angles are measured from the sketch x axis
                pts = [to_world(frame, (e["c"][0] + r * math.cos(t), e["c"][1] + r * math.sin(t)))
                       for t in (a0, (a0 + a1) / 2.0, a1)]
                lines.append(Part.Arc(pts[0], pts[1], pts[2]).toShape())
        loop_ids += [last] * (len(loops) - len(loop_ids))
        line_ids += [last] * (len(lines) - len(line_ids))
        pieces = {}
        regions = regions_with_text(sketch_regions(frame, loops, lines, loop_ids + line_ids, pieces), texts)
        pieces = {h: [x for x in v if x[1]] for h, v in pieces.items()}
        curves = {}
        for e in f.get("entities", []):
            try:
                edge = text_edges.get(e.get("id")) or entity_edge(frame, e)
                if edge is not None and e.get("id"):
                    curves[e["id"]] = edge
            except Exception:
                pass
        self.sketches[f["id"]] = {
            "frame": frame,
            "regions": [(r, face_center(r), r.Area) for r in regions],
            "marks": area_marks(regions, pieces, kinds, list(zip(texts, text_edges))),
            "curves": curves,
            "lines": {e["id"]: (e["a"], e["b"]) for e in f.get("entities", []) if e["type"] == "line" and e.get("id")},
            "points": {e["id"]: to_world(frame, e["p"]) for e in f.get("entities", []) if e["type"] == "point"},
        }

    def f_extrude(self, f):
        if f.get("body") == "surface":
            return self._surface_extrude(f)
        sel = f.get("regions") or []
        if not sel:
            raise FeatureError("Select faces or sketch regions to extrude")
        import parttools
        tool = parttools.extrude_tool(self, f)
        self.apply_boolean(f, tool)

    def f_revolve(self, f):
        sel = f.get("regions") or []
        if not sel:
            raise FeatureError("Select sketch %s to revolve" % ("curves or regions" if f.get("body") == "surface" else "regions"))
        axis = f.get("axis")
        if not axis:
            raise FeatureError("Select a revolve axis")
        sk = self.sketches.get(axis.get("sketch"))
        if sk is None:
            raise FeatureError("Missing reference: axis")
        # where the line is now: it may have moved since it was picked, with a dimension or a variable
        line = sk.get("lines", {}).get(axis.get("entity")) or (axis["a"], axis["b"])
        a, b = to_world(sk["frame"], line[0]), to_world(sk["frame"], line[1])
        ang = float(f.get("angle", 360))
        if f.get("flip"):
            ang = -ang
        if f.get("body") == "surface":
            shapes = [w.revolve(a, b - a, ang) for w, _ in self.curve_inputs(sel)]
            return self.add_surface(f, shapes)
        tools = []
        for ref in sel:
            face, _ = self.resolve_region(ref)
            tools.append(face.revolve(a, b - a, ang))
        tool = tools[0] if len(tools) == 1 else tools[0].fuse(tools[1:]).removeSplitter()
        self.apply_boolean(f, tool)

    def add_surface(self, f, shapes, k=0):
        """A new surface body from the faces of shapes (joined into a shell where they meet)."""
        faces = [fc for sh in shapes for fc in sh.Faces]
        if not faces:
            raise FeatureError("No surface was made")
        pid = "%s.%d" % (f["id"], k)
        self.add_part(pid, sew_faces(faces))
        return pid

    def curve_inputs(self, refs):
        """Wires for the surface features: a sketch region or planar face gives its boundary (outline and holes),
        sketch curves and part edges are chained into wires. -> [(wire, normal of its sketch or plane, or None)]"""
        out, loose, loose_n = [], [], None
        for r in refs or []:
            k = r.get("kind")
            if k == "region":
                face, n = self.resolve_region(r)
                out += [(w, V(n)) for w in face.Wires]
            elif k == "face":
                face = self.resolve_face(r)
                n = face_normal(face) if is_planar(face) else None
                out += [(w, n and V(n.x, n.y, n.z)) for w in face.Wires]
            elif k in ("skline", "skcurve"):
                sk = self.sketches.get(r.get("sketch"))
                e = sk and sk["curves"].get(r.get("entity"))
                if e is None:
                    raise FeatureError("Missing reference: sketch curve")
                loose.extend(e.Edges)
                if loose_n is None and not sk.get("helix") and not sk.get("curve3d"):
                    loose_n = V(sk["frame"][3])
            elif k == "edge":
                for es in self.resolve_edges([r]).values():
                    loose.extend(es)
        if loose:
            for grp in Part.sortEdges(loose):
                w = Part.Wire(grp)
                n = loose_n
                if n is None:
                    try:
                        pl = w.findPlane()
                        n = V(pl.Axis) if pl is not None else None
                    except Exception:
                        n = None
                out.append((w, n))
        return out

    def _surface_extrude(self, f):
        sel = f.get("regions") or []
        if not sel:
            raise FeatureError("Select sketch curves, regions or edges to extrude")
        depth = float(f.get("depth", 25))
        if depth <= 0:
            raise FeatureError("Depth must be greater than zero")
        over = self._transform_dir(f["direction"]) if f.get("direction") else None
        flip = -1.0 if f.get("flip") else 1.0
        shapes = []
        for w, n in self.curve_inputs(sel):
            d = V(over) if over is not None else n
            if d is None:
                raise FeatureError("These edges do not lie in one plane: pick a direction")
            d.normalize()
            d = d * (depth * flip)
            if f.get("endType") == "symmetric":
                w = w.copy()
                w.translate(d * -0.5)
            shapes.append(w.extrude(d))
        self.add_surface(f, shapes)

    def apply_boolean(self, f, tool):
        op = f.get("op", "new")
        self.note_tool(f, op, [tool])
        if op == "new":
            for k, s in enumerate(solids_of(tool)):
                self.add_part("%s.%d" % (f["id"], k), s)
            return
        if f.get("mergeAll", True) or not f.get("targets"):
            targets = self.touching(tool)
        else:
            ids = [t if isinstance(t, str) else t.get("part") for t in f["targets"]]
            targets = [pid for pid in dict.fromkeys(ids) if pid in self.parts and self.parts[pid].Solids]
        if op == "add":
            if not targets:
                for k, s in enumerate(solids_of(tool)):
                    self.add_part("%s.%d" % (f["id"], k), s)
                return
            first = targets[0]
            others = [self.parts[p] for p in targets[1:]] + [tool]
            res = self.parts[first].fuse(others).removeSplitter()
            for p in targets[1:]:
                self.remove_part(p)
            self.set_part_result(first, res)
        elif op == "remove":
            if not targets:
                raise FeatureError("Remove did not intersect any part")
            for p in targets:
                m = self.sheets.get(p)
                sm = plugins.service("sheetmetal")      # the Sheet metal plugin
                if sm and m is not None and m.get("shape") is self.parts[p] and not m.get("flat"):
                    sm.cut(self, p, m, tool)            # holes go into the sheet model, so they unfold
                    continue
                self.set_part_result(p, self.parts[p].cut(tool).removeSplitter())
        elif op == "intersect":
            if not targets:
                raise FeatureError("Intersect did not touch any part")
            for p in targets:
                self.set_part_result(p, self.parts[p].common(tool).removeSplitter())
        else:
            raise FeatureError("Unknown operation " + op)

    def f_fillet(self, f):
        if f.get("variable") and f.get("edges"):
            import parttools
            return parttools.variable_fillet(self, f)
        self._edge_op(f, "fillet")

    def f_chamfer(self, f):
        self._edge_op(f, "chamfer")

    def _edge_op(self, f, kind):
        refs = f.get("edges") or []
        if not refs:
            raise FeatureError("Select edges or faces to %s" % kind)
        size = float(f.get("radius" if kind == "fillet" else "distance", 2))
        if size <= 0:
            raise FeatureError("Size must be greater than zero")
        spec = self._chamfer_spec(f) if kind == "chamfer" else None
        for pid, edges in self.resolve_edges(refs).items():
            res, failed = self._edge_try(self.parts[pid], edges, size, kind, spec)
            if failed == len(edges):
                raise FeatureError("%s failed: radius may be too large for the selected edges"
                                   % kind.capitalize())
            if failed:
                self.errors[f["id"]] = "%d of %d edges could not be %sed" % (
                    failed, len(edges), "fillet" if kind == "fillet" else "chamfer")
            self.set_part_result(pid, res)

    @classmethod
    def _edge_try(cls, shape, edges, size, kind, spec=None):
        """Fillet/chamfer edges of one shape -> (result, number of edges that failed).
        spec (from _chamfer_spec) makes it a two-distance or distance-and-angle chamfer; size is then the
        first distance."""
        if spec is not None:
            return cls._chamfer_try(shape, edges, size, spec)
        make = lambda s, es: s.makeFillet(size, es) if kind == "fillet" else s.makeChamfer(size, es)
        res = cls._edges_in_groups(shape, edges, make) if len(edges) > EDGE_GROUP else None
        try:
            res = res or make(shape, edges)
        except Exception:
            res = None
        if res is not None and res.isValid() and res.Solids:
            return res, 0
        # Retry edge by edge: often succeeds where the batch fails
        res = shape
        failed = 0
        for e in progress.each(edges, "edge"):
            try:
                cand = res.makeFillet(size, [cls._match_edge(res, e)]) if kind == "fillet" \
                    else res.makeChamfer(size, [cls._match_edge(res, e)])
                if cand.isValid() and cand.Solids:
                    res = drop_names(cand)
                else:
                    failed += 1
            except Exception:
                failed += 1
        return res, failed

    @staticmethod
    def _edges_in_groups(shape, edges, make):
        """Hundreds of edges, some at a time: as fast and the same result as all at once, but the kernel says
        nothing until it is done, so this is what gives the user progress. Edges that meet stay together.
        None when that doesn't work out: then they are done in one go."""
        where = lambda e: tuple(round(x, 5) for x in (*e.CenterOfMass, e.Length))
        ends = {}
        groups = []
        for e in edges:
            keys = {tuple(round(x, 5) for x in v.Point) for v in e.Vertexes}
            mine = {"edges": [where(e)], "ends": keys}
            for g in {id(ends[k]): ends[k] for k in keys if k in ends}.values():
                mine["edges"] += g["edges"]
                mine["ends"] |= g["ends"]
                g["edges"] = []
            for k in mine["ends"]:
                ends[k] = mine
            groups.append(mine)
        size = max(EDGE_GROUP, len(edges) // 20)
        batches = [[]]
        for g in groups:
            if g["edges"]:
                if len(batches[-1]) >= size:
                    batches.append([])
                batches[-1] += g["edges"]
        if len(batches) < 2:
            return None
        res, done = shape, 0
        for batch in batches:
            progress.report(done, len(edges), "edge")
            if done and ON_FACES:
                ON_FACES.step(shape, res)
            there = {where(e): e for e in res.Edges}
            try:
                res = drop_names(make(res, [there[w] for w in batch]))
            except Exception:
                return None         # an edge was used up by its neighbours, or a size that is too large
            done += len(batch)
        progress.report(done, len(edges), "edge")
        return res

    def max_edge_size(self, f, budget=20.0, tol=0.005):
        """Largest fillet radius / chamfer distance for which every selected edge of feature f builds.
        Run on a studio rolled back to just before f. Bisection on the real kernel with the same edge
        operation the feature uses, so "builds" means exactly what a rebuild would do."""
        kind = "fillet" if f.get("type") == "fillet" else "chamfer"
        refs = f.get("edges") or []
        if not refs:
            raise FeatureError("Select edges or faces to %s" % kind)
        groups = [(self.parts[pid], edges) for pid, edges in self.resolve_edges(refs).items()]
        spec = self._chamfer_spec(f) if kind == "chamfer" else None
        t0 = _time.time()
        memo = {}

        def ok(r):
            r = round(r, 6)
            if r not in memo:
                progress.report(len(memo), 0, "sizes tried, largest so far %g mm" % max([k for k, v in memo.items() if v], default=0))
                good = True
                for shape, edges in groups:
                    res, failed = self._edge_try(shape, edges, r, kind, spec)
                    if failed or len(res.Solids) != max(len(shape.Solids), 1):
                        good = False
                        break
                memo[r] = good
            return memo[r]

        diag = max(s.BoundBox.DiagonalLength for s, _ in groups)
        out = lambda: _time.time() - t0 > budget
        r0 = float(f.get("radius" if kind == "fillet" else "distance") or 1.0)
        r0 = min(max(r0, 1e-3), diag)
        lo, hi = 0.0, None
        if ok(r0):
            lo = r = r0
            while r < diag and not out():      # grow until it breaks (or the part is used up)
                r = min(r * 2, diag)
                if not ok(r):
                    hi = r
                    break
                lo = r
        else:
            hi = r = r0
            while r > 1e-3 and not out():      # shrink until it builds
                r /= 4
                if ok(r):
                    lo = r
                    break
                hi = r
        if lo <= 0:
            raise FeatureError("No %s size builds on these edges" % kind)
        while hi is not None and hi - lo > max(tol, lo * 1e-4) and not out():
            mid = (lo + hi) / 2
            if ok(mid):
                lo = mid
            else:
                hi = mid
        # report a tidy number just under the limit, and make sure that number builds too
        best = math.floor(lo * 100) / 100 if lo >= 0.02 else lo
        if best != lo and not ok(best):
            best = lo
        return {"max": round(best, 4), "limit": None if hi is None else round(hi, 4), "tries": len(memo),
                "seconds": round(_time.time() - t0, 3), "complete": not out(), "kind": kind}

    @staticmethod
    def _match_edge(shape, edge):
        m = edge_mid(edge)
        return min(shape.Edges, key=lambda e: (edge_mid(e) - m).Length)

    # -- chamfer with two distances, or a distance and an angle
    def _chamfer_spec(self, f):
        """None for an equal-distance chamfer. Otherwise how to size each edge: the first distance is measured
        on a selected face when the edge belongs to one, else on the edge's first face; flip swaps sides."""
        t = f.get("chamferType") or "equal"
        if t == "equal":
            return None
        spec = {"type": t, "flip": bool(f.get("flip")), "faces": []}
        if t == "twoDistance":
            spec["d2"] = float(f.get("distance2", f.get("distance", 1)))
            if spec["d2"] <= 0:
                raise FeatureError("Second distance must be greater than zero")
        elif t == "distanceAngle":
            a = float(f.get("angle", 45))
            if not 0 < a < 180:
                raise FeatureError("Angle must be between 0 and 180 degrees")
            spec["angle"] = math.radians(a)
        else:
            raise FeatureError("Unknown chamfer type: %s" % t)
        for ref in f.get("edges") or []:
            if ref.get("kind") == "face":
                spec["faces"].append(self.resolve_face(ref))
        return spec

    @staticmethod
    def _edge_faces(shape, edge):
        """Faces of shape that share edge, in the order FreeCAD's makeChamfer sees them (first = where d1 goes)."""
        out = []
        for fc in shape.Faces:
            if any(edge.isSame(x) for x in fc.Edges) and not any(fc.isSame(g) for g in out):
                out.append(fc)
        return out

    @staticmethod
    def _corner(edge, on, other):
        """(middle of the edge, a point just inside face `on`, angle of the corner the chamfer cuts or fills)."""
        m = (edge.FirstParameter + edge.LastParameter) / 2
        p = edge.valueAt(m)
        t = edge.tangentAt(m)

        def normal(fc):
            u, v = fc.Surface.parameter(p)
            return fc.normalAt(u, v)

        n1, n2 = normal(on), normal(other)
        d = n1.cross(t)
        if d.Length < 1e-12:
            return p, p, math.pi
        d.normalize()
        eps = 1e-3 * max(1.0, edge.Length)
        dist = lambda q: on.distToShape(Part.Vertex(q))[0]
        if dist(p + d * eps) > dist(p - d * eps):
            d = -d
        # between the outward normals is the turn from one face to the other; the triangle the chamfer cuts
        # (convex edge) or fills (concave edge) has the supplement of that at the edge
        return p, p + d * eps, math.pi - n1.getAngle(n2)

    @classmethod
    def _chamfer_try(cls, shape, edges, size, spec):
        plan, failed = [], 0
        for e in edges:
            faces = cls._edge_faces(shape, e)
            if len(faces) != 2:
                failed += 1
                continue
            on = next((g for g in faces if any(g.isSame(fc) for fc in spec["faces"])), faces[0])
            if spec["flip"]:
                on = faces[1] if on.isSame(faces[0]) else faces[0]
            other = faces[1] if on.isSame(faces[0]) else faces[0]
            _, side, corner = cls._corner(e, on, other)
            if spec["type"] == "twoDistance":
                b = spec["d2"]
            else:
                s = math.sin(corner + spec["angle"])
                if s <= 1e-6:
                    failed += 1        # the angle is too steep for this corner
                    continue
                b = size * math.sin(spec["angle"]) / s
            plan.append((e, size, b, side))
        res = shape
        while plan:
            # makeChamfer(d1, d2) puts d1 on each edge's first face: order each pair for the shape as it is now
            groups = {}
            for item in plan:
                e, a, b, side = item
                cur = cls._match_edge(res, e)
                faces = cls._edge_faces(res, cur)
                v = Part.Vertex(side)
                if len(faces) == 2 and faces[1].distToShape(v)[0] < faces[0].distToShape(v)[0]:
                    a, b = b, a
                groups.setdefault((round(a, 9), round(b, 9)), []).append((item, cur))
            (a, b), batch = next(iter(groups.items()))
            done = [it for it, _ in batch]
            cand = cls._chamfer_once(res, a, b, [c for _, c in batch])
            if cand is None and len(batch) > 1:      # retry edge by edge
                done = done[:1]
                cand = cls._chamfer_once(res, a, b, [batch[0][1]])
            if cand is None:
                failed += len(done)
            else:
                res = drop_names(cand)
            plan = [it for it in plan if not any(it is x for x in done)]
        return res, failed

    @staticmethod
    def _chamfer_once(shape, d1, d2, edges):
        try:
            res = shape.makeChamfer(d1, d2, edges)
        except Exception:
            return None
        return res if res.isValid() and res.Solids else None


    # -- construction plane
    def f_plane(self, f):
        t = f.get("planeType", "offset")
        if t == "offset":
            base = f.get("ref")
            if not base:
                raise FeatureError("Select a plane or planar face")
            o, x, y, n = self.resolve_frame(base)
            d = float(f.get("offset", 0)) * (-1.0 if f.get("flip") else 1.0)
            fr = (o + n * d, x, y, n)
        elif t == "planePoint":      # parallel to a plane, through a point
            if not f.get("ref") or not f.get("point"):
                raise FeatureError("Select a plane and a point (vertex, edge or circle)")
            o, x, y, n = self.resolve_frame(f["ref"])
            p = self.point_of(f["point"])
            fr = (o + n * n.dot(p - o), x, y, n)
        elif t == "midPlane":        # halfway between two planes or faces
            if not f.get("ref") or not f.get("ref2"):
                raise FeatureError("Select two planes or planar faces")
            o1, x, y, n = self.resolve_frame(f["ref"])
            o2 = self.point_of(f["ref2"])
            fr = (o1 + n * (n.dot(o2 - o1) / 2.0), x, y, n)
        elif t == "lineAngle":       # through a line, rotated from a reference plane
            if not f.get("line"):
                raise FeatureError("Select a straight edge or sketch line")
            if f["line"].get("kind") in ("skline", "skcurve"):
                e = self.edge_of(f["line"])
                p0 = e.Vertexes[0].Point
                d = e.Vertexes[-1].Point - p0
                d.normalize()
            else:
                p0, d = self.resolve_direction(f["line"])
            if f.get("ref"):
                n0 = self.resolve_frame(f["ref"])[3]
            else:
                n0 = V(0, 0, 1) if abs(d.z) < 0.9 else V(1, 0, 0)
            n0 = n0 - d * n0.dot(d)
            if n0.Length < 1e-9:
                raise FeatureError("The line is perpendicular to the reference plane")
            n0.normalize()
            a = math.radians(float(f.get("angle", 0)) * (-1.0 if f.get("flip") else 1.0))
            n = n0 * math.cos(a) + d.cross(n0) * math.sin(a)
            n.normalize()
            fr = (p0, d, n.cross(d), n)
        elif t == "pointNormal":     # normal to an edge, at its start / middle / end
            if not f.get("line"):
                raise FeatureError("Select an edge")
            e = self.edge_of(f["line"])
            u = e.FirstParameter + (e.LastParameter - e.FirstParameter) * max(0.0, min(1.0, float(f.get("position", 50)) / 100.0))
            p = e.valueAt(u)
            n = e.tangentAt(u)
            n.normalize()
            ref = V(1, 0, 0) if abs(n.x) < 0.9 else V(0, 1, 0)
            x = ref - n * ref.dot(n)
            x.normalize()
            fr = (p, x, n.cross(x), n)
        elif t == "threePoint":
            pts = [self.point_of(r) for r in (f.get("points") or [])]
            if len(pts) < 3:
                raise FeatureError("Select three points (vertices, edges, circles or faces)")
            a, b, c = pts[:3]
            n = (b - a).cross(c - a)
            if n.Length < 1e-9:
                raise FeatureError("The three points are in a line")
            n.normalize()
            x = b - a
            x.normalize()
            fr = (a, x, n.cross(x), n)
        else:
            raise FeatureError("Unknown plane type " + str(t))
        o, x, y, n = fr
        if t != "offset" and f.get("flipNormal"):
            n, y = n * -1, y * -1
        self.datums[f["id"]] = (o, x, y, n)

    def edge_of(self, ref):
        if ref.get("kind") in ("skline", "skcurve"):
            sk = self.sketches.get(ref.get("sketch"))
            if not sk:
                raise FeatureError("Missing reference: sketch")
            e = sk["curves"].get(ref.get("entity"))
            if e is None:
                raise FeatureError("Missing reference: sketch curve")
            return e
        return list(self.resolve_edges([ref]).values())[0][0]

    def point_of(self, ref):
        """A 3D point from a reference: vertex, circle centre, edge midpoint, face centre or plane origin."""
        k = ref.get("kind")
        if k == "vertex":
            p, sh = vec(ref["p"]), self.ref_shape(ref.get("part"))
            if sh is None or not sh.Vertexes:
                return p
            q = min((v.Point for v in sh.Vertexes), key=lambda v: (v - p).Length)      # follows the part when it changes
            if (q - p).Length > max(2.0, sh.BoundBox.DiagonalLength * 0.1):
                raise FeatureError("Missing reference: vertex not found")
            return V(q)
        if k == "skpoint":
            p = ((self.sketches.get(ref.get("sketch")) or {}).get("points") or {}).get(ref.get("entity"))
            if p is None:
                raise FeatureError("Missing reference: sketch point")
            return V(p)
        if k in ("plane", "datum"):
            return self.resolve_frame(ref)[0]
        if k == "face":
            return face_center(self.resolve_face(ref))
        if k in ("edge", "skline", "skcurve"):
            e = self.edge_of(ref)
            if e.Curve.TypeId == "Part::GeomCircle":
                return V(e.Curve.Center)
            return edge_mid(e)
        if "c" in ref:
            return vec(ref["c"])
        raise FeatureError("Cannot use that selection as a point")

    # -- shell: hollow a part, removing the selected faces
    def f_shell(self, f):
        refs = f.get("faces") or []
        if not refs:
            raise FeatureError("Select faces to remove")
        t = float(f.get("thickness", 1))
        if t <= 0:
            raise FeatureError("Thickness must be greater than zero")
        by_part = {}
        for r in refs:
            by_part.setdefault(r.get("part"), []).append(self.resolve_face(r))
        for pid, faces in by_part.items():
            shape = self.parts[pid]
            sign = 1.0 if f.get("outward") else -1.0
            res = shape.makeThickness(faces, sign * t, 1e-3)
            if res is None or not res.isValid() or not res.Solids:
                raise FeatureError("Shell failed: try a smaller thickness")
            self.set_part_result(pid, res)

    # -- mirror and patterns: advanced.py

    # -- move or rotate parts (optionally as copies)
    def _transform_dir(self, ref):
        """Unit direction for a translate: a straight edge, a circular edge's axis, a planar face or plane normal."""
        if ref.get("kind") == "plane":
            return V(self.resolve_frame(ref)[3])
        if ref.get("kind") == "face" and not is_planar(self.resolve_face(ref)):
            raise FeatureError("Pick a planar face, a straight edge or a plane for the direction")
        return self.resolve_direction(ref)[1]

    def _transform_axis(self, ref):
        """(point, unit direction) of a rotation axis: a straight edge, a circular edge, or a cylindrical/conical face."""
        if ref.get("kind") == "face":
            srf = self.resolve_face(ref).Surface
            if srf.TypeId == "Part::GeomCylinder":
                return V(srf.Center), V(srf.Axis)
            if srf.TypeId == "Part::GeomCone":
                return V(srf.Apex), V(srf.Axis)
            raise FeatureError("Pick a straight edge, a circular edge or a cylindrical face as the axis")
        return self.resolve_direction(ref)

    def f_transform(self, f):
        pids = self.resolve_parts(f.get("parts"))
        if not pids:
            raise FeatureError("Select parts to transform")
        t = f.get("transformType", "translate")
        if t == "translate":
            if not f.get("direction"):
                raise FeatureError("Select a direction (edge, planar face or plane)")
            d = self._transform_dir(f["direction"])
            d.normalize()
            v = d * (float(f.get("distance", 0)) * (-1.0 if f.get("flip") else 1.0))
            move = lambda s: s.translate(v)
        elif t == "translateXYZ":
            v = V(float(f.get("dx", 0)), float(f.get("dy", 0)), float(f.get("dz", 0)))
            move = lambda s: s.translate(v)
        elif t == "rotate":
            if not f.get("axis"):
                raise FeatureError("Select an axis (straight or circular edge, or cylindrical face)")
            c0, axis = self._transform_axis(f["axis"])
            ang = float(f.get("angle", 0)) * (-1.0 if f.get("flip") else 1.0)
            move = lambda s: s.rotate(c0, axis, ang)
        else:
            raise FeatureError("Unknown transform type: %s" % t)
        moved = []
        for p in pids:
            s = self.parts[p].copy()
            move(s)
            moved.append(s)
        if f.get("copy"):
            self.apply_copies(dict(f, op="new"), pids, moved, of=pids)
        else:       # moved in place: the parts keep their ids, so later references still resolve
            for p, s in zip(pids, moved):
                self.parts[p] = s
            for k, pic in list(self.pictures.items()):        # a picture on the part goes along
                if pic["part"] in pids:
                    self.pictures[k] = move_picture(pic, move)

    def apply_copies(self, f, pids, copies, ks=None, of=None):
        """New parts for copies, or joined to the parts they touch. ks: a stable number for each copy's part id.
        of: the part each copy was made from, so what is known about it (set_part_info) goes along."""
        ks = list(range(len(copies))) if ks is None else ks
        facts = {k: self.get_part_info(p) for k, p in zip(ks, of or ())}
        if f.get("op", "new") == "add":
            for p in pids:
                if not self.parts[p].Solids:
                    continue
                touching = [c for c in copies if c.Solids and touches(c, self.parts[p])]
                if touching:
                    self.set_part_result(p, self.parts[p].fuse(touching).removeSplitter())
                    ks = [k for k, c in zip(ks, copies) if c not in touching]
                    copies = [c for c in copies if c not in touching]
        for k, c in zip(ks, copies):
            if is_surface(c):
                self.add_part("%s.%d" % (f["id"], k * 100), c)
                continue
            for j, s in enumerate(solids_of(c)):
                self.add_part("%s.%d" % (f["id"], k * 100 + j), s)
                if facts.get(k):
                    self.set_part_info("%s.%d" % (f["id"], k * 100 + j), facts[k])

    # -- boolean between parts
    def f_boolean(self, f):
        op = f.get("op", "union")
        tools = self.resolve_parts(f.get("tools"))
        if not tools:
            raise FeatureError("Select tool parts")
        if any(is_surface(self.parts[p]) for p in tools + self.resolve_parts(f.get("targets"))):
            raise FeatureError("Booleans work on solid parts: thicken the surface or knit it into a solid first")
        if op == "union":
            if len(tools) < 2:
                raise FeatureError("Select at least two parts to union")
            first = tools[0]
            res = self.parts[first].fuse([self.parts[p] for p in tools[1:]]).removeSplitter()
            for p in tools[1:]:
                self.remove_part(p)
            self.set_part_result(first, res)
            return
        targets = [p for p in self.resolve_parts(f.get("targets")) if p not in tools]
        if not targets:
            raise FeatureError("Select target parts")
        tool = make_compound([self.parts[p] for p in tools])
        for p in targets:
            res = self.parts[p].cut(tool) if op == "subtract" else self.parts[p].common(tool)
            self.set_part_result(p, res.removeSplitter())
        if not f.get("keepTools"):
            for p in tools:
                self.remove_part(p)


    # -- helpers for sweep / loft
    def resolve_profile(self, ref):
        if ref.get("kind") == "region":
            face, _ = self.resolve_region(ref)
            if face.ShapeType == "Compound":
                raise FeatureError("Sketch text can be extruded or revolved, not swept or lofted")
            return face
        face = self.resolve_face(ref)
        if not is_planar(face):
            raise FeatureError("Profiles must be sketch regions or planar faces")
        return face

    def resolve_path_edges(self, refs):
        edges = []
        for r in refs or []:
            if r.get("kind") in ("skline", "skcurve"):
                sk = self.sketches.get(r.get("sketch"))
                e = sk and sk["curves"].get(r.get("entity"))
                if e is None:
                    raise FeatureError("Missing reference: sketch curve")
                edges.extend(e.Edges)
            else:
                for es in self.resolve_edges([r]).values():
                    edges.extend(es)
        if not edges:
            raise FeatureError("Select a path")
        groups = Part.sortEdges(edges)
        if len(groups) != 1:
            raise FeatureError("The path must be one connected chain of curves")
        return Part.Wire(groups[0])

    # -- sweep
    def _helical(self, refs):
        """Is the path a helix (from a Helix feature)? It is swept with the true Frenet frame, which follows a
        helix exactly; the corrected frame used for other paths lets a thread profile drift."""
        return any((self.sketches.get(r.get("sketch")) or {}).get("helix") for r in refs or [])

    def f_sweep(self, f):
        profiles = f.get("regions") or []
        if not profiles:
            raise FeatureError("Select profiles to sweep")
        path = self.resolve_path_edges(f.get("path"))
        helical = self._helical(f.get("path"))
        if f.get("body") == "surface":
            shapes = []
            for w, n in self.curve_inputs(profiles):
                ps = Part.BRepOffsetAPI.MakePipeShell(path)
                if f.get("profileControl") == "fixed" and n is not None:
                    ps.setTrihedronMode(path.Vertexes[0].Point, n)
                else:
                    ps.setFrenetMode(helical)
                ps.add(w, False, False)
                if not ps.isReady():
                    raise FeatureError("Sweep could not be built for this profile and path")
                ps.build()
                shapes.append(ps.shape())
            return self.add_surface(f, shapes)
        # tightest bend of the path: a profile wider than that would sweep through itself, and the
        # kernel can spin for a very long time on such a shape, so refuse it up front
        kmax = 0.0
        for e in path.Edges:
            try:
                u0, u1 = e.ParameterRange
                for i in range(81):
                    try:
                        kmax = max(kmax, abs(e.curvatureAt(u0 + (u1 - u0) * i / 80.0)))
                    except Exception:
                        pass
            except Exception:
                pass
        rmin = 1.0 / kmax if kmax > 1e-12 else None
        shaped = float(f.get("twist") or 0) or float(f.get("scale") or 1) != 1
        tools = []
        for ref in profiles:
            face = self.resolve_profile(ref)
            mode = f.get("profileControl", "frenet")
            if rmin is not None:
                try:
                    start = min((v.Point for v in path.Vertexes), key=lambda q: face.distToShape(Part.Vertex(q))[0])
                    reach = max((q - start).Length for q in face.OuterWire.discretize(64))
                except Exception:
                    reach = 0.0
                if reach >= rmin * 0.995:
                    raise FeatureError("The path bends too tightly for this profile: its tightest bend has a %.1f mm radius but the "
                                       "profile reaches %.1f mm from the path, so the sweep would cut through itself. Make the "
                                       "profile smaller or the path's curves gentler." % (rmin, reach))
            pn = face_normal(face)
            p0 = path.Vertexes[0].Point if path.Vertexes else face_center(face)

            if shaped:
                axis = next((self.sketches[r["sketch"]]["frame"][3] for r in f["path"] if helical and r.get("sketch") in self.sketches), None)
                tools.append(self.twisted_sweep(f, face, path, axis and [axis.x, axis.y, axis.z]))
                continue

            def sweep(wire):
                ps = Part.BRepOffsetAPI.MakePipeShell(path)
                if mode == "fixed":
                    ps.setTrihedronMode(p0, pn)          # keep the profile's orientation
                else:
                    # "follow path": corrected Frenet. Pure Frenet flips the profile at every inflection of
                    # the path (an S-curve came out as separate twisted segments). A helix has none, and only
                    # the pure frame keeps a thread profile in place along it.
                    ps.setFrenetMode(helical)
                ps.add(wire, False, False)
                if not ps.isReady():
                    raise FeatureError("Sweep could not be built for this profile and path")
                ps.build()
                ps.makeSolid()
                return ps.shape()
            try:
                solid = sweep(face.OuterWire)
                for w in face.Wires:
                    if not w.isSame(face.OuterWire):
                        solid = solid.cut(sweep(w))
            except FeatureError:
                raise
            except Exception:
                solid = path.makePipeShell([face.OuterWire], True, False)
            tools.append(solid)
        tool = tools[0] if len(tools) == 1 else tools[0].fuse(tools[1:]).removeSplitter()
        if not solids_of(tool):
            raise FeatureError("Sweep did not produce a solid: check that the profile is not tangent to the path")
        self.apply_boolean(f, tool)

    # -- loft
    def f_loft(self, f):
        refs = f.get("profiles") or []
        if len(refs) < 2:
            raise FeatureError("Select at least two profiles, in order")
        if f.get("body") == "surface":
            wires = []
            for r in refs:
                ws = self.curve_inputs([r])
                if not ws:
                    raise FeatureError("A profile gave no curve")
                wires.append(ws[0][0])     # a region's outline (its holes are not lofted)
            try:
                tool = Part.makeLoft(wires, False, bool(f.get("ruled")), bool(f.get("closed")))
            except Exception as e:
                raise FeatureError("Loft failed: profiles may be twisted or self-intersecting (%s)" % e)
            return self.add_surface(f, [tool])
        if f.get("guides") or any((f.get(k) or "free") != "free" for k in ("startCondition", "endCondition")):
            return self.apply_boolean(f, self.guided_loft(f, refs))
        wires = [self.resolve_profile(r).OuterWire for r in refs]
        try:
            tool = Part.makeLoft(wires, True, bool(f.get("ruled")), bool(f.get("closed")))
        except Exception as e:
            raise FeatureError("Loft failed: profiles may be twisted or self-intersecting (%s)" % e)
        if not solids_of(tool):
            raise FeatureError("Loft did not produce a solid")
        self.apply_boolean(f, tool)

    # ---------------------------------------------------------------- helix and surface features
    def surface_sources(self, refs, whole_solids=False):
        """Picked surfaces -> [(shape, part id when a whole part was picked, else None)]. A surface part gives
        itself; faces picked on one part are joined into one shell; a whole solid part gives its outer skin."""
        out, faces = [], {}
        for r in refs or []:
            k = r.get("kind")
            if k == "part" or (k is None and r.get("part")):
                pid = r.get("part")
                sh = self.parts.get(pid)
                if sh is None:
                    raise FeatureError("Missing reference: part was deleted")
                if sh.Solids and not whole_solids:
                    out.append((sh.Shells[0] if len(sh.Shells) == 1 else Part.makeCompound(sh.Shells), pid))
                else:
                    out.append((sh, pid))
            elif k == "face" and is_surface(self.parts.get(r.get("part"))):
                if not any(pid == r.get("part") for _, pid in out):     # a face of a surface body: the whole body
                    out.append((self.parts[r["part"]], r["part"]))
            elif k == "face":
                fc = self.resolve_face(r)
                lst = faces.setdefault(r.get("part"), [])
                if not any(fc.isSame(x) for x in lst):
                    lst.append(fc)
        for pid, lst in faces.items():
            out.append((sew_faces(lst), None))
        return out

    def f_helix(self, f):
        """A helix curve (a sweep path for springs, coils and threads), around a circular edge or sketch circle,
        a cylindrical face, a straight edge or the normal of a plane."""
        base = f.get("base")
        if not base:
            raise FeatureError("Select a circle, cylindrical face, axis edge or plane to put the helix on")
        k = base.get("kind")
        r0, o, axis, xd = None, None, None, None
        if k in ("skline", "skcurve"):
            sk = self.sketches.get(base.get("sketch"))
            e = sk and sk["curves"].get(base.get("entity"))
            if e is None:
                raise FeatureError("Missing reference: sketch curve")
            if e.Curve.TypeId == "Part::GeomCircle":
                o, axis, r0 = V(e.Curve.Center), V(sk["frame"][3]), float(e.Curve.Radius)
                xd = V(sk["frame"][1])
            elif e.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment"):
                o, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
                axis = b - o
            else:
                raise FeatureError("Pick a sketch circle or line")
        elif k == "plane":
            o, xd, _, axis = self.resolve_frame(base)
            o, xd, axis = V(o), V(xd), V(axis)
        elif k == "face":
            fc = self.resolve_face(base)
            srf = fc.Surface
            if srf.TypeId == "Part::GeomCylinder":
                axis, r0 = V(srf.Axis), float(srf.Radius)
                o = V(srf.Center)
                t = min((v.Point - o).dot(axis) for v in fc.Vertexes) if fc.Vertexes else 0.0
                o = o + axis * t           # start at the cylinder's end
            elif is_planar(fc):
                o, xd, _, axis = plane_frame_from_face(fc)
                o, xd, axis = V(o), V(xd), V(axis)
            else:
                raise FeatureError("Pick a cylindrical or flat face")
        elif k == "edge":
            e = list(self.resolve_edges([base]).values())[0][0]
            tid = e.Curve.TypeId
            if tid == "Part::GeomCircle":
                o, axis, r0 = V(e.Curve.Center), V(e.Curve.Axis), float(e.Curve.Radius)
            elif tid in ("Part::GeomLine", "Part::GeomLineSegment"):
                o = e.Vertexes[0].Point
                axis = e.Vertexes[-1].Point - o
            else:
                raise FeatureError("Pick a circular or straight edge")
        elif k == "axis":
            o, axis = vec(base.get("o", [0, 0, 0])), vec(base["d"])
        else:
            raise FeatureError("Unsupported helix base")
        if axis.Length < 1e-9:
            raise FeatureError("The axis has no length")
        axis.normalize()
        if f.get("flip"):
            axis = axis * -1.0
        r = float(f.get("radius") or 0) if (f.get("setRadius") or r0 is None) else r0
        if r <= 0:
            raise FeatureError("Give the helix a radius")
        mode = f.get("mode", "pitchHeight")
        pitch, height, turns = float(f.get("pitch", 5) or 0), float(f.get("height", 20) or 0), float(f.get("turns", 4) or 0)
        if mode == "turnsHeight":
            if turns <= 0:
                raise FeatureError("Turns must be greater than zero")
            pitch = height / turns
        elif mode == "pitchTurns":
            height = pitch * turns
        if pitch <= 0 or height <= 0:
            raise FeatureError("Pitch and height must be greater than zero")
        if height / pitch > 2000:
            raise FeatureError("Too many turns (more than 2000)")
        if xd is None or abs(xd.dot(axis)) > 0.99:
            xd = V(1, 0, 0) if abs(axis.x) < 0.9 else V(0, 1, 0)
        xd = xd - axis * xd.dot(axis)
        xd.normalize()
        yd = axis.cross(xd)
        wire = Part.makeHelix(pitch, height, r, 0, bool(f.get("leftHanded")))
        m = App.Matrix(xd.x, yd.x, axis.x, o.x, xd.y, yd.y, axis.y, o.y, xd.z, yd.z, axis.z, o.z, 0, 0, 0, 1)
        start = float(f.get("startAngle", 0) or 0)
        if start:
            wire.rotate(V(0, 0, 0), V(0, 0, 1), start)
        wire = wire.copy()
        wire.transformShape(m)
        self.sketches[f["id"]] = {"frame": (o, xd, yd, axis), "regions": [], "curves": {"helix": wire}, "helix": True}

    def f_thicken(self, f):
        """Grow surfaces (surface bodies, or faces of any part) into a solid."""
        src = self.surface_sources(f.get("surfaces"))
        if not src:
            raise FeatureError("Select surfaces or faces to thicken")
        t = float(f.get("thickness", 2))
        if t <= 0:
            raise FeatureError("Thickness must be greater than zero")
        side = f.get("side", "one")
        sign = -1.0 if f.get("flip") else 1.0
        tools = []
        for sh, pid in src:
            try:
                if side == "both":
                    mid = sh.makeOffsetShape(-t / 2.0, 1e-6)
                    solid = offset_thicken(mid, t)
                else:
                    solid = offset_thicken(sh, t * sign)
            except FeatureError:
                raise
            except Exception as e:
                raise FeatureError("Thicken failed: try a smaller thickness (%s)" % e)
            if not solid.Solids:
                raise FeatureError("Thicken did not make a solid")
            tools.append(solid)
        tool = tools[0] if len(tools) == 1 else tools[0].fuse(tools[1:]).removeSplitter()
        if not f.get("keepSurface"):
            for sh, pid in src:
                if pid and is_surface(self.parts.get(pid)):
                    self.remove_part(pid)
        self.apply_boolean(f, tool)

    def f_offsetSurface(self, f):
        src = self.surface_sources(f.get("surfaces"))
        if not src:
            raise FeatureError("Select surfaces or faces to offset")
        d = float(f.get("distance", 5)) * (-1.0 if f.get("flip") else 1.0)
        for k, (sh, _) in enumerate(src):
            if abs(d) < 1e-9:
                res = sh.copy()
            else:
                try:
                    res = sh.makeOffsetShape(d, 1e-6, False, False, 0, 0, False)
                except Exception as e:
                    raise FeatureError("Offset failed: the distance may be larger than a curve's radius (%s)" % e)
            self.add_surface(f, [res], k)

    def f_fillSurface(self, f):
        """A surface spanning a closed loop of edges and sketch curves (planar loops give a flat face)."""
        refs = f.get("edges") or []
        edges, supports = [], []
        for r in refs:
            if r.get("kind") in ("skline", "skcurve"):
                sk = self.sketches.get(r.get("sketch"))
                e = sk and sk["curves"].get(r.get("entity"))
                if e is None:
                    raise FeatureError("Missing reference: sketch curve")
                edges.extend((x, None) for x in e.Edges)
            elif r.get("kind") == "edge":
                for pid, es in self.resolve_edges([r]).items():
                    for e in es:
                        sup = None
                        if f.get("tangent"):
                            fs = self.ref_shape(pid).ancestorsOfType(e, Part.Face)
                            sup = fs[0] if fs else None
                        edges.append((e, sup))
        if not edges:
            raise FeatureError("Select edges or sketch curves that make a closed loop")
        groups = Part.sortEdges([e for e, _ in edges])
        if len(groups) != 1 or not Part.Wire(groups[0]).isClosed():
            raise FeatureError("The boundary must be one closed loop of curves")
        wire = Part.Wire(groups[0])
        face = None
        if not any(s for _, s in edges):
            try:
                if wire.findPlane() is not None:
                    face = Part.Face(wire)
            except Exception:
                face = None
        if face is None:
            try:
                mf = Part.BRepOffsetAPI.MakeFilling()
                for e, sup in edges:
                    if sup is not None:
                        mf.add(e, sup, 1, True)
                    else:
                        mf.add(e, 0, True)
                mf.build()
                face = mf.shape()
            except Exception as e:
                raise FeatureError("Fill failed: %s" % e)
        if not face.Faces:
            raise FeatureError("Fill did not make a surface")
        self.add_surface(f, [face])

    def f_knit(self, f):
        """Join surfaces along shared edges; a closed result becomes a solid."""
        pids = self.resolve_parts(f.get("parts"))
        if not pids:
            raise FeatureError("Select surfaces to knit")
        faces = [fc for p in pids for fc in self.parts[p].Faces]
        tol = float(f.get("tolerance", 0.01) or 0.01)
        sh = Part.makeCompound(faces).copy()
        try:
            sh.sewShape(tol)
        except Exception as e:
            raise FeatureError("Knit failed: %s" % e)
        shells = list(sh.Shells)
        res = None
        if f.get("makeSolid", True) and shells and all(s2.isClosed() for s2 in shells):
            try:
                sols = []
                for s2 in shells:
                    so = Part.Solid(s2)
                    if so.Volume < 0:
                        so.reverse()
                    sols.append(so)
                res = sols[0] if len(sols) == 1 else Part.makeCompound(sols)
            except Exception:
                res = None
        elif f.get("makeSolid", True) and f.get("requireSolid"):
            raise FeatureError("The surfaces do not close up into a solid: look for gaps larger than the tolerance")
        if res is None:
            res = shells[0] if len(shells) == 1 else sew_faces(sh.Faces, tol)
            if f.get("makeSolid", True):
                self.notes[f["id"]] = "The surfaces do not enclose a volume, so the result is a surface"
        for p in pids:
            self.remove_part(p)
        if res.Solids:
            for k, so in enumerate(res.Solids):
                self.add_part("%s.%d" % (f["id"], k), so)
        else:
            self.add_part("%s.0" % f["id"], res)

    def f_deleteFace(self, f):
        """Remove faces from a part. Heal: close the gap from the neighbouring faces so the part stays solid;
        otherwise the part becomes an open surface."""
        refs = f.get("faces") or []
        if not refs:
            raise FeatureError("Select faces to delete")
        by_part = {}
        for r in refs:
            fc = self.resolve_face(r)
            lst = by_part.setdefault(r.get("part"), [])
            if not any(fc.isSame(x) for x in lst):
                lst.append(fc)
        for pid, faces in by_part.items():
            shape = self.parts[pid]
            if f.get("heal", True) and shape.Solids:
                try:
                    res = shape.defeaturing(faces)
                except Exception as e:
                    raise FeatureError("These faces cannot be healed over (%s). Turn off Heal to leave an opening" % e)
                if not res.Solids or not res.isValid() or res.isSame(shape):
                    raise FeatureError("These faces cannot be healed over. Turn off Heal to leave an opening")
                self.set_part_result(pid, res)
            else:
                keep = [x for x in shape.Faces if not any(x.isSame(y) for y in faces)]
                if not keep:
                    self.remove_part(pid)
                else:
                    self.parts[pid] = sew_faces(keep)

    def _trim_tool(self, ref, target):
        """(shape, classifier point -> True on the kept side before flipping)."""
        k = ref.get("kind")
        if k == "plane" or (k == "face" and is_planar(self.resolve_face(ref))):
            o, x, y, n = self.resolve_frame(ref)
            bb = target.BoundBox
            size = bb.DiagonalLength * 4 + 10
            c = V((bb.XMin + bb.XMax) / 2, (bb.YMin + bb.YMax) / 2, (bb.ZMin + bb.ZMax) / 2)
            c = c - n * (c - o).dot(n)
            corner = c - x * (size / 2) - y * (size / 2)
            return Part.makePlane(size, size, corner, n, x), lambda p: (p - o).dot(n) > 0
        if k == "face":
            fc = self.resolve_face(ref)

            def side(p):
                d, pairs, _ = fc.distToShape(Part.Vertex(p))
                q = pairs[0][0]
                u, v = fc.Surface.parameter(q)
                return (p - q).dot(fc.normalAt(u, v)) > 0
            return fc, side
        pid = ref.get("part")
        sh = self.parts.get(pid)
        if sh is None:
            raise FeatureError("Missing reference: part was deleted")
        if sh.Solids:
            return sh, lambda p: not sh.isInside(p, 1e-6, True)
        raise FeatureError("Trim with a plane, a face or a solid part")

    def f_trimSurface(self, f):
        """Cut surfaces with a plane, face or solid and keep one side."""
        pids = self.resolve_parts(f.get("parts"))
        if not pids:
            raise FeatureError("Select surfaces to trim")
        tref = f.get("tool")
        if not tref:
            raise FeatureError("Select a plane, face or part to trim with")
        flip = bool(f.get("flip"))
        for pid in pids:
            target = self.parts[pid]
            if not is_surface(target):
                raise FeatureError("Trim works on surfaces: use Split or Extrude remove on solids")
            tool, side = self._trim_tool(tref, target)
            _, mp = target.generalFuse([tool], 1e-6)
            pieces = [fc for s2 in mp[0] for fc in s2.Faces]
            keep = []
            for fc in pieces:
                try:
                    p = fc.distToShape(Part.Vertex(fc.CenterOfMass))[1][0][0]
                except Exception:
                    p = face_center(fc)
                if side(p) != flip:
                    keep.append(fc)
            if not keep:
                raise FeatureError("Nothing is left on that side: flip the side")
            if len(keep) == len(pieces):
                raise FeatureError("The trim tool does not cut %s" % self.part_default_names.get(pid, pid))
            self.parts[pid] = sew_faces(keep)

    # -- split parts with a plane or planar face
    def f_split(self, f):
        pids = self.resolve_parts(f.get("parts"))
        if not pids:
            raise FeatureError("Select parts to split")
        tool = f.get("tool")
        if not tool:
            raise FeatureError("Select a plane or planar face to split with")
        o, x, y, n = self.resolve_frame(tool if tool.get("kind") != "face" else tool)
        for pid in pids:
            shape = self.parts[pid]
            bb = shape.BoundBox
            size = bb.DiagonalLength * 4 + 10
            c = V((bb.XMin + bb.XMax) / 2, (bb.YMin + bb.YMax) / 2, (bb.ZMin + bb.ZMax) / 2)
            c = c - n * (c - o).dot(n)
            corner = c - x * (size / 2) - y * (size / 2)
            half = Part.makePlane(size, size, corner, n, x).extrude(n * size)
            a = shape.common(half).removeSplitter()
            b = shape.cut(half).removeSplitter()
            if not solids_of(a) or not solids_of(b):
                raise FeatureError("The split plane does not cut %s" % pid)
            keep = solids_of(a) + solids_of(b)
            self.parts[pid] = keep[0]
            for k, s2 in enumerate(keep[1:], start=1):
                self.add_part("%s.%d" % (f["id"], len(self.part_order) * 10 + k), s2)

    # -- derived: parts from another document's Part Design, re-read on every regen
    # (standard parts, f_standard, moved to the Libraries plugin: plugins/libraries/engine)

    def f_custom(self, f):
        """a custom feature written in Groma Script (engine/featlang.py); the feature carries its code"""
        import featlang
        snap = self.snapshot()
        try:
            out = featlang.run_feature(self, f)
        except featlang.ScriptError as e:
            self.restore(snap)
            self._custom_log(f, getattr(e, "ctx", None))
            raise FeatureError("%s: %s" % (f.get("fn") or "Custom feature", e))
        except featlang.FeatureFailed as e:
            self.restore(snap)
            self._custom_log(f, e.ctx)
            raise FeatureError(("Line %d: %s" % (e.line, e.msg)) if e.line else e.msg)
        self._custom_log(f, None, out)
        if out["warnings"]:
            self.notes[f["id"]] = "; ".join(out["warnings"])

    def _custom_log(self, f, ctx, out=None):
        if not hasattr(self, "custom_logs"):
            self.custom_logs = {}
        self.custom_logs[f["id"]] = {"log": list(out["log"] if out else ctx.log if ctx else []),
                                     "steps": list(out["build_steps"] if out else ctx.build_steps if ctx else [])}

    def f_import(self, f):
        import os
        name = f.get("file")
        d = import_files_dir()
        if not name or not d:
            raise FeatureError("Choose a file to import")
        path = os.path.join(d, os.path.basename(name))
        if not os.path.exists(path):
            raise FeatureError("The imported file is missing (%s)" % name)
        scale = UNITS_MM.get(f.get("units") or "mm", 1.0)
        most = int(f.get("maxTriangles") or 60000)
        kinds = None
        if ON_IMPORT and not any(k[0] == path for k in _import_cache):
            ON_IMPORT(path, f, scale)
        if f.get("meshFaces") == "find" and IMPORT_FORMATS.get(os.path.splitext(path)[1].lower().lstrip(".")) == "mesh":
            bodies, notes, kinds = load_mesh_faces(path, scale, max(0.0, float(f.get("meshTolerance") or 0)), most)
            scale = 1.0
        else:
            bodies, notes = load_model(path, most)
        shapes = []
        colours = []
        for nm, sh, fc in bodies:
            sh = sh.copy()
            if scale != 1.0:
                sh.scale(scale)
            shapes.append((nm, sh))
            colours.append(fc)
        if kinds and f.get("showMatch"):
            colours = [[MATCH_COLOURS[k] for k in ks] for ks in kinds]
        # where it goes: as in the file, centred on the origin, or standing on the Top plane
        place = f.get("placement") or "file"
        if place in ("center", "floor"):
            bb = None
            for _, sh in shapes:
                b = sh.BoundBox
                bb = b if bb is None else bb.united(b)
            dz = -bb.ZMin if place == "floor" else -bb.Center.z
            off = V(-bb.Center.x, -bb.Center.y, dz)
            for _, sh in shapes:
                sh.translate(off)
        rot = [float(v or 0) for v in (f.get("rotation") or [0, 0, 0])]
        pos = [float(v or 0) for v in (f.get("position") or [0, 0, 0])]
        for _, sh in shapes:
            for axis, ang in ((V(1, 0, 0), rot[0]), (V(0, 1, 0), rot[1]), (V(0, 0, 1), rot[2])):
                if ang:
                    sh.rotate(V(0, 0, 0), axis, ang)
            if any(pos):
                sh.translate(V(*pos))
        # a component file (e.g. a circuit board) can hold hundreds of little solids: by default more than
        # SEPARATE_MAX of them come in as one part, which is what you want to place and measure
        mode = f.get("bodies") or "auto"
        if len(shapes) > 1 and (mode == "one" or (mode == "auto" and len(shapes) > SEPARATE_MAX)):
            if mode == "auto":
                notes = list(notes) + ["%d bodies combined into one part (choose Separate parts to split them)" % len(shapes)]
            flat = []
            for (_, sh), fc in zip(shapes, colours):
                flat += fc or [None] * len(sh.Faces)
            colours = [flat if any(c is not None for c in flat) else None]
            shapes = [("", Part.makeCompound([sh for _, sh in shapes]))]
        base = f.get("partName") or os.path.splitext(os.path.basename(f.get("label") or name))[0]
        taken = set(self.part_default_names.values())
        for k, (nm, sh) in enumerate(shapes):
            pid = "%s.%d" % (f["id"], k)
            self.add_part(pid, sh)
            want = base if len(shapes) == 1 else "%s %s" % (base, nm)
            label, n = want, 2
            while label in taken:      # two imports of the same file must not share a name
                label, n = "%s (%d)" % (want, n), n + 1
            taken.add(label)
            self.part_default_names[pid] = label
            fc = colours[k] if k < len(colours) else None
            if fc and len(fc) == len(sh.Faces) and any(c is not None for c in fc):
                set_face_colours(sh, fc)
        if notes:
            self.notes[f["id"]] = "; ".join(notes)

    # sheet metal and foam board features come from the Sheet metal plugin (plugins/sheetmetal); self.sheets
    # holds their sheet models so Extrude remove can cut holes into them (they unfold).

    def f_derived(self, f):
        doc, tab, pids = f.get("doc"), f.get("tab"), f.get("parts") or []
        if not doc or not tab or not pids:
            raise FeatureError("Choose a document, Part Design and parts")
        if self.depth > 4:
            raise FeatureError("Derived parts nested too deeply")
        src = load_studio_features(doc, tab)
        if src is None:
            raise FeatureError("Source document or Part Design not found")
        st = Studio(src, depth=self.depth + 1).run()
        for k, pid in enumerate(pids):
            shape = st.parts.get(pid)
            if shape is None:
                self.errors[f["id"]] = "Some derived parts no longer exist in the source"
                continue
            self.add_part("%s.%d" % (f["id"], k), shape.copy())
            self.part_default_names["%s.%d" % (f["id"], k)] = (f.get("names") or {}).get(pid) or st.part_default_names.get(pid, pid)


# ---------------------------------------------------------------- output

MESH_LEVELS = {"draft": (6.0, 1.2), "coarse": (2.0, 0.8), "fine": (1.0, 0.4)}   # (size factor, angle limit in radians)
EDGE_ANGLE = {"draft": 0.5, "coarse": 0.2, "fine": 0.1}    # radians: largest turn between two segments of a drawn edge


def _triangle_data(faces):
    """Corners (n x 3 x 3), centres, normals and areas of triangle faces, all at once: face by face takes ten times longer."""
    X = []
    for i in range(0, len(faces), 6000):        # in parts: during one call to the kernel this process answers nobody
        pts, tris = Part.makeCompound(faces[i:i + 6000]).tessellate(1.0)
        if len(tris) != len(faces[i:i + 6000]):          # not all of them are triangles
            return None
        X.append(_np.array([(p.x, p.y, p.z) for p in pts])[_np.array(tris, dtype=_np.int64)])
        _time.sleep(0.002)
    X = _np.concatenate(X)
    n = _np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0])
    L = _np.linalg.norm(n, axis=1)
    if not (L > 1e-14).all():
        return None
    return X, X.mean(1), n / L[:, None], L / 2


def tessellate_triangles(shape, faces):
    """Display data for a shape made of thousands of triangle faces (an imported mesh): each face is already a
    triangle, so take its corners instead of meshing face by face; edges are left out (there are too many)."""
    d = _triangle_data(faces)
    if d is None:
        return None
    X, c, n, a = d
    k = len(X)
    bb = shape.BoundBox
    return {"verts": X.ravel().round(4).tolist(), "idx": list(range(3 * k)), "groups": [[i, 1, i] for i in range(k)],
            "faces": [{"c": p, "n": q, "planar": True, "area": w} for p, q, w in zip(c.round(4).tolist(), n.round(4).tolist(), a.round(4).tolist())],
            "edges": [], "volume": round(float((X[:, 0] * _np.cross(X[:, 1], X[:, 2])).sum() / 6), 4) if shape.Solids else 0.0,
            "bbox": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]}


def _cylinder_normals(face, srf, P, n0, tol):
    """Outward normals at points of a cylindrical face (holes, pins and most fillets), straight from its axis; None
    when the points don't fit the cylinder (a placement FreeCAD hasn't applied to the surface)."""
    c, a = srf.Center, srf.Axis
    c, a = _np.array((c.x, c.y, c.z)), _np.array((a.x, a.y, a.z))

    def radial(Q):
        d = Q - c
        d = d - _np.outer(d @ a, a)
        L = _np.linalg.norm(d, axis=1)
        return d / _np.maximum(L, 1e-30)[:, None], L

    N, L = radial(P)
    if _np.abs(L - srf.Radius).max() > max(tol * 0.02, 1e-6):
        return None
    m = face.valueAt(*face_mid(face))
    side = float(radial(_np.array([(m.x, m.y, m.z)]))[0][0] @ (n0.x, n0.y, n0.z))
    return N if side > 0.99 else -N if side < -0.99 else None


def _exact_normals(face, P, tol, n0):
    """The surface normal at each mesh point (zero where there is none, like the tip of a revolved nose),
    read at the mesher's own (u, v) nodes and matched to the points by position. P: n x 3 array."""
    out = _np.zeros_like(P)
    srf = None
    try:
        srf = face.Surface
        if srf.TypeId == "Part::GeomCylinder":
            N = _cylinder_normals(face, srf, P, n0, tol)
            if N is not None:
                return N
    except Exception:
        pass
    try:
        uv = face.getUVNodes()
    except Exception:
        return out
    q = max(tol * 0.02, 1e-6)
    # face.valueAt / normalAt cost ~55 us a call; the bare surface moved by the face's placement ~2 us.
    # Use the fast form when it reproduces the slow one on a few nodes (it may not on a mirrored copy).
    slow = lambda u, v: (face.valueAt(u, v), face.normalAt(u, v))
    ev = slow
    try:
        pl = face.Placement
        rot, sgn = pl.Rotation, (-1.0 if face.Orientation == "Reversed" else 1.0)
        fast = lambda u, v: (pl.multVec(srf.value(u, v)), rot.multVec(srf.normal(u, v)) * sgn)
        checks = 0
        for (u, v) in uv[:: max(1, len(uv) // 4)][:4]:
            try:
                (p1, n1), (p2, n2) = fast(u, v), slow(u, v)
            except Exception:
                continue
            if (p1 - p2).Length > q or (n1 - n2).Length > 1e-3:
                checks = -1
                break
            checks += 1
        if checks > 0:
            ev = fast
    except Exception:
        pass
    exact = {}
    for (u, v) in uv:
        try:
            p, nn = ev(u, v)
        except Exception:
            continue
        if nn.Length > 0.5:
            exact[(round(p.x / q), round(p.y / q), round(p.z / q))] = (nn.x, nn.y, nn.z)
    if not exact:
        return out
    near = [(dx, dy, dz) for dx in (0, -1, 1) for dy in (0, -1, 1) for dz in (0, -1, 1)]
    for i, (kx, ky, kz) in enumerate(_np.rint(P / q).astype(_np.int64).tolist()):
        for dx, dy, dz in near:
            nn = exact.get((kx + dx, ky + dy, kz + dz))
            if nn is not None:
                out[i] = nn
                break
    return out


def _orient_and_normals(face, P, T, tol, n0, planar):
    """Wind the face's triangles outward and give every mesh point a shading normal -> (n x 3 normals, triangles).

    The viewer used to average the triangle normals around each point. That goes wrong on long thin
    triangles, which the mesher makes on gently curved faces like a fuselage: neighbouring points got
    normals up to 40 deg apart and the shading came out blotchy. The surface's own normal is exact, and
    it also agrees across a smooth (tangent) boundary between two faces, so a lofted body shades as one
    surface while sharp edges stay sharp (each face keeps its own points).

    Winding is decided against those exact normals, triangle by triangle in a vote. (Comparing the first
    triangle with the normal at the middle of the face flipped revolved faces, where the two can sit on
    opposite sides of the axis.)"""
    n0 = _np.array((n0.x, n0.y, n0.z))
    if planar:
        a, b, c = P[T[0]]
        if _np.cross(b - a, c - a) @ n0 < 0:
            T = T[:, (0, 2, 1)]
        return _np.tile(n0.round(3), (len(P), 1)), T
    E = _exact_normals(face, P, tol, V(*n0))
    W = _np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    # area-weighted triangle normals summed at each point, as the mesher wound them
    acc = _np.stack([_np.bincount(T.ravel(), _np.repeat(W[:, k], 3), len(P)) for k in range(3)], 1)
    have = E.any(1)
    # the vote: how far the triangles agree with the surface normals, over the whole face
    vote = float((acc * E).sum()) if have.any() else 0.0
    if vote == 0.0:
        vote = float(W[0] @ n0)
    if vote < 0:
        T = T[:, (0, 2, 1)]
        acc = -acc
    L = _np.linalg.norm(acc, axis=1)
    avg = _np.where(L[:, None] > 1e-30, acc / _np.maximum(L, 1e-30)[:, None], n0)
    # an exact normal that points against the triangles around it is a bad match: average instead
    use = have & ((acc * E).sum(1) >= 0)
    return _np.where(use[:, None], E, avg).round(3), T


HOLLOW_PULL_MAX = 0.4   # mm: the most a mesh point is moved by _pull_back_hollows


def _pull_back_hollows(P, T, N, limit):
    """Keep a hollow (concave) curved face from being drawn in front of where it really is.

    Flat triangles cut the corners of a curved face. On an outward bulge that puts the drawn surface just
    inside the part, which nobody notices. In a hollow, like the inside wall of a fuselage, it puts the drawn
    surface out in the air by up to the mesh tolerance, so a part fitted 0.3 mm inside (a servo tray) showed
    through the skin although the two never touch. Each point of a hollow region is moved into the part by
    how far the triangle edges around it cut across the hollow (for an arc: sag = chord x angle / 8), at
    most `limit`. Returns how far each point should move; points on the face's border move too (a sleeve
    0.15 mm inside a fuselage crossed it right at the wall's end), and tessellate_part moves the matching
    points of the neighbouring faces by the same amount so the faces still meet."""
    if len(P) < 4:
        return None
    off = _np.zeros(len(P))
    for a, b in ((0, 1), (1, 2), (2, 0)):
        i, j = T[:, a], T[:, b]
        d = ((N[j] - N[i]) * (P[j] - P[i])).sum(1)     # < 0 where the normals close in: a hollow
        sag = _np.where(d < 0, -d / 8.0, 0.0)
        _np.maximum.at(off, i, sag)
        _np.maximum.at(off, j, sag)
    if not off.any():
        return None
    return -N * _np.minimum(off, limit)[:, None]


MESH_MIN_ANGLE = 0.1    # radians: the finest angle limit tessellate_part re-meshes a face with


def _chord_sag(P, T, N):
    """How far the worst triangle edge of a curved face cuts across the real surface (bulge or hollow),
    estimated from the surface normals at its ends: sag = chord x angle / 8 for an arc."""
    if len(P) < 3:
        return 0.0
    worst = 0.0
    for a, b in ((0, 1), (1, 2), (2, 0)):
        i, j = T[:, a], T[:, b]
        d = _np.abs(((N[j] - N[i]) * (P[j] - P[i])).sum(1))
        worst = max(worst, float(d.max()) / 8.0)
    return worst


def _move_points(P, moves):
    """Apply the _pull_back_hollows moves. A point shared by several faces (a face border) gets the largest
    move any of them asks for, also in faces that asked for none (the flat end of a tube), so no crack opens.
    P: the points of all faces; moves: their moves, zero where none was asked for."""
    if not moves.any():
        return P
    at = _np.ascontiguousarray(_np.rint(P * 1000).astype(_np.int64)).view(_np.dtype((_np.void, 24))).ravel()
    _, which = _np.unique(at, return_inverse=True)
    which = which.ravel()
    order = _np.argsort((moves * moves).sum(1), kind="stable")
    best = _np.zeros((which.max() + 1, 3))
    best[which[order]] = moves[order]        # the last one written stays: the largest
    return P + best[which]


def _show_faces(shape, meshed, first):
    """The faces done since the last time, for ON_FACES"""
    new = meshed[first:]
    if not new:
        return
    at = _np.cumsum([0] + [len(m[4]) for m in new])
    ON_FACES.faces("%x/%d" % (id(shape), first), _np.concatenate([m[4] for m in new]).round(3).ravel().tolist(),
                   _np.concatenate([m[5] for m in new]).round(3).ravel().tolist(),
                   _np.concatenate([m[6] + k for m, k in zip(new, at)]).ravel().tolist(), False)


_MIXED = []


def _straight(face):
    """Three straight sides? Where a hole goes through a mesh, some triangles keep three corners but get a curved side."""
    edges = face.Edges
    try:
        return len(edges) == 3 and all(e.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment") for e in edges)
    except Exception:
        return False


def tessellate_part(shape, level="fine"):
    every = shape.Faces
    some = None         # a mesh with found faces: its triangles {face number: row}, and their data
    if len(every) > 3000:
        if all(len(f.Vertexes) == 3 for f in every[:5] + every[::max(1, len(every) // 100)]):     # (found faces come first)
            d = tessellate_triangles(shape, every)
            if d is not None:
                return d
        if _MIXED and _MIXED[0] is shape:       # the other level of detail, a moment ago
            some = _MIXED[1]
        else:
            small = [i for i, f in enumerate(every) if len(f.Vertexes) == 3 and f.Surface.TypeId == "Part::GeomPlane" and _straight(f)]
            if len(small) > 2000:
                d = _triangle_data([every[i] for i in small])
                if d is not None:
                    some = {i: k for k, i in enumerate(small)}, d
                    _MIXED[:] = [shape, some]
    diag = max(shape.BoundBox.DiagonalLength, 1.0)
    k, ang = MESH_LEVELS.get(level, MESH_LEVELS["fine"])
    tol = max(0.01, diag * 0.0015) * k
    groups, faces = [], []
    meshed = []        # per face: index, face, normal, planar, points, point normals, triangles, hollow moves
    if some:
        corners, one, normals = some[1][0], _np.array([[0, 1, 2]]), some[1][2].round(4).repeat(3, axis=0).reshape(-1, 3, 3)
        recs = [{"c": c, "n": q, "planar": True, "area": w} for c, q, w in
                zip(some[1][1].round(4).tolist(), some[1][2].round(5).tolist(), some[1][3].round(4).tolist())]
    steps, shown = len(every) + len(shape.Edges), 0
    for fi, face in enumerate(every):
        if level != "draft":
            progress.report(fi, steps, "faces and edges")
            if ON_FACES and ON_FACES.faces_due():
                _show_faces(shape, meshed, shown)
                shown = len(meshed)
        if some and fi in some[0]:
            r = some[0][fi]
            meshed.append((fi, face, None, True, corners[r], normals[r], one, None))
            continue
        n = face_normal(face)
        planar = is_planar(face)
        a = ang
        grid = None if planar else gridmesh.face_mesh(face, level)
        if grid:
            meshed.append((fi, face, n, planar, *grid[:3], None))
            continue
        fine = not planar and gridmesh.dense(face)      # a relief cut to an outline: small shapes on a large part
        sag = min(tol, 0.04 * k) if fine else tol
        while True:
            pts = tris = None
            if _MeshPart is not None:
                # linear AND angular deflection: plain face.tessellate() only bounds the chord error and
                # over-refines high-degree B-spline faces (a swept tube gave 200k triangles in 6 s)
                try:
                    m = _MeshPart.meshFromShape(Shape=face, LinearDeflection=sag, AngularDeflection=max(a, 0.5) if fine else a, Relative=False)
                    pts, tris = m.Topology
                except Exception:
                    pts = tris = None
            if not tris:
                try:
                    pts, tris = face.tessellate(tol)
                except Exception:
                    pts = tris = None
            if not tris:
                break
            pts = _np.array([(p.x, p.y, p.z) for p in pts])
            nrm, tris = _orient_and_normals(face, pts, _np.array(tris, dtype=_np.int64), tol, n, planar)
            # the mesher does not always keep to LinearDeflection: on a fuselage skin (a revolved B-spline) its
            # triangles left the real surface by 1.5 mm at a 0.38 mm tolerance, so a servo tray and a sleeve
            # fitted 0.15-0.3 mm inside showed through. Re-mesh such a face with a finer angle limit.
            if planar or fine or a <= MESH_MIN_ANGLE or _chord_sag(pts, tris, nrm) <= 1.5 * tol:
                break
            a = max(a / 2.0, MESH_MIN_ANGLE)
        if tris is None or not len(tris):
            continue
        mv = None if planar else _pull_back_hollows(pts, tris, nrm, min(tol, HOLLOW_PULL_MAX))
        meshed.append((fi, face, n, planar, pts, nrm, tris, mv))
    if meshed:
        verts = _np.concatenate([m[4] for m in meshed])
        verts = _move_points(verts, _np.concatenate([_np.zeros_like(m[4]) if m[7] is None else m[7] for m in meshed]))
        first = _np.cumsum([0] + [len(m[4]) for m in meshed])      # where each face's points start
        verts = verts.round(4).ravel().tolist()
        norms = _np.concatenate([m[5] for m in meshed]).ravel().tolist()
        idx = _np.concatenate([m[6] + k for m, k in zip(meshed, first)]).ravel().tolist()
    else:
        verts, norms, idx = [], [], []
    start = 0
    for (fi, face, n, planar, _, _, tris, _) in meshed:
        groups.append([start, len(tris), fi])
        start += len(tris)
        if some and fi in some[0]:
            faces.append(recs[some[0][fi]])
            continue
        frec = {"c": arr(face_center(face)), "n": arr(n, 5), "planar": planar, "area": round(face.Area, 4)}
        try:      # round faces carry their axis (a mate connector on a cylinder or cone sits on it)
            srf = face.Surface
            if srf.TypeId in ("Part::GeomCylinder", "Part::GeomCone"):
                ap = srf.Center if srf.TypeId == "Part::GeomCylinder" else srf.Apex
                frec.update(axis=arr(srf.Axis, 6), axisPt=arr(ap))
                if srf.TypeId == "Part::GeomCylinder":     # the Measure panel shows its radius and diameter
                    frec.update(surf="cylinder", r=round(srf.Radius, 5))
                else:
                    frec.update(surf="cone", angle=round(math.degrees(srf.SemiAngle), 4))
            elif srf.TypeId == "Part::GeomSphere":
                frec.update(surf="sphere", center=arr(srf.Center), r=round(srf.Radius, 5))
            if frec.get("surf") in ("cylinder", "sphere"):        # inside of a hole or socket: its normal points to the axis
                u, v = face_mid(face)
                q = face.Surface.value(u, v)
                d = q.sub(srf.Center)
                if srf.TypeId == "Part::GeomCylinder":
                    d = d.sub(V(srf.Axis).multiply(d.dot(srf.Axis)))
                if n.dot(d) < 0:
                    frec["inner"] = True
        except Exception:
            pass
        faces.append(frec)
    vol = None
    if level != "draft":          # exact numbers for what has spline faces or edges (the kernel's are a little off there)
        vol, areas = part_measure(shape)
        for m, rec in zip(meshed, faces):
            if not (some and m[0] in some[0]):
                rec["area"] = round(areas[m[0]], 4)
    edges = []
    # outlines: a chord-height limit alone left a small hole as an 8-sided polygon at the part's tolerance, so
    # also limit the turn between segments (about 64 per full circle when fine); a straight edge stays 2 points
    edge_ang = EDGE_ANGLE.get(level, EDGE_ANGLE["fine"])
    lines = shape.Edges
    if some:        # those between two triangles are left out: there are too many, and nobody builds on one
        seen, lines = set(), []
        cut = set()          # what a hole left of triangles counts as one too, when the part is nearly all triangles
        if len(some[0]) > 0.9 * len(every):
            most = float(some[1][3].max()) * (1 + 1e-6)
            cut = {fi for fi, face in enumerate(every) if fi not in some[0] and face.Surface.TypeId == "Part::GeomPlane" and face.Area <= most}
        for fi, face in enumerate(every):
            if fi not in some[0] and fi not in cut:
                for e in face.Edges:
                    if e.hashCode() not in seen:
                        seen.add(e.hashCode())
                        lines.append(e)
    for ei, e in enumerate(lines):
        if level != "draft":
            progress.report(len(every) + ei, steps, "faces and edges")
        try:
            pts = e.discretize(Angular=edge_ang, Curvature=tol, Minimum=2)
        except Exception:
            try:
                pts = e.discretize(Deflection=tol)
            except Exception:
                continue
        flat = []
        for p in pts:
            flat.extend((round(p.x, 4), round(p.y, 4), round(p.z, 4)))
        info = {"p": flat, "c": arr(edge_mid(e)), "len": round(e.Length, 5)}
        try:
            tid = e.Curve.TypeId
            if tid == "Part::GeomCircle":
                info.update(kind="circle", center=arr(e.Curve.Center), axis=arr(e.Curve.Axis, 6), r=round(e.Curve.Radius, 5))
                if len(e.Vertexes) == 2 and not e.isClosed():
                    info.update(arc=True, a=arr(e.Vertexes[0].Point), b=arr(e.Vertexes[1].Point), m=arr(edge_mid(e)))
            elif tid in ("Part::GeomLine", "Part::GeomLineSegment"):
                info.update(kind="line", a=arr(e.Vertexes[0].Point), b=arr(e.Vertexes[-1].Point))
        except Exception:
            pass
        edges.append(info)
    bb = shape.BoundBox
    return {"verts": verts, "norms": norms, "idx": idx, "groups": groups, "faces": faces, "edges": edges,
            "volume": round(shape.Volume if vol is None else vol, 4), "size": part_size(shape),
            "bbox": [bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax]}


def part_volume(shape):
    """mm3. Shape.Volume is off when a part has spline faces or edges (engine/volume.py)."""
    import volume
    return volume.volume(shape)


def part_measure(shape):
    """-> mm3, [mm2 of each of shape.Faces]. Shape.Area and Face.Area are off in the same way."""
    import volume
    return volume.measure(shape)


def part_area(shape):
    """mm2 of a part, or of one face"""
    import volume
    return volume.face_area(shape) if shape.ShapeType == "Face" else volume.area(shape)


def part_center(shape):
    """The centre of mass as a vector. CenterOfGravity is off in the same way."""
    import volume
    return volume.center(shape)


def part_size(shape):
    """[x, y, z] the part measures, exactly. BoundBox is a little small on round parts once they have a mesh (15.99 for a
    16 mm rod) and too big on splines. Parts with very many faces make do with it."""
    b = shape.optimalBoundingBox(False, False) if len(shape.Faces) <= 1000 else shape.BoundBox
    return [round(b.XLength, 4), round(b.YLength, 4), round(b.ZLength, 4)]


def tessellate_face_flat(face):
    pts = tris = None
    if _MeshPart is not None:      # face.tessellate() takes ten times as long on a region with hundreds of holes
        try:
            pts, tris = _MeshPart.meshFromShape(Shape=face, LinearDeflection=0.05, AngularDeflection=0.3, Relative=False).Topology
        except Exception:
            pts = tris = None
    if not tris:
        pts, tris = face.tessellate(0.05)
    verts = []
    for p in pts:
        verts.extend((round(p.x, 4), round(p.y, 4), round(p.z, 4)))
    idx = []
    for t in tris:
        idx.extend(t)
    return verts, idx


def cached_mesh(shape, level="fine"):
    k = (id(shape), level)
    hit = _MESH.get(k)
    if hit is not None and hit[0] is shape:
        _MESH.move_to_end(k)
        return hit[1]
    other = _MESH.get((id(shape), "coarse" if level == "fine" else "fine"))
    if other is not None and other[0] is shape and len(shape.Faces) > 3000 and not other[1].get("norms"):
        d = other[1]            # nothing but triangles: no finer than they are
    else:
        d = tessellate_part(shape, level)
    _MESH[k] = (shape, d)
    while len(_MESH) > _MESH_MAX:
        _MESH.popitem(last=False)
    return d


def max_edge_size(features, index, budget=20.0):
    """Largest radius (fillet) or distance (chamfer) that still builds for features[index].
    -> {max, limit, tries, seconds, complete, kind} or {error}."""
    if ELSEWHERE and ELSEWHERE.available():
        return ELSEWHERE.call("max_edge_size", [features, index, budget])
    index = int(index)
    st = Studio(features, index).run()
    if not 0 <= index < len(st.features):
        return {"error": "No such feature"}
    f = st.features[index]
    if f.get("type") not in ("fillet", "chamfer"):
        return {"error": "Only fillets and chamfers have a largest size"}
    if f.get("variable"):
        return {"error": "A variable-radius fillet has no single largest size"}
    try:
        return st.max_edge_size(f, float(budget))
    except FeatureError as e:
        return {"error": str(e)}
    except Exception as e:
        return {"error": "Search failed: %s" % e}


def regenerate(features, rollback=None, detail="fine", on_step=None):
    if ELSEWHERE and ELSEWHERE.available():
        got = ELSEWHERE.regenerate(features, rollback, detail)
        if got is not None:
            return got
    t0 = _time.time()
    st = Studio(features, rollback).run(on_step)
    t1 = _time.time()
    parts = []
    for pid in st.part_order:
        shape = st.parts[pid]
        d = dict(cached_mesh(shape, detail))
        fc = face_colours(shape)
        if fc:
            d["faceColors"] = fc
        d["id"] = pid
        d["defaultName"] = st.part_default_names[pid]
        pics = [dict(p, id=k) for k, p in st.pictures.items() if pid == p["part"] or pid.startswith(p["part"] + "~")]
        if pics:
            d["pictures"] = pics
        if is_surface(shape):
            d["surface"] = True
            d["volume"] = 0.0
        sm = dict.get(st.sheets, pid)
        if sm is not None and sm.get("shape") is shape and plugins.service("sheetmetal"):
            d["sheet"] = plugins.service("sheetmetal").summary(sm)
        info = dict.get(st.tools, "@" + pid)
        if info:
            d["info"] = info
        parts.append(d)
    sketches = []
    for sid, sk in st.sketches.items():
        o, x, y, n = sk["frame"]
        regs = []
        for (face, center, area), known in zip(sk["regions"], sk.get("marks") or [None] * len(sk["regions"])):
            k = ("r", id(face))
            hit = _MESH.get(k)
            if hit is not None and hit[0] is face:
                verts, idx, area = hit[1]
            else:
                progress.report(len(regs), len(sk["regions"]), "sketch region")
                verts, idx = tessellate_face_flat(face)
                area = part_area(face)
                _MESH[k] = (face, (verts, idx, area))
            regs.append({"c": arr(center), "a": round(area, 4), "verts": verts, "idx": idx, **({"b": known} if known else {})})
        out = {"id": sid, "frame": {"o": arr(o), "x": arr(x, 6), "y": arr(y, 6), "n": arr(n, 6)}, "regions": regs}
        if sk.get("helix") or sk.get("curve3d"):       # a 3D curve (Helix and the curve features): drawn and picked as a polyline in world space
            out["curves"] = []
            for ent, w in sk["curves"].items():
                pts = polyline(w, max(0.01, w.BoundBox.DiagonalLength * 0.0005))
                flat = []
                for q in pts:
                    flat.extend((round(q.x, 4), round(q.y, 4), round(q.z, 4)))
                out["curves"].append({"entity": ent, "p": flat, "len": round(w.Length, 4)})
        sketches.append(out)
    planes = []
    for pid, (o, x, y, n) in st.datums.items():
        planes.append({"id": pid, "frame": {"o": arr(o), "x": arr(x, 6), "y": arr(y, 6), "n": arr(n, 6)}})
    return {"parts": parts, "sketches": sketches, "planes": planes, "patterns": {k[1:]: v for k, v in dict.items(st.tools) if k[0] == "#"}, "errors": st.errors, "notes": st.notes, "logs": getattr(st, "custom_logs", {}),
            "timings": st.timings, "reused": st.reused, "skipped": st.skipped, "detail": detail, "buildTime": round(t1 - t0, 3), "totalTime": round(_time.time() - t0, 3)}


def flat_pattern(features, part_id, fmt="json", name="Flat pattern"):
    """the flat pattern of a sheet metal part: drawing data (json), SVG or DXF text (None: not a sheet metal part).
    Needs the Sheet metal plugin (plugins/sheetmetal)."""
    if ELSEWHERE and ELSEWHERE.available():
        return ELSEWHERE.call("flat_pattern", [features, part_id, fmt, name])
    sm = plugins.service("sheetmetal")
    if sm is None:
        raise FeatureError("Flat patterns need the Sheet metal plugin, which is not loaded")
    st = Studio(features).run()
    m = dict.get(st.sheets, part_id)
    if m is None:
        return None
    return sm.flat(m, fmt, name)


def face_outline(features, rollback, part_id, index, c=None):
    """the smooth outline through a side face, for a tangent mate (outline.py); None when it has none"""
    if ELSEWHERE and ELSEWHERE.available():
        return ELSEWHERE.call("face_outline", [features, rollback, part_id, index, c])
    import outline
    if rollback is not None:
        features = features[:rollback]
    sh = Studio(features).run().parts.get(part_id)
    if sh is None or not 0 <= index < len(sh.Faces):
        return None
    if c is not None and (face_center(sh.Faces[index]) - V(*c)).Length > 1e-3:        # the index names another face now
        index = min(range(len(sh.Faces)), key=lambda i: (face_center(sh.Faces[i]) - V(*c)).Length)
    return outline.face_outline(sh, index)


def build_part_shape(features, part_id):
    st = Studio(features).run()
    return st.parts.get(part_id)


import parttools  # noqa: E402  (needs the names above): Hole, Draft, Rib, extrude end options
parttools.install(Studio)
plugins.register_core_features(Studio)
