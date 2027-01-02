"""Technical drawings: a Drawing tab (sheet, views, dimensions, notes, balloons, parts list) -> sheet primitives,
and the primitives -> SVG (the window shows it), PDF and DXF.

Views are orthographic projections with hidden-line removal (FreeCAD's TechDraw.projectEx, which runs OCCT's HLR).
Each view has a frame: R (to the right on paper), U (up on paper), D (towards the viewer). Geometry is kept in the
view's local 2D coordinates (model mm: x along R, y along U); dimensions, balloons and detail circles are stored in
those coordinates too, so they move with their view. Dimensions follow the model: anchors.py finds their points again.

Sheet coordinates are mm from the top-left corner of the paper, y downwards (as in SVG).

Drawing tab:
{ id, type: 'drawing', name,
  sheet: {size: 'A3', orient: 'landscape'|'portrait', angle: 'first'|'third', scale: 'auto'|number, decimals: 1,
          hidden: true, tangent: true},
  title: {title, number, material, author, checked, date, company, revision, tolerance, finish},
  views: [{id, kind: 'base'|'projected'|'section'|'detail', source: {tab, part?} (base),
           dir: [x,y,z], up: [x,y,z] (base), parent, pos: 'right'|'left'|'above'|'below'|'ur'|'ul'|'dr'|'dl' (projected),
           cut: {a:[x,y], b:[x,y], flip} (section), c: [x,y], r, k (detail), letter, at: [x,y] sheet (optional),
           scale (base, optional), hidden, tangent, centerMarks, label}],
  dims: [{id, view, kind: 'h'|'v'|'aligned'|'diameter'|'radius'|'angle', a, b, c (angle vertex), t: [x,y] local, text, tol}],
  notes: [{id, at: [x,y] sheet, text, size, leader: {view, p}}],
  balloons: [{id, view, p: [x,y] local, t: [x,y] local, item: a number typed by hand, part: ref of its parts list item}],
  partsList: {show, view, at: [x,y] sheet bottom-right corner, cols: [column keys]}}
"""
import json
import re
import math
import time
import zlib

from groma_sdk import report_progress

from . import anchors

# ---------------------------------------------------------------------------------------------------- sheet
SHEETS = {   # name: (width, height) in landscape, mm
    "A4": (297.0, 210.0), "A3": (420.0, 297.0), "A2": (594.0, 420.0), "A1": (841.0, 594.0), "A0": (1189.0, 841.0),
    "Letter": (279.4, 215.9), "Tabloid": (431.8, 279.4), "ANSI C": (558.8, 431.8), "ANSI D": (863.6, 558.8),
}
SCALES = [50, 20, 10, 5, 2, 1, 1 / 2, 1 / 5, 1 / 10, 1 / 20, 1 / 50, 1 / 100, 1 / 200, 1 / 500, 1 / 1000]
STD_DIRS = {   # name: (towards the viewer, up)
    "front": ((0, -1, 0), (0, 0, 1)), "back": ((0, 1, 0), (0, 0, 1)), "top": ((0, 0, 1), (0, 1, 0)),
    "bottom": ((0, 0, -1), (0, -1, 0)), "right": ((1, 0, 0), (0, 0, 1)), "left": ((-1, 0, 0), (0, 0, 1)),
    "iso": ((1, -1, 1), (0, 0, 1)), "isometric": ((1, -1, 1), (0, 0, 1)),
}
# line weights (mm) and dash patterns (mm), after ISO 128 for an A3/A4 sheet
W_THICK, W_THIN, W_BORDER = 0.35, 0.18, 0.5
DASH = {"hidden": [2.5, 1.0], "center": [8.0, 1.5, 1.0, 1.5], "phantom": [8.0, 1.5, 1.0, 1.5, 1.0, 1.5]}
TEXT_H = 3.5            # dimension and note text height
ARROW_L, ARROW_W = 3.0, 1.0

# Helvetica / Helvetica-Bold advance widths (1/1000 em) for ' '..'~' and a few symbols: PDF text alignment
_HV = [278, 278, 355, 556, 556, 889, 667, 222, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556,
       556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833,
       722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 222, 556, 556, 500, 556,
       556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334,
       260, 334, 584]
_HVB = [278, 333, 474, 556, 556, 889, 722, 278, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556,
        556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611,
        833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 278, 556, 611, 556,
        611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500,
        389, 280, 389, 584]
_SYM = {"Ø": 778, "±": 584, "°": 400, "×": 584, "µ": 556, "²": 333, "³": 333}


def text_width(s, size, bold=False):
    tab = _HVB if bold else _HV
    w = 0
    for ch in str(s):
        o = ord(ch)
        w += tab[o - 32] if 32 <= o < 127 else _SYM.get(ch, 556)
    return w / 1000.0 * size


class DrawingError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------- vectors
def v_add(a, b):
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]


