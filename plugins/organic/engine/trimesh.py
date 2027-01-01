"""Sculpting parts that are made of triangles: figures, scans and other free-form meshes that find no real faces on import.

One patch of the "organic" feature then covers a whole region of triangles that hang together, not one face. Its points are
the corners of the triangles (long ones are split first, by the feature's detail), moved in the window by the same brushes
(ui/meshclay.js). The part stays a solid of flat triangles, so holes and the other exact features work on it. Real faces
next to the region hold still, and so do the corners on its rim.

Patch data: mesh true, key (of the points it was sculpted on), idx, at (numbers and unsculpted places of the moved points and
their neighbours), disp + scale (int16 steps, in the world), box (of the region). With another key the sculpt is carried over
by place, stretched with the box."""
import base64
import hashlib

import numpy as np
import FreeCAD  # noqa: F401  (before Part)
import Part
from groma_sdk import FeatureError

import meshfaces

LEAST = 40              # fewer small flat faces than this side by side are a design, not a mesh
SMALL = 0.03            # of the part's surface: a flat face larger than this is sculpted as a face
MOST = 12000            # splitting stops here: holes through more triangles take the kernel minutes
MOVED = 1e-6
CROSSES = "The sculpted surface runs through itself or another face of the part. Undo the last stroke or smooth it there"

_SOUPS = []             # [(shape, Soup)]


def _keys(P):
    return np.round(np.asarray(P, float) / 1e-5).astype(np.int64)


def _join(P):
    """(points without doubles, the number of each old point)"""
    _, first, back = np.unique(_keys(P), axis=0, return_index=True, return_inverse=True)
    return P[first], back.reshape(-1)


class Soup:
    """The small flat faces of a solid as triangles, in regions that hang together."""

    def __init__(self, solid):
        self.faces = solid.Faces
        solid.tessellate(1e3)                  # all at once is faster; flat faces get no points but their corners
        limit, pts, tris, owner, n = SMALL * solid.Area, [], [], [], 0
        for i, f in enumerate(self.faces):
            p, t = f.tessellate(1e3)
            if not t or len(p) > 8:
                continue
            p, area = np.array([tuple(x) for x in p]), f.Area
            # flat with straight sides, when its few triangles cover it exactly
            if area > limit or any(e.Curve.TypeId != "Part::GeomLine" for e in f.Edges) or abs(np.linalg.norm(_normals(p, np.array(t)), axis=1).sum() / 2 - area) > 1e-7 * area:
                continue
            pts.append(p)
            tris.append(np.array(t) + n)
            owner += [i] * len(t)
            n += len(p)
        self.region = {}                       # face number -> region number
        self.regions = []                      # [(points, triangles, face numbers)]
        if len(tris) < LEAST:
            return
        P, back = _join(np.concatenate(pts))
        T, owner = back[np.concatenate(tris)], np.array(owner)
        lab = self._parts(T, len(P))
        for k in range(int(lab.max()) + 1):
            at = np.flatnonzero(lab == k)
            own = np.unique(owner[at])
            if len(own) < LEAST:
                continue
            used, t = np.unique(T[at], return_inverse=True)
            self.region.update((int(i), len(self.regions)) for i in own)
            self.regions.append((P[used], t.reshape(-1, 3), own))

    @staticmethod
    def _parts(T, n):
        """A label per triangle: those that share an edge get the same one."""
        e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
        of = np.tile(np.arange(len(T)), 3)
        k = e[:, 0] * n + e[:, 1]
        o = np.argsort(k, kind="stable")
        same = np.flatnonzero(k[o][1:] == k[o][:-1])
        return meshfaces.groups_of(len(T), of[o][same], of[o][same + 1])


def soup_of(solid):
    for s, m in _SOUPS:
        if s.isSame(solid):
            return m
    m = Soup(solid)
    _SOUPS.append((solid, m))
    del _SOUPS[:-4]
    return m


def region_of(solid, face):
    """The number of the region this face of the solid is in, or None."""
    if len(solid.Faces) < LEAST:
        return None
    m = soup_of(solid)
    if not m.regions:
        return None
    for i, x in enumerate(m.faces):
        if x.isSame(face) and i in m.region:
            return m.region[i]
    # a triangle that a hole has cut into holds still, but a stroke that starts on it is meant for the mesh around it
    if face.Area <= SMALL * solid.Area:
        mine = set(map(tuple, _keys([tuple(v.Point) for v in face.Vertexes]).tolist()))
        for k, (P, _, _) in enumerate(m.regions):
            if not mine.isdisjoint(map(tuple, _keys(P).tolist())):
                return k
    return None


