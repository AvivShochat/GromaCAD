"""Groma topology optimisation core (numpy + scipy, no FreeCAD needed).

A structured grid of 8-node hexahedra (all the same size h) covers the design region. Every element has a
density x in [0, 1]; stiffness E(x) = Emin + x^p (E0 - Emin) (SIMP). Densities are smoothed by a cone filter
(the minimum member size) and updated with optimality criteria until the structure is as stiff as possible for
the material allowed. The linear systems are solved with conjugate gradients preconditioned by a geometric
multigrid V-cycle (Galerkin coarse grids), which keeps 100k-element problems at a few seconds per step.

Grid layout: elements (nx, ny, nz), nodes (nx+1, ny+1, nz+1); node (i, j, k) -> id i + (nx+1) * (j + (ny+1) * k).
Element arrays are indexed e = i + nx * (j + ny * k) (Fortran order of an (nx, ny, nz) array).
Units: mm, N, MPa.
"""
import math
import time

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
from scipy import ndimage


# --------------------------------------------------------------------------- element stiffness
def hex8_stiffness(nu, h=1.0, E=1.0):
    """24x24 stiffness of a cube of side h (2x2x2 Gauss). DOF order: node n -> 3n, 3n+1, 3n+2;
    local nodes in the order (0,0,0) (1,0,0) (1,1,0) (0,1,0) (0,0,1) (1,0,1) (1,1,1) (0,1,1)."""
    c = E / ((1 + nu) * (1 - 2 * nu))
    D = c * np.array([[1 - nu, nu, nu, 0, 0, 0], [nu, 1 - nu, nu, 0, 0, 0], [nu, nu, 1 - nu, 0, 0, 0],
                      [0, 0, 0, (1 - 2 * nu) / 2, 0, 0], [0, 0, 0, 0, (1 - 2 * nu) / 2, 0], [0, 0, 0, 0, 0, (1 - 2 * nu) / 2]])
    corners = np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1], [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], float)
    g = 1 / math.sqrt(3)
    K = np.zeros((24, 24))
    for xi in (-g, g):
        for eta in (-g, g):
            for ze in (-g, g):
                dN = np.zeros((3, 8))
                for a in range(8):
                    sx, sy, sz = corners[a]
                    dN[0, a] = sx * (1 + sy * eta) * (1 + sz * ze) / 8
                    dN[1, a] = sy * (1 + sx * xi) * (1 + sz * ze) / 8
                    dN[2, a] = sz * (1 + sx * xi) * (1 + sy * eta) / 8
                J = h / 2.0
                dN = dN / J
                B = np.zeros((6, 24))
                for a in range(8):
                    B[0, 3 * a] = dN[0, a]
                    B[1, 3 * a + 1] = dN[1, a]
                    B[2, 3 * a + 2] = dN[2, a]
                    B[3, 3 * a] = dN[1, a]; B[3, 3 * a + 1] = dN[0, a]
                    B[4, 3 * a + 1] = dN[2, a]; B[4, 3 * a + 2] = dN[1, a]
                    B[5, 3 * a] = dN[2, a]; B[5, 3 * a + 2] = dN[0, a]
                K += B.T @ D @ B * J ** 3
    return K


LOCAL = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])


