// The sculpting engine: a grid of control points over a flat face, moved by brushes. No three.js and no DOM in here, so
// it can be tested on its own (tests/organic_clay.test.mjs).
//
// Everything is in the face's own frame in mm: x and y along the face, z out of it. The points are the control points of
// one bicubic B-spline surface (knots at 0, 1, 2 ... cells, clamped ends), the same surface plugins/organic/engine/grid.py
// hands to the exact engine. What is drawn are the surface's points at the knots, so the view shows the real surface.

export function greville(n) {
  const s = n - 3, k = [0, 0, 0];
  for (let i = 0; i <= s; i++) k.push(i);
  k.push(s, s, s);
  return Float64Array.from({ length: n }, (_, i) => (k[i + 1] + k[i + 2] + k[i + 3]) / 3);
}

// value and slope weights of the 4 control points (from index i) that shape the curve at parameter t, in s cells
export function basis(t, s) {
  const i = Math.min(s - 1, Math.max(0, Math.floor(t)));
  const U = (j) => Math.min(s, Math.max(0, j - 3));
  const N = [1, 0, 0, 0], L = [0, 0, 0, 0], R = [0, 0, 0, 0];
  let low = null;
  for (let p = 1; p <= 3; p++) {
    L[p] = t - U(i + 3 + 1 - p); R[p] = U(i + 3 + p) - t;
    if (p === 3) low = N.slice(0, 3);
    let saved = 0;
    for (let r = 0; r < p; r++) {
      const q = N[r] / (R[r + 1] + L[p - r]);
      N[r] = saved + R[r + 1] * q;
      saved = L[p - r] * q;
    }
    N[p] = saved;
  }
  const D = [0, 0, 0, 0];
  for (let r = 0; r < 4; r++) {
    const a = U(i + r + 3) - U(i + r), b = U(i + r + 4) - U(i + r + 1);
    D[r] = 3 * ((r > 0 && a > 0 ? low[r - 1] / a : 0) - (r < 3 && b > 0 ? low[r] / b : 0));
  }
  return { i, N, D };
}

const smooth = (t) => { const s = Math.max(0, 1 - t * t); return s * s; };       // 1 in the middle of the brush, 0 at its rim

export class Clay {
  // grid: [nu, nv]; size: [length, width] in mm; lock: truthy for the points that must stay
  constructor({ grid, size, lock }) {
    [this.nu, this.nv] = grid;
    [this.L, this.W] = size;
    const { nu, nv } = this, n = nu * nv;
    this.lock = Uint8Array.from({ length: n }, (_, k) => (+lock[k] ? 1 : 0));
    this.gu = greville(nu).map((x) => x / (nu - 3) * this.L);
    this.gv = greville(nv).map((x) => x / (nv - 3) * this.W);
    this.p = new Float64Array(n * 3);            // the control points
    this.reset();
    this.mu = nu - 2; this.mv = nv - 2;          // drawn points: one per knot
    this.bu = Array.from({ length: this.mu }, (_, i) => basis(i, nu - 3));
    this.bv = Array.from({ length: this.mv }, (_, j) => basis(j, nv - 3));
    this.pos = new Float32Array(this.mu * this.mv * 3);
    this.nrm = new Float32Array(this.mu * this.mv * 3);
    this.update();
  }

  reset() {
    for (let i = 0, k = 0; i < this.nu; i++) for (let j = 0; j < this.nv; j++, k += 3) {
      this.p[k] = this.gu[i]; this.p[k + 1] = this.gv[j]; this.p[k + 2] = 0;
    }
  }

  triangles() {
    const { mu, mv } = this, idx = new Uint32Array((mu - 1) * (mv - 1) * 6);
    let k = 0;
    for (let i = 0; i < mu - 1; i++) for (let j = 0; j < mv - 1; j++) {
      const a = i * mv + j, b = a + mv;
      idx.set((i + j) % 2 ? [a, b, a + 1, b, b + 1, a + 1] : [a, b, b + 1, a, b + 1, a + 1], k); k += 6;
    }
    return idx;
  }

  // drawn points and normals from the control points, all or only those the points in box [i0, i1, j0, j1] shape
  update(box = [0, this.nu - 1, 0, this.nv - 1]) {
    const { p, nv, mu, mv, bu, bv, pos, nrm } = this;
    const i0 = Math.max(0, box[0] - 3), i1 = Math.min(mu - 1, box[1]), j0 = Math.max(0, box[2] - 3), j1 = Math.min(mv - 1, box[3]);
    for (let i = i0; i <= i1; i++) {
      const A = bu[i];
      for (let j = j0; j <= j1; j++) {
        const B = bv[j];
        let x = 0, y = 0, z = 0, ax = 0, ay = 0, az = 0, bx = 0, by = 0, bz = 0;
        for (let a = 0; a < 4; a++) {
          const na = A.N[a], da = A.D[a];
          if (!na && !da) continue;
          for (let b = 0; b < 4; b++) {
            const k = ((A.i + a) * nv + B.i + b) * 3, w = na * B.N[b], wu = da * B.N[b], wv = na * B.D[b];
            const X = p[k], Y = p[k + 1], Z = p[k + 2];
            x += w * X; y += w * Y; z += w * Z;
            ax += wu * X; ay += wu * Y; az += wu * Z;
            bx += wv * X; by += wv * Y; bz += wv * Z;
          }
        }
        const k = (i * mv + j) * 3;
        const nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx, l = Math.hypot(nx, ny, nz) || 1;
        pos[k] = x; pos[k + 1] = y; pos[k + 2] = z;
        nrm[k] = nx / l; nrm[k + 1] = ny / l; nrm[k + 2] = nz / l;
      }
    }
  }

