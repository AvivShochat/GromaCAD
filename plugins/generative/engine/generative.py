"""Groma Generative Part: topology optimisation of a region, with a smooth organic result.

Input (from a Generative Part tab): the tab's own feature list (parts made there or derived from other tabs),
a role per part (design space / keep / avoid / ignore), supports and loads picked on faces, a material and how
much of the design space may be filled. Pipeline:

  1. voxelise the parts on a structured grid (ray parity on their tessellation)
  2. SIMP topology optimisation (engine/topopt.py: multigrid-preconditioned CG, optimality criteria)
  3. smooth surface: cubic resampling of the density field, marching tetrahedra, Taubin smoothing
  4. stress check of the smoothed shape with Gmsh + CalculiX (the Simulation tab's solver), when available

The result is a mesh body (not an editable feature list). The density field is kept on disk so the surface
can be re-extracted at another threshold without solving again.
Units: mm, N, MPa.
"""
import json
import math
import os
import time

import numpy as np
from scipy import ndimage

import sim
from usererror import UserError

from . import topopt

RESOLUTION = {"coarse": 15000, "medium": 40000, "fine": 100000}
ROLES = ("design", "keep", "avoid", "off")
FIELD_DIR = None      # set by server.py: where density fields are stored


# --------------------------------------------------------------------------- voxelisation
def shape_tris(shape, h):
    """Closed triangle soup of a shape, fine enough for a grid of spacing h."""
    tol = max(0.01, min(h * 0.15, shape.BoundBox.DiagonalLength * 0.002))
    pts, tris = shape.tessellate(tol)
    if not tris:
        return np.zeros((0, 3, 3))
    P = np.array([[p.x, p.y, p.z] for p in pts])
    return P[np.array(tris, dtype=np.int64)]


def inside_grid(T, xs, ys, zs):
    """bool (len(xs), len(ys), len(zs)): grid points inside the closed triangle soup T (m, 3, 3).
    Counts crossings of a +z ray from every (x, y) column with the triangles (parity)."""
    nx, ny, nz = len(xs), len(ys), len(zs)
    out = np.zeros((nx, ny, nz), bool)
    if not len(T) or not nx or not ny or not nz:
        return out
    # nudge the columns off any vertex or edge of the tessellation
    xs = np.asarray(xs) + 1.234567e-6 * (xs[1] - xs[0] if nx > 1 else 1.0)
    ys = np.asarray(ys) + 2.345678e-6 * (ys[1] - ys[0] if ny > 1 else 1.0)
    x0, dx = xs[0], (xs[1] - xs[0]) if nx > 1 else 1.0
    y0, dy = ys[0], (ys[1] - ys[0]) if ny > 1 else 1.0
    A, B, C = T[:, 0], T[:, 1], T[:, 2]
    det = (B[:, 0] - A[:, 0]) * (C[:, 1] - A[:, 1]) - (C[:, 0] - A[:, 0]) * (B[:, 1] - A[:, 1])
    ok = np.abs(det) > 1e-14
    A, B, C, det = A[ok], B[ok], C[ok], det[ok]
    lo = np.minimum(np.minimum(A, B), C)
    hi = np.maximum(np.maximum(A, B), C)
    i0 = np.clip(np.ceil((lo[:, 0] - x0) / dx).astype(np.int64), 0, nx)
    i1 = np.clip(np.floor((hi[:, 0] - x0) / dx).astype(np.int64) + 1, 0, nx)
    j0 = np.clip(np.ceil((lo[:, 1] - y0) / dy).astype(np.int64), 0, ny)
    j1 = np.clip(np.floor((hi[:, 1] - y0) / dy).astype(np.int64) + 1, 0, ny)
    ni, nj = np.maximum(i1 - i0, 0), np.maximum(j1 - j0, 0)
    cnt = ni * nj
    keep = cnt > 0
    if not keep.any():
        return out
    A, B, C, det, i0, j0, ni, nj, cnt = (v[keep] for v in (A, B, C, det, i0, j0, ni, nj, cnt))
    crossings = np.zeros((nx, ny, nz + 1), np.int32)
    # process in chunks to bound memory
    start = 0
    csum = np.cumsum(cnt)
    while start < len(cnt):
        base = csum[start - 1] if start else 0
        stop = int(np.searchsorted(csum, base + 4_000_000, side="right"))
        stop = max(stop, start + 1)
        sl = slice(start, stop)
        c = cnt[sl]
        t = np.repeat(np.arange(start, stop), c)
        k = np.arange(c.sum()) - np.repeat(np.cumsum(c) - c, c)
        ii = i0[t] + k // nj[t]
        jj = j0[t] + k % nj[t]
        px, py = xs[ii], ys[jj]
        a, b, cc, d = A[t], B[t], C[t], det[t]
        l1 = ((b[:, 0] - px) * (cc[:, 1] - py) - (cc[:, 0] - px) * (b[:, 1] - py)) / d
        l2 = ((cc[:, 0] - px) * (a[:, 1] - py) - (a[:, 0] - px) * (cc[:, 1] - py)) / d
        l3 = 1.0 - l1 - l2
        hit = (l1 >= 0) & (l2 >= 0) & (l3 >= 0)
        z = l1 * a[:, 2] + l2 * b[:, 2] + l3 * cc[:, 2]
        kz = np.searchsorted(zs, z[hit], side="right")      # points above this crossing
        np.add.at(crossings, (ii[hit], jj[hit], kz), 1)
        start = stop
    par = np.cumsum(crossings, axis=2)[:, :, :nz] % 2 == 1
    return par