class Grid:
    """Connectivity of an nx*ny*nz hex grid."""

    def __init__(self, nx, ny, nz):
        self.n = (nx, ny, nz)
        self.nel = nx * ny * nz
        self.nn = (nx + 1) * (ny + 1) * (nz + 1)
        self.ndof = 3 * self.nn
        i, j, k = np.meshgrid(np.arange(nx), np.arange(ny), np.arange(nz), indexing="ij")
        i, j, k = (a.ravel(order="F") for a in (i, j, k))
        nodes = np.stack([(i + LOCAL[a, 0]) + (nx + 1) * ((j + LOCAL[a, 1]) + (ny + 1) * (k + LOCAL[a, 2])) for a in range(8)], 1)
        self.enodes = nodes.astype(np.int64)                                     # (nel, 8)
        self.edofs = (3 * nodes[:, :, None] + np.arange(3)[None, None, :]).reshape(self.nel, 24)

    def node_xyz(self, origin, h):
        nx, ny, nz = self.n
        ids = np.arange(self.nn)
        i = ids % (nx + 1)
        j = (ids // (nx + 1)) % (ny + 1)
        k = ids // ((nx + 1) * (ny + 1))
        return np.stack([origin[0] + i * h, origin[1] + j * h, origin[2] + k * h], 1)


class Assembler:
    """K(E) = sum_e E_e KE on the structured grid. Every node couples to its 27 neighbours, so K is stored as a
    stencil Kn[node, a, neighbour, b] filled with 64 plain slice-adds (one per pair of element corners), then
    gathered into a CSR matrix whose pattern is built once."""

    def __init__(self, grid, KE, active=None):
        self.KE = KE
        self.grid = grid
        nx, ny, nz = grid.n
        self.offs = [(di, dj, dk) for dk in (-1, 0, 1) for dj in (-1, 0, 1) for di in (-1, 0, 1)]   # ascending node id
        oi = {o: q for q, o in enumerate(self.offs)}
        self.pairs = []
        for la in range(8):
            for lb in range(8):
                o = tuple(int(v) for v in LOCAL[lb] - LOCAL[la])
                self.pairs.append((la, oi[o], KE[3 * la:3 * la + 3, 3 * lb:3 * lb + 3].copy()))
        # CSR pattern: row (node, a), columns (neighbour, b) for neighbours inside the grid
        N = (nx + 1, ny + 1, nz + 1)
        I, J, Kk = np.meshgrid(np.arange(N[0]), np.arange(N[1]), np.arange(N[2]), indexing="ij")
        I, J, Kk = (v.ravel(order="F") for v in (I, J, Kk))
        nn = grid.nn
        valid = np.zeros((nn, 27), bool)
        col_node = np.zeros((nn, 27), np.int64)
        for q, (di, dj, dk) in enumerate(self.offs):
            ii, jj, kk = I + di, J + dj, Kk + dk
            valid[:, q] = (ii >= 0) & (ii < N[0]) & (jj >= 0) & (jj < N[1]) & (kk >= 0) & (kk < N[2])
            col_node[:, q] = ii + N[0] * (jj + N[1] * kk)
        V = np.broadcast_to(valid[:, None, :, None], (nn, 3, 27, 3))
        C = 3 * col_node[:, None, :, None] + np.arange(3)[None, None, None, :]
        C = np.broadcast_to(C, (nn, 3, 27, 3))
        self.take = np.flatnonzero(V.ravel())
        self.indices = C.ravel()[self.take].astype(np.int32)
        per_row = valid.sum(1)
        self.indptr = np.concatenate([[0], np.cumsum(np.repeat(per_row * 3, 3))]).astype(np.int64)
        self.n = grid.ndof
        self.N = N
        self.rows = np.repeat(np.arange(self.n), np.diff(self.indptr))
        self.diag = np.flatnonzero(self.rows == self.indices)
        self.bc = None

    def set_fixed(self, fixed):
        """Supports: rows and columns of fixed dofs become identity."""
        self.bc = (~fixed[self.rows]) & (~fixed[self.indices])
        self.fixdiag = self.diag[fixed[self.rows[self.diag]]]

    def matrix(self, Ee):
        nx, ny, nz = self.grid.n
        N = self.N
        E = Ee.reshape((nx, ny, nz), order="F")
        # Kn indexed [i, j, k, a, neighbour, b] in node (Fortran) order
        Kn = np.zeros((N[0], N[1], N[2], 3, 27, 3), order="F")
        for la, q, blk in self.pairs:
            di, dj, dk = LOCAL[la]
            Kn[di:di + nx, dj:dj + ny, dk:dk + nz, :, q, :] += E[:, :, :, None, None] * blk[None, None, None, :, :]
        data = Kn.reshape((-1, 3, 27, 3), order="F").ravel()[self.take]
        if self.bc is not None:
            data *= self.bc
            data[self.fixdiag] = 1.0
        return sp.csr_matrix((data, self.indices, self.indptr), shape=(self.n, self.n))


# --------------------------------------------------------------------------- multigrid
def prolongation_1d(n):
    """Linear interpolation from n//2+1 coarse nodes to n+1 fine nodes (n even)."""
    nc = n // 2
    rows, cols, vals = [], [], []
    for i in range(n + 1):
        if i % 2 == 0:
            rows.append(i); cols.append(i // 2); vals.append(1.0)
        else:
            rows += [i, i]; cols += [i // 2, i // 2 + 1]; vals += [0.5, 0.5]
    return sp.csr_matrix((vals, (rows, cols)), shape=(n + 1, nc + 1))


def prolongation(n):
    nx, ny, nz = n
    P = sp.kron(prolongation_1d(nz), sp.kron(prolongation_1d(ny), prolongation_1d(nx)))
    return sp.kron(P, sp.identity(3), format="csr")


class Multigrid:
    def __init__(self, K, grid_n, levels):
        self.A = [K]
        self.P = []
        self.D = []
        n = grid_n
        for _ in range(levels):
            if any(v % 2 or v < 4 for v in n):
                break
            P = prolongation(n)
            self.P.append(P)
            self.A.append((P.T @ self.A[-1] @ P).tocsr())
            n = tuple(v // 2 for v in n)
        # Chebyshev smoother on the Jacobi-scaled operator: much more robust than damped Jacobi when the
        # stiffness jumps by orders of magnitude between solid and void (4-8x fewer CG steps here)
        self.deg = 4
        for A in self.A:
            d = A.diagonal().copy()
            d[d <= 0] = 1.0
            Di = 1.0 / d
            v = np.random.RandomState(0).rand(A.shape[0])
            lm = 1.0
            for _ in range(15):
                v = Di * (A @ v)
                lm = np.linalg.norm(v) or 1.0
                v /= lm
            self.D.append((Di, 0.055 * lm, 1.1 * lm))
        self.coarse = spla.splu(self.A[-1].tocsc())

    def smooth(self, lvl, b, x):
        A = self.A[lvl]
        Di, a, bb = self.D[lvl]
        th, de = (bb + a) / 2, (bb - a) / 2
        sig = th / de
        rho = 1 / sig
        r = Di * (b - A @ x)
        d = r / th
        for _ in range(self.deg):
            x = x + d
            r = r - Di * (A @ d)
            rho1 = 1 / (2 * sig - rho)
            d = rho1 * rho * d + 2 * rho1 / de * r
            rho = rho1
        return x + d

    def vcycle(self, lvl, b):
        if lvl == len(self.A) - 1:
            return self.coarse.solve(b)
        x = self.smooth(lvl, b, np.zeros_like(b))
        r = b - self.A[lvl] @ x
        x = x + self.P[lvl] @ self.vcycle(lvl + 1, self.P[lvl].T @ r)
        return self.smooth(lvl, b, x)

    def solve(self, b, x0=None, tol=1e-6, maxit=200):
        A = self.A[0]
        x = np.zeros_like(b) if x0 is None else x0.copy()
        r = b - A @ x
        nb = np.linalg.norm(b) or 1.0
        z = self.vcycle(0, r)
        p = z.copy()
        rz = r @ z
        for it in range(maxit):
            Ap = A @ p
            a = rz / (p @ Ap)
            x += a * p
            r -= a * Ap
            if np.linalg.norm(r) / nb < tol:
                return x, it + 1
            z = self.vcycle(0, r)
            rz2 = r @ z
            p = z + (rz2 / rz) * p
            rz = rz2
        return x, maxit


# --------------------------------------------------------------------------- filter
def cone_kernel(r):
    R = int(math.ceil(r)) - 1 if r > 1 else 0
    ax = np.arange(-R, R + 1)
    X, Y, Z = np.meshgrid(ax, ax, ax, indexing="ij")
    w = np.maximum(0.0, r - np.sqrt(X ** 2 + Y ** 2 + Z ** 2))
    return w


class Filter:
    """Density filter restricted to the elements that may hold material (others don't dilute it)."""

    def __init__(self, n, r, domain):
        self.n = n
        self.k = cone_kernel(r)
        self.mask = domain.reshape(n, order="F").astype(float)
        self.norm = ndimage.convolve(self.mask, self.k, mode="constant")
        self.norm[self.norm <= 0] = 1.0

    def fwd(self, x):
        X = x.reshape(self.n, order="F") * self.mask
        return (ndimage.convolve(X, self.k, mode="constant") / self.norm).ravel(order="F")

    def back(self, g):
        G = g.reshape(self.n, order="F") / self.norm
        return (ndimage.convolve(G, self.k, mode="constant") * self.mask).ravel(order="F")


# --------------------------------------------------------------------------- the optimiser
def optimise(grid, h, nu, E0, design, keep, fixed_dofs, F, volfrac, rmin, body=None, penal=3.0, maxit=60,
             tol=0.01, Emin_rel=1e-6, on_iter=None, cancelled=None, levels=4):
    """design: bool per element, may change; keep: bool per element, always solid.
    Elements in neither are empty. F: nodal load vector (ndof). body: per-element nodal force of a fully dense
    element (nel, 24) for self weight, or None. volfrac: fraction of the design elements to fill.
    Returns (xPhys, history)."""
    nel = grid.nel
    active = design | keep
    KE = hex8_stiffness(nu, h, 1.0)
    asm = Assembler(grid, KE)
    fixed = np.zeros(grid.ndof, bool)
    fixed[fixed_dofs] = True
    # dofs of nodes not touching any active element: pin them (keeps K regular)
    used = np.zeros(grid.nn, bool)
    used[grid.enodes[active].ravel()] = True
    fixed |= np.repeat(~used, 3)
    free = ~fixed
    asm.set_fixed(fixed)
    filt = Filter(grid.n, rmin, active)
    x = np.where(keep, 1.0, np.where(design, volfrac, 0.0))
    nd = max(int(design.sum()), 1)
    Emin = E0 * Emin_rel
    hist = []
    U = None
    t0 = time.time()
    beta = 1.0
    for it in range(1, maxit + 1):
        if cancelled and cancelled():
            break
        xt = filt.fwd(x)
        xt = np.where(keep, 1.0, np.where(design, xt, 0.0))
        Ee = Emin + xt ** penal * (E0 - Emin)
        K = asm.matrix(Ee)
        Ft = F.copy()
        if body is not None:
            np.add.at(Ft, grid.edofs.ravel(), (body * xt[:, None]).ravel())
        Ft[fixed] = 0
        mg = Multigrid(K, grid.n, levels)
        U, cg_it = mg.solve(Ft, U, tol=1e-4 if it > 1 else 1e-6)
        Ue = U[grid.edofs]
        ce = np.einsum("ij,jk,ik->i", Ue, KE, Ue)
        comp = float(np.sum(Ee * ce))
        dc = -penal * xt ** (penal - 1) * (E0 - Emin) * ce
        if body is not None:
            dc += 2.0 * np.einsum("ij,ij->i", Ue, body)
        dc = np.where(design, dc, 0.0)
        dv = np.where(design, 1.0, 0.0)
        dc = filt.back(dc)
        dv = filt.back(dv)
        dc = np.minimum(dc, 0.0)
        # optimality criteria with bisection on the volume
        l1, l2, move = 0.0, 1e9, 0.2
        xd = x[design]
        B = np.sqrt(np.maximum(-dc[design] / np.maximum(dv[design], 1e-12), 0))
        xnew = xd
        for _ in range(80):
            lm = 0.5 * (l1 + l2)
            xnew = np.clip(xd * B / math.sqrt(lm), np.maximum(0, xd - move), np.minimum(1, xd + move))
            xn_full = x.copy()
            xn_full[design] = xnew
            vol = filt.fwd(xn_full)[design].sum() / nd
            if vol > volfrac:
                l1 = lm
            else:
                l2 = lm
            if (l2 - l1) / (l1 + l2 + 1e-30) < 1e-4:
                break
        change = float(np.abs(xnew - xd).max()) if xd.size else 0.0
        x[design] = xnew
        vol_now = float(xt[design].sum() / nd)
        hist.append({"it": it, "compliance": comp, "volume": vol_now, "change": change, "cg": cg_it, "time": time.time() - t0})
        if on_iter:
            on_iter(it, comp, vol_now, change, cg_it, xt)
        if it > 10 and change < tol:
            break
        if it > 20:   # OC can keep flipping a few grey elements: stop once the stiffness has settled
            c5 = [q["compliance"] for q in hist[-6:]]
            if (max(c5) - min(c5)) / max(abs(c5[-1]), 1e-30) < 2e-3:
                break
    xt = filt.fwd(x)
    xt = np.where(keep, 1.0, np.where(design, xt, 0.0))
    return xt, hist, U


# --------------------------------------------------------------------------- surfaces
# Kuhn split of a cube into 6 tetrahedra around its main diagonal (corner 0 -> corner 6). Every cube of the
# grid is split the same way, so neighbouring cubes agree on the shared faces and the surface is watertight.
CUBE = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])
TETS = np.array([[0, 1, 2, 6], [0, 2, 3, 6], [0, 3, 7, 6], [0, 7, 4, 6], [0, 4, 5, 6], [0, 5, 1, 6]])


def isosurface(F, origin, h, level=0.5):
    """Triangle mesh (verts (n,3), tris (m,3)) of {F > level} for a field sampled on grid points
    origin + (i, j, k) * h. Marching tetrahedra; vertices are shared along grid edges; normals point out."""
    F = np.asarray(F, float).copy()
    F[F == level] = level + 1e-9
    n0, n1, n2 = F.shape
    inside = F > level
    # cubes with mixed corners
    c = np.zeros((n0 - 1, n1 - 1, n2 - 1), np.int8)
    for (a, b, d) in CUBE:
        c += inside[a:n0 - 1 + a, b:n1 - 1 + b, d:n2 - 1 + d]
    ci, cj, ck = np.nonzero((c > 0) & (c < 8))
    if not len(ci):
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    pid = lambda i, j, k: (i * n1 + j) * n2 + k
    corner = np.stack([pid(ci + a, cj + b, ck + d) for (a, b, d) in CUBE], 1)        # (nc, 8)
    T = corner[:, TETS].reshape(-1, 4)                                                 # (6nc, 4)
    Ff = F.ravel()
    ins = Ff[T] > level
    cnt = ins.sum(1)
    tris = []
    # one corner differs: one triangle around it
    for want in (1, 3):
        sel = cnt == want
        if not sel.any():
            continue
        t = T[sel]
        odd = ins[sel] if want == 1 else ~ins[sel]
        o = np.argmax(odd, 1)
        rest = np.array([[1, 2, 3], [0, 2, 3], [0, 1, 3], [0, 1, 2]])[o]
        v = t[np.arange(len(t)), o]
        r = np.take_along_axis(t, rest, 1)
        tris.append(np.stack([np.stack([v, r[:, q]], 1) for q in range(3)], 1))     # (m, 3 edges, 2)
    sel = cnt == 2
    if sel.any():
        t = T[sel]
        order = np.argsort(~ins[sel], 1, kind="stable")                                  # inside corners first
        s4 = np.take_along_axis(t, order, 1)
        a, b, cc, d = s4[:, 0], s4[:, 1], s4[:, 2], s4[:, 3]
        e = lambda p, q: np.stack([p, q], 1)
        tris.append(np.stack([e(a, cc), e(a, d), e(b, d)], 1))
        tris.append(np.stack([e(a, cc), e(b, d), e(b, cc)], 1))
    E = np.concatenate(tris, 0)                                                         # (m, 3, 2) grid-point pairs
    lo, hi = np.minimum(E[..., 0], E[..., 1]), np.maximum(E[..., 0], E[..., 1])
    key = lo * (n0 * n1 * n2) + hi
    uk, inv = np.unique(key.ravel(), return_inverse=True)
    ea, eb = uk // (n0 * n1 * n2), uk % (n0 * n1 * n2)

    def xyz(p):
        i, rem = np.divmod(p, n1 * n2)
        j, k = np.divmod(rem, n2)
        return np.stack([i, j, k], 1).astype(float)
    fa, fb = Ff[ea], Ff[eb]
    w = ((level - fa) / (fb - fa))[:, None]
    V = xyz(ea) * (1 - w) + xyz(eb) * w
    V = np.asarray(origin, float)[None, :] + V * h
    tri = inv.reshape(-1, 3)
    # orient: normal along -grad F (out of the material)
    P = V[tri]
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ein = np.where((Ff[E[:, 0, 0]] > level)[:, None], 0, 1)
    pin = xyz(np.take_along_axis(E[:, 0, :], ein, 1)[:, 0]) * h + np.asarray(origin)[None, :]
    flip = np.einsum("ij,ij->i", nrm, P[:, 0] - pin) < 0
    tri[flip] = tri[flip][:, [0, 2, 1]]
    good = (tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])
    return V, tri[good]


def adjacency(nv, tri):
    r = np.concatenate([tri[:, 0], tri[:, 1], tri[:, 2], tri[:, 1], tri[:, 2], tri[:, 0]])
    c = np.concatenate([tri[:, 1], tri[:, 2], tri[:, 0], tri[:, 0], tri[:, 1], tri[:, 2]])
    A = sp.coo_matrix((np.ones(len(r)), (r, c)), shape=(nv, nv)).tocsr()
    A.data[:] = 1.0
    deg = np.asarray(A.sum(1)).ravel()
    deg[deg == 0] = 1
    return sp.diags(1.0 / deg) @ A


def taubin(V, tri, iterations=12, lam=0.5, mu=-0.53, pinned=None):
    """Smooths the surface without shrinking it (Taubin lambda|mu). pinned: bool per vertex kept in place."""
    W = adjacency(len(V), tri)
    V = V.copy()
    keep = None if pinned is None else pinned[:, None]
    for _ in range(iterations):
        for f in (lam, mu):
            D = W @ V - V
            if keep is not None:
                D = np.where(keep, 0.0, D)
            V = V + f * D
    return V


def mesh_volume(V, tri):
    P = V[tri]
    return float(np.einsum("ij,ij->i", P[:, 0], np.cross(P[:, 1], P[:, 2])).sum() / 6.0)


def vertex_normals(V, tri):
    P = V[tri]
    fn = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    N = np.zeros_like(V)
    for q in range(3):
        np.add.at(N, tri[:, q], fn)
    L = np.linalg.norm(N, axis=1)
    L[L == 0] = 1
    return N / L[:, None]


def resample(x, origin, h, step, extra=None):
    """Element densities (cell centres origin + (i + .5) h) -> a smooth field on a lattice of spacing `step`
    that reaches one cell past the grid (so the surface closes). Cubic spline, values clipped to [0, 1].
    Returns (field, lattice origin)."""
    nx, ny, nz = x.shape
    pad = np.pad(x, 2)
    lo = np.asarray(origin, float) - h
    n = [int(math.ceil((s + 2) * h / step)) + 1 for s in (nx, ny, nz)]
    axes = [lo[d] + np.arange(n[d]) * step for d in range(3)]
    # index of a point in the padded array: (p - origin) / h - 0.5 + 2
    u = [(a - origin[d]) / h - 0.5 + 2 for d, a in enumerate(axes)]
    G = np.meshgrid(*u, indexing="ij")
    F = ndimage.map_coordinates(pad, [g.ravel() for g in G], order=3, mode="constant", cval=0.0).reshape(n)
    np.clip(F, 0, 1, out=F)
    return F, lo, axes
