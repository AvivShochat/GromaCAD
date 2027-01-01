"""The brushes of ui/clay.js for AI agents: the same strokes, worked out with numpy on the same points, and written as the
same patches, so that a sculpt an agent made can be opened and continued in the window, and the other way round.

Clay and MeshClay of the window are one thing here: numbered points with a place, the unsculpted place and normal, a lock,
and neighbours. tests/organic_agent.py compares the result with the window's code."""
import base64

import numpy as np

from . import grid

STEP = 0.25             # of the radius, between two touches of a stroke
BRUSHES = ("clay", "inflate", "crease", "smooth", "flatten", "erase", "grab")


def _raw(text, t):
    return np.frombuffer(base64.b64decode(text), t)


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def _fall(t):
    return np.maximum(0, 1 - t * t) ** 2


class Net:
    """One patch as the engine described it for the window (builder._for_window, trimesh.Region.for_window)."""

    def __init__(self, lay, data):
        self.lay, self.mesh, self.data = lay, bool(lay.get("mesh")), lay.get("eased") or data or {}
        if self.mesh:
            self.B = _raw(lay["points"], "<f4").reshape(-1, 3).astype(float)
            self.T = _raw(lay["tris"], "<u4").reshape(-1, 3).astype(np.int64)
            self.lock = _raw(lay["lock"], "u1").astype(bool)
            self.N = self.normals(self.B)
            e = np.concatenate([self.T[:, [0, 1]], self.T[:, [1, 2]], self.T[:, [2, 0]]])
            self.edges = np.unique(np.concatenate([e, e[:, ::-1]]), axis=0)
        else:
            self.shape = nu, nv = tuple(lay["grid"])
            self.wrap = lay["wrap"]
            self.B, self.tu, self.N = (_raw(lay["points"], "<f4").reshape(3, -1, 3).astype(float))
            self.tv = np.cross(self.N, self.tu)
            self.lock = np.frombuffer(lay["lock"].encode(), "u1") == ord("1")
            k, e = np.arange(nu * nv).reshape(nu, nv), []
            for ax in (0, 1):
                q = np.roll(k, -1, ax)
                a, b = (k, q) if self.wrap[ax] else (k.take(range(k.shape[ax] - 1), ax), q.take(range(k.shape[ax] - 1), ax))
                e += [np.stack([a.ravel(), b.ravel()], 1), np.stack([b.ravel(), a.ravel()], 1)]
            self.edges = np.concatenate(e)
        self.start()

    def start(self):
        """The sculpt there is already."""
        d, self.P = self.data, self.B.copy()
        if not d.get("disp"):
            return
        if self.mesh:
            self.P[_raw(d["idx"], "<u4")] += _raw(d["disp"], "<i2").reshape(-1, 3) * float(d["scale"])
        else:
            m = grid.decode(d["disp"], d["scale"], *self.shape).reshape(-1, 3)
            was, now = d.get("size"), self.lay["size"]
            if was and min(was) > 0:
                m = m * [now[0] / was[0], now[1] / was[1], 1]
            self.P += m[:, :1] * self.tu + m[:, 1:2] * self.tv + m[:, 2:] * self.N
        self.P[self.lock] = self.B[self.lock]

    def normals(self, P):
        if self.mesh:
            n, t = np.zeros(P.shape), self.T
            q = np.cross(P[t[:, 1]] - P[t[:, 0]], P[t[:, 2]] - P[t[:, 0]])
            for a in range(3):
                for x in range(3):
                    n[:, x] += np.bincount(t[:, a], q[:, x], len(P))
            return _unit(n)
        G = P.reshape(*self.shape, 3)

        def slope(ax):
            if self.wrap[ax]:
                return np.roll(G, -1, ax) - np.roll(G, 1, ax)
            p = np.concatenate([G.take([0], ax), G, G.take([-1], ax)], ax)
            n = p.shape[ax]
            return p.take(range(2, n), ax) - p.take(range(n - 2), ax)
        return _unit(np.cross(slope(0), slope(1))).reshape(-1, 3)

    def side(self, side, deep=0):
        k = np.arange(len(self.B)).reshape(self.shape)
        k = k if side < 2 else k.T
        return k[deep if side % 2 == 0 else -1 - deep]

    def patch(self):
        """What the document stores."""
        D = self.P - self.B
        if self.mesh:
            return grid.mesh_patch(self.lay["key"], self.lay["box"], self.B, D, self.edges)
        d = np.stack([(D * x).sum(1) for x in (self.tu, self.tv, self.N)], 1).reshape(*self.shape, 3)
        disp, scale = grid.encode(d) if np.abs(d).max() > 1e-6 else ("", 0)
        return {"disp": disp, "scale": scale, "grid": list(self.shape), "wrap": self.wrap, "size": self.lay["size"], "dir": self.lay["dir"]}