def _edges(T):
    """(unique edges, the three edge numbers of each triangle, how many triangles each edge has)"""
    e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    u, back, n = np.unique(e, axis=0, return_inverse=True, return_counts=True)
    return u, back.reshape(3, -1).T, n


def _halve(T, mid, te):
    """Triangles T with the edges halved that have a new point (mid, -1: none; te: the edge numbers of each triangle).
    -> (triangles, the old triangle each came from)"""
    m = mid[te]
    k = (m >= 0).sum(1)
    # turned so that the pattern starts at the first corner
    turn = np.where(k == 1, (m >= 0).argmax(1), np.where(k == 2, ((m < 0).argmax(1) + 1) % 3, 0))
    r = (np.arange(3) + turn[:, None]) % 3
    t, m = np.take_along_axis(T, r, 1), np.take_along_axis(m, r, 1)
    a, b, c, x, y, z = (*t.T, *m.T)            # x halves a-b, y b-c, z c-a
    out, of = [T[k == 0]], [np.flatnonzero(k == 0)]
    for n, new in ((1, ((a, x, c), (x, b, c))), (2, ((x, b, y), (a, x, y), (a, y, c))), (3, ((a, x, z), (x, b, y), (z, y, c), (x, y, z)))):
        for q in new:
            out.append(np.stack(q, 1)[k == n])
            of.append(np.flatnonzero(k == n))
    return np.concatenate(out), np.concatenate(of)