  // the drawn normal nearest to control point (i, j)
  normalAt(i, j) {
    const k = (Math.min(this.mu - 1, Math.max(0, i - 1)) * this.mv + Math.min(this.mv - 1, Math.max(0, j - 1))) * 3;
    return [this.nrm[k], this.nrm[k + 1], this.nrm[k + 2]];
  }

  // unlocked points within r of c: { k: [point numbers], w: [weights], box }
  near(c, r) {
    const { p, nu, nv, lock } = this, k = [], w = [], box = [nu, -1, nv, -1], r2 = r * r;
    for (let i = 0, n = 0; i < nu; i++) for (let j = 0; j < nv; j++, n++) {
      if (lock[n]) continue;
      const dx = p[n * 3] - c[0], dy = p[n * 3 + 1] - c[1], dz = p[n * 3 + 2] - c[2], d2 = dx * dx + dy * dy + dz * dz;
      if (d2 >= r2) continue;
      k.push(n); w.push(smooth(Math.sqrt(d2) / r));
      if (i < box[0]) box[0] = i; if (i > box[1]) box[1] = i; if (j < box[2]) box[2] = j; if (j > box[3]) box[3] = j;
    }
    return { k, w, box };
  }

  // One touch of a brush at c (mm, on the surface). s: strength 0..1, sign: -1 pushes in.
  dab(brush, c, r, s, sign = 1) {
    const at = this.near(c, r), { p, nv } = this;
    if (!at.k.length) return null;
    const n = [0, 0, 0], mid = [0, 0, 0];
    let W = 0;
    const normals = at.k.map((k) => this.normalAt((k / nv) | 0, k % nv));
    at.k.forEach((k, m) => {
      const w = at.w[m]; W += w;
      for (let a = 0; a < 3; a++) { n[a] += w * normals[m][a]; mid[a] += w * p[k * 3 + a]; }
    });
    const l = Math.hypot(...n) || 1;
    for (let a = 0; a < 3; a++) { n[a] /= l; mid[a] /= W || 1; }
    const step = 0.12 * r * s * sign;
    if (brush === 'smooth') this.relax(at, s, 2, true);
    else at.k.forEach((k, m) => {
      const w = at.w[m], q = k * 3;
      if (brush === 'clay') for (let a = 0; a < 3; a++) p[q + a] += w * step * n[a];
      else if (brush === 'inflate') for (let a = 0; a < 3; a++) p[q + a] += w * step * normals[m][a];
      else if (brush === 'flatten') {
        const h = (p[q] - mid[0]) * n[0] + (p[q + 1] - mid[1]) * n[1] + (p[q + 2] - mid[2]) * n[2];
        for (let a = 0; a < 3; a++) p[q + a] -= w * 0.5 * s * h * n[a];
      } else if (brush === 'crease') {      // pinch towards the middle and pull a ridge (sign -1: cut a groove)
        const d = [c[0] - p[q], c[1] - p[q + 1], c[2] - p[q + 2]], h = d[0] * n[0] + d[1] * n[1] + d[2] * n[2];
        for (let a = 0; a < 3; a++) p[q + a] += w * (0.12 * s * (d[a] - h * n[a]) + w * step * 0.6 * n[a]);
      } else if (brush === 'erase') {
        const i = (k / nv) | 0, j = k % nv, e = w * s * 0.4;
        p[q] += (this.gu[i] - p[q]) * e; p[q + 1] += (this.gv[j] - p[q + 1]) * e; p[q + 2] -= p[q + 2] * e;
      }
    });
    if (brush === 'clay' || brush === 'inflate') this.relax(at, 0.25, 1, false);
    this.update(at.box);
    return at.box;
  }