class Body:
    """All the patches as one set of points."""

    def __init__(self, nets, links):
        self.nets = nets
        self.at = np.cumsum([0] + [len(n.B) for n in nets])
        cat = lambda k: np.concatenate([getattr(n, k) for n in nets])
        self.P, self.B, self.N, self.lock = cat("P"), cat("B"), cat("N"), cat("lock")
        self.mesh = np.concatenate([np.full(len(n.B), n.mesh) for n in nets])
        self.pairs, e = np.zeros((0, 2), int), [n.edges + a for n, a in zip(nets, self.at)]
        self.seam = np.zeros(len(self.P), bool)
        for a, sa, b, sb, rev in links:
            turn = slice(None, None, -1) if rev else slice(None)
            A, B = nets[a].side(sa) + self.at[a], (nets[b].side(sb) + self.at[b])[turn]
            self.pairs = np.concatenate([self.pairs, np.stack([A, B], 1)])
            self.seam[A] = self.seam[B] = True
            e += [np.stack([A, (nets[b].side(sb, 1) + self.at[b])[turn]], 1), np.stack([B, nets[a].side(sa, 1) + self.at[a]], 1)]
        self.a, self.b = np.concatenate(e).T
        self.count = np.bincount(self.a, minlength=len(self.P))
        self.can = np.where(self.mesh, self.count > 0, self.count == 4)     # a rim point of a grid has no neighbour on one side

    def sew(self):
        if len(self.pairs):
            a, b = self.pairs.T
            self.P[a] = self.P[b] = (self.P[a] + self.P[b]) / 2

    def normals(self):
        n = np.concatenate([x.normals(self.P[a:b]) for x, a, b in zip(self.nets, self.at, self.at[1:])])
        if len(self.pairs):
            a, b = self.pairs.T
            n[a] = n[b] = _unit(n[a] + n[b])
        return n

    def average(self, V):
        s = np.stack([np.bincount(self.a, V[self.b, x], len(V)) for x in range(3)], 1)
        return np.where(self.can[:, None], s / np.maximum(self.count, 1)[:, None] - V, 0)

    def near(self, c, r, n):
        d = np.linalg.norm(self.P - c, axis=1)
        face = np.minimum(1, (self.N @ n + 0.5) * 2)         # the far side of a thin wall is left alone
        k = np.flatnonzero((d < r) & ~self.lock & (face > 0))
        return k, face[k] * _fall(d[k] / r)

    def relax(self, k, w, s, full, rounds=1):
        for _ in range(rounds):
            e = self.average(self.P - self.B)
            if full:
                raw = self.mesh | self.seam
                if raw[k].any():
                    e[raw] = self.average(self.P)[raw]
            else:
                n = self.normals()
                e -= (e * n).sum(1)[:, None] * n
            self.P[k] += e[k] * (s * w)[:, None]
            self.sew()

    def dab(self, brush, c, r, s, sign, n):
        k, w = self.near(c, r, n)
        if not len(k):
            return 0
        if brush == "smooth":
            self.relax(k, w, s, True, 2)
            return len(k)
        q = self.normals()[k]
        up, mid, p = _unit((q * w[:, None]).sum(0)), (self.P[k] * w[:, None]).sum(0) / max(w.sum(), 1e-12), self.P[k]
        step, W = 0.12 * r * s * sign, w[:, None]
        if brush == "clay":
            p = p + W * step * up
        elif brush == "inflate":
            p = p + W * step * q
        elif brush == "flatten":
            p = p - W * 0.5 * s * ((p - mid) @ up)[:, None] * up
        elif brush == "crease":
            d = c - p
            p = p + W * (0.12 * s * (d - (d @ up)[:, None] * up) + W * step * 0.6 * up)
        elif brush == "erase":
            p = p + (self.B[k] - p) * W * s * 0.4
        self.P[k] = p
        self.sew()
        if brush in ("clay", "inflate"):
            self.relax(k, w, 0.25, False)
        return len(k)

    def grab(self, holds, r):
        """holds: [(place, normal, move)], several for mirror images. They add up where they overlap."""
        found = [(self.near(c, r, n), m) for c, n, m in holds]
        for (k, w), m in found:
            self.P[k] += w[:, None] * m
        self.sew()
        for (k, w), _ in found:
            if len(k):
                self.relax(k, w, 0.5, False, 4)
        return sum(len(k) for (k, _), _ in found)

    def on_surface(self, p, net):
        """(the place on the sculpted surface nearest to p, the unsculpted normal there); net: which patch it is on"""
        i = slice(self.at[net], self.at[net + 1])
        k = int(((self.P[i] - p) ** 2).sum(1).argmin()) + self.at[net]
        n = self.normals()[k]
        return p - ((p - self.P[k]) @ n) * n, self.N[k]

    def patches(self):
        for n, a, b in zip(self.nets, self.at, self.at[1:]):
            n.P = self.P[a:b]
        return [n.patch() for n in self.nets]


def along(path, r):
    """Points along a path, close enough for touches to run into each other. -> (points, how many touches add up at one place)"""
    p = np.asarray(path, float).reshape(-1, 3)
    out = [p[0]]
    for a, b in zip(p, p[1:]):
        n = max(1, int(np.ceil(np.linalg.norm(b - a) / (STEP * r))))
        out += [a + (b - a) * i / n for i in range(1, n + 1)]
    q = np.array(out)
    return q, max(_fall(np.minimum(np.linalg.norm(q - x, axis=1) / r, 1)).sum() for x in q)


def passes(brush, depth, r, adds):
    """(how many times over the path, strength) for a height of depth mm"""
    one = 0.12 * r * adds * (0.6 if brush == "crease" else 1)
    n = max(1, int(np.ceil(abs(depth) / one)))
    return n, abs(depth) / one / n
