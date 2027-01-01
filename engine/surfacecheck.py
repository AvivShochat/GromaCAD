"""Checks of a part's surface: how thick its walls are, how much its faces lean (draft) and how smoothly they meet.

    thickness(shape, min_mm)    walls too thin to print or mould, and the thickness everywhere for a picture
    draft(shape, dir, min_deg)  faces that lean too little to come out of a mould
    smoothness(shape)           how tightly each face bends, and edges that are almost but not quite smooth

Thickness: the surface is cut into small triangles, and from the middle of each a ray goes straight into the material
until it comes out on the other side (Rays, a tree of boxes worked through with numpy, so 20,000 rays take about a second).
Near a corner the ray meets the side face next to it, which says nothing about a wall: a hit counts only when the two
surfaces face away from each other (WEDGE). Such places get the value of their neighbours. The mesh is finer than the one on screen, and its points lie on the real surface:
the display mesh moves points of hollow faces inward by up to 0.4 mm (regen._pull_back_hollows), too much here.
Coordinates are the part's own. geomjobs.py calls this for the window and for agents."""
import math

import numpy as np

import progress
import regen
from usererror import UserError

AIM = 20000           # triangles the surface is cut into, about (small faces get more than their share)
MOST = 120000         # a part with hundreds of holes is cut more coarsely, to stay near this
EVEN = 0.7            # a triangle's edges longer than this share of its longest are cut together
WEDGE = math.cos(math.radians(40))      # surfaces that meet at less than 40 deg are a thin place, others a corner
MANY = 3000           # faces: an imported mesh, taken as it is drawn
FINER = 12000         # triangles at the borders of thick and thin that are measured again in small pieces
LISTED = 40
KINK = (0.3, 10.0)    # degrees between two faces: below it is smooth, above it is meant to be an edge


class NoSolid(UserError):
    """This part has no such answer (an open surface has no thickness); the message says why."""


class Mesh:
    """P, N: points and outward normals. T: triangles. F: the face of each triangle. off: how far T leaves the real surface"""
    def __init__(self, P, N, T, F, off, flat):
        self.P, self.N, self.T, self.F, self.off, self.flat = P, N, T, F, off, flat


def mesh(shape, angle=0.2):
    faces = shape.Faces
    diag = max(shape.BoundBox.DiagonalLength, 1e-3)
    if len(faces) > MANY:
        d = regen.cached_mesh(shape)
        P, T = np.array(d["verts"], float).reshape(-1, 3), np.array(d["idx"], dtype=np.int64).reshape(-1, 3)
        F = np.concatenate([np.full(c, fi) for _, c, fi in d["groups"]])
        flat = np.zeros(len(faces), bool)
        for (_, _, fi), f in zip(d["groups"], d["faces"]):
            flat[fi] = f["planar"]
        if d.get("norms"):
            N = np.array(d["norms"], float).reshape(-1, 3)
        else:
            N = np.zeros_like(P)
            N[T.ravel()] = np.repeat(np.array([f["n"] for f in d["faces"]], float), 3, axis=0)
        return Mesh(P, N, T, F, min(0.4, max(0.01, diag * 0.0015)) if d.get("norms") else 0.0, flat)
    tol = min(0.05, max(0.005, diag * 0.0005))
    Ps, Ns, Ts, Fs, n, flat = [], [], [], [], 0, np.zeros(len(faces), bool)
    for fi, face in enumerate(progress.each(faces, "face")):
        try:
            P, T = regen._MeshPart.meshFromShape(Shape=face, LinearDeflection=tol, AngularDeflection=angle, Relative=False).Topology
        except Exception:
            P = T = None
        if not T:
            P, T = face.tessellate(tol)
        if not T:
            continue
        flat[fi] = regen.is_planar(face)
        P = np.array([(p.x, p.y, p.z) for p in P])
        N, T = regen._orient_and_normals(face, P, np.array(T, dtype=np.int64), tol, regen.face_normal(face), bool(flat[fi]))
        Ps.append(P), Ns.append(N), Ts.append(T + n), Fs.append(np.full(len(T), fi))
        n += len(P)
    if not Ps:
        raise NoSolid("This part has no surface to check")
    return Mesh(np.concatenate(Ps), np.concatenate(Ns), np.concatenate(Ts), np.concatenate(Fs), tol, flat)


def areas(P, T):
    return np.linalg.norm(np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), axis=1) / 2


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=1), 1e-30)[:, None]