def classify(shapes, xs, ys, zs, h):
    # a lattice point that lies exactly on a face (a box face at a round coordinate) would be in or out at
    # random along that face, leaving pinholes in the skin: nudge the points by a tiny odd offset so a whole
    # layer falls on the same side
    xs, ys, zs = (np.asarray(a, float) + f * h for a, f in zip((xs, ys, zs), (1.37e-3, 2.71e-3, 1.93e-3)))
    m = np.zeros((len(xs), len(ys), len(zs)), bool)
    for s in shapes:
        for sol in (s.Solids or [s]):
            m |= inside_grid(shape_tris(sol, h), xs, ys, zs)
    return m


def clear_faces(st, req, roles, h):
    """Faces of Keep parts that must stay bare: the Clear face picks, plus (unless switched off) the faces that
    carry a support or a load. Material may not grow past them; the returned shapes are treated like Avoid parts.
    A flat face is swept outward into a prism (so it stays flat), a round face (a boss, a shaft seat, a ball)
    gets a skin a few elements thick laid over it (so it stays round), h is the element size."""
    import FreeCAD
    import Part
    out = []
    auto = req.get("clearLoadFaces", req.get("flatLoadFaces", True)) is not False
    for L in req.get("loads") or []:
        typ = L.get("type")
        if typ == "gravity" or (typ not in CLEAR and not auto):
            continue
        for ref in L.get("faces") or []:
            if roles.get(ref.get("part")) != "keep":
                continue
            try:
                f = st.resolve_face(ref)
                u0, u1, v0, v1 = f.ParameterRange
                um, vm = (u0 + u1) / 2, (v0 + v1) / 2
                n = f.normalAt(um, vm)
                if "Plane" in f.Surface.TypeId:
                    b = st.parts[ref["part"]].BoundBox
                    reach = 4.0 * max(b.DiagonalLength, 1.0) + 1000.0
                    # the outline only: bolt holes in the face would leave columns where stray bits can grow
                    out.append(Part.Face(f.OuterWire).extrude(FreeCAD.Vector(n.x, n.y, n.z) * reach))
                    continue
                skin = clear_skin(f, um, vm, n, h)
                if skin is not None:
                    out.append(skin)
            except Exception:
                continue
    return out


def clear_skin(f, um, vm, n, h):
    """A solid skin over a curved face, on the side its normal points to (out of the part). Convex faces get a
    skin about 3 elements thick; a concave one (a hole) is filled up to near its axis."""
    surf = f.Surface
    p = f.valueAt(um, vm)
    r = None
    radial = None
    if hasattr(surf, "Radius") and hasattr(surf, "Center"):
        c = surf.Center
        d = p - c
        if hasattr(surf, "Axis") and "Sphere" not in surf.TypeId:
            a = surf.Axis
            d = d - a * d.dot(a)
        r, radial = float(surf.Radius), d
    D = max(3.0 * h, min(0.5 * r, 8.0 * h)) if r else 3.0 * h
    if radial is not None and radial.Length > 1e-9 and n.dot(radial) < 0:
        D = 0.9 * r                                # concave: the normal points to the axis
    import Part
    for k in (1.0, 0.6, 0.35):
        try:
            try:
                sk = f.makeOffsetShape(D * k, 1e-3, fill=True)
            except Exception:                      # a closed face (a whole ball) has no edges to fill between
                o = f.makeOffsetShape(D * k, 1e-3)
                a, b = Part.Solid(Part.Shell(o.Faces)), Part.Solid(Part.Shell([f]))
                sk = a.cut(b) if a.Volume >= b.Volume else b.cut(a)
            if sk.Volume < 0:                      # a face near a pole can come out inside out
                sk.reverse()
            if sk.Volume > 1e-6 and sk.isValid():
                return sk
        except Exception:
            continue
    return None


def hole_cylinders(shape):
    """Concave cylindrical faces (holes) of a part: [(centre, axis, radius, t0, t1)] along the axis."""
    out = []
    for f in shape.Faces:
        try:
            s = f.Surface
            if "Cylinder" not in s.TypeId:
                continue
            ax = s.Axis
            ax = np.array([ax.x, ax.y, ax.z]); ax /= np.linalg.norm(ax)
            c0 = np.array([s.Center.x, s.Center.y, s.Center.z])
            u0, u1, v0, v1 = f.ParameterRange
            p = f.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
            n = f.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
            p = np.array([p.x, p.y, p.z]); n = np.array([n.x, n.y, n.z])
            radial = (p - c0) - ((p - c0) @ ax) * ax
            if radial @ n >= 0:          # normal points away from the axis: a boss, not a hole
                continue
            pts = np.array([[v.X, v.Y, v.Z] for v in f.Vertexes] or [p])
            ts = (pts - c0) @ ax
            out.append((c0, ax, float(s.Radius), float(ts.min()), float(ts.max())))
        except Exception:
            continue
    return out