def split(P, T, target, most=MOST):
    """Halve edges longer than target until there are none, or too many triangles. Edges on the rim stay whole, since the
    faces beyond them keep theirs. -> (points, triangles, [(halved edges, their new points) of each round])"""
    rounds = []
    for _ in range(8):
        u, te, n = _edges(T)
        long = np.where(n == 2, np.linalg.norm(P[u[:, 0]] - P[u[:, 1]], axis=1), 0)
        cut = np.argsort(-long, kind="stable")[:max((most - len(T)) // 2, 0)]       # each makes two triangles more
        cut = np.sort(cut[long[cut] > target])
        if not len(cut):
            break
        mid = np.full(len(u), -1)
        mid[cut] = len(P) + np.arange(len(cut))
        rounds.append((u[cut], mid[cut]))
        P = np.concatenate([P, (P[u[cut, 0]] + P[u[cut, 1]]) / 2])
        T, _ = _halve(T, mid, te)
    return P, T, rounds


def split_at(T, rounds, moved):
    """The same split, only for the triangles that hold moved points: fewer triangles for the kernel. Numbers of points stay."""
    n = len(moved)
    hot = np.zeros(len(T), bool)
    # which first triangles hold moved points: follow every triangle of the full split back to where it came from
    full, of = T, np.arange(len(T))
    maps = []
    for e, new in rounds:
        maps.append(dict(zip((e[:, 0] * n + e[:, 1]).tolist(), new.tolist())))
        u, te, _ = _edges(full)
        full, back = _halve(full, np.array([maps[-1].get(k, -1) for k in (u[:, 0] * n + u[:, 1]).tolist()]), te)
        of = of[back]
    hot[of[moved[full].any(1)]] = True
    for m in maps:
        u, te, _ = _edges(T)
        mine = np.zeros(len(u), bool)
        mine[te[hot].ravel()] = True
        mid = np.array([m.get(k, -1) for k in (u[:, 0] * n + u[:, 1]).tolist()])
        T, back = _halve(T, np.where(mine, mid, -1), te)
        hot = hot[back]
    return T


class Region:
    """A sculpted region of triangles. disp: how far each point has moved, in the world."""

    def __init__(self, solid, number, data, cells):
        soup = soup_of(solid)
        P, T, self.own = soup.regions[number]
        self.solid, self.number, self.data, self.cells = solid, number, data, cells
        self.box = np.array([P.min(0), P.max(0)])
        self.first = T
        self.P, self.T, self.rounds = split(P, T, 1.6 * np.ptp(P, axis=0).max() / max(8, cells))
        u, _, n = _edges(self.T)
        self.lock = np.zeros(len(self.P), bool)
        self.lock[u[n != 2].ravel()] = True
        self.edges = u
        self.disp = np.zeros(self.P.shape)
        self.whole = len(self.own) == len(soup.faces)
        self._key = hashlib.sha1(self.P.astype("<f4").tobytes() + self.T.astype("<u4").tobytes()).hexdigest()[:16]

    def key(self):
        return self._key

    def load(self):
        d = self.data
        if not d.get("disp"):
            return
        raw = lambda k, t: np.frombuffer(base64.b64decode(d[k]), t)
        move = raw("disp", "<i2").reshape(-1, 3) * float(d["scale"])
        if d.get("key") == self._key:
            self.disp[raw("idx", "<u4")] = move
        else:
            was, box = raw("at", "<f4").reshape(-1, 3).astype(float), np.array(d["box"], float)
            k = np.ptp(self.box, axis=0) / np.maximum(np.ptp(box, axis=0), 1e-9)
            self.disp = carry((was - box[0]) * k + self.box[0], move * k, self.P)
        self.disp[self.lock] = 0

    def on(self, solid):
        """This sculpt on another state of the solid, after something else on it was sculpted."""
        if solid.isSame(self.solid):
            return self
        mine, best = set(map(tuple, _keys(self.P[np.unique(self.first)]).tolist())), (0, None)
        for k, (P, _, _) in enumerate(soup_of(solid).regions):
            best = max(best, (len(mine.intersection(map(tuple, _keys(P).tolist()))), k), key=lambda x: x[0])
        if best[1] is None:
            raise FeatureError("The sculpted triangles are no longer there")
        r = Region(solid, best[1], self.encode(), self.cells)
        r.load()
        return r

    def encode(self):
        """The sculpt as the window writes it, for these points."""
        m = self.moved()
        k = np.flatnonzero(m | np.isin(np.arange(len(m)), self.edges[m[self.edges].any(1)]))
        scale = float(np.abs(self.disp).max()) / 32767 or 1.0
        b64 = lambda a, t: base64.b64encode(np.asarray(a, t).tobytes()).decode()
        return {"mesh": True, "key": self._key, "box": self.box.tolist(), "scale": scale, "idx": b64(k, "<u4"), "at": b64(self.P[k], "<f4"),
                "disp": b64(np.round(self.disp[k] / scale), "<i2")}

    def moved(self):
        return np.abs(self.disp).max(axis=1) > MOVED

    def for_window(self, ref, have, first):
        """first: the number of the solid's first face among the part's"""
        out = {"key": self._key, "part": ref["part"], "mesh": True, "c": ref["c"], "box": self.box.tolist(), "count": len(self.P)}
        if self.data.get("disp") and self.data.get("key") != self._key:
            out["eased"] = self.encode()
        if self._key not in have:
            b64 = lambda a, t: base64.b64encode(np.asarray(a, t).tobytes()).decode()
            out.update(points=b64(self.P, "<f4"), tris=b64(self.T, "<u4"), lock=b64(self.lock, "u1"), own=b64(self.own + first, "<u4"))
        return out


def carry(was, move, P, near=3):
    """The moves of the points `was` for the points P: from the nearest few, none far from all of them."""
    out = np.zeros(P.shape)
    if len(was) < near:
        return out
    some = was[:: max(1, len(was) // 200)]
    gap = np.median([np.partition(((was - q) ** 2).sum(1), 1)[1] for q in some]) ** 0.5
    lo, hi = was.min(0) - 2 * gap, was.max(0) + 2 * gap
    at = np.flatnonzero(((P >= lo) & (P <= hi)).all(1))
    for s in range(0, len(at), 500):
        i = at[s:s + 500]
        d = ((P[i, None] - was[None]) ** 2).sum(2)
        k = np.argpartition(d, near - 1, axis=1)[:, :near]
        d = np.sqrt(np.take_along_axis(d, k, 1))
        w = 1 / (d + 1e-4 * gap) ** 2
        out[i] = (w[..., None] * move[k]).sum(1) / w.sum(1)[:, None] * np.clip(2.5 - d.min(1) / gap, 0, 1)[:, None]
    return out


# ------------------------------------------------------------------ the checks
def _normals(P, T):
    return np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])


def _pierce(a, b, tri):
    """Which segments a-b go through their triangle."""
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    da, db = ((a - tri[:, 0]) * n).sum(1), ((b - tri[:, 0]) * n).sum(1)
    ok = da * db < 0
    t = np.where(ok, da / np.where(ok, da - db, 1), 0)
    p = a + t[:, None] * (b - a)
    for i in range(3):
        ok &= (np.cross(tri[:, (i + 1) % 3] - tri[:, i], p - tri[:, i]) * n).sum(1) > 0
    return ok


def _cross(A, B):
    """Which pairs of triangles (n, 3, 3) cross."""
    ok = np.zeros(len(A), bool)
    for x, y in ((A, B), (B, A)):
        for i in range(3):
            ok |= _pierce(x[:, i], x[:, (i + 1) % 3], y)
    return ok


def crossings(P, T, was, moved):
    """True when triangles with moved points cross others that they did not cross before, or are folded back flat."""
    hot = np.flatnonzero(moved[T].any(1))
    lo, hi = P[T].min(1).astype("f4"), P[T].max(1).astype("f4")
    for s in range(0, len(hot), 400):
        h = hot[s:s + 400]
        near = np.ones((len(h), len(T)), bool)
        for x in range(3):
            near &= (lo[h, None, x] <= hi[None, :, x]) & (hi[h, None, x] >= lo[None, :, x])
        i, j = np.nonzero(near)
        i = h[i]
        ok = ~(T[i][:, :, None] == T[j][:, None, :]).any((1, 2))
        i, j = i[ok], j[ok]
        x = _cross(P[T[i]], P[T[j]])
        if x.any() and (~_cross(was[T[i[x]]], was[T[j[x]]])).any():
            return True
    e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), axis=1)
    of, k = np.tile(np.arange(len(T)), 3), e[:, 0] * len(P) + e[:, 1]
    o = np.argsort(k, kind="stable")
    q = np.flatnonzero(k[o][1:] == k[o][:-1])
    a, b = of[o][q], of[o][q + 1]
    turn = []
    for X in (P, was):
        n = _normals(X, T)
        n /= np.maximum(np.linalg.norm(n, axis=1), 1e-30)[:, None]
        turn.append((n[a] * n[b]).sum(1))
    return bool(((turn[0] < -0.995) & (turn[1] > -0.9)).any())