  // Move points towards the middle of their neighbours: all of the way for the Smooth brush, or (full: false) only
  // along the surface, which spreads stretched points out again and keeps the shape.
  relax(at, s, rounds, full) {
    const { p, nv } = this, out = new Float64Array(at.k.length * 3);
    for (let round = 0; round < rounds; round++) {
      at.k.forEach((k, m) => {
        // an unlocked point is never in the outer row, so it has all four neighbours. Uneven spacing at the ends (the
        // clamped knots) must not pull a flat face out of shape, so the flat grid's own offsets are taken off.
        const i = (k / nv) | 0, j = k % nv, q = k * 3, u = (k - nv) * 3, d = (k + nv) * 3, l = q - 3, r = q + 3;
        const rest = [(this.gu[i - 1] + this.gu[i + 1] - 2 * this.gu[i]) / 4, (this.gv[j - 1] + this.gv[j + 1] - 2 * this.gv[j]) / 4, 0];
        const e = [0, 1, 2].map((a) => (p[u + a] + p[d + a] + p[l + a] + p[r + a]) / 4 - p[q + a] - rest[a]);
        if (!full) {
          const N = this.normalAt(i, j), h = e[0] * N[0] + e[1] * N[1] + e[2] * N[2];
          for (let a = 0; a < 3; a++) e[a] -= h * N[a];
        }
        for (let a = 0; a < 3; a++) out[m * 3 + a] = p[q + a] + e[a] * s * at.w[m];
      });
      at.k.forEach((k, m) => { for (let a = 0; a < 3; a++) p[k * 3 + a] = out[m * 3 + a]; });
    }
  }

  // Grab: take hold at c, then pull(d) moves what was held by d (from where it was at the start)
  hold(c, r) {
    const at = this.near(c, r);
    return { ...at, from: at.k.map((k) => [this.p[k * 3], this.p[k * 3 + 1], this.p[k * 3 + 2]]) };
  }

  // several holds at once (mirrored): pulls = [[hold, d], ...]; their moves add up where they overlap
  pull(pulls) {
    for (const [h] of pulls) h.k.forEach((k, m) => { for (let a = 0; a < 3; a++) this.p[k * 3 + a] = h.from[m][a]; });
    for (const [h, d] of pulls) h.k.forEach((k, m) => { for (let a = 0; a < 3; a++) this.p[k * 3 + a] += h.w[m] * d[a]; });
    for (const [h] of pulls) if (h.k.length) this.update(h.box);
  }

  // the end of a grab: spread the stretched points out along the surface
  settle(h) {
    if (!h.k.length) return;
    for (let i = 0; i < 4; i++) { this.relax(h, 0.5, 1, false); this.update(h.box); }
  }

  snapshot() { return this.p.slice(); }
  restore(p) { this.p.set(p); this.update(); }

  // ---- the document's form: displacements from the flat grid as int16 steps (grid.py decode / encode)
  encode() {
    const { p, nu, nv } = this, d = new Float64Array(p.length);
    let m = 0;
    for (let i = 0, k = 0; i < nu; i++) for (let j = 0; j < nv; j++, k += 3) {
      d[k] = p[k] - this.gu[i]; d[k + 1] = p[k + 1] - this.gv[j]; d[k + 2] = p[k + 2];
      m = Math.max(m, Math.abs(d[k]), Math.abs(d[k + 1]), Math.abs(d[k + 2]));
    }
    if (m < 1e-9) return { disp: '', scale: 0 };
    const scale = m / 32767, b = new DataView(new ArrayBuffer(d.length * 2));
    d.forEach((x, k) => b.setInt16(k * 2, Math.round(x / scale), true));
    const bytes = new Uint8Array(b.buffer);
    let s = '';
    for (let k = 0; k < bytes.length; k += 8192) s += String.fromCharCode(...bytes.subarray(k, k + 8192));
    return { disp: btoa(s), scale };
  }

  // from: the feature { disp, scale, grid, size }; another grid is resampled, another size stretches along the face
  load(from) {
    this.reset();
    if (from?.disp && from.grid) {
      const [nu, nv] = from.grid, raw = atob(from.disp);
      if (raw.length === nu * nv * 6) {
        const b = new DataView(Uint8Array.from(raw, (c) => c.charCodeAt(0)).buffer);
        const k0 = [from.scale * this.L / (from.size?.[0] || this.L), from.scale * this.W / (from.size?.[1] || this.W), from.scale];
        const d = (i, j, a) => b.getInt16((i * nv + j) * 6 + a * 2, true) * k0[a];
        const same = nu === this.nu && nv === this.nv;
        const gu = greville(this.nu), gv = greville(this.nv);
        for (let i = 0, n = 0; i < this.nu; i++) for (let j = 0; j < this.nv; j++, n++) {
          if (this.lock[n]) continue;
          if (same) { for (let a = 0; a < 3; a++) this.p[n * 3 + a] += d(i, j, a); continue; }
          // the old surface at this point's place on the face
          const A = basis(gu[i] / (this.nu - 3) * (nu - 3), nu - 3), B = basis(gv[j] / (this.nv - 3) * (nv - 3), nv - 3);
          for (let a = 0; a < 3; a++) {
            let s = 0;
            for (let x = 0; x < 4; x++) for (let y = 0; y < 4; y++) s += A.N[x] * B.N[y] * d(A.i + x, B.i + y, a);
            this.p[n * 3 + a] += s;
          }
        }
      }
    }
    this.update();
  }
}