def in_cylinders(cyls, X, Y, Z, margin):
    m = np.zeros(X.shape, bool)
    for c0, ax, r, t0, t1 in cyls:
        dX, dY, dZ = X - c0[0], Y - c0[1], Z - c0[2]
        t = dX * ax[0] + dY * ax[1] + dZ * ax[2]
        d2 = dX ** 2 + dY ** 2 + dZ ** 2 - t ** 2
        m |= (d2 < (r * 0.98) ** 2) & (t > t0 - margin) & (t < t1 + margin)
    return m


# --------------------------------------------------------------------------- faces -> samples
def face_samples(face, spacing):
    """Points on a face with their area weights and outward normals: [(p, w, n)] as arrays."""
    pts, tris = face.tessellate(max(0.01, spacing * 0.2))
    if not tris:
        return np.zeros((0, 3)), np.zeros(0), np.zeros((0, 3))
    P = np.array([[p.x, p.y, p.z] for p in pts])
    T = P[np.array(tris)]
    out_p, out_w, out_n = [], [], []
    rev = face.Orientation == "Reversed"
    for a, b, c in T:
        cr = np.cross(b - a, c - a)
        A = 0.5 * np.linalg.norm(cr)
        if A <= 0:
            continue
        L = max(np.linalg.norm(b - a), np.linalg.norm(c - b), np.linalg.norm(a - c))
        k = max(1, int(math.ceil(L / spacing)))
        nrm = cr / (2 * A)
        # barycentric lattice of (k+1)(k+2)/2 points with equal weights
        ps = []
        for i in range(k + 1):
            for j in range(k + 1 - i):
                ps.append(a + (b - a) * (i + 1 / 3) / (k + 1) + (c - a) * (j + 1 / 3) / (k + 1))
        ps = np.array(ps)
        out_p.append(ps); out_w.append(np.full(len(ps), A / len(ps))); out_n.append(np.repeat(nrm[None], len(ps), 0))
    P, W, N = np.concatenate(out_p), np.concatenate(out_w), np.concatenate(out_n)
    # make normals point out of the solid: compare with the face's own normal
    try:
        u0, u1, v0, v1 = face.ParameterRange
        fn = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        fn = np.array([fn.x, fn.y, fn.z])
        if (N.mean(0) @ fn) < 0:
            N = -N
    except Exception:
        if rev:
            N = -N
    return P, W, N


CLEAR = ("clear", "flat")                       # "flat" is the old name of Clear face
AXES = {"x": [1, 0, 0], "y": [0, 1, 0], "z": [0, 0, 1], "-x": [-1, 0, 0], "-y": [0, -1, 0], "-z": [0, 0, -1],
        "+x": [1, 0, 0], "+y": [0, 1, 0], "+z": [0, 0, 1]}


def load_vectors(L, N):
    """Per-sample unit direction of a force/pressure load."""
    d = L.get("direction", "normal")
    if L.get("type") == "pressure" or d in (None, "normal"):
        return -N
    if d == "-normal":
        return N
    v = np.array(d if isinstance(d, (list, tuple)) else AXES.get(str(d).lower(), [0, 0, -1]), float)
    v /= np.linalg.norm(v) or 1.0
    return np.repeat(v[None], len(N), 0)


# --------------------------------------------------------------------------- the job
def material(req):
    m = sim.material_of(req.get("material") or "PLA", req.get("customMaterial") if str(req.get("material")).upper() == "CUSTOM" else None)
    return m