def v_sub(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def v_mul(a, k):
    return [a[0] * k, a[1] * k, a[2] * k]


def v_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def v_cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def v_norm(a):
    n = math.sqrt(v_dot(a, a))
    if n < 1e-12:
        raise DrawingError("A view direction has zero length")
    return [a[0] / n, a[1] / n, a[2] / n]


def make_frame(d, up):
    """towards-viewer d and an up hint -> (R, U, D), a right-handed frame (R x U = D)"""
    D = v_norm(d)
    u = list(up or (0, 0, 1))
    if abs(v_dot(v_norm(u), D)) > 0.999:          # looking along the up hint: pick another
        u = [0, 1, 0] if abs(D[1]) < 0.9 else [0, 0, 1]
    U = v_norm(v_sub(u, v_mul(D, v_dot(u, D))))
    R = v_cross(U, D)
    return R, U, D


def frame_of_name(name):
    d, up = STD_DIRS[name]
    return make_frame(d, up)


POS = {"right": (1, 0), "left": (-1, 0), "above": (0, 1), "below": (0, -1), "ur": (1, 1), "ul": (-1, 1), "dr": (1, -1), "dl": (-1, -1)}


def projected_frame(parent, pos, angle):
    """the frame of a view placed at pos ('right', 'above', 'ur', ...) next to a parent view.
    Third angle: the view placed on the right shows the part as seen from the right. First angle: as seen from the left."""
    R, U, D = parent
    sx, sy = POS[pos]
    k = 1 if angle == "third" else -1
    if sy == 0:
        return make_frame(v_mul(R, sx * k), U)
    if sx == 0:
        return make_frame(v_mul(U, sy * k), v_mul(D, -sy * k))
    # corner positions: a pictorial (isometric-like) view from that corner
    d = v_add(v_add(v_mul(R, sx * k), v_mul(U, sy * k)), D)
    return make_frame(d, U)


def fmt_scale(s):
    if s >= 1:
        return "%g:1" % round(s, 3)
    return "1:%g" % round(1 / s, 3)


def parse_scale(s, default=1.0):
    if s in (None, "", "auto"):
        return default
    if isinstance(s, (int, float)):
        return float(s) if s > 0 else default
    t = str(s).strip().replace(" ", "")
    if ":" in t:
        a, b = t.split(":", 1)
        return float(a) / float(b)
    return float(t)


def fmt_num(v, dec=1, trim=True):
    s = "%.*f" % (max(0, int(dec)), v)
    if trim and "." in s:
        s = s.rstrip("0").rstrip(".")
    if s in ("-0", ""):
        s = "0"
    return s


# ---------------------------------------------------------------------------------------------------- 2D helpers
def dist2(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def clip_polyline_circle(pts, c, r):
    """the parts of a polyline inside a circle"""
    out, cur = [], []

    def inside(p):
        return dist2(p, c) <= r

    for i in range(len(pts) - 1):
        p, q = pts[i], pts[i + 1]
        dx, dy = q[0] - p[0], q[1] - p[1]
        fx, fy = p[0] - c[0], p[1] - c[1]
        A = dx * dx + dy * dy
        ts = [0.0]
        if A > 1e-18:
            B = 2 * (fx * dx + fy * dy)
            C = fx * fx + fy * fy - r * r
            disc = B * B - 4 * A * C
            if disc > 0:
                sq = math.sqrt(disc)
                for t in ((-B - sq) / (2 * A), (-B + sq) / (2 * A)):
                    if 0 < t < 1:
                        ts.append(t)
        ts.append(1.0)
        ts.sort()
        for j in range(len(ts) - 1):
            t0, t1 = ts[j], ts[j + 1]
            m = (t0 + t1) / 2
            pa = (p[0] + dx * t0, p[1] + dy * t0)
            pb = (p[0] + dx * t1, p[1] + dy * t1)
            if inside((p[0] + dx * m, p[1] + dy * m)):
                if not cur:
                    cur = [pa]
                cur.append(pb)
            elif cur:
                out.append(cur)
                cur = []
    if len(cur) > 1:
        out.append(cur)
    return out


def hatch_polygons(loops, angle_deg, spacing):
    """45° section lines inside a set of closed loops (even-odd: holes stay empty) -> segments"""
    if not loops or spacing <= 0:
        return []
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    # rotate so the hatch lines are horizontal: v = -x sin + y cos
    rl = [[(x * ca + y * sa, -x * sa + y * ca) for x, y in lp] for lp in loops]
    vs = [p[1] for lp in rl for p in lp]
    v0, v1 = min(vs), max(vs)
    n = int((v1 - v0) / spacing)
    if n > 4000:
        spacing = (v1 - v0) / 4000.0
        n = 4000
    segs = []
    off = (v0 // spacing + 1) * spacing
    for k in range(n + 1):
        v = off + k * spacing
        if v >= v1:
            break
        xs = []
        for lp in rl:
            for i in range(len(lp)):
                p, q = lp[i], lp[(i + 1) % len(lp)]
                if (p[1] <= v < q[1]) or (q[1] <= v < p[1]):
                    t = (v - p[1]) / (q[1] - p[1])
                    xs.append(p[0] + (q[0] - p[0]) * t)
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            u0, u1 = xs[i], xs[i + 1]
            if u1 - u0 < 1e-9:
                continue
            segs.append([(u0 * ca - v * sa, u0 * sa + v * ca), (u1 * ca - v * sa, u1 * sa + v * ca)])
    return segs


# ---------------------------------------------------------------------------------------------------- projection
_PROJ = {}     # key -> projection (OCCT hidden-line removal is the slow part; layout changes reuse it)


def _cache(key, fn):
    hit = _PROJ.pop(key, None)
    if hit is None:
        hit = fn()
    _PROJ[key] = hit
    while len(_PROJ) > 48:
        _PROJ.pop(next(iter(_PROJ)))
    return hit


def _to_frame(shape, frame):
    import FreeCAD
    R, U, D = frame
    M = FreeCAD.Matrix(R[0], R[1], R[2], 0, U[0], U[1], U[2], 0, D[0], D[1], D[2], 0, 0, 0, 0, 1)
    s = shape.copy()
    s.transformShape(M, True)
    return s


def _edge_polys(comp, defl):
    """edges of a projected compound -> ([polyline], [(cx, cy, r, full)])"""
    polys, circles = [], []
    if comp is None:
        return polys, circles
    for e in comp.Edges:
        try:
            c = e.Curve
            if c.__class__.__name__ == "Circle":
                circles.append((c.Center.x, c.Center.y, c.Radius, e.isClosed()))
            pts = e.discretize(Deflection=defl)
        except Exception:
            continue
        if len(pts) >= 2:
            polys.append([(p.x, p.y) for p in pts])
    return polys, circles


def project_bodies(bodies, frame, cut=None, tol_scale=1.0):
    """bodies: [(key, shape)] already placed in the world. -> dict with local-2D polylines:
    vis, hid, tan (tangent edges), circles, faces (section faces: [(body index, [loop])]), keys, bbox"""
    import FreeCAD
    import Part
    import TechDraw
    shapes = []
    for key, sh in bodies:
        if sh is None or sh.isNull():
            continue
        shapes.append((key, sh))
    if not shapes:
        return {"vis": [], "hid": [], "tan": [], "circles": [], "faces": [], "bbox": None}
    comp = Part.makeCompound([s for _, s in shapes])
    bb = comp.BoundBox
    diag = max(bb.DiagonalLength, 1e-3)
    faces = []
    if cut is not None:      # section: keep what is behind the plane (seen from the viewer)
        p0, n = cut      # point on the plane, its normal towards the viewer (removed side)
        n = v_norm(n)
        big = diag * 4 + 10
        u = v_norm(v_cross(n, [0, 0, 1] if abs(n[2]) < 0.9 else [1, 0, 0]))
        w = v_cross(n, u)
        corner = v_sub(v_sub(p0, v_mul(u, big / 2)), v_mul(w, big / 2))
        # the plane through p0 nearest the model centre, so the slab covers it
        pl = Part.makePlane(big, big, FreeCAD.Vector(*corner), FreeCAD.Vector(*n), FreeCAD.Vector(*u))
        slab = pl.extrude(FreeCAD.Vector(*v_mul(n, big)))
        kept = []
        for key, sh in shapes:
            try:
                r = sh.cut(slab)
            except Exception:
                r = sh
            if r.isNull() or not (r.Solids or r.Faces):
                continue
            kept.append((key, r))
            for f in r.Faces:
                try:
                    if f.Surface.__class__.__name__ != "Plane":
                        continue
                    fn = f.normalAt(*f.Surface.parameter(f.CenterOfMass)) if False else f.Surface.Axis
                    if abs(abs(v_dot([fn.x, fn.y, fn.z], n)) - 1) > 1e-6:
                        continue
                    c = f.CenterOfMass
                    if abs(v_dot(v_sub([c.x, c.y, c.z], p0), n)) > 1e-4 * diag + 1e-6:
                        continue
                    faces.append((key, f))
                except Exception:
                    continue
        shapes = kept
        if not shapes:
            return {"vis": [], "hid": [], "tan": [], "circles": [], "faces": [], "bbox": None}
        comp = Part.makeCompound([s for _, s in shapes])
    local = _to_frame(comp, frame)
    defl = max(diag * 0.0005, 0.002) * tol_scale
    r = TechDraw.projectEx(local, FreeCAD.Vector(0, 0, 1))
    # projectEx: visible sharp, smooth, sewn, outline, iso; then the same hidden
    vis, circ = [], []
    for i in (0, 2, 3):
        p, c = _edge_polys(r[i], defl)
        vis += p
        circ += [x + (True,) for x in c]
    hid = []
    for i in (5, 7, 8):
        p, c = _edge_polys(r[i], defl)
        hid += p
        circ += [x + (False,) for x in c]
    tan, _ = _edge_polys(r[1], defl)
    fl = []
    for key, f in faces:
        lf = _to_frame(f, frame)
        loops = []
        for w in lf.Wires:
            try:
                pts = [(q.x, q.y) for q in w.discretize(Deflection=defl)]
            except Exception:
                continue
            if len(pts) > 3 and dist2(pts[0], pts[-1]) < 1e-9:
                pts = pts[:-1]
            if len(pts) >= 3:
                loops.append(pts)
        if loops:
            fl.append((key, loops))
    xs = [p[0] for pl in vis + hid + tan for p in pl]
    ys = [p[1] for pl in vis + hid + tan for p in pl]
    box = (min(xs), min(ys), max(xs), max(ys)) if xs else None
    return {"vis": vis, "hid": hid, "tan": tan, "circles": circ, "faces": fl, "bbox": box}


def ray_pick(bodies, frame, p):
    """which body is seen at local point p of a view: the nearest along the line of sight"""
    import FreeCAD
    import Part
    R, U, D = frame
    best = None
    for key, sh in bodies:
        bb = sh.BoundBox
        far = bb.DiagonalLength + 1000
        c = [bb.Center.x, bb.Center.y, bb.Center.z]
        base = v_add(v_add(v_mul(R, p[0]), v_mul(U, p[1])), v_mul(D, v_dot(c, D) + far))
        end = v_sub(base, v_mul(D, 2 * far))
        try:
            line = Part.makeLine(FreeCAD.Vector(*base), FreeCAD.Vector(*end))
            d, pts, _ = sh.distToShape(line)
        except Exception:
            continue
        if d > max(1e-3, bb.DiagonalLength * 0.01):
            continue
        q = pts[0][0]
        depth = v_dot([q.x, q.y, q.z], D)
        if best is None or depth > best[0] + 1e-6 or (abs(depth - best[0]) <= 1e-6 and d < best[2]):
            best = (depth, key, d)
    return best[1] if best else None


# ---------------------------------------------------------------------------------------------------- sources
class Sources:
    """resolves a view's source ({tab, part?}) to placed shapes. ctx: the server's helpers
    (studio(features) -> rebuilt regen.Studio, to_engine(features), doc helpers from agent.py)."""

    def __init__(self, doc, ctx):
        self.doc, self.ctx = doc, ctx
        self._memo = {}

    def tab(self, tid):
        return next((t for t in self.doc.get("tabs", []) if t.get("id") == tid or t.get("name") == tid), None)

    def bodies(self, src):
        """-> [(key, shape, info)] info: {group, name, source}"""
        if not src or not src.get("tab"):
            raise DrawingError("The view has no model: pick a Part Design or an assembly")
        k = json.dumps(src, sort_keys=True)
        if k in self._memo:
            return self._memo[k]
        import agent
        agent.incontext.use_doc(self.doc)      # parts may be fitted to other parts of this document
        t = self.tab(src["tab"])
        if t is None:
            t = agent.studio_by_id(self.doc, src["tab"])
        if t is None:
            raise DrawingError("The view's model (%s) was deleted" % src["tab"])
        out = []
        if t.get("type") == "assembly":
            class _S:
                pass
            s = _S()
            s.doc, s.host = self.doc, self.ctx.host
            for b in agent.asm_bodies(s, t):
                st = agent.studio_by_id(self.doc, b["features"] and next(
                    (i["studio"] for i in t.get("instances", []) if i["id"] == agent.node_of(b["id"])), None))
                sh = self.studio_shape(b["features"], b["part"])
                if sh is None:
                    continue
                sh = self.ctx.place(sh, b["matrix"])
                sid = st["id"] if st else "?"
                pname = self.part_name(st, b["part"]) if st else b["part"]
                if "@" in sid and b.get("name"):
                    # a configured library item: its instance name says which size ("M3x10 button head screw")
                    pname = re.sub(r"\s*<\d+>$", "", b["name"].split(" > ")[0]) or pname
                out.append((b["id"], sh, {"group": "%s|%s" % (sid, b["part"]), "name": pname,
                                          "source": (st or {}).get("name", ""), "inst": b["name"]}))
        else:
            feats = t.get("features", [])
            if t.get("rollback") is not None:
                feats = feats[:t["rollback"]]
            st = self.ctx.studio(feats)
            hidden = t.get("hidden") or {}
            for pid in st.part_order:
                if src.get("part") and pid != src["part"]:
                    continue
                if not src.get("part") and hidden.get(pid):
                    continue
                sh = st.parts[pid]
                L = agent.part_local(t, pid) if t.get("joints") else None
                if L:
                    sh = self.ctx.place(sh, L)
                nm = (t.get("partNames") or {}).get(pid) or st.part_default_names.get(pid, pid)
                if not (t.get("partNames") or {}).get(pid) and len([q for q in st.part_order if not hidden.get(q)]) <= 1:
                    nm = t.get("name") or nm
                out.append((pid, sh, {"group": "%s|%s" % (t["id"], pid), "name": nm, "source": t.get("name", "")}))
        if not out:
            raise DrawingError("%s has no parts to draw" % t.get("name", "The model"))
        self._memo[k] = out
        return out

    def studio_shape(self, features, pid):
        st = self.ctx.studio(features)
        return st.parts.get(pid)

    def part_name(self, st, pid):
        """a part's name for the parts list: its own name if it has one, else its Part Design's name
        (when that holds just this part), else "<Part Design> / Part n"."""
        nm = (st.get("partNames") or {}).get(pid)
        if nm:
            return nm
        try:
            stu = self.ctx.studio(st.get("features", []))
            shown = [q for q in stu.part_order if not (st.get("hidden") or {}).get(q)]
            if len(shown) <= 1:
                return st.get("name") or pid
            return "%s / %s" % (st.get("name", ""), stu.part_default_names.get(pid, pid))
        except Exception:
            return st.get("name") or pid

    def key(self, src):
        """what the projection depends on: the source's features and placements"""
        import agent
        t = self.tab(src.get("tab")) or {}
        if t.get("type") == "assembly":
            ids = set()
            for i in t.get("instances", []):
                ids.add(i.get("studio"))
            dep = [t.get("instances"), t.get("mates"), t.get("relations")]
            for sid in sorted(x for x in ids if x):
                s2 = agent.studio_by_id(self.doc, sid) or {}
                dep.append([sid, agent.full_features(self.doc, s2), s2.get("rollback"), s2.get("hidden"), s2.get("joints")])
            return json.dumps([src, dep], sort_keys=True, default=str)
        return json.dumps([src, agent.full_features(self.doc, t), t.get("rollback"), t.get("hidden"), t.get("joints")], sort_keys=True, default=str)


# ---------------------------------------------------------------------------------------------------- composer
class Sheet:
    def __init__(self, W, H):
        self.W, self.H = W, H
        self.prims = []
        self.owner = "frame"

    def add(self, p):
        p["o"] = self.owner
        self.prims.append(p)

    def line(self, a, b, w=W_THIN, style=None):
        self.add({"t": "pl", "p": [list(a), list(b)], "w": w, "s": style})

    def poly(self, pts, w=W_THIN, style=None, closed=False):
        if len(pts) >= 2:
            self.add({"t": "pl", "p": [list(p) for p in pts], "w": w, "s": style, "z": closed})

    def fill(self, pts):
        self.add({"t": "fill", "p": [list(p) for p in pts]})

    def circle(self, c, r, w=W_THIN, style=None, fill=False):
        self.add({"t": "circle", "c": list(c), "r": r, "w": w, "s": style, "f": fill})

    def text(self, at, s, size=TEXT_H, anchor="start", rot=0.0, bold=False):
        if s is None or s == "":
            return
        self.add({"t": "text", "at": list(at), "v": str(s), "h": size, "a": anchor, "r": rot, "b": bold})

    def arrow(self, tip, frm, size=ARROW_L):
        dx, dy = tip[0] - frm[0], tip[1] - frm[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        bx, by = tip[0] - ux * size, tip[1] - uy * size
        hw = ARROW_W * size / ARROW_L / 2 * 1.0
        self.fill([tip, (bx - uy * hw, by + ux * hw), (bx + uy * hw, by - ux * hw)])


class View:
    def __init__(self, spec):
        self.look = None          # its points and lines, for anchors.py
        self.circs = []
        self.now = None           # where its section line or detail circle is drawn when that is not certain
        self.spec = spec
        self.id = spec["id"]
        self.kind = spec.get("kind", "base")
        self.frame = None
        self.scale = 1.0
        self.proj = None
        self.at = None
        self.cx = self.cy = 0.0
        self.bodies = []
        self.src = None
        self.error = None

    def to_sheet(self, p):
        return (self.at[0] + (p[0] - self.cx) * self.scale, self.at[1] - (p[1] - self.cy) * self.scale)

    def to_local(self, q):
        return ((q[0] - self.at[0]) / self.scale + self.cx, -(q[1] - self.at[1]) / self.scale + self.cy)

    def size(self):
        b = self.proj and self.proj.get("bbox")
        if not b:
            return (0.0, 0.0)
        return ((b[2] - b[0]) * self.scale, (b[3] - b[1]) * self.scale)


def letters():
    for c in "ABCDEFGHJKLMNPRSTUVWXYZ":
        yield c
    for c in "ABCDEFGHJKLMNPRSTUVWXYZ":
        for d in "ABCDEFGHJKLMNPRSTUVWXYZ":
            yield c + d


def compose(doc, tab, ctx, today=None, _scale=None, lists=None, pick=None):
    """the whole sheet -> {W, H, prims, views (meta), items (parts list), errors}. lists: the Parts lists plugin's service
    (numbers, materials, masses ...), None when it is off: then the list has just names and counts. pick: (view, point) -> "picked", the part seen there"""
    sh_spec = tab.get("sheet") or {}
    size = sh_spec.get("size") or "A3"
    if size not in SHEETS:
        raise DrawingError("Unknown sheet size %r (use %s)" % (size, ", ".join(SHEETS)))
    W, H = SHEETS[size]
    if sh_spec.get("orient") == "portrait":
        W, H = H, W
    angle = "third" if sh_spec.get("angle") == "third" else "first"
    dec = int(sh_spec.get("decimals", 1) if sh_spec.get("decimals") is not None else 1)
    S = Sheet(W, H)
    srcs = Sources(doc, ctx)
    errors = []
    ml, mo = 20.0, 10.0         # ISO 5457: 20 mm filing margin on the left, 10 mm elsewhere
    if W < 300:
        ml = mo = 10.0
    area = (ml, mo, W - mo, H - mo)
    tb_w, tb_h = 180.0, 40.0
    tb = (area[2] - tb_w, area[3] - tb_h, area[2], area[3])

    # --- views: frames and projections, parents first
    specs = list(tab.get("views") or [])
    views = {}
    order = []
    pending = list(specs)
    while pending:
        moved = False
        for s in list(pending):
            if s.get("kind", "base") == "base" or s.get("parent") in views:
                v = View(s)
                views[v.id] = v
                order.append(v)
                pending.remove(s)
                moved = True
            elif not any(x["id"] == s.get("parent") for x in specs):
                pending.remove(s)
                errors.append({"view": s["id"], "message": "View %s lost its parent view" % s["id"]})
                moved = True
        if not moved:
            for s in pending:
                errors.append({"view": s["id"], "message": "View %s has a parent loop" % s["id"]})
            break

    # letters for sections and details
    used = {v.spec.get("letter") for v in order if v.spec.get("letter")}
    gen = (c for c in letters() if c not in used)
    for v in order:
        if v.kind in ("section", "detail"):
            v.letter = v.spec.get("letter") or next(gen)

    def frame_of(v):
        s = v.spec
        if v.kind == "base":
            if s.get("dir"):
                return make_frame(s["dir"], s.get("up") or (0, 0, 1))
            return frame_of_name(str(s.get("orientation") or "front").lower())
        p = views[s["parent"]]
        if v.kind == "projected":
            return projected_frame(p.frame, s.get("pos") or "right", angle)
        if v.kind == "detail":
            return p.frame
        if v.kind == "section":
            R, U, D = p.frame
            a, b = s["cut"]["a"], s["cut"]["b"]
            L = v_norm(v_add(v_mul(R, b[0] - a[0]), v_mul(U, b[1] - a[1])))
            n = v_norm(v_cross(L, D))
            if s["cut"].get("flip"):
                n = v_mul(n, -1)
            rU = root(v).frame[1] if root(v).frame else U
            if abs(v_dot(n, rU)) < 0.7:          # keep the base view's up (usually the model's Z) when it can
                return make_frame(n, rU)
            if abs(v_dot(n, U)) > abs(v_dot(n, R)):
                up = v_mul(D, -1 if v_dot(n, U) > 0 else 1)
                if angle == "first":
                    up = v_mul(up, -1)
            else:
                up = U if abs(v_dot(L, U)) >= abs(v_dot(L, R)) else v_mul(L, 1)
            return make_frame(n, up)
        raise DrawingError("Unknown view kind %r" % v.kind)

    def root(v):
        while v.kind != "base":
            v = views[v.spec["parent"]]
        return v

    for v in order:
        try:
            v.frame = frame_of(v)
            r = root(v)
            v.src = r.spec.get("source")
            v.bodies = srcs.bodies(v.src)
        except DrawingError as e:
            v.error = str(e)
        except Exception as e:   # noqa: BLE001
            v.error = "%s: %s" % (type(e).__name__, e)

    # scale: 'auto' fits the base view and its neighbours in the sheet
    sheet_scale = sh_spec.get("scale", "auto")
    base0 = next((v for v in order if v.kind == "base" and not v.error), None)
    crowded = []
    if _scale is not None:
        sc = _scale
    elif sheet_scale in (None, "", "auto"):
        sc = 1.0
        if base0 is not None:
            R, U, D = base0.frame
            pts = []
            for _, shp, _ in base0.bodies:
                bb = shp.BoundBox
                for x in (bb.XMin, bb.XMax):
                    for y in (bb.YMin, bb.YMax):
                        for z in (bb.ZMin, bb.ZMax):
                            pts.append((x, y, z))
            ext = [max(v_dot(p, A) for p in pts) - min(v_dot(p, A) for p in pts) for A in (R, U, D)]
            kids = [x for x in order if x.kind == "projected" and x.spec.get("parent") == base0.id]
            # columns and rows of views: a corner view shares the column and row of the side views
            nx = len({0} | {POS.get(x.spec.get("pos"), (0, 0))[0] for x in kids})
            ny = len({0} | {POS.get(x.spec.get("pos"), (0, 0))[1] for x in kids})
            need_w = ext[0] + ext[2] * max(0, min(2, nx - 1)) * 1.0
            need_h = ext[1] + ext[2] * max(0, min(2, ny - 1)) * 1.0
            avail_w = (area[2] - area[0]) - 25.0 * (min(nx, 3) + 1)
            avail_h = (area[3] - area[1]) - tb_h - 20.0 * (min(ny, 3) + 1)
            fit = min(avail_w / max(need_w, 1e-6), avail_h / max(need_h, 1e-6))
            sc = next((s for s in SCALES if s <= fit), SCALES[-1])
    else:
        sc = parse_scale(sheet_scale)

    for nth, v in enumerate(order):
        report_progress(nth, len(order), "view")
        if v.error:
            continue
        s = v.spec
        if v.kind == "base":
            v.scale = parse_scale(s.get("scale"), sc) if s.get("scale") not in (None, "", "auto") else sc
        elif v.kind == "detail":
            v.scale = views[s["parent"]].scale * float(s.get("k") or 2.0)
        else:
            v.scale = parse_scale(s.get("scale"), views[s["parent"]].scale) if s.get("scale") else views[s["parent"]].scale
        try:
            if v.kind in ("section", "detail"):
                follow_parent(v, views[s["parent"]], tab.get("looks") or {})
            v.frame = frame_of(v)
            v.proj = view_projection(v, views, srcs)
            v.circs = view_circles(v.proj)
            v.look = anchors.make(v.proj["vis"] + v.proj["hid"] + v.proj["tan"], v.circs)
        except DrawingError as e:
            v.error = str(e)
        except Exception as e:   # noqa: BLE001
            v.error = "Projection failed: %s: %s" % (type(e).__name__, e)

    # --- placement: given positions; projected views stay aligned with their parent; views without a position
    # go to the first free spot near where they belong
    gap = 18.0
    items = parts_list_items(doc, tab, views, order, ctx, lists)
    pl_cols, pl_rows = parts_table_cells(items, tab.get("partsList") or {}, lists)
    taken = [(tb[0] - 2, tb[1] - 2, tb[2], tb[3])]
    if (tab.get("partsList") or {}).get("show"):
        plx, ply = (tab.get("partsList") or {}).get("at") or (tb[2], tb[1])
        taken.append((plx - sum(c["w"] for c in pl_cols) - 2, ply - 7.0 * len(pl_rows) - 2, plx, ply))
    for n in tab.get("notes") or []:
        at = n.get("at") or [50, 50]
        lines = str(n.get("text") or "").split("\n")
        sz = float(n.get("size") or TEXT_H)
        taken.append((at[0] - 1, at[1] - sz - 1, at[0] + max(text_width(x, sz) for x in lines) + 1, at[1] + sz * 1.5 * len(lines)))

    def vbox(at, w, h):
        return (at[0] - w / 2 - 5, at[1] - h / 2 - 5, at[0] + w / 2 + 5, at[1] + h / 2 + 12)

    def free(b):
        if b[0] < area[0] or b[1] < area[1] or b[2] > area[2] or b[3] > area[3]:
            return False
        return not any(b[0] < t[2] and t[0] < b[2] and b[1] < t[3] and t[1] < b[3] for t in taken)

    def spot(pref, w, h, axis=None):
        if free(vbox(pref, w, h)):
            return pref
        best = None
        step = 5.0
        if axis is not None:       # aligned views slide along their axis only
            for k in range(1, 400):
                for sg in (1, -1):
                    q = (pref[0] + axis[0] * k * step * sg, pref[1] + axis[1] * k * step * sg)
                    if free(vbox(q, w, h)):
                        return q
            crowded.append(1)
            return pref
        nx, ny = int((area[2] - area[0]) / step), int((area[3] - area[1]) / step)
        for i in range(nx + 1):
            for j in range(ny + 1):
                q = (area[0] + i * step, area[1] + j * step)
                d = dist2(q, pref)
                if (best is None or d < best[0]) and free(vbox(q, w, h)):
                    best = (d, q)
        if best is None:
            crowded.append(1)
        return best[1] if best else pref

    for v in order:
        if v.error or not v.proj or not v.proj.get("bbox"):
            if not v.error:
                v.error = "Nothing to see in this view"
            continue
        b = v.proj["bbox"]
        if v.kind == "detail":
            v.cx, v.cy = v.spec["c"]
        else:
            v.cx, v.cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        w, h = v.size()
        at = v.spec.get("at")
        if v.kind == "base":
            if at:
                v.at = tuple(at)
            else:
                first = v is base0 or base0 is None
                if first:
                    x0 = area[0] + 20 + w / 2
                    y0 = (area[1] + 20 + h / 2) if angle == "first" else (area[3] - tb_h - 20 - h / 2)
                    v.at = (x0, y0)
                else:
                    v.at = ((area[0] + area[2]) / 2, (area[1] + area[3]) / 2)
        elif v.kind == "projected":
            p = views[v.spec["parent"]]
            if p.at is None:
                v.error = v.error or "Its parent view failed"
                continue
            sx, sy = POS.get(v.spec.get("pos") or "right", (1, 0))
            pw, ph = p.size()
            # on paper: right is +x, above is -y
            off = v.spec.get("off")
            if off is not None:
                at = True
            if sx and not sy:
                ax = p.at[0] + off if off is not None else at[0] if at else p.at[0] + sx * (pw / 2 + gap + w / 2)
                v.at = (ax, p.at[1] + (v.cy - p.cy) * v.scale)
            elif sy and not sx:
                ay = p.at[1] + off if off is not None else at[1] if at else p.at[1] - sy * (ph / 2 + gap + h / 2)
                v.at = (p.at[0] + (p.cx - v.cx) * -v.scale if False else p.at[0] + (v.cx - p.cx) * v.scale, ay)
            else:
                v.at = tuple(at) if at else (p.at[0] + sx * (pw / 2 + gap + w / 2), p.at[1] - sy * (ph / 2 + gap + h / 2))
        else:
            p = views[v.spec["parent"]]
            if p.at is None:
                v.error = v.error or "Its parent view failed"
                continue
            if at:
                v.at = tuple(at)
            else:
                pw, ph = p.size()
                if v.kind == "section":
                    n = v.frame[2]
                    side = 1 if angle == "third" else -1
                    dx, dy = v_dot(n, p.frame[0]) * side, v_dot(n, p.frame[1]) * side
                    if abs(dx) >= abs(dy):
                        v.at = (p.at[0] + (1 if dx >= 0 else -1) * (pw / 2 + gap + w / 2), p.at[1])
                    else:
                        v.at = (p.at[0], p.at[1] - (1 if dy >= 0 else -1) * (ph / 2 + gap + h / 2 + 6))
                else:
                    v.at = (p.at[0] + pw / 2 + gap + w / 2, p.at[1] + ph / 2 + h / 2 * 0.2)
        if v.at is not None and not at and v.kind != "base" or (v.kind == "base" and not at and v is not base0):
            if v.kind == "projected" and POS.get(v.spec.get("pos") or "right", (1, 0))[0] == 0:
                v.at = spot(v.at, w, h, (0, 1))
            elif v.kind == "projected" and POS.get(v.spec.get("pos") or "right", (1, 0))[1] == 0:
                v.at = spot(v.at, w, h, (1, 0))
            else:
                v.at = spot(v.at, w, h)
        if v.at is not None:
            taken.append(vbox(v.at, w, h))

    # --- border, zones, title block
    S.owner = "frame"
    S.add({"t": "rect", "p": [0, 0, W, H], "w": 0, "s": "paper"})
    S.poly([(area[0], area[1]), (area[2], area[1]), (area[2], area[3]), (area[0], area[3])], W_BORDER, closed=True)
    zones_x = max(2, int(round((area[2] - area[0]) / 50.0)))
    zones_y = max(2, int(round((area[3] - area[1]) / 50.0)))
    for i in range(zones_x):
        x = area[0] + (area[2] - area[0]) * (i + 0.5) / zones_x
        S.text((x, area[1] - 3.2), str(i + 1), 2.5, "middle")
        S.text((x, area[3] + 5.0), str(i + 1), 2.5, "middle")
        if i:
            xx = area[0] + (area[2] - area[0]) * i / zones_x
            S.line((xx, area[1]), (xx, area[1] - 3))
            S.line((xx, area[3]), (xx, area[3] + 3))
    for j in range(zones_y):
        y = area[1] + (area[3] - area[1]) * (j + 0.5) / zones_y
        lab = "ABCDEFGHJKLMNPRSTUVWXYZ"[j % 23]
        S.text((area[0] - (ml + 1) / 2, y + 0.9), lab, 2.5, "middle")
        S.text((area[2] + mo / 2, y + 0.9), lab, 2.5, "middle")
        if j:
            yy = area[1] + (area[3] - area[1]) * j / zones_y
            S.line((area[0], yy), (area[0] - 3, yy))
            S.line((area[2], yy), (area[2] + 3, yy))
    # centring marks
    for (a, b) in (((W / 2, 0), (W / 2, area[1])), ((W / 2, H), (W / 2, area[3])), ((0, H / 2), (area[0], H / 2)), ((W, H / 2), (area[2], H / 2))):
        S.line(a, b, W_BORDER)

    title_block(S, tb, tab, doc, sc, size, angle, today)

    # --- views
    for v in order:
        if v.error or v.at is None:
            if v.error:
                errors.append({"view": v.id, "message": v.error})
            continue
        S.owner = "v:" + v.id
        draw_view(S, v, views, dec)
        if v.now:
            errors.append({"view": v.id, "on": "v:" + v.id, "now": v.now, "message": "The %s lost its place when the model changed. "
                           "Check where it is, then keep it or make it again" % ("line of section %s" % v.letter if v.kind == "section" else "circle of detail %s" % v.letter)})

    # --- parts list + balloons
    if (tab.get("partsList") or {}).get("show"):
        S.owner = "pl"
        parts_table(S, pl_cols, pl_rows, (tab.get("partsList") or {}).get("at") or (tb[2], tb[1]))
    tips = {}
    for bl in tab.get("balloons") or []:
        v = views.get(bl.get("view"))
        if v is None or v.at is None or v.error:
            errors.append({"balloon": bl.get("id"), "message": "Balloon %s lost its view" % bl.get("id")})
            continue
        S.owner = "b:" + bl["id"]
        n0 = len(S.prims)
        was = bl.get("p")
        bl, now, why = follow_balloon(bl, v, items, ctx, tab.get("looks") or {})
        tips[bl["id"]] = list(bl["p"])
        if was and bl.get("t"):       # the number goes along with the tip
            bl["t"] = [bl["t"][k] + bl["p"][k] - was[k] for k in (0, 1)]
        draw_balloon(S, bl, v, items, ctx)
        if why:
            in_red(S, n0)
            e = {"balloon": bl["id"], "on": "b:" + bl["id"], "message": why}
            if now:
                e["now"] = now
            errors.append(e)

    # --- dimensions and notes
    dim_vals = {}
    for d in tab.get("dims") or []:
        v = views.get(d.get("view"))
        if v is None or v.at is None or v.error:
            errors.append({"dim": d.get("id"), "message": "Dimension %s lost its view" % d.get("id")})
            continue
        S.owner = "d:" + d["id"]
        try:
            near = max(6.0 / v.scale, 1e-3)
            now, why = anchors.follow(d, tab.get("looks"), v.look, v.snaps, v.circs, near)
            val = dim_vals[d["id"]] = draw_dim(S, dict(d, **now), v, dec, why is None)
            if why:
                e = {"dim": d["id"], "on": "d:" + d["id"], "message": "Dimension %s %s. " % (dim_text(d, val, dec), "lost its point when the model changed" if why == "lost" else
                                                                     "went to the nearest point when the model changed")}
                if anchors.follow(dict(d, look=None, **now), None, v.look, v.snaps, v.circs, near)[1] is None:
                    e.update(now=now, message=e["message"] + "Check what it measures, then keep it or make it again")
                else:
                    e["message"] += "Delete it or make it again"
                errors.append(e)
        except Exception as e:   # noqa: BLE001
            errors.append({"dim": d.get("id"), "message": "Dimension %s: %s" % (d.get("id"), e)})
    for n in tab.get("notes") or []:
        S.owner = "n:" + n["id"]
        ld = n.get("leader")
        v = views.get(ld.get("view")) if ld else None
        if v is None or v.at is None:
            draw_note(S, n, views)
            continue
        q, ok = anchors.place((tab.get("looks") or {}).get(ld.get("look")), v.look, ld["p"], ON_EDGE / v.scale)
        n0 = len(S.prims)
        draw_note(S, dict(n, leader=dict(ld, p=q)), views)
        if not ok:
            in_red(S, n0)
            text = str(n.get("text") or "").split("\n")[0]
            errors.append({"note": n["id"], "on": "n:" + n["id"], "now": {"p": q}, "message": "The arrow of the note \"%s\" lost its place when the "
                           "model changed. Check where it points, then keep it or make it again" % (text[:30] + "..." if len(text) > 30 else text)})

    # where a balloon for each parts-list item can point in each view (agents: add_balloons)
    for v in order:
        v.anchors = {}
        if v.error or v.at is None or v.kind not in ("base", "projected"):
            continue
        for it in items:
            sh = next((shp for k, shp, _ in v.bodies if k == it["keys"][0]), None)
            if sh is None:
                continue
            try:
                q = balloon_spot(sh, v.frame)
                if q:
                    v.anchors[it["item"]] = q
            except Exception:
                continue

    meta = []
    for v in order:
        m = {"id": v.id, "kind": v.kind, "error": v.error}
        if v.letter if hasattr(v, "letter") else False:
            m["letter"] = v.letter
        if v.at is not None and not v.error:
            w, h = v.size()
            if v.kind == "detail":
                rr = float(v.spec.get("r") or 5) * v.scale
                w = h = 2 * rr
            m.update(at=[round(v.at[0], 4), round(v.at[1], 4)], scale=v.scale, c=[v.cx, v.cy],
                     box=[v.at[0] - w / 2, v.at[1] - h / 2, v.at[0] + w / 2, v.at[1] + h / 2],
                     frame=[[round(x, 9) for x in a] for a in v.frame], snaps=v.snaps, circles=v.circs, lines=v.lines, look=v.look,
                     anchors=getattr(v, "anchors", {}))
        meta.append(m)
    if crowded and _scale is None and sheet_scale in (None, "", "auto"):
        # the views did not all fit: the next smaller standard scales
        for s2 in [x for x in SCALES if x < sc - 1e-12][:4]:
            r2 = compose(doc, tab, ctx, today, s2, lists, pick)
            if not r2["crowded"]:
                return r2
    return {"crowded": bool(crowded), "W": W, "H": H, "size": size, "scale": sc, "angle": angle, "prims": S.prims, "views": meta,
            "picked": part_at(views[pick[0]], pick[1], ctx) if pick and pick[0] in views and views[pick[0]].frame else None,
            "items": items, "errors": errors, "dims": dim_vals, "tips": tips, "tb": list(tb),
            "plAt": list((tab.get("partsList") or {}).get("at") or (tb[2], tb[1]))}


def view_projection(v, views, srcs):
    s = v.spec
    bodies = [(k, sh) for k, sh, _ in v.bodies]
    if v.kind == "detail":
        p = views[s["parent"]]
        if p.proj is None:
            raise DrawingError("Its parent view failed")
        c, r = s.get("c"), float(s.get("r") or 5)
        if not c:
            raise DrawingError("A detail view needs a centre")
        clip = lambda pls: [q for pl in pls for q in clip_polyline_circle(pl, c, r)]
        out = {"vis": clip(p.proj["vis"]), "hid": clip(p.proj["hid"]), "tan": clip(p.proj["tan"]),
               "circles": [x for x in p.proj["circles"] if dist2(x, c) < r],
               "faces": [], "hatch": [seg for seg in clip(p.proj.get("hatch") or [])], "bbox": (c[0] - r, c[1] - r, c[0] + r, c[1] + r)}
        return out
    key = srcs.key(v.src)
    cut = None
    if v.kind == "section":
        p = views[s["parent"]]
        R, U, D = p.frame
        a = s["cut"]["a"]
        p0 = v_add(v_mul(R, a[0]), v_mul(U, a[1]))
        cut = (p0, v.frame[2])
    ck = json.dumps([key, [[round(x, 9) for x in a] for a in v.frame], cut and [[round(x, 6) for x in cut[0]], [round(x, 9) for x in cut[1]]]])
    proj = _cache(ck, lambda: srcs.ctx.locked(lambda: project_bodies(bodies, v.frame, cut)))
    proj = dict(proj)
    if v.kind == "section":
        hatch = []
        angles = [45, 135, 30, 120, 60, 150]
        keys = []
        for k, _ in proj["faces"]:
            if k not in keys:
                keys.append(k)
        for k, loops in proj["faces"]:
            hatch += hatch_polygons(loops, angles[keys.index(k) % len(angles)], 2.5 / v.scale)
        proj["hatch"] = hatch
    return proj


def view_circles(pr):
    """[[x, y, radius, full]], each once"""
    out = []
    for (cx, cy, r, full, vis) in pr["circles"]:
        c4 = [round(cx, 4), round(cy, 4), round(r, 4), 1 if full else 0]
        same = [q for q in out if all(abs(c4[k] - q[k]) < 1e-3 for k in range(3))]
        if not same:
            out.append(c4)
        elif full:
            for q in same:
                q[3] = 1
    return out


ON_EDGE = 1.5       # mm on paper: an arrow that ends this near to an edge is on the edge


def follow_parent(v, p, looks):
    """a section line or detail circle goes where its parent view went (the document keeps where it was made)"""
    s, old, tol = v.spec, looks.get(v.spec.get("look")), ON_EDGE / p.scale
    if v.kind == "detail" and s.get("c"):
        c, ok = anchors.circle(old, p.look, s["c"], float(s.get("r") or 5), tol)
        v.spec, v.now = dict(s, c=c), None if ok else {"c": c}
    elif v.kind == "section":
        (a, b), ok = anchors.cut(old, p.look, s["cut"]["a"], s["cut"]["b"], tol)
        v.spec = dict(s, cut=dict(s["cut"], a=a, b=b))
        v.now = None if ok else {"cut": v.spec["cut"]}


def in_red(S, n0):
    """everything drawn since n0: what the model lost is drawn, but marked"""
    for p in S.prims[n0:]:
        p["err"] = True


def draw_view(S, v, views, dec):
    s = v.spec
    pr = v.proj
    tf = v.to_sheet
    ortho = all(abs(abs(x) - 1) < 1e-6 or abs(x) < 1e-6 for x in v.frame[2])
    show_hidden = s.get("hidden")
    if show_hidden is None:
        show_hidden = ortho and v.kind != "section"
    show_tan = s.get("tangent", True)
    for pl in pr.get("hatch") or []:
        S.poly([tf(p) for p in pl], W_THIN * 0.8)
    if show_tan:
        for pl in pr["tan"]:
            S.poly([tf(p) for p in pl], W_THIN)
    if show_hidden:
        for pl in pr["hid"]:
            S.poly([tf(p) for p in pl], W_THIN, "hidden")
    for pl in pr["vis"]:
        S.poly([tf(p) for p in pl], W_THICK)
    # centre marks on full circles seen face-on
    seen = []
    for (cx, cy, r, full, vis) in pr["circles"]:
        if not full or s.get("centerMarks") is False or not ortho:
            continue
        if any(dist2((cx, cy), q) < 1e-6 for q in seen):
            continue
        seen.append((cx, cy))
        c = tf((cx, cy))
        rr = r * v.scale
        ext = rr + 2.0
        if rr < 0.8:
            continue
        S.line((c[0] - ext, c[1]), (c[0] + ext, c[1]), W_THIN, "center" if rr > 4 else None)
        S.line((c[0], c[1] - ext), (c[0], c[1] + ext), W_THIN, "center" if rr > 4 else None)
    # snap points (local): edge ends, circle centres; straight lines for picking
    pts, lines = [], []
    for pl in pr["vis"] + pr["hid"] + pr["tan"]:
        for q in (pl[0], pl[-1]):
            if not any(abs(q[0] - x[0]) < 1e-6 and abs(q[1] - x[1]) < 1e-6 for x in pts[-200:]):
                pts.append((round(q[0], 5), round(q[1], 5)))
        if len(pl) == 2 and dist2(pl[0], pl[1]) > 1e-6:
            lines.append([round(pl[0][0], 5), round(pl[0][1], 5), round(pl[1][0], 5), round(pl[1][1], 5)])
    for c in v.circs:
        pts.append((c[0], c[1]))
    v.snaps = [list(p) for p in dedupe(pts)]
    v.lines = lines
    # detail boundary
    if v.kind == "detail":
        c = tf(s["c"])
        S.circle(c, float(s.get("r") or 5) * v.scale, W_THIN)
    # labels
    w, h = v.size()
    lab = s.get("label")
    if lab is None:
        if v.kind == "section":
            lab = "SECTION %s-%s" % (v.letter, v.letter)
        elif v.kind == "detail":
            lab = "DETAIL %s (%s)" % (v.letter, fmt_scale(v.scale))
        else:
            lab = ""
        p = views.get(s.get("parent"))
        if v.kind == "section" and p is not None and abs(v.scale - p.scale) > 1e-9:
            lab += " (%s)" % fmt_scale(v.scale)
    if lab:
        hh = (float(s.get("r") or 5) * v.scale) if v.kind == "detail" else h / 2
        S.text((v.at[0], v.at[1] + hh + 7.0), lab, 5.0 if v.kind in ("section", "detail") else TEXT_H, "middle")
    # marks this view puts on its parent: section line, detail circle
    n0 = len(S.prims)
    if v.kind == "section":
        p = views[s["parent"]]
        if p.at is not None:
            S.owner = "v:" + v.id
            a, b = s["cut"]["a"], s["cut"]["b"]
            bb = p.proj.get("bbox") if p.proj else None
            if bb:        # draw the line across the parent's geometry only, however long it was given
                m = 6.0 / p.scale
                dx0, dy0 = b[0] - a[0], b[1] - a[1]
                t0, t1 = -1e18, 1e18
                for (o, dd, lo, hi) in ((a[0], dx0, bb[0] - m, bb[2] + m), (a[1], dy0, bb[1] - m, bb[3] + m)):
                    if abs(dd) < 1e-12:
                        continue
                    u0, u1 = (lo - o) / dd, (hi - o) / dd
                    t0, t1 = max(t0, min(u0, u1)), min(t1, max(u0, u1))
                if t0 < t1 and t0 > -1e17:
                    a, b = (a[0] + dx0 * t0, a[1] + dy0 * t0), (a[0] + dx0 * t1, a[1] + dy0 * t1)
            A, B = p.to_sheet(a), p.to_sheet(b)
            dx, dy = B[0] - A[0], B[1] - A[1]
            n = math.hypot(dx, dy) or 1.0
            ux, uy = dx / n, dy / n
            ext = 4.0
            A2, B2 = (A[0] - ux * ext, A[1] - uy * ext), (B[0] + ux * ext, B[1] + uy * ext)
            S.line(A2, B2, W_THIN, "center")
            S.line(A2, (A2[0] + ux * 6, A2[1] + uy * 6), W_THICK * 2)
            S.line(B2, (B2[0] - ux * 6, B2[1] - uy * 6), W_THICK * 2)
            look = v_mul(v.frame[2], -1)          # the direction of sight
            lx, ly = v_dot(look, p.frame[0]), -v_dot(look, p.frame[1])
            ln = math.hypot(lx, ly) or 1.0
            lx, ly = lx / ln, ly / ln
            for E in (A2, B2):
                S.line(E, (E[0] + lx * 8, E[1] + ly * 8), W_THIN)
                S.arrow((E[0] + lx * 8, E[1] + ly * 8), E, 3.5)
                S.text((E[0] + lx * 12 - ux * 0, E[1] + ly * 12 + 1.8), v.letter, 5.0, "middle", bold=True)
    if v.kind == "detail":
        p = views[s["parent"]]
        if p.at is not None:
            c = p.to_sheet(s["c"])
            rr = float(s.get("r") or 5) * p.scale
            S.circle(c, rr, W_THIN, "phantom")
            S.text((c[0] + rr * 0.75 + 1.5, c[1] - rr * 0.75 - 1.5), v.letter, 5.0, "start", bold=True)
    if v.now:
        in_red(S, n0)


def dedupe(pts):
    out, seen = [], set()
    for p in pts:
        k = (round(p[0], 4), round(p[1], 4))
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


# ---------------------------------------------------------------------------------------------------- annotations
def dim_text(d, val, dec):
    s = fmt_num(val, d.get("decimals", dec))
    pre = {"diameter": "Ø", "radius": "R"}.get(d.get("kind"), "")
    if d.get("kind") == "angle":
        s = s + "°"
    s = pre + s
    if d.get("text"):
        s = str(d["text"]).replace("<>", s)
    if d.get("tol"):
        t = str(d["tol"])
        s += (" " + t) if t[:1] in "±+-" else (" " + t)
    return s


def draw_dim(S, d, v, dec, ok=True):
    """-> the measured value (model mm or degrees). ok False: drawn in red, its points are not certain (anchors.follow)"""
    k = d.get("kind")
    tf = v.to_sheet
    if k in ("h", "v", "aligned"):
        a, b = d["a"], d["b"]
        A, B = tf(a), tf(b)
        T = tf(d.get("t") or ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        if k == "h":
            val = abs(b[0] - a[0])
            u = (1.0, 0.0)
        elif k == "v":
            val = abs(b[1] - a[1])
            u = (0.0, 1.0)
        else:
            val = dist2(a, b)
            n = dist2(A, B) or 1.0
            u = ((B[0] - A[0]) / n, (B[1] - A[1]) / n)
        nrm = (-u[1], u[0])
        # dimension line through T, along u
        off_a = (T[0] - A[0]) * nrm[0] + (T[1] - A[1]) * nrm[1]
        off_b = (T[0] - B[0]) * nrm[0] + (T[1] - B[1]) * nrm[1]
        P = (A[0] + nrm[0] * off_a, A[1] + nrm[1] * off_a)
        Q = (B[0] + nrm[0] * off_b, B[1] + nrm[1] * off_b)
        for E, F, off in ((A, P, off_a), (B, Q, off_b)):
            sg = 1 if off >= 0 else -1
            if abs(off) > 1.2:
                S.line((E[0] + nrm[0] * sg * 1.0, E[1] + nrm[1] * sg * 1.0), (F[0] + nrm[0] * sg * 2.0, F[1] + nrm[1] * sg * 2.0))
        txt = dim_text(d, val, dec)
        tw = text_width(txt, TEXT_H)
        L = dist2(P, Q)
        inside = L > 2 * ARROW_L + 1.5
        if L < 1e-9:
            return val
        uu = ((Q[0] - P[0]) / L, (Q[1] - P[1]) / L)
        if inside:
            S.line(P, Q)
            S.arrow(P, Q)
            S.arrow(Q, P)
        else:
            S.line((P[0] - uu[0] * 8, P[1] - uu[1] * 8), (Q[0] + uu[0] * 8, Q[1] + uu[1] * 8))
            S.arrow(P, (P[0] - uu[0] * 5, P[1] - uu[1] * 5))
            S.arrow(Q, (Q[0] + uu[0] * 5, Q[1] + uu[1] * 5))
        # text above the line, reading from the bottom or the right
        ang = math.degrees(math.atan2(uu[1], uu[0]))     # on paper (y down): -90 is up
        if ang > 89.99 or ang <= -90.01:                  # read from the bottom or from the right
            ang -= 180
            if ang <= -180:
                ang += 360
        ra = math.radians(ang)
        up = (math.sin(ra), -math.cos(ra))           # perpendicular, towards the top of the text
        # along the line: the text stays where it was dragged
        tpos = (T[0] - P[0]) * uu[0] + (T[1] - P[1]) * uu[1]
        if not inside and 0 <= tpos <= L:
            tpos = L + 4 + tw / 2
        M = (P[0] + uu[0] * tpos, P[1] + uu[1] * tpos)
        if tpos < -0.5 or tpos > L + 0.5:          # text outside the extension lines: extend the line under it
            far = tpos + (tw / 2 + 1) * (1 if tpos > L else -1)
            S.line((P[0] + uu[0] * (L if tpos > L else 0), P[1] + uu[1] * (L if tpos > L else 0)), (P[0] + uu[0] * far, P[1] + uu[1] * far))
        S.text((M[0] + up[0] * 1.0, M[1] + up[1] * 1.0), txt, TEXT_H, "middle", ang)
    elif k in ("diameter", "radius"):
        (cx, cy), r = d["c"], d["r"]
        C = tf((cx, cy))
        R = r * v.scale
        T = tf(d.get("t") or (cx + r * 1.5, cy + r * 1.5))
        dx, dy = T[0] - C[0], T[1] - C[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        val = 2 * r if k == "diameter" else r
        txt = dim_text(d, val, dec)
        tw = text_width(txt, TEXT_H)
        near = (C[0] + ux * R, C[1] + uy * R)
        if k == "diameter":
            far = (C[0] - ux * R, C[1] - uy * R)
            if n > R:
                S.line(far, T)
                S.arrow(near, C)
                S.arrow(far, C)
            else:
                S.line(far, near)
                S.arrow(near, C)
                S.arrow(far, C)
        else:
            S.line(C if n <= R else C, T if n > R else near)
            S.arrow(near, C)
        # shoulder + horizontal text
        sg = 1 if ux >= 0 else -1
        if n > R:
            S.line(T, (T[0] + sg * (tw + 2), T[1]))
            S.text((T[0] + sg * (tw / 2 + 1), T[1] - 1.0), txt, TEXT_H, "middle")
        else:
            S.text((T[0], T[1] - 1.0), txt, TEXT_H, "middle")
    elif k == "angle":
        a, b, c = d["a"], d["b"], d["c"]
        C, A, B = tf(c), tf(a), tf(b)
        T = tf(d.get("t") or a)
        a1 = math.atan2(A[1] - C[1], A[0] - C[0])
        a2 = math.atan2(B[1] - C[1], B[0] - C[0])
        rad = dist2(T, C) or 10.0
        sweep = (a2 - a1) % (2 * math.pi)
        if sweep > math.pi:
            a1, a2 = a2, a1
            sweep = 2 * math.pi - sweep
        val = math.degrees(sweep)
        pts = [(C[0] + rad * math.cos(a1 + sweep * i / 32), C[1] + rad * math.sin(a1 + sweep * i / 32)) for i in range(33)]
        S.poly(pts)
        for E, ang in ((A, a1), (B, a2)):
            dE = dist2(E, C)
            if rad > dE + 1:
                S.line((C[0] + (dE + 1) * math.cos(ang), C[1] + (dE + 1) * math.sin(ang)), (C[0] + (rad + 2) * math.cos(ang), C[1] + (rad + 2) * math.sin(ang)))
        S.arrow(pts[0], pts[3])
        S.arrow(pts[-1], pts[-4])
        mid = a1 + sweep / 2
        txt = dim_text(d, val, dec)
        S.text((C[0] + (rad + 4) * math.cos(mid), C[1] + (rad + 4) * math.sin(mid) + 1.2), txt, TEXT_H, "middle")
    else:
        raise DrawingError("Unknown dimension kind %r" % k)
    if not ok:     # a reference the model lost: drawn, but marked
        for p in S.prims:
            if p["o"] == S.owner:
                p["err"] = True
    return round(val, 6)


def draw_note(S, n, views):
    at = n.get("at") or [50, 50]
    size = float(n.get("size") or TEXT_H)
    lines = str(n.get("text") or "").split("\n")
    for i, ln in enumerate(lines):
        S.text((at[0], at[1] + i * size * 1.5), ln, size, "start", bold=bool(n.get("bold")))
    ld = n.get("leader")
    if ld and views.get(ld.get("view")) is not None and views[ld["view"]].at is not None:
        v = views[ld["view"]]
        P = v.to_sheet(ld["p"])
        start = (at[0] - 1.5, at[1] - size * 0.35)
        S.line(start, P)
        S.arrow(P, start)


def parts_list_items(doc, tab, views, order, ctx=None, lists=None):
    """the items of the parts list -> [{item, name, qty, keys: bodies, refs, source, columns...}]"""
    pl = tab.get("partsList") or {}
    v = views.get(pl.get("view")) if pl.get("view") else next((x for x in order if x.kind == "base" and not x.error), None)
    if v is None or not v.bodies:
        return []
    if lists is not None:
        def parts_of(sid):
            import agent
            from groma_sdk import part_size, part_volume
            st = ctx.studio(agent.studio_by_id(doc, sid)["features"])

            def facts(pid):
                sh = st.parts[pid]
                return {"id": pid, "defaultName": st.part_default_names.get(pid, pid), "volume": part_volume(sh) if sh.Solids else 0.0,
                        "size": part_size(sh), "info": (getattr(st, "part_info", None) or {}).get(pid)}
            return [facts(pid) for pid in st.part_order]
        out = lists.build(doc, v.spec["source"]["tab"] if v.kind == "base" else root_source(v, views), parts_of)
        here = {k for k, _, _ in v.bodies}
        items = []
        for r in out["rows"]:
            keys = [k for k in r["instances"] if k in here]
            if keys:          # a view of one part of a Part Design lists just that part
                items.append(dict(r, keys=keys, qty=r["qty"] if len(keys) == len(r["instances"]) else len(keys), group=r["ref"], source=""))
        for it in items:
            it["columns"] = out["all_columns"]
        return items
    groups = []
    for key, sh, info in v.bodies:
        g = next((x for x in groups if x["group"] == info["group"]), None)
        if g is None:
            g = {"group": info["group"], "refs": [info["group"]], "name": info["name"], "source": info.get("source", ""), "qty": 0, "keys": []}
            groups.append(g)
        g["qty"] += 1
        g["keys"].append(key)
    for i, g in enumerate(groups):
        g["item"] = i + 1
        g["description"] = g["source"] if g["source"] not in g["name"] else ""
    return groups


def root_source(v, views):
    while v.spec.get("parent") in views:
        v = views[v.spec["parent"]]
    return v.spec["source"]["tab"]


PL_COLS = ["item", "name", "qty", "description"]         # a drawing that says nothing else
PL_HEAD = {"item": "ITEM", "name": "PART", "qty": "QTY", "description": "DESCRIPTION"}


def parts_table_cells(items, pl, lists=None):
    """-> ([{key, w, mid}], rows of text, the heading first). As wide as the title block when the columns fit in that."""
    keys = [k for k in pl.get("cols") or PL_COLS if k in PL_HEAD or items and any(c["key"] == k for c in items[0].get("columns") or [])] or PL_COLS
    names = {c["key"]: c["label"].upper() for c in (items[0].get("columns") or [])} if items else {}
    rows = [[PL_HEAD.get(k) or names[k] for k in keys]]
    rows += [lists.cells(it, keys) if lists is not None else [str(it.get(k, "")) for k in keys] for it in items]
    need = [max(text_width(r[c], 3.0, n == 0) for n, r in enumerate(rows)) + 4.0 for c in range(len(keys))]
    wide = [c for c, k in enumerate(keys) if k not in ("item", "qty", "mass", "totalMass")] or list(range(len(keys)))
    w = [max(x, 14.0) if c not in wide else x for c, x in enumerate(need)]
    spare = 180.0 - sum(w)
    if spare >= 0:
        for c in wide:
            w[c] += spare / len(wide)
    else:             # too much text: the longest cells give way first, headings stay whole; more columns than fit make it wider
        least = [min(w[c], max(24.0, text_width(rows[0][c], 3.0, True) + 4.0)) if c in wide else w[c] for c in range(len(w))]
        cut = max(w)
        while cut > 24.0 and sum(max(min(w[c], cut), least[c]) for c in range(len(w))) > 180.0:
            cut -= 0.5
        w = [max(min(x, cut), least[c]) for c, x in enumerate(w)]
    return [{"key": k, "w": w[c], "mid": k in ("item", "qty")} for c, k in enumerate(keys)], rows


def parts_table(S, cols, rows, corner):
    """ISO style: header row on the title block, items numbered upwards"""
    rh = 7.0
    x1, y1 = corner
    x0 = x1 - sum(c["w"] for c in cols)
    y = y1
    for ri, row in enumerate(rows):
        top = y - rh
        S.poly([(x0, y), (x1, y), (x1, top), (x0, top)], W_THICK if ri == 0 else W_THIN, closed=True)
        x = x0
        for ci, (cell, col) in enumerate(zip(row, cols)):
            if ci:
                S.line((x, y), (x, top), W_THIN)
            txt = str(cell)
            if text_width(txt, 3.0, ri == 0) > col["w"] - 2:
                while txt and text_width(txt + "...", 3.0, ri == 0) > col["w"] - 2:
                    txt = txt[:-1]
                txt = txt.rstrip() + "..."
            S.text((x + (col["w"] / 2 if col["mid"] else 1.5), y - 2.2), txt, 3.0, "middle" if col["mid"] else "start", bold=ri == 0)
            x += col["w"]
        y = top


def corners(sh, frame):
    return [(v_dot(list(q.Point), frame[0]), v_dot(list(q.Point), frame[1])) for q in sh.Vertexes]


def balloon_spot(sh, frame):
    """where a balloon points at a body: its corner nearest to the middle"""
    c = sh.CenterOfGravity if hasattr(sh, "CenterOfGravity") else sh.CenterOfMass
    c = (v_dot(list(c), frame[0]), v_dot(list(c), frame[1]))
    q = min(corners(sh, frame), key=lambda q: dist2(q, c), default=None)
    return q and [round(q[0], 4), round(q[1], 4)]


def body_at(v, p, ctx):
    """the body of a view seen at a point, or None"""
    try:
        return ctx.locked(lambda: ray_pick([(k, sh) for k, sh, _ in v.bodies], v.frame, p))
    except Exception:
        return None


def part_at(v, p, ctx):
    """the part ("group" of Sources.bodies) seen at a point of a view, or None"""
    key = body_at(v, p, ctx)
    return next((info["group"] for k, _, info in v.bodies if k == key), None)


def follow_balloon(bl, v, items, ctx, looks):
    """-> (the balloon where it belongs now, what "Keep it" stores, what is wrong or None). One that knows its part stays on it"""
    old = bl.get("p") or [v.cx, v.cy]
    p, ok = anchors.place(looks.get(bl.get("look")), v.look, old, ON_EDGE / v.scale)
    part, who = bl.get("part"), "Balloon %s" % bl.get("id")
    if not part:
        return dict(bl, p=p), None if ok else {"p": p}, None if ok else who + " lost its place when the model changed. Check where it points, then keep it or make it again"
    row = next((x for x in items if part in x["refs"]), None) or {"refs": [part], "keys": []}
    # a row of the parts list can be one part, several alike, or a whole Part Design ("<tab>", its parts are "<tab>|<part>")
    mine = {k: sh for k, sh, info in v.bodies if k in row["keys"] or info["group"] in row["refs"] or info["group"].split("|")[0] in (part, *row["refs"])}
    if not mine:
        there = part_at(v, p, ctx)
        return dict(bl, p=p, part=None), there and {"p": p, "part": there}, \
            who + " pointed at a part that is gone. " + ("Check where it points, then keep it or delete it" if there else "Delete it or make it again")
    try:
        if ok and (any(dist2(q, p) < 1e-3 for sh in mine.values() for q in corners(sh, v.frame)) or body_at(v, p, ctx) in mine):
            return dict(bl, p=p), None, None
        spots = [q for q in (balloon_spot(sh, v.frame) for sh in mine.values()) if q]
        if spots:
            return dict(bl, p=min(spots, key=lambda q: dist2(q, p))), None, None
    except Exception:       # a body without a middle: where it was
        pass
    return dict(bl, p=p), {"p": p}, who + " lost its place when the model changed. Check where it points, then keep it or make it again"


def draw_balloon(S, bl, v, items, ctx):
    p = bl.get("p") or [v.cx, v.cy]
    item = bl.get("item")
    if not item and bl.get("part"):           # follows its part when the list is put in another order
        item = next((x["item"] for x in items if bl["part"] in x["refs"]), None)
    if not item:
        key = None
        try:
            key = ctx.locked(lambda: ray_pick([(k, sh) for k, sh, _ in v.bodies], v.frame, p))
        except Exception:
            key = None
        it = next((x for x in items if key in x["keys"]), None)
        item = it["item"] if it else "?"
    P = v.to_sheet(p)
    T = v.to_sheet(bl.get("t") or (p[0] + 10 / v.scale, p[1] + 10 / v.scale))
    r = 4.5
    dx, dy = P[0] - T[0], P[1] - T[1]
    n = math.hypot(dx, dy) or 1.0
    if n > r:
        S.line((T[0] + dx / n * r, T[1] + dy / n * r), P)
        S.circle(P, 0.6, W_THIN, fill=True)
    S.circle(T, r, W_THIN)
    S.text((T[0], T[1] + 1.25), str(item), 3.5, "middle")


def title_block(S, tb, tab, doc, sc, size, angle, today):
    S.owner = "tb"
    x0, y0, x1, y1 = tb
    t = tab.get("title") or {}
    S.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], W_BORDER, closed=True)
    # rows (from the top): 10 | 10 | 20 (title + number)
    r1, r2 = y0 + 10, y0 + 20
    S.line((x0, r1), (x1, r1))
    S.line((x0, r2), (x1, r2), W_THICK)
    cw = (x1 - x0) / 6.0
    for i in range(1, 6):
        S.line((x0 + cw * i, y0), (x0 + cw * i, r2))
    # bottom: title | drawing number | rev | sheet
    xa, xb, xc = x0 + 100, x0 + 150, x0 + 165
    S.line((xa, r2), (xa, y1))
    S.line((xb, r2), (xb, y1))
    S.line((xc, r2), (xc, y1))

    def field(x, y, label, value, w, size=3.0, bold=False):
        S.text((x + 1.2, y + 2.6), label, 1.8)
        val = str(value or "")
        while val and text_width(val, size, bold) > w - 2.4:
            val = val[:-1]
        S.text((x + 1.2, y + 7.6 if size <= 3.5 else y + 13.5), val, size, "start", bold=bold)

    date = t.get("date") or (today or time.strftime("%Y-%m-%d"))
    row1 = [("DRAWN BY", t.get("author", "")), ("CHECKED", t.get("checked", "")), ("DATE", date),
            ("MATERIAL", t.get("material", "")), ("FINISH", t.get("finish", "")), ("GENERAL TOLERANCE", t.get("tolerance", "ISO 2768-m"))]
    row2 = [("COMPANY", t.get("company", "")), ("SCALE", fmt_scale(sc)), ("SIZE", size), ("UNITS", "mm"),
            ("PROJECTION", ""), ("WEIGHT", t.get("weight", ""))]
    for i, (lab, val) in enumerate(row1):
        field(x0 + cw * i, y0, lab, val, cw)
    for i, (lab, val) in enumerate(row2):
        field(x0 + cw * i, r1, lab, val, cw)
    # projection symbol in its cell
    sx, sy = x0 + cw * 4 + cw / 2, r1 + 6.2
    proj_symbol(S, (sx, sy), angle)
    field(x0, r2, "TITLE", t.get("title") or tab.get("name") or "", 100, 5.0, True)
    field(xa, r2, "DRAWING NO.", t.get("number", ""), 50, 3.5, True)
    field(xb, r2, "REV", t.get("revision", ""), 15, 3.5)
    field(xc, r2, "SHEET", t.get("sheet", "1 / 1"), 15, 3.5)


def proj_symbol(S, c, angle):
    """first/third angle symbol: a truncated cone seen from the side, and seen from its small end"""
    h = 3.2
    cx, cy = c
    if angle == "third":      # end view on the left, cone on the right with its small end towards it
        circ, x_small, x_big = cx - 6.0, cx - 1.0, cx + 8.0
    else:                     # end view on the right, the cone's small end away from it
        circ, x_small, x_big = cx + 6.5, cx - 7.5, cx + 1.5
    S.poly([(x_small, cy - h * 0.55), (x_big, cy - h), (x_big, cy + h), (x_small, cy + h * 0.55)], W_THIN, closed=True)
    S.line((min(x_small, circ - h) - 1.5, cy), (max(x_big, circ + h) + 1.5, cy), W_THIN, "center")
    S.circle((circ, cy), h, W_THIN)
    S.circle((circ, cy), h * 0.55, W_THIN)


# ---------------------------------------------------------------------------------------------------- output
def _f(x):
    return ("%.3f" % x).rstrip("0").rstrip(".")


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def to_svg(r, interactive=False):
    W, H = r["W"], r["H"]
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%smm" height="%smm" viewBox="0 0 %s %s" '
           'font-family="Helvetica, Arial, sans-serif" stroke-linecap="round" stroke-linejoin="round">' % (_f(W), _f(H), _f(W), _f(H))]
    cur = None
    for p in r["prims"]:
        if p["o"] != cur:
            if cur is not None:
                out.append("</g>")
            cur = p["o"]
            out.append('<g data-k="%s">' % _esc(cur) if interactive else "<g>")
        col = "#c62828" if p.get("err") else "#000"
        t = p["t"]
        if t == "rect":
            out.append('<rect class="paper" x="0" y="0" width="%s" height="%s" fill="#fff"/>' % (_f(W), _f(H)))
        elif t == "pl":
            dash = DASH.get(p.get("s") or "")
            d = "M" + " L".join("%s %s" % (_f(q[0]), _f(q[1])) for q in p["p"]) + (" Z" if p.get("z") else "")
            out.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s"%s/>' % (
                d, col, _f(p["w"]), (' stroke-dasharray="%s"' % " ".join(_f(x) for x in dash)) if dash else ""))
        elif t == "fill":
            out.append('<path d="M%s Z" fill="%s" stroke="none"/>' % (" L".join("%s %s" % (_f(q[0]), _f(q[1])) for q in p["p"]), col))
        elif t == "circle":
            dash = DASH.get(p.get("s") or "")
            out.append('<circle cx="%s" cy="%s" r="%s" fill="%s" stroke="%s" stroke-width="%s"%s/>' % (
                _f(p["c"][0]), _f(p["c"][1]), _f(p["r"]), col if p.get("f") else "none", col, _f(p["w"]),
                (' stroke-dasharray="%s"' % " ".join(_f(x) for x in dash)) if dash else ""))
        elif t == "text":
            anchor = {"start": "start", "middle": "middle", "end": "end"}[p["a"]]
            tr = ' transform="rotate(%s %s %s)"' % (_f(p["r"]), _f(p["at"][0]), _f(p["at"][1])) if p.get("r") else ""
            out.append('<text x="%s" y="%s" font-size="%s" text-anchor="%s"%s fill="%s"%s>%s</text>' % (
                _f(p["at"][0]), _f(p["at"][1]), _f(p["h"]), anchor, ' font-weight="bold"' if p.get("b") else "", col, tr, _esc(p["v"])))
    if cur is not None:
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(out)


def _pdf_str(s):
    b = str(s).encode("cp1252", "replace")
    return "(" + b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)").decode("latin-1") + ")"