def cut_small(m, h):
    """Split edges longer than h in the middle, each triangle's longest ones first, until none is left. An edge two triangles share is split for both, so no
    gaps open. -> (P, N, T, the triangle of m each one is from)"""
    P, N, T, src = m.P, m.N, m.T, np.arange(len(m.T))
    for _ in range(60):
        n = len(P)
        a, b = T, T[:, (1, 2, 0)]
        L = np.linalg.norm(P[a] - P[b], axis=2)
        long = (L > h) & (L >= L.max(1)[:, None] * EVEN)
        if not long.any():
            break
        key = np.minimum(a, b) * n + np.maximum(a, b)
        long = np.isin(key, key[long])          # the triangle next to it splits this edge as well
        cut, at = np.unique(key[long], return_inverse=True)
        lo, hi = cut // n, cut % n
        mid = np.full(T.shape, -1, dtype=np.int64)
        mid[long] = n + at.ravel()
        P = np.concatenate([P, (P[lo] + P[hi]) / 2])
        N = np.concatenate([N, unit(N[lo] + N[hi])])
        k = long.sum(1)
        new, frm = [T[k == 0]], [src[k == 0]]

        def turned(rows, first):      # the same triangles, each starting at corner `first`
            o = (first[:, None] + np.arange(3)) % 3
            return np.take_along_axis(T[rows], o, 1), np.take_along_axis(mid[rows], o, 1)
        r = np.nonzero(k == 1)[0]
        t, q = turned(r, long[r].argmax(1))
        new += [np.stack([t[:, 0], q[:, 0], t[:, 2]], 1), np.stack([q[:, 0], t[:, 1], t[:, 2]], 1)]
        frm += [src[r]] * 2
        r = np.nonzero(k == 2)[0]
        t, q = turned(r, (~long[r]).argmax(1))      # the whole edge is 0-1
        new += [np.stack([q[:, 1], t[:, 2], q[:, 2]], 1), np.stack([t[:, 0], t[:, 1], q[:, 1]], 1), np.stack([t[:, 0], q[:, 1], q[:, 2]], 1)]
        frm += [src[r]] * 3
        r = np.nonzero(k == 3)[0]
        t, q = T[r], mid[r]
        new += [np.stack([t[:, 0], q[:, 0], q[:, 2]], 1), np.stack([q[:, 0], t[:, 1], q[:, 1]], 1),
                np.stack([q[:, 2], q[:, 1], t[:, 2]], 1), q]
        frm += [src[r]] * 4
        T, src = np.concatenate(new), np.concatenate(frm)
    return P, N, T, src