def setup(job, engine, req):
    """Parts, roles, grid, element classes, supports and loads. Returns a dict for the optimiser."""
    import FreeCAD  # noqa: F401
    with sim.engine_lock(req):
        st = engine.Studio(req.get("features", [])).run()
    roles = req.get("roles") or {}
    parts = {pid: s for pid, s in st.parts.items()}
    by = {r: [parts[p] for p in parts if (roles.get(p) or "design") == r] for r in ROLES}
    names = req.get("partNames") or {}
    job.say("Parts: " + (", ".join("%s (%s)" % (names.get(p) or st.part_default_names.get(p, p), roles.get(p) or "design") for p in parts) or "none"))
    if st.errors:
        job.say("Feature errors: %s" % "; ".join("%s" % v for v in list(st.errors.values())[:3]))
    if not by["design"] and not by["keep"]:
        raise UserError("Mark at least one part as Design space or Keep")

    # --- the box we work in
    def bbox(shapes):
        lo = np.array([1e18] * 3); hi = -lo
        for s in shapes:
            b = s.BoundBox
            lo = np.minimum(lo, [b.XMin, b.YMin, b.ZMin]); hi = np.maximum(hi, [b.XMax, b.YMax, b.ZMax])
        return lo, hi
    explicit = bool(by["design"])
    if explicit:
        lo, hi = bbox(by["design"] + by["keep"])
    else:
        lo, hi = bbox(by["keep"])
        pad = 0.15 * max(hi - lo)
        lo, hi = lo - pad, hi + pad
    size = hi - lo
    vol_box = float(np.prod(np.maximum(size, 1e-6)))
    target = RESOLUTION.get(req.get("resolution") or "medium", 40000)
    if req.get("elements"):
        target = int(req["elements"])
    # how much of the box is design space: first a coarse look
    frac = 1.0
    if explicit:
        h0 = (vol_box / 6000.0) ** (1 / 3)
        xs0, ys0, zs0 = (lo[d] + (np.arange(max(1, int(size[d] / h0))) + 0.5) * h0 for d in range(3))
        m0 = classify(by["design"] + by["keep"], xs0, ys0, zs0, h0)
        frac = max(0.02, m0.mean())
    h = (vol_box * frac / target) ** (1 / 3)
    if req.get("elementSize"):
        h = float(req["elementSize"])
    n = [max(4, int(math.ceil(size[d] / h))) for d in range(3)]
    n = [v + (-v) % 8 for v in n]                       # multigrid wants multiples of 8
    # put the low faces of the parts on cell faces (not through cell centres), spare cells split both sides
    spare = np.floor((np.array(n) * h - size) / (2 * h))
    origin = lo - spare * h
    job.live.update(grid="%d × %d × %d" % tuple(n), element_size=round(h, 3))
    job.step("Grid %d × %d × %d, element %.2f mm" % (n[0], n[1], n[2], h), 0.04)
    xs, ys, zs = (origin[d] + (np.arange(n[d]) + 0.5) * h for d in range(3))
    clears = clear_faces(st, req, roles, h)
    if clears:
        job.say("%d face%s of Keep parts kept clear" % (len(clears), "" if len(clears) == 1 else "s"))

    # --- element classes
    job.step("Placing the parts on the grid", 0.05)
    keep = classify(by["keep"], xs, ys, zs, h) if by["keep"] else np.zeros(n, bool)
    if explicit:
        design = classify(by["design"], xs, ys, zs, h)
    else:
        design = np.ones(n, bool)
    avoid = classify(by["avoid"], xs, ys, zs, h) if by["avoid"] else np.zeros(n, bool)
    if clears:
        # one more element all round, so material can't reach a clear face by an element edge at its rim
        # (it would hang on by a hinge that the smooth surface then cuts)
        cm = ndimage.binary_dilation(classify(clears, xs, ys, zs, h), structure=np.ones((3, 3, 3), bool))
        avoid |= cm & ~keep
        by["avoid"] = by["avoid"] + clears
    holes = []
    if req.get("keepHolesOpen", True):
        for s in by["keep"]:
            holes += hole_cylinders(s)
        if holes:
            X, Y, Z = np.meshgrid(xs, ys, zs, indexing="ij")
            hm = in_cylinders(holes, X, Y, Z, 2 * h)
            avoid |= hm & ~keep
    design &= ~keep & ~avoid
    if not design.any():
        raise UserError("The design space is empty on the grid (is it inside a Keep or Avoid part, or too thin?)")
    job.live.update(elements=int(design.sum() + keep.sum()))

    # --- supports and loads on grid nodes
    grid = topopt.Grid(*n)
    active = (design | keep).ravel(order="F")
    node_used = np.zeros(grid.nn, bool)
    node_used[grid.enodes[active].ravel()] = True
    nodes = grid.node_xyz(origin, h)
    from scipy.spatial import cKDTree
    tree = cKDTree(nodes[node_used])
    used_ids = np.flatnonzero(node_used)
    tol = 0.75 * h
    fixed = set()
    F = np.zeros(grid.ndof)
    mat = material(req)
    gravity = None
    faces_out = []
    for L in req.get("loads") or []:
        typ = L.get("type")
        if typ in CLEAR:
            continue
        if typ == "gravity":
            gravity = (float(L.get("value", 1.0)), np.array(AXES.get(str(L.get("direction", "-z")).lower(), [0, 0, -1]), float))
            continue
        P, W, Nn = [], [], []
        for ref in L.get("faces") or []:
            try:
                face = st.resolve_face(ref)
            except Exception:
                raise UserError("%s: a face it uses no longer exists" % (L.get("name") or typ.capitalize()))
            p, w, nn = face_samples(face, h / 3)
            P.append(p); W.append(w); Nn.append(nn)
            faces_out.append({"load": L.get("id"), "c": ref.get("c")})
        if not P:
            continue
        P, W, Nn = np.concatenate(P), np.concatenate(W), np.concatenate(Nn)
        d, idx = tree.query(P, distance_upper_bound=tol)
        ok = np.isfinite(d)
        if not ok.any():
            raise UserError("%s is not on any material (put it on a Keep part or the design space)" % (L.get("name") or typ.capitalize()))
        nid = used_ids[idx[ok]]
        if typ == "fixed":
            # every material node near the face
            near = tree.query_ball_point(P, tol)
            for lst in near:
                fixed.update(used_ids[lst].tolist())
            continue
        val = float(L.get("value", 0))
        dirs = load_vectors(L, Nn)[ok]
        w = W[ok]
        if typ == "pressure":
            f = dirs * (val * w)[:, None]
        else:
            f = dirs * (val * w / w.sum())[:, None]
        for c in range(3):
            np.add.at(F, 3 * nid + c, f[:, c])
    if not fixed:
        raise UserError("Add a Fixed support")
    fixed = np.array(sorted(fixed))
    fixed_dofs = (3 * fixed[:, None] + np.arange(3)).ravel()
    body = None
    if gravity:
        g, dv = gravity
        fe = mat["rho"] * 1e-9 * h ** 3 * 9810.0 * g / 8.0      # N per node of a dense element
        body = np.tile(dv * fe, 8)[None, :].repeat(grid.nel, 0)
    if not np.any(F) and body is None:
        raise UserError("Add a Force, Pressure or Gravity")
    return dict(st=st, grid=grid, h=h, origin=origin, n=n, design=design, keep=keep, avoid=avoid, F=F, fixed_dofs=fixed_dofs,
                body=body, mat=mat, by=by, holes=holes, explicit=explicit, names=names, fixed_nodes=fixed)