def to_pdf(r, title="Drawing"):
    W, H = r["W"], r["H"]
    k = 72.0 / 25.4
    ops = ["1 J 1 j", "%s 0 0 %s 0 %s cm" % (_f(k), _f(-k), _f(H * k))]     # mm, y down, origin top-left

    def stroke_style(p):
        dash = DASH.get(p.get("s") or "")
        ops.append("%s w [%s] 0 d" % (_f(p["w"]), " ".join(_f(x) for x in dash) if dash else ""))
        ops.append("0.776 0.157 0.157 RG 0.776 0.157 0.157 rg" if p.get("err") else "0 G 0 g")

    for p in r["prims"]:
        t = p["t"]
        if t == "rect":
            continue
        if t == "pl":
            stroke_style(p)
            q = p["p"]
            ops.append("%s %s m " % (_f(q[0][0]), _f(q[0][1])) + " ".join("%s %s l" % (_f(x), _f(y)) for x, y in q[1:]) + (" h S" if p.get("z") else " S"))
        elif t == "fill":
            ops.append("0.776 0.157 0.157 rg" if p.get("err") else "0 g")
            q = p["p"]
            ops.append("%s %s m " % (_f(q[0][0]), _f(q[0][1])) + " ".join("%s %s l" % (_f(x), _f(y)) for x, y in q[1:]) + " h f")
        elif t == "circle":
            stroke_style(p)
            cx, cy, rr = p["c"][0], p["c"][1], p["r"]
            c = 0.5523 * rr
            seg = ["%s %s m" % (_f(cx + rr), _f(cy)),
                   "%s %s %s %s %s %s c" % (_f(cx + rr), _f(cy + c), _f(cx + c), _f(cy + rr), _f(cx), _f(cy + rr)),
                   "%s %s %s %s %s %s c" % (_f(cx - c), _f(cy + rr), _f(cx - rr), _f(cy + c), _f(cx - rr), _f(cy)),
                   "%s %s %s %s %s %s c" % (_f(cx - rr), _f(cy - c), _f(cx - c), _f(cy - rr), _f(cx), _f(cy - rr)),
                   "%s %s %s %s %s %s c" % (_f(cx + c), _f(cy - rr), _f(cx + rr), _f(cy - c), _f(cx + rr), _f(cy))]
            ops.append(" ".join(seg) + (" b" if p.get("f") else " S"))
        elif t == "text":
            ops.append("0.776 0.157 0.157 rg" if p.get("err") else "0 g")
            h = p["h"]
            w = text_width(p["v"], h, p.get("b"))
            dx = {"start": 0, "middle": -w / 2, "end": -w}[p["a"]]
            a = math.radians(p.get("r") or 0)
            ca, sa = math.cos(a), math.sin(a)
            x0 = p["at"][0] + dx * ca
            y0 = p["at"][1] + dx * sa
            # text matrix: x along (ca, sa), y up on paper = (sa, -ca) in our y-down space
            ops.append("BT /%s %s Tf %s %s %s %s %s %s Tm %s Tj ET" % (
                "F2" if p.get("b") else "F1", _f(h), _f(ca), _f(sa), _f(sa), _f(-ca), _f(x0), _f(y0), _pdf_str(p["v"])))
    content = zlib.compress("\n".join(ops).encode("latin-1"))
    objs = []
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] /Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> /Contents 4 0 R >>"
                 % (_f(W * k), _f(H * k))).encode())
    objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(content) + content + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    objs.append(("<< /Title %s /Creator (GromaCAD) /Producer (GromaCAD) >>" % _pdf_str(title)).encode("latin-1"))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offs = []
    for i, o in enumerate(objs):
        offs.append(len(out))
        out += b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, len(objs), xref)
    return bytes(out)