class Rays:
    """Where rays leave a closed mesh. The triangles are sorted along a curve through space (so neighbours end up
    together) and put in a binary tree of boxes, LEAF of them in each of its ends."""
    LEAF = 4

    def __init__(self, P, T):
        A, B, C = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
        mid = (A + B + C) / 3
        lo, size = mid.min(0), max(float(np.ptp(mid, axis=0).max()), 1e-9)
        q = np.minimum(((mid - lo) / size * 1023).astype(np.int64), 1023)
        code = np.zeros(len(T), dtype=np.int64)
        for bit in range(10):
            for ax in range(3):
                code |= ((q[:, ax] >> bit) & 1) << (3 * bit + ax)
        self.order = np.argsort(code, kind="stable")
        A, B, C = A[self.order], B[self.order], C[self.order]
        self.A, self.U, self.W = A, B - A, C - A
        self.n = unit(np.cross(self.U, self.W))
        ends = -(-len(T) // self.LEAF)
        self.depth = max(0, math.ceil(math.log2(ends)))
        full = 1 << self.depth
        start = np.arange(0, len(T), self.LEAF)
        bl, bh = np.full((full, 3), np.inf), np.full((full, 3), -np.inf)
        bl[:ends] = np.minimum.reduceat(np.minimum(np.minimum(A, B), C), start)
        bh[:ends] = np.maximum.reduceat(np.maximum(np.maximum(A, B), C), start)
        pad = 1e-6 * size + 1e-9
        self.levels = [(bl - pad, bh + pad)]
        while len(bl) > 1:
            bl, bh = np.minimum(bl[::2], bl[1::2]), np.maximum(bh[::2], bh[1::2])
            self.levels.insert(0, (bl - pad, bh + pad))
        for bl, bh in self.levels:
            bl[~np.isfinite(bl)] = bh[~np.isfinite(bh)] = 1e30          # a box with nothing in it: no ray gets there

    def _reach(self, O, D, far):
        """(distance to where each ray comes out, the triangle there) within far; inf, -1: nothing"""
        t, hit = np.full(len(O), np.inf), np.full(len(O), -1)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / np.where(np.abs(D) < 1e-12, 1e-12, D)
        r, node = np.arange(len(O)), np.zeros(len(O), dtype=np.int64)
        for lv, (bl, bh) in enumerate(self.levels):
            a, b = (bl[node] - O[r]) * inv[r], (bh[node] - O[r]) * inv[r]
            near, out = np.minimum(a, b).max(1), np.maximum(a, b).min(1)
            ok = (out >= near) & (out >= 0) & (near <= far)
            r, node = r[ok], node[ok]
            if lv < self.depth:
                r, node = np.repeat(r, 2), np.repeat(node * 2, 2)
                node[1::2] += 1
        if not len(r):
            return t, hit
        tri = (node[:, None] * self.LEAF + np.arange(self.LEAF)).ravel()
        r = np.repeat(r, self.LEAF)
        ok = tri < len(self.A)
        r, tri = r[ok], tri[ok]
        ok = (D[r] * self.n[tri]).sum(1) > 1e-3          # only where it leaves the material
        r, tri = r[ok], tri[ok]
        u, w, d = self.U[tri], self.W[tri], D[r]
        p = np.cross(d, w)
        det = (u * p).sum(1)
        with np.errstate(divide="ignore", invalid="ignore"):
            s = O[r] - self.A[tri]
            x = (s * p).sum(1) / det
            q = np.cross(s, u)
            y = (d * q).sum(1) / det
            z = (w * q).sum(1) / det
        ok = (x >= -1e-6) & (y >= -1e-6) & (x + y <= 1 + 1e-6) & (z > 1e-3) & (z <= far)
        r, tri, z = r[ok], tri[ok], z[ok]
        o = np.lexsort((z, r))
        r, tri, z = r[o], tri[o], z[o]
        first = np.ones(len(r), bool)
        first[1:] = r[1:] != r[:-1]
        t[r[first]], hit[r[first]] = z[first], tri[first]
        return t, hit

    def cast(self, O, D, near):
        """(t, hit, normal there) per ray. Most walls are thin, so the near ones are looked for first"""
        t, hit = np.full(len(O), np.inf), np.full(len(O), -1)
        size = 4096
        for i in range(0, len(O), size):
            progress.report(i, len(O), "%Measuring the walls")
            s = slice(i, i + size)
            t[s], hit[s] = self._reach(O[s], D[s], near)
            left = np.nonzero(~np.isfinite(t[s]))[0] + i
            if len(left):
                t[left], hit[left] = self._reach(O[left], D[left], np.inf)
        n = np.where((hit >= 0)[:, None], self.n[hit], 0.0)
        return t, np.where(hit >= 0, self.order[hit], -1), n


_RAYS = []            # [shape, its measured surface]: another minimum needs no new rays


def _measured(shape):
    for s, r in _RAYS:
        if s is shape:
            return r
    r = _sharper(_walls(shape), shape)
    r["tv"] = _per_point(r)
    _RAYS.append((shape, r))
    del _RAYS[:-6]
    return r


def _sharper(r, shape):
    """Where the thickness jumps (the wall behind ends), the border would be as ragged as the triangles are large: those
    triangles are cut finer and each measured by itself."""
    T, n = r["T"], len(r["P"])
    v = np.where(np.isfinite(r["raw"]), r["raw"], 1e6)
    lo, hi = np.full(n, np.inf), np.full(n, -np.inf)
    np.minimum.at(lo, T.ravel(), np.repeat(v, 3))
    np.maximum.at(hi, T.ravel(), np.repeat(v, 3))
    at = (hi > 1.25 * lo)[T].any(1) & (r["a"] > (r["h"] / 12) ** 2)
    if not at.any() or at.sum() > 4 * FINER:
        return r
    idx = np.nonzero(at)[0]
    P, N, C, src = cut_small(Mesh(r["P"], r["N"], T[idx], None, 0, None), r["h"] / (6 if at.sum() <= FINER else 3))
    c, nn, a = P[C].mean(1), unit(N[C].sum(1)), areas(P, C)
    t, hit, nh = Rays(r["P"], T).cast(c, -nn, shape.BoundBox.DiagonalLength * 0.06)
    wall = (hit >= 0) & ((nn * nh).sum(1) < -WEDGE)
    src = idx[src]
    for k, x in (("T", C), ("F", r["F"][src]), ("C", c), ("a", a), ("n", nn), ("t", np.where(wall, t, np.nan)), ("raw", t), ("off", r["off"][src])):
        r[k] = np.concatenate([r[k][~at], x])
    r["P"], r["N"] = P, N
    return r


def _walls(shape):
    if not shape.Solids:
        raise NoSolid("Thickness needs a solid. This part is an open surface: give it a thickness first")
    m = mesh(shape)
    a = areas(m.P, m.T)
    h = max(0.2, 1.52 * math.sqrt(a.sum() / AIM))
    while True:
        P, N, T, src = cut_small(m, h)
        if len(T) <= max(MOST, 1.3 * len(m.T)):
            break
        h *= 1.6
    C, n = P[T].mean(1), unit(N[T].sum(1))
    a = areas(P, T)
    ok = a > 1e-12
    T, src, C, n, a = T[ok], src[ok], C[ok], n[ok], a[ok]
    # one ray for the triangles of a face that are within half a step of each other: slivers give many at one place
    F = m.F[src]
    o = np.argsort(-a, kind="stable")
    _, one, same = np.unique(np.column_stack([F[o], np.floor(C[o] / (0.7 * h)).astype(np.int64)]), axis=0, return_index=True, return_inverse=True)
    one, of = o[one], np.empty(len(o), dtype=np.int64)
    of[o] = same.ravel()
    # against the small triangles too: in a plate full of holes the mesh has long slivers, whose boxes all overlap
    t, hit, nh = (x[of] for x in Rays(P, T).cast(C[one], -n[one], shape.BoundBox.DiagonalLength * 0.06))
    wall = (hit >= 0) & ((n * nh).sum(1) < -WEDGE)
    off = np.where(m.flat[F] & m.flat[F[np.maximum(hit, 0)]], 2e-3, m.off + 2e-3)
    r = {"P": P, "T": T, "F": F, "C": C, "a": a, "n": n, "t": np.where(wall, t, np.nan), "raw": t, "off": off, "h": h, "N": N}
    return r


def _per_point(r):
    """The thickness at every point, for colours that blend: the mean of the triangles around it. Points near corners,
    where no triangle measured a wall, take it from the points next to them."""
    T, t, n = r["T"], r["t"], len(r["P"])
    good = np.isfinite(t)
    c = np.repeat(good, 3)
    w = np.bincount(T.ravel()[c], minlength=n).astype(float)
    v = np.bincount(T.ravel()[c], np.repeat(t, 3)[c], n)
    v = np.where(w > 0, v / np.maximum(w, 1), np.nan)
    for _ in range(40):
        miss = np.isnan(v)
        if not miss.any():
            break
        x = v[T]
        k = np.isfinite(x)
        use = k.any(1) & ~k.all(1)
        if not use.any():
            break
        mean = np.where(k[use], x[use], 0).sum(1) / k[use].sum(1)
        s, q = np.bincount(T[use].ravel(), np.repeat(mean, 3), n), np.bincount(T[use].ravel(), minlength=n)
        v = np.where(miss & (q > 0), s / np.maximum(q, 1), v)
    # a face that is all corner: what the rays said, or plenty
    raw = np.where(np.isfinite(r["raw"]), r["raw"], 1e3)
    s, q = np.bincount(T.ravel(), np.repeat(raw, 3), n), np.bincount(T.ravel(), minlength=n)
    return np.where(np.isnan(v), s / np.maximum(q, 1), v)


def _groups(r, thin):
    """Thin triangles -> one list per wall: those that touch, and those on the two sides of the same wall"""
    ids = np.nonzero(thin)[0]
    up = list(range(len(ids)))

    def root(i):
        while up[i] != i:
            up[i] = up[up[i]]
            i = up[i]
        return i

    def tie(i, j):
        i, j = root(i), root(j)
        if i != j:
            up[max(i, j)] = min(i, j)
    at = {}
    for k, pts in enumerate(np.rint(r["P"][r["T"][ids]] * 1000).astype(np.int64).tolist()):
        for p in pts:
            tie(at.setdefault(tuple(p), k), k)
    h = r["h"]
    cell = lambda X: np.floor(X / h).astype(np.int64).tolist()
    near = {}
    for k, c in enumerate(cell(r["C"][ids])):
        near.setdefault(tuple(c), k)
    for k, c in enumerate(cell(r["C"][ids] - r["n"][ids] * r["t"][ids][:, None])):      # where its ray came out
        for d in ((0, 0, 0), (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            o = near.get((c[0] + d[0], c[1] + d[1], c[2] + d[2]))
            if o is not None:
                tie(o, k)
                break
    out = {}
    for k in range(len(ids)):
        out.setdefault(root(k), []).append(ids[k])
    return [np.array(v) for v in out.values()]


R = lambda v, n=3: round(float(v), n)


def _spot(r, g, at):
    X = r["P"][r["T"][g]].reshape(-1, 3)
    return {"at": [R(v) for v in r["C"][at]], "region_min": [R(v) for v in X.min(0)], "region_max": [R(v) for v in X.max(0)],
            "faces": [int(f) for f in np.unique(r["F"][g])][:200]}


def thickness(shape, min_mm=0.8, picture=False):
    """-> {min_mm, thinnest_mm, thin_area_mm2, walls: [{min_mm, area_mm2, at, region_min, region_max, faces, tapers}], more}
    and with picture: mesh {verts, idx, t}. faces are numbers in the order of the part's faces."""
    r = _measured(shape)
    t = r["t"]
    thin = np.isfinite(t) & (t < min_mm - r["off"])
    walls = []
    for g in _groups(r, thin) if thin.any() else []:
        area = r["a"][g].sum()
        if area < 0.02 * min_mm * min_mm:        # a speck in a corner
            continue
        at = g[np.argmin(t[g])]
        lo = float(t[at])
        w = {"min_mm": R(lo), "area_mm2": R(area, 2), **_spot(r, g, at)}
        if lo < 0.15 * min_mm and np.median(t[g]) > 2 * lo:
            w["tapers"] = True              # it runs out to a sharp edge, so its thinnest point is always near zero
        walls.append(w)
    walls.sort(key=lambda w: -w["area_mm2"])
    good = t[np.isfinite(t)]
    out = {"min_mm": min_mm, "thinnest_mm": R(good.min()) if len(good) else None, "thin_area_mm2": R(sum(w["area_mm2"] for w in walls), 2),
           "area_mm2": R(r["a"].sum(), 2), "walls": walls[:LISTED], "more": max(0, len(walls) - LISTED)}
    if picture:
        out["mesh"] = {"verts": r["P"].round(5).ravel().tolist(), "idx": r["T"].ravel().tolist(), "t": np.minimum(r["tv"], 1e3).round(3).tolist()}
    return out


def draft(shape, direction=(0, 0, 1), min_deg=1.0):
    """How far each face leans from standing straight along direction: 0 is upright, 90 lies flat, minus faces the other
    way. -> {areas, faces: the ones with less than min_deg, by area}"""
    d = np.array(direction, float)
    if not np.isfinite(d).all() or np.linalg.norm(d) < 1e-9:
        raise UserError("The pull direction has no length")
    d /= np.linalg.norm(d)
    m = mesh(shape)
    a = areas(m.P, m.T)
    ang = np.degrees(np.arcsin(np.clip(unit(m.N[m.T].sum(1)) @ d, -1, 1)))
    steep = np.abs(ang) < min_deg - 0.05         # (normals are rounded: 0.05 deg)
    faces, records = [], shape.Faces
    for fi in np.unique(m.F[steep]):
        on = m.F == fi
        s = on & steep
        faces.append({"face": int(fi), "at": [R(v) for v in regen.arr(regen.face_center(records[fi]))], "area_mm2": R(a[s].sum(), 2),
                      "angle_min": R(ang[on].min(), 2), "angle_max": R(ang[on].max(), 2), "part_of_face": bool((on & ~steep).any())})
    faces.sort(key=lambda f: -f["area_mm2"])
    return {"min_deg": min_deg, "direction": [R(v, 5) for v in d], "steep_area_mm2": R(a[steep].sum(), 2),
            "out_area_mm2": R(a[~steep & (ang > 0)].sum(), 2), "back_area_mm2": R(a[~steep & (ang < 0)].sum(), 2),
            "faces": faces[:LISTED], "more": max(0, len(faces) - LISTED)}


def _bend(face, P):
    """How much the surface bends at each point, 1/mm, the stronger of its two directions: plus bulges out, minus is hollow"""
    side = 1.0 if face.Orientation == "Reversed" else -1.0
    srf = face.Surface
    kind = srf.TypeId
    if kind in ("Part::GeomCylinder", "Part::GeomSphere"):
        k = face.curvatureAt(*regen.face_mid(face))
        return np.full(len(P), side * max(k, key=abs))
    out = np.zeros(len(P))
    at = {}
    key = lambda p: (round(p[0], 2), round(p[1], 2), round(p[2], 2))
    for u, v in face.getUVNodes():
        try:
            p, k = face.valueAt(u, v), face.curvatureAt(u, v)
        except Exception:
            continue
        k = side * max(k, key=abs)
        if math.isfinite(k):
            at[key(p)] = k
    miss = []
    for i, p in enumerate(P.tolist()):
        k = at.get(key(p))
        if k is None:
            miss.append(i)
        else:
            out[i] = k
    if miss and at:
        Q, K = np.array(list(at)), np.array(list(at.values()))
        for i in miss:
            out[i] = K[((Q - P[i]) ** 2).sum(1).argmin()]
    return out


def _seams(shape):
    """The angle between the two faces at each edge they share: [(edge number, edge, largest angle, where, faces)]"""
    faces, sides = shape.Faces, {}
    for fi, f in enumerate(faces):
        for e in f.Edges:
            sides.setdefault(e.hashCode(), []).append((fi, e))
    out = []
    for ei, e in enumerate(progress.each(shape.Edges, "edge")):
        on = [x for x in sides.get(e.hashCode(), []) if x[1].isSame(e)]
        if len(on) != 2 or on[0][0] == on[1][0] or e.Degenerated:
            continue
        try:
            cs = [faces[fi].curveOnSurface(e) for fi, _ in on]
            worst = (-1.0, None)
            for k in (0.1, 0.3, 0.5, 0.7, 0.9):
                n = []
                for (fi, _), (c, a, b) in zip(on, cs):
                    q = c.value(a + (b - a) * k)
                    n.append(faces[fi].normalAt(q.x, q.y))
                ang = math.degrees(n[0].getAngle(n[1]))
                if ang > worst[0]:
                    a, b = e.ParameterRange
                    worst = (ang, e.valueAt(a + (b - a) * k))
        except Exception:
            continue
        out.append((ei, e, worst[0], worst[1], (on[0][0], on[1][0])))
    return out


def smoothness(shape, picture=False):
    """-> {tightest_bulge_mm, tightest_hollow_mm (radii), edges: {smooth, sharp}, kinks: [{angle_deg, length_mm, at, edge, faces}]}
    and with picture: mesh {verts, idx, k (1/mm)}"""
    faces = shape.Faces
    if len(faces) > MANY:
        raise NoSolid("This part is a mesh of %d triangles, which are all flat. Turn it into real faces first (Find faces in its Import dialog)" % len(faces))
    m = mesh(shape, 0.1)
    k = np.zeros(len(m.P))
    for fi in range(len(faces)):
        progress.report(fi, len(faces), "face")
        on = np.unique(m.T[m.F == fi])
        if len(on) and not m.flat[fi]:
            k[on] = _bend(faces[fi], m.P[on])
    seams = _seams(shape)
    kinks = [{"angle_deg": R(a, 2), "length_mm": R(e.Length), "at": regen.arr(p), "edge": ei, "faces": list(f)}
             for ei, e, a, p, f in seams if KINK[0] <= a <= KINK[1]]
    kinks.sort(key=lambda x: -x["length_mm"])
    out = {"tightest_bulge_mm": R(1 / k.max()) if k.max() > 1e-6 else None, "tightest_hollow_mm": R(-1 / k.min()) if k.min() < -1e-6 else None,
           "edges": {"smooth": sum(1 for s in seams if s[2] < KINK[0]), "sharp": sum(1 for s in seams if s[2] > KINK[1])},
           "kinks": kinks[:LISTED], "more": max(0, len(kinks) - LISTED)}
    if picture:
        out["mesh"] = {"verts": m.P.round(4).ravel().tolist(), "norms": m.N.round(3).ravel().tolist(), "idx": m.T.ravel().tolist(), "k": k.round(6).tolist()}
    return out