def target_fraction(req, S):
    mat = S["mat"]
    h = S["h"]
    vd = float(S["design"].sum()) * h ** 3
    vk = float(S["keep"].sum()) * h ** 3
    if req.get("targetMode") == "mass" and req.get("targetMass"):
        m = float(req["targetMass"])                          # grams
        v = m / (mat["rho"] * 1e-3)                           # mm³ (rho g/cm³ = 1e-3 g/mm³)
        f = (v - vk) / max(vd, 1e-9)
    else:
        f = float(req.get("volumeFraction", 30)) / 100.0
    return max(0.03, min(0.9, f)), vd, vk


def drop_pieces(V, T, min_piece):
    """Remove loose pieces smaller than min_piece x the volume of the biggest (1.0: keep only the biggest)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]]])
    k, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(V), len(V))), directed=False)
    if k <= 1:
        return V, T
    P = V[T]
    tl = lab[T[:, 0]]
    vol = np.abs(np.bincount(tl, weights=np.einsum("ij,ij->i", P[:, 0], np.cross(P[:, 1], P[:, 2])) / 6.0, minlength=k))
    ok = vol >= min_piece * vol.max() * 0.999
    T = T[ok[tl]]
    used = np.unique(T)
    remap = np.full(len(V), -1)
    remap[used] = np.arange(len(used))
    return V[used], remap[T]


def surface(x, S, level=0.5, step_div=2.0, smooth=10, max_tris=400000, blur=0.5, min_piece=0.05):
    """Smooth mesh of the density field, with Keep parts forced solid and Avoid parts forced empty at the
    finer lattice, so their boundaries stay where they were modelled."""
    h, origin = S["h"], S["origin"]
    for div in (step_div, step_div / 1.4, step_div / 2):
        step = h / div
        Fd, lo, axes = topopt.resample(x, origin, h, step)
        # a light blur (about half an element) irons out the element-sized lumps the cubic resample keeps;
        # members are at least a few elements thick (the density filter), so none of them disappear
        if blur > 0:
            Fd = ndimage.gaussian_filter(Fd, blur * h / step, mode="constant")
        # force Keep / Avoid on the fine lattice
        if S.get("by"):
            ks = S["by"]["keep"]
            if ks:
                k = classify(ks, axes[0], axes[1], axes[2], step)
                Fd = np.where(k, np.maximum(Fd, 0.85), Fd)
            av = S["by"]["avoid"]
            m = classify(av, axes[0], axes[1], axes[2], step) if av else np.zeros(Fd.shape, bool)
            if S.get("holes"):
                X, Y, Z = np.meshgrid(*axes, indexing="ij")
                m |= in_cylinders(S["holes"], X, Y, Z, 0)
            if S.get("explicit") and S["by"]["design"]:
                inside = classify(S["by"]["design"] + ks, axes[0], axes[1], axes[2], step)
                m |= ~inside
            Fd = np.where(m, np.minimum(Fd, 0.15), Fd)
        V, T = topopt.isosurface(Fd, lo, step, level)
        if len(T) <= max_tris or div == step_div / 2:
            break
    if not len(T):
        return V, T
    V, T = drop_pieces(V, T, min_piece)
    V = topopt.taubin(V, T, smooth)
    return V, T


def mesh_payload(V, T):
    Nn = topopt.vertex_normals(V, T)
    return {"verts": np.round(V, 3).ravel().tolist(), "tris": T.astype(int).ravel().tolist(),
            "normals": np.round(Nn, 3).ravel().tolist()}


def run(job, engine, req):
    t0 = time.time()
    job.step("Building the parts", 0.01)
    S = setup(job, engine, req)
    frac, vd, vk = target_fraction(req, S)
    mat = S["mat"]
    h, grid = S["h"], S["grid"]
    # minimum member size -> filter radius (in elements)
    tmin = float(req.get("minThickness") or 0)
    rmin = max(1.5, 0.6 * tmin / h) if tmin > 0 else 1.5
    job.live.update(volume_fraction=round(frac, 3), filter=round(rmin * h, 2))
    job.say("Material %s, fill %.0f%% of the design space, minimum member ≈ %.1f mm" % (mat["name"], frac * 100, 2 * rmin * h * 0.8))
    maxit = int(req.get("iterations") or 80)
    design = S["design"].ravel(order="F")
    keep = S["keep"].ravel(order="F")
    job.series["compliance"] = []
    prev = {"t": 0}

    def on_iter(it, comp, vol, change, cg, xt):
        job.stage = "Optimising: step %d" % it
        job.progress = max(job.progress, 0.08 + 0.72 * min(1.0, it / maxit))
        job.live.update(iteration=it, compliance=round(comp, 5), volume=round(vol, 3), cg=cg)
        job.series["compliance"].append([it, comp])
        if it == 1 or time.time() - prev["t"] > 2.5:
            prev["t"] = time.time()
            try:
                X = xt.reshape(S["n"], order="F")
                F0, lo, _ = topopt.resample(X, S["origin"], h, h)
                V, T = topopt.isosurface(F0, lo, h, 0.5)
                if len(T):
                    V = topopt.taubin(V, T, 3)
                    job.preview = mesh_payload(V, T)
                    job.live["preview"] = job.live.get("preview", 0) + 1
            except Exception as e:      # a preview must never stop the run
                job.say("preview failed: %s" % e)

    if req.get("_dump") and os.environ.get("GROMA_DEV"):      # dev engines: save the problem for offline tuning
        np.savez_compressed(req["_dump"], n=np.array(S["n"]), h=h, design=design, keep=keep, F=S["F"], fixed=S["fixed_dofs"],
                            frac=frac, rmin=rmin, E=mat["E"], nu=mat["nu"])
    job.step("Optimising", 0.08)
    x, hist, U = topopt.optimise(grid, h, mat["nu"], mat["E"], design, keep, S["fixed_dofs"], S["F"], frac, rmin,
                                 body=S["body"], maxit=maxit, on_iter=on_iter, cancelled=lambda: job.cancelled)
    if job.cancelled:
        raise sim.Cancelled()
    X = x.reshape(S["n"], order="F")
    comp = hist[-1]["compliance"] if hist else 0.0
    umax = float(np.abs(U).reshape(-1, 3).__pow__(2).sum(1).max() ** 0.5) if U is not None else 0.0

    job.step("Building the smooth surface", 0.82)
    level = float(req.get("level") or 0.5)
    V, T = surface(X, S, level)
    if not len(T):
        raise UserError("The optimised shape is empty: raise the fill or check the loads")
    vol = topopt.mesh_volume(V, T)
    mass = vol * mat["rho"] * 1e-3
    vol_design = vd + vk
    keep_parts = [pid for pid, r in (req.get("roles") or {}).items() if r == "keep"]
    summary = {"material": mat["name"], "volume": round(vol, 2), "mass": round(mass, 3), "fill": round(frac, 3),
               "designVolume": round(vol_design, 1), "compliance": round(comp, 5), "maxDispGrid": round(umax, 5),
               "iterations": len(hist), "grid": list(S["n"]), "elementSize": round(h, 3),
               "elements": int(S["design"].sum() + S["keep"].sum()), "triangles": int(len(T)), "level": level,
               "holesKept": len(S["holes"])}
    out = {"kind": "generative", "mesh": mesh_payload(V, T), "summary": summary,
           "history": [[q["it"], q["compliance"], q["volume"]] for q in hist], "keepParts": keep_parts}
    # keep the field for re-extraction at another level
    out["field"] = save_field(req, X, S)

    # stress check of the smoothed shape
    if req.get("verify", True):
        try:
            job.step("Checking strength of the result (Gmsh + CalculiX)", 0.86)
            # strong smoothing can press two thin walls into each other; gmsh rejects a self-intersecting
            # surface, so fall back to lighter smoothing (marching tets alone never self-intersects)
            for k, smooth in enumerate((10, 4, 0)):
                Vc, Tc = surface(X, S, level, step_div=1.25, smooth=smooth, max_tris=120000, min_piece=1.0)
                try:
                    out["check"] = verify(job, Vc, Tc, req, S)
                    break
                except RuntimeError as e:
                    if k == 2 or not any(w in str(e).lower() for w in ("gmsh", "meshing")):
                        raise
                    job.say("Strength check: surface rejected by the mesher, retrying with smoothing %d" % (4 if k == 0 else 0))
            s = out["check"]["summary"]
            summary.update(minFos=s.get("minFos"), maxStress=s.get("maxStress"), maxDisp=s.get("maxDisp"), fosMode=s.get("fosMode"))
        except sim.Cancelled:
            raise
        except Exception as e:
            job.say("Strength check skipped: %s" % e)
            summary["checkError"] = str(e)[:300]
    summary["time"] = round(time.time() - t0, 1)
    job.live.update({k: v for k, v in summary.items() if isinstance(v, (int, float, str))})
    return out


# --------------------------------------------------------------------------- field storage + re-extraction
def save_field(req, X, S):
    if not FIELD_DIR:
        return None
    os.makedirs(FIELD_DIR, exist_ok=True)
    key = "%s__%s" % (str(req.get("_docKey") or "doc"), str(req.get("_tabKey") or "tab"))
    path = os.path.join(FIELD_DIR, key + ".npz")
    np.savez_compressed(path, x=X.astype(np.float32), origin=S["origin"], h=S["h"])
    return os.path.basename(path)


def resurface(engine, req):
    """New surface of a stored field at another threshold (no solve). req: field, level, features, roles."""
    path = os.path.join(FIELD_DIR or "", os.path.basename(req.get("field") or ""))
    if not req.get("field") or not os.path.exists(path):
        raise UserError("Run the study first")
    d = np.load(path)
    X = d["x"].astype(float)
    S = {"h": float(d["h"]), "origin": d["origin"], "by": None, "holes": []}
    try:
        with sim.engine_lock(req):
            st = engine.Studio(req.get("features", [])).run()
        roles = req.get("roles") or {}
        S["by"] = {r: [s for p, s in st.parts.items() if (roles.get(p) or "design") == r] for r in ROLES}
        S["by"]["avoid"] += clear_faces(st, req, roles, S["h"])
        S["explicit"] = bool(S["by"]["design"])
        if req.get("keepHolesOpen", True):
            for s in S["by"]["keep"]:
                S["holes"] += hole_cylinders(s)
    except Exception:
        S["by"] = None
    level = float(req.get("level") or 0.5)
    V, T = surface(X, S, level)
    vol = topopt.mesh_volume(V, T) if len(T) else 0.0
    mat = material(req)
    return {"mesh": mesh_payload(V, T), "level": level, "volume": round(vol, 2), "mass": round(vol * mat["rho"] * 1e-3, 3),
            "triangles": int(len(T))}


# --------------------------------------------------------------------------- stress check (Gmsh + CalculiX)
def write_stl(path, V, T):
    P = V[T]
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    L = np.linalg.norm(nrm, axis=1); L[L == 0] = 1
    nrm /= L[:, None]
    with open(path, "w") as fh:
        fh.write("solid groma\n")
        for n_, (a, b, c) in zip(nrm, P):
            fh.write("facet normal %.6g %.6g %.6g\n outer loop\n  vertex %.6f %.6f %.6f\n  vertex %.6f %.6f %.6f\n  vertex %.6f %.6f %.6f\n endloop\nendfacet\n"
                     % (n_[0], n_[1], n_[2], a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2]))
        fh.write("endsolid groma\n")


def verify(job, V, T, req, S):
    gm, ccx = sim.gmsh_exe(), sim.ccx_exe()
    if not gm or not ccx:
        raise RuntimeError("Gmsh or CalculiX not found")
    d = sim.workdir("gen")
    write_stl(os.path.join(d, "shape.stl"), V, T)
    h = S["h"]
    size = h * float(req.get("checkMeshFactor") or 1.6)
    threads = max(1, (os.cpu_count() or 2) - 1)
    with open(os.path.join(d, "model.geo"), "w") as fh:
        # the smoothed triangles are used as they are (a discrete surface): re-parametrising an organic shape
        # with holes through it fails, and the triangles are already good enough to fill with tets
        fh.write('Merge "shape.stl";\nSurface Loop(1) = {1};\nVolume(1) = {1};\nPhysical Volume(1) = {1};\n'
                 "Mesh.MeshSizeMax = %g;\nMesh.ElementOrder = 2;\nMesh.SecondOrderLinear = 1;\n"
                 "Mesh.Optimize = 1;\nMesh.Algorithm3D = 1;\nGeneral.NumThreads = %d;\nMesh.MshFileVersion = 2.2;\n"
                 % (size, threads))

    def gline(line):
        m = __import__("re").search(r"Meshing (\d)D", line)
        if m:
            job.stage = "Strength check: meshing %sD" % m.group(1)
    job.run_proc([gm, "model.geo", "-3", "-format", "msh22", "-o", "model.msh"], d, gline)
    mesh = sim.read_msh(os.path.join(d, "model.msh"))
    tets, nodes = mesh["tets"], mesh["nodes"]
    if not tets:
        raise RuntimeError("meshing gave no volume elements")
    job.live.update(check_nodes=len(nodes), check_elements=len(tets))
    # supports and loads: surface nodes near the picked faces
    from scipy.spatial import cKDTree
    st = S["st"]
    faces = sim.boundary_faces(tets)
    bnodes = sorted({nid for f in faces for nid in f[:3]})
    if not bnodes:
        raise RuntimeError("no boundary")
    bxyz = np.array([nodes[i] for i in bnodes])
    tree = cKDTree(bxyz)
    tol = 0.9 * h
    fixed, cload, grav = set(), {}, None
    # surface triangle areas around each boundary node, to share loads by area
    node_area = {}
    for f in faces:
        P = [nodes[i] for i in f[:3]]
        A = sim.tri_area(P)
        for nid in f[:3]:
            node_area[nid] = node_area.get(nid, 0.0) + A / 3.0
    for L in req.get("loads") or []:
        typ = L.get("type")
        if typ in CLEAR:
            continue
        if typ == "gravity":
            g = sim.unit(sim.AXES.get(str(L.get("direction", "-z")).lower(), [0, 0, -1]))
            grav = (float(L.get("value", 1.0)) * 9810.0, g)
            continue
        P, W, Nn = [], [], []
        for ref in L.get("faces") or []:
            p, w, nn = face_samples(st.resolve_face(ref), h / 3)
            P.append(p); W.append(w); Nn.append(nn)
        if not P:
            continue
        P, W, Nn = np.concatenate(P), np.concatenate(W), np.concatenate(Nn)
        near = tree.query_ball_point(P, tol)
        hit = sorted({bnodes[i] for lst in near for i in lst})
        if not hit:
            raise UserError("%s: the smoothed shape does not reach its faces" % (L.get("name") or typ))
        if typ == "fixed":
            fixed.update(hit)
            continue
        dirs = load_vectors(L, Nn)
        val = float(L.get("value", 0))
        total = (dirs * (val * W)[:, None]).sum(0) if typ == "pressure" else (dirs * (W / W.sum())[:, None]).sum(0) * val
        wsum = sum(node_area.get(i, 0.0) for i in hit) or 1.0
        for i in hit:
            f = total * node_area.get(i, 0.0) / wsum
            acc = cload.setdefault(i, [0.0, 0.0, 0.0])
            for c in range(3):
                acc[c] += float(f[c])
    if not fixed:
        raise UserError("the supports do not touch the smoothed shape")
    skin, _, _ = sim.print_props(S["mat"], None)
    groups = [{"props": skin, "printed": False, "body": 0, "kind": "wall"}]
    ax = sim.build_frame("z")
    sim.write_inp_groups(os.path.join(d, "job.inp"), nodes, tets, {}, groups, ax, fixed, cload, grav)
    job.stage = "Strength check: solving (%d unknowns)" % (3 * len(nodes))
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), CCX_NPROC_EQUATION_SOLVER=str(threads))
    job.run_proc([ccx, "-i", "job"], d, None, env=env)
    U, Sg = sim.read_frd(os.path.join(d, "job.frd"))
    if not U:
        raise RuntimeError("CalculiX gave no results")
    res = sim.post_groups(nodes, tets, {}, groups, U, Sg, ax, ["Generated"])
    res["summary"].update(nodes=len(nodes), elements=len(tets), folder=d)
    return res


# --------------------------------------------------------------------------- files of the result
def stl_bytes(V, T):
    """Binary STL."""
    import struct
    P = V[T].astype(np.float32)
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    L = np.linalg.norm(nrm, axis=1)
    L[L == 0] = 1
    nrm = (nrm / L[:, None]).astype(np.float32)
    rec = np.zeros(len(T), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = nrm, P
    return b"Groma generative part".ljust(80, b" ") + struct.pack("<I", len(T)) + rec.tobytes()


def threemf_bytes(V, T, name="Generative part"):
    import io
    import zipfile
    from xml.sax.saxutils import escape
    vs = "".join('<vertex x="%.4f" y="%.4f" z="%.4f"/>' % tuple(p) for p in V)
    ts = "".join('<triangle v1="%d" v2="%d" v3="%d"/>' % tuple(t) for t in T)
    model = ('<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
             'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><resources>'
             '<object id="1" type="model" name="%s"><mesh><vertices>%s</vertices><triangles>%s</triangles></mesh></object>'
             '</resources><build><item objectid="1"/></build></model>' % (escape(name), vs, ts))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?>\n<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>')
        z.writestr("3D/3dmodel.model", model)
    return buf.getvalue()


def mesh_arrays(mesh):
    V = np.asarray(mesh.get("verts") or [], float).reshape(-1, 3)
    T = np.asarray(mesh.get("tris") or [], np.int64).reshape(-1, 3)
    if not len(T) or T.max() >= len(V):
        raise RuntimeError("No result mesh to save")
    return V, T


BODY_TRIANGLES = 10000      # a Part Design body: turning triangles into a solid costs seconds per few thousand


def reduced(V, T, target=BODY_TRIANGLES):
    """The mesh simplified to about target triangles (FreeCAD's quadric decimation), for a light solid body."""
    if len(T) <= target:
        return V, T
    import Mesh
    m = Mesh.Mesh()
    m.addFacets([[V[a].tolist(), V[b].tolist(), V[c].tolist()] for a, b, c in T])
    m.decimate(int(target))
    P = np.array([[list(p) for p in f.Points] for f in m.Facets], float).reshape(-1, 3)
    Vr, inv = np.unique(np.round(P, 5), axis=0, return_inverse=True)
    return Vr, inv.reshape(-1, 3)