def _used(P, T):
    k, t = np.unique(T, return_inverse=True)
    return P[k], t.reshape(-1, 3)


def sculpt(r):
    """The solid with the region's sculpt."""
    moved = r.moved()
    P, T = r.P + r.disp, split_at(r.first, r.rounds, moved)
    rest = [] if r.whole else [f for i, f in enumerate(soup_of(r.solid).faces) if i not in set(r.own.tolist())]
    X, was, Y = P, r.P, T
    if rest:                 # real faces near the sculpt, as triangles
        box = FreeCAD.BoundBox(*P[moved].min(0), *P[moved].max(0))
        near = [f for f in rest if f.BoundBox.intersect(box)]
        if near:
            p, t = Part.makeCompound(near).tessellate(0.05)
            p = np.array([tuple(x) for x in p])
            # the points on the rim get the region's own numbers
            at = {tuple(k): i for i, k in enumerate(_keys(r.P).tolist()) if r.lock[i]}
            num = np.array([at.get(tuple(k), len(P) + i) for i, k in enumerate(_keys(p).tolist())])
            X, was, Y = np.concatenate([P, p]), np.concatenate([r.P, p]), np.concatenate([T, num[np.array(t)]])
    if crossings(X, Y, was, np.r_[moved, np.zeros(len(X) - len(P), bool)]):
        raise FeatureError(CROSSES)
    try:
        if r.whole:
            got = meshfaces.triangles(*_used(P, T), False)
            s = got[0] if len(got) == 1 else None
        else:
            new = meshfaces.plain(*_used(P, T), np.zeros(len(T), int), False)
            c = Part.makeCompound(rest + new.Faces)
            c.sewShape(1e-5)
            s = Part.Solid(c.Shells[0]) if len(c.Shells) == 1 and c.Shells[0].isClosed() else None
    except meshfaces.MeshProblem:
        raise FeatureError("The sculpt squeezes the surface flat in one place. Undo the last stroke or smooth it there")
    if s is None or s.ShapeType != "Solid" or not s.isValid():
        raise FeatureError("The sculpted surface does not make a clean solid here. Undo the last stroke or smooth it a little")
    if s.Volume < 0:
        s.reverse()
    return s