def to_dxf(r):
    """AutoCAD R12 ASCII DXF, mm, y up. Layers: VISIBLE, HIDDEN, THIN, CENTER, TEXT, BORDER."""
    H = r["H"]
    L = []

    def g(code, val):
        L.append(str(code))
        L.append(str(val))

    def layer_of(p):
        o = p.get("o", "")
        if p["t"] == "text":
            return "TEXT"
        if o in ("frame", "tb", "pl"):
            return "BORDER"
        if o.startswith(("d:", "b:", "n:")):
            return "DIMENSIONS"
        s = p.get("s")
        if s == "hidden":
            return "HIDDEN"
        if s in ("center", "phantom"):
            return "CENTER"
        return "VISIBLE" if p.get("w", 0) >= W_THICK - 1e-9 else "THIN"

    g(0, "SECTION"); g(2, "HEADER")
    g(9, "$ACADVER"); g(1, "AC1009")
    g(9, "$INSUNITS"); g(70, 4)
    g(9, "$LTSCALE"); g(40, 1.0)
    g(9, "$EXTMIN"); g(10, 0.0); g(20, 0.0)
    g(9, "$EXTMAX"); g(10, r["W"]); g(20, H)
    g(0, "ENDSEC")
    g(0, "SECTION"); g(2, "TABLES")
    g(0, "TABLE"); g(2, "LTYPE"); g(70, 3)
    for name, desc, pat in (("CONTINUOUS", "Solid line", []), ("HIDDEN", "Hidden __ __ __", [2.5, -1.0]),
                            ("CENTER", "Center ____ _ ____", [8.0, -1.5, 1.0, -1.5])):
        g(0, "LTYPE"); g(2, name); g(70, 0); g(3, desc); g(72, 65); g(73, len(pat)); g(40, sum(abs(x) for x in pat))
        for x in pat:
            g(49, x)
    g(0, "ENDTAB")
    layers = [("VISIBLE", 7, "CONTINUOUS"), ("THIN", 8, "CONTINUOUS"), ("HIDDEN", 8, "HIDDEN"), ("CENTER", 1, "CENTER"),
              ("DIMENSIONS", 3, "CONTINUOUS"), ("TEXT", 7, "CONTINUOUS"), ("BORDER", 7, "CONTINUOUS")]
    g(0, "TABLE"); g(2, "LAYER"); g(70, len(layers))
    for name, col, lt in layers:
        g(0, "LAYER"); g(2, name); g(70, 0); g(62, col); g(6, lt)
    g(0, "ENDTAB")
    g(0, "TABLE"); g(2, "STYLE"); g(70, 1)
    g(0, "STYLE"); g(2, "STANDARD"); g(70, 0); g(40, 0.0); g(41, 1.0); g(50, 0.0); g(71, 0); g(42, 2.5); g(3, "arial.ttf"); g(4, "")
    g(0, "ENDTAB")
    g(0, "ENDSEC")
    g(0, "SECTION"); g(2, "ENTITIES")

    def Y(y):
        return H - y

    for p in r["prims"]:
        t = p["t"]
        if t == "rect":
            continue
        ly = layer_of(p)
        if t == "pl":
            q = p["p"]
            if len(q) == 2 and not p.get("z"):
                g(0, "LINE"); g(8, ly)
                g(10, _f(q[0][0])); g(20, _f(Y(q[0][1]))); g(30, 0)
                g(11, _f(q[1][0])); g(21, _f(Y(q[1][1]))); g(31, 0)
            else:
                g(0, "POLYLINE"); g(8, ly); g(66, 1); g(10, 0); g(20, 0); g(30, 0); g(70, 1 if p.get("z") else 0)
                for x, y in q:
                    g(0, "VERTEX"); g(8, ly); g(10, _f(x)); g(20, _f(Y(y))); g(30, 0)
                g(0, "SEQEND"); g(8, ly)
        elif t == "fill":
            q = p["p"]
            if len(q) in (3, 4):
                q4 = list(q) + ([q[-1]] if len(q) == 3 else [])
                g(0, "SOLID"); g(8, ly)
                order = [q4[0], q4[1], q4[3], q4[2]]       # SOLID's odd vertex order
                for i, (x, y) in enumerate(order):
                    g(10 + i, _f(x)); g(20 + i, _f(Y(y))); g(30 + i, 0)
        elif t == "circle":
            g(0, "CIRCLE"); g(8, ly); g(10, _f(p["c"][0])); g(20, _f(Y(p["c"][1]))); g(30, 0); g(40, _f(p["r"]))
        elif t == "text":
            just = {"start": 0, "middle": 1, "end": 2}[p["a"]]
            x, y = p["at"][0], Y(p["at"][1])
            g(0, "TEXT"); g(8, ly); g(10, _f(x)); g(20, _f(y)); g(30, 0); g(40, _f(p["h"] * 0.72 / 0.72)); g(1, str(p["v"]).replace("Ø", "%%c").replace("±", "%%p").replace("°", "%%d"))
            if p.get("r"):
                g(50, _f(-p["r"]))
            if just:
                g(72, just); g(11, _f(x)); g(21, _f(y)); g(31, 0)
    g(0, "ENDSEC")
    g(0, "EOF")
    return ("\n".join(L) + "\n").encode("cp1252", "replace")
