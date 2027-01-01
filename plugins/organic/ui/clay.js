// The sculpting engine: grids of control points over the faces of a part, moved by brushes. No three.js and no DOM in here,
// so it can be tested on its own (tests/organic_clay.test.mjs).
//
// Everything is in mm in the part's own coordinates. A Clay is one face: its points are the control points of one bicubic
// B-spline surface (knots at 0, 1, 2 ... cells, clamped ends, or closed around a tube), the same surface
// plugins/organic/engine/grid.py hands to the exact engine. What is drawn are the surface's points at the knots, so the view
// shows the real surface. A Body is all the sculpted faces together: brushes work on it by distance, across faces.

export function greville(n, wrap = false) {
  if (wrap) return Float64Array.from({ length: n }, (_, i) => i);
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

// the same for either kind of direction: k = the 4 point numbers
function weights(t, n, wrap) {
  if (!wrap) { const b = basis(t, n - 3); return { k: [0, 1, 2, 3].map((a) => b.i + a), N: b.N, D: b.D }; }
  const i = Math.floor(t), x = t - i, y = 1 - x;
  return { k: [0, 1, 2, 3].map((a) => (((i - 1 + a) % n) + n) % n),
    N: [y * y * y / 6, (3 * x * x * x - 6 * x * x + 4) / 6, (-3 * x * x * x + 3 * x * x + 3 * x + 1) / 6, x * x * x / 6],
    D: [-y * y / 2, (3 * x * x - 4 * x) / 2, (-3 * x * x + 2 * x + 1) / 2, x * x / 2] };
}

const smooth = (t) => { const s = Math.max(0, 1 - t * t); return s * s; };       // 1 in the middle of the brush, 0 at its rim
const TILE = 16;           // drawn cells along a side of a tile, see reach and hit
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

function floats(text) {
  const raw = atob(text);
  return new Float32Array(Uint8Array.from(raw, (c) => c.charCodeAt(0)).buffer);
}

export class Clay {
  // grid: [nu, nv]; wrap: closed around u / v; size: [length, width] in mm; lock: truthy for the points that must stay;
  // points: what the engine sent, the unsculpted control points, their u directions and normals. Without it: a flat face.
  constructor({ grid, size, lock, points, wrap }) {
    [this.nu, this.nv] = grid;
    [this.L, this.W] = size;
    this.wrap = wrap ? [!!wrap[0], !!wrap[1]] : [false, false];
    const { nu, nv } = this, n = nu * nv;
    this.lock = Uint8Array.from({ length: n }, (_, k) => (+lock[k] ? 1 : 0));
    this.links = [];           // sides shared with another face, see Body
    if (points) {
      const f = typeof points === 'string' ? floats(points) : points;
      this.base = Float64Array.from(f.subarray(0, n * 3)); this.tu = f.slice(n * 3, n * 6); this.n = f.slice(n * 6, n * 9);
    } else {
      const gu = greville(nu), gv = greville(nv);
      this.base = new Float64Array(n * 3); this.tu = new Float32Array(n * 3); this.n = new Float32Array(n * 3);
      for (let k = 0; k < n; k++) {
        this.base[k * 3] = gu[(k / nv) | 0] / (nu - 3) * this.L; this.base[k * 3 + 1] = gv[k % nv] / (nv - 3) * this.W;
        this.tu[k * 3] = 1; this.n[k * 3 + 2] = 1;
      }
    }
    this.p = this.base.slice();            // the control points
    this.mu = this.wrap[0] ? nu + 1 : nu - 2; this.mv = this.wrap[1] ? nv + 1 : nv - 2;          // drawn points: one per knot
    this.bu = Array.from({ length: this.mu }, (_, i) => weights(i, nu, this.wrap[0]));
    this.bv = Array.from({ length: this.mv }, (_, j) => weights(j, nv, this.wrap[1]));
    this.pos = new Float32Array(this.mu * this.mv * 3);
    this.nrm = new Float32Array(this.mu * this.mv * 3);
    this.ta = Math.ceil((this.mu - 1) / TILE); this.tb = Math.ceil((this.mv - 1) / TILE);
    this.tiles = new Float32Array(this.ta * this.tb * 6);          // the box around each tile's drawn points
    this.update();
  }

  reset() { this.p.set(this.base); }

  // the direction across the grid at a point (n x tu)
  tv(k) {
    const a = this.n, b = this.tu, q = k * 3;
    return [a[q + 1] * b[q + 2] - a[q + 2] * b[q + 1], a[q + 2] * b[q] - a[q] * b[q + 2], a[q] * b[q + 1] - a[q + 1] * b[q]];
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

  // which drawn rows (of m) the points a..b (of n) shape
  drawn(a, b, n, m, wrap) {
    if (!wrap) return [Math.max(0, a - 3), Math.min(m - 1, b)];
    return a < 2 || b > n - 3 ? [0, m - 1] : [a - 1, b + 1];
  }

  // drawn points and normals from the control points, all or only those the points in box [i0, i1, j0, j1] shape
  update(box = [0, this.nu - 1, 0, this.nv - 1]) {
    if (box[1] < box[0]) return;
    this.dirty = true;         // for whoever saves it
    this.rev = (this.rev || 0) + 1;       // for the graphics card's copy
    const { p, nv, mu, mv, bu, bv, pos, nrm } = this;
    const [i0, i1] = this.drawn(box[0], box[1], this.nu, mu, this.wrap[0]), [j0, j1] = this.drawn(box[2], box[3], nv, mv, this.wrap[1]);
    for (let i = i0; i <= i1; i++) {
      const A = bu[i];
      for (let j = j0; j <= j1; j++) {
        const B = bv[j];
        let x = 0, y = 0, z = 0, ax = 0, ay = 0, az = 0, bx = 0, by = 0, bz = 0;
        for (let a = 0; a < 4; a++) {
          const na = A.N[a], da = A.D[a], row = A.k[a] * nv;
          if (!na && !da) continue;
          for (let b = 0; b < 4; b++) {
            const k = (row + B.k[b]) * 3, w = na * B.N[b], wu = da * B.N[b], wv = na * B.D[b];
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
    this.drew(i0, i1, j0, j1);
  }

  // drawn rows i0..i1, columns j0..j1 have new points
  drew(i0, i1, j0, j1) {
    const f = this.fresh, { mv, pos, tiles, ta, tb } = this;
    this.fresh = f ? [Math.min(f[0], i0), Math.max(f[1], i1)] : [i0, i1];          // rows that whoever draws it must send again
    for (let a = Math.max(0, Math.floor((i0 - 1) / TILE)); a < ta && a * TILE <= i1; a++) for (let b = Math.max(0, Math.floor((j0 - 1) / TILE)); b < tb && b * TILE <= j1; b++) {
      let x0 = Infinity, y0 = Infinity, z0 = Infinity, x1 = -Infinity, y1 = -Infinity, z1 = -Infinity;
      for (let i = a * TILE, ie = Math.min(this.mu - 1, i + TILE), je = Math.min(mv - 1, (b + 1) * TILE); i <= ie; i++) for (let j = b * TILE, k = (i * mv + j) * 3; j <= je; j++, k += 3) {
        const x = pos[k], y = pos[k + 1], z = pos[k + 2];
        if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; if (z < z0) z0 = z; if (z > z1) z1 = z;
      }
      tiles.set([x0, y0, z0, x1, y1, z1], (a * tb + b) * 6);
    }
  }

  // the drawn points to send to the screen since the last time: [first, how many], or null
  sent() {
    const f = this.fresh;
    this.fresh = null;
    return f && [f[0] * this.mv, (f[1] - f[0] + 1) * this.mv];
  }

  // [i0, i1, j0, j1]: a part of the grid that holds every point within r of c (with room to spare), null: none are near
  reach(c, r) {
    const { tiles, ta, tb } = this, R = r * 1.1, box = [ta, -1, tb, -1];
    for (let a = 0, k = 0; a < ta; a++) for (let b = 0; b < tb; b++, k += 6) {
      let d2 = 0;
      for (let x = 0; x < 3; x++) { const d = Math.max(tiles[k + x] - c[x], c[x] - tiles[k + 3 + x], 0); d2 += d * d; }
      if (d2 > R * R) continue;
      if (a < box[0]) box[0] = a; if (a > box[1]) box[1] = a; if (b < box[2]) box[2] = b; if (b > box[3]) box[3] = b;
    }
    if (box[1] < 0) return null;
    const side = (a, b, n, wrap) => {
      const lo = a * TILE - 4, hi = (b + 1) * TILE + 5;
      return wrap && (lo < 0 || hi > n - 1) ? [0, n - 1] : [Math.max(0, lo), Math.min(n - 1, hi)];
    };
    return [...side(box[0], box[1], this.nu, this.wrap[0]), ...side(box[2], box[3], this.nv, this.wrap[1])];
  }

  // where the ray from o along d first meets the drawn surface: { t (in lengths of d), uv, a (a drawn point there) } or null.
  // ok(u, v) can turn a place down (outside the face's outline).
  hit(o, d, ok = null) {
    const { tiles, ta, tb, mu, mv, pos } = this, near = [];
    for (let m = 0; m < ta * tb; m++) {
      let t0 = 0, t1 = Infinity;
      for (let x = 0; x < 3; x++) {
        const lo = tiles[m * 6 + x] - 1e-5 - o[x], hi = tiles[m * 6 + 3 + x] + 1e-5 - o[x];
        if (!d[x]) { if (lo > 0 || hi < 0) t1 = -1; continue; }
        const a = lo / d[x], b = hi / d[x];
        t0 = Math.max(t0, Math.min(a, b)); t1 = Math.min(t1, Math.max(a, b));
      }
      if (t0 <= t1) near.push([t0, m]);
    }
    near.sort((a, b) => a[0] - b[0]);
    let best = null;
    const tri = (a, b, c) => {
      const p = a * 3, q = b * 3, r = c * 3;
      const ax = pos[q] - pos[p], ay = pos[q + 1] - pos[p + 1], az = pos[q + 2] - pos[p + 2], bx = pos[r] - pos[p], by = pos[r + 1] - pos[p + 1], bz = pos[r + 2] - pos[p + 2];
      const hx = d[1] * bz - d[2] * by, hy = d[2] * bx - d[0] * bz, hz = d[0] * by - d[1] * bx, det = ax * hx + ay * hy + az * hz;
      if (!det) return;
      const sx = o[0] - pos[p], sy = o[1] - pos[p + 1], sz = o[2] - pos[p + 2], u = (sx * hx + sy * hy + sz * hz) / det;
      if (u < -1e-6 || u > 1 + 1e-6) return;
      const qx = sy * az - sz * ay, qy = sz * ax - sx * az, qz = sx * ay - sy * ax, v = (d[0] * qx + d[1] * qy + d[2] * qz) / det;
      if (v < -1e-6 || u + v > 1 + 1e-6) return;
      const t = (bx * qx + by * qy + bz * qz) / det;
      if (t < 0 || (best && t >= best.t)) return;
      const at = (n, k) => (k ? n % mv : (n / mv) | 0), mix = (k) => at(a, k) + u * (at(b, k) - at(a, k)) + v * (at(c, k) - at(a, k));
      const uv = { x: mix(0) / (mu - 1), y: mix(1) / (mv - 1) };
      if (!ok || ok(uv)) best = { t, uv, a };
    };
    for (const [t0, m] of near) {
      if (best && t0 > best.t) break;
      const i0 = ((m / tb) | 0) * TILE, j0 = (m % tb) * TILE;
      for (let i = i0; i < Math.min(mu - 1, i0 + TILE); i++) for (let j = j0; j < Math.min(mv - 1, j0 + TILE); j++) {
        const a = i * mv + j, b = a + mv;                                // the same triangles as triangles()
        if ((i + j) % 2) { tri(a, b, a + 1); tri(b, b + 1, a + 1); } else { tri(a, b, b + 1); tri(a, b + 1, a + 1); }
      }
    }
    return best;
  }

  // the drawn normal nearest to control point (i, j)
  normalAt(i, j) {
    const a = this.wrap[0] ? i : Math.min(this.mu - 1, Math.max(0, i - 1)), b = this.wrap[1] ? j : Math.min(this.mv - 1, Math.max(0, j - 1));
    const k = (a * this.mv + b) * 3;
    return [this.nrm[k], this.nrm[k + 1], this.nrm[k + 2]];
  }

  // the unsculpted face's normal at a drawn point
  baseNormal(m) {
    const i = (m / this.mv) | 0, j = m % this.mv;
    const k = (((this.wrap[0] ? i % this.nu : i + 1) * this.nv) + (this.wrap[1] ? j % this.nv : j + 1)) * 3;
    return [this.n[k], this.n[k + 1], this.n[k + 2]];
  }

  // Unlocked points within r of c: { k: [point numbers], w: [weights], box }. n: the unsculpted normal under the brush;
  // a surface that faces the other way (the back of a thin wall, the far side of a tube) is left alone.
  near(c, r, n = null) {
    const { p, nu, nv, lock } = this, k = [], w = [], box = [nu, -1, nv, -1], r2 = r * r, part = this.reach(c, r);
    if (!part) return { k, w, box };
    for (let i = part[0]; i <= part[1]; i++) for (let j = part[2], m = i * nv + j; j <= part[3]; j++, m++) {
      if (lock[m]) continue;
      const q = m * 3, dx = p[q] - c[0], dy = p[q + 1] - c[1], dz = p[q + 2] - c[2], d2 = dx * dx + dy * dy + dz * dz;
      if (d2 >= r2) continue;
      let f = 1;
      if (n) {
        f = Math.min(1, (n[0] * this.n[q] + n[1] * this.n[q + 1] + n[2] * this.n[q + 2] + 0.5) * 2);
        if (f <= 0) continue;
      }
      k.push(m); w.push(f * smooth(Math.sqrt(d2) / r));
      if (i < box[0]) box[0] = i; if (i > box[1]) box[1] = i; if (j < box[2]) box[2] = j; if (j > box[3]) box[3] = j;
    }
    return { k, w, box };
  }

  // the point next to k in direction (di, dj): [clay, number], on the other face where k is on a shared side; null at a locked rim
  beside(k, di, dj) {
    let i = ((k / this.nv) | 0) + di, j = k % this.nv + dj;
    if (this.wrap[0]) i = (i + this.nu) % this.nu;
    if (this.wrap[1]) j = (j + this.nv) % this.nv;
    if (i >= 0 && i < this.nu && j >= 0 && j < this.nv) return [this, i * this.nv + j];
    const side = i < 0 ? 0 : i >= this.nu ? 1 : j < 0 ? 2 : 3, l = this.links.find((x) => x.side === side);
    if (!l) return null;
    return [l.to, l.to.onSide(l.toSide, l.turn(side < 2 ? j : i), 1)];
  }

  // number of the m-th point of a side's row, `deep` rows in
  onSide(side, m, deep = 0) {
    const { nu, nv } = this;
    return side === 0 ? deep * nv + m : side === 1 ? (nu - 1 - deep) * nv + m : side === 2 ? m * nv + deep : m * nv + nv - 1 - deep;
  }
  along(side) { return side < 2 ? this.nv : this.nu; }
  sideOf(k) {
    const i = (k / this.nv) | 0, j = k % this.nv;
    return this.links.find((l) => (l.side === 0 ? i === 0 : l.side === 1 ? i === this.nu - 1 : l.side === 2 ? j === 0 : j === this.nv - 1));
  }

  // ---- the document's form: displacements from the unsculpted points, in each point's own frame (along u, across, out),
  // as int16 steps (grid.py decode / encode)
  encode() {
    const { p, base, tu, n } = this, d = new Float64Array(p.length);
    let m = 0;
    for (let k = 0; k < p.length / 3; k++) {
      const q = k * 3, e = [p[q] - base[q], p[q + 1] - base[q + 1], p[q + 2] - base[q + 2]];
      if (!e[0] && !e[1] && !e[2]) continue;
      d[q] = dot(e, [tu[q], tu[q + 1], tu[q + 2]]); d[q + 1] = dot(e, this.tv(k)); d[q + 2] = dot(e, [n[q], n[q + 1], n[q + 2]]);
      m = Math.max(m, Math.abs(d[q]), Math.abs(d[q + 1]), Math.abs(d[q + 2]));
    }
    const at = { grid: [this.nu, this.nv], wrap: this.wrap, size: [this.L, this.W] };
    if (m < 1e-6) return { disp: '', scale: 0, ...at };
    const scale = m / 32767, b = new DataView(new ArrayBuffer(d.length * 2));
    d.forEach((x, k) => b.setInt16(k * 2, Math.round(x / scale), true));
    const bytes = new Uint8Array(b.buffer);
    let s = '';
    for (let k = 0; k < bytes.length; k += 8192) s += String.fromCharCode(...bytes.subarray(k, k + 8192));
    return { disp: btoa(s), scale, ...at };
  }

  // from: { disp, scale, grid, wrap, size }; another grid is resampled, another size stretches along the face
  load(from) {
    this.reset();
    if (from?.disp && from.grid) {
      const [nu, nv] = from.grid, wrap = from.wrap || [false, false], raw = atob(from.disp);
      if (raw.length === nu * nv * 6 && !!wrap[0] === this.wrap[0] && !!wrap[1] === this.wrap[1]) {
        const b = new DataView(Uint8Array.from(raw, (c) => c.charCodeAt(0)).buffer);
        const k0 = [from.scale * this.L / (from.size?.[0] || this.L), from.scale * this.W / (from.size?.[1] || this.W), from.scale];
        const same = nu === this.nu && nv === this.nv;
        const place = (n, m, w) => Array.from(greville(n, w), (g) => weights(w ? g / n * m : g / (n - 3) * (m - 3), m, w));
        const gu = same ? null : place(this.nu, nu, wrap[0]), gv = same ? null : place(this.nv, nv, wrap[1]);
        for (let i = 0, k = 0; i < this.nu; i++) for (let j = 0; j < this.nv; j++, k++) {
          if (this.lock[k]) continue;
          const d = [0, 0, 0];
          for (let a = 0; a < 3; a++) {
            if (same) d[a] = b.getInt16(k * 6 + a * 2, true) * k0[a];
            // the old sculpt at this point's place on the face
            else for (let x = 0; x < 4; x++) for (let y = 0; y < 4; y++) d[a] += gu[i].N[x] * gv[j].N[y] * b.getInt16((gu[i].k[x] * nv + gv[j].k[y]) * 6 + a * 2, true) * k0[a];
          }
          const v = this.tv(k);
          for (let a = 0; a < 3; a++) this.p[k * 3 + a] += d[0] * this.tu[k * 3 + a] + d[1] * v[a] + d[2] * this.n[k * 3 + a];
        }
      }
    }
    this.update();
  }

  // the brushes on this face alone
  get body() { return (this._body ||= new Body([this])); }
  dab(...a) { return this.body.dab(...a); }
  hold(...a) { return this.body.hold(...a); }
  pull(...a) { return this.body.pull(...a); }
  settle(...a) { return this.body.settle(...a); }
  // exact, but for very fine grids half the memory
  snapshot() { return this.p.length > 120000 ? Float32Array.from(this.p) : this.p.slice(); }
  restore(p) { this.take(p); this.update(); }

  // points kept as 32-bit numbers (an old state, or what the graphics card made), `every` numbers apart. Those that did
  // not really move keep their exact place, so that a face nobody touched still counts as untouched.
  take(from, every = 3) {
    const { p, base } = this;
    if (from instanceof Float64Array) { p.set(from); return; }
    for (let k = 0, q = 0; k < p.length; k += 3, q += every) for (let a = 0; a < 3; a++) {
      const x = from[q + a];
      if (Math.fround(p[k + a]) !== x) p[k + a] = Math.fround(base[k + a]) === x ? base[k + a] : x;
    }
  }
}

export class Body {
  constructor(clays = []) { this.clays = clays; }      // may have gaps (null): faces the engine has not answered for yet

  // links from the engine: [clay, side, other clay, its side, runs the other way]. The two rows are one edge that may move.
  link(links) {
    for (const c of this.clays) if (c) c.links = [];
    for (const [a, sa, b, sb, rev] of links) {
      const A = this.clays[a], B = this.clays[b];
      if (!A || !B || A.along(sa) !== B.along(sb)) continue;
      const turn = rev ? (m) => A.along(sa) - 1 - m : (m) => m;
      A.links.push({ side: sa, to: B, toSide: sb, turn });
      B.links.push({ side: sb, to: A, toSide: sa, turn });
    }
  }

  // both faces of a moved edge get the same points
  sew() {
    for (const c of this.clays) for (const l of c?.links || []) {
      if (this.clays.indexOf(l.to) < this.clays.indexOf(c)) continue;
      for (let m = 0; m < c.along(l.side); m++) {
        const a = c.onSide(l.side, m) * 3, b = l.to.onSide(l.toSide, l.turn(m)) * 3;
        for (let x = 0; x < 3; x++) c.p[a + x] = l.to.p[b + x] = (c.p[a + x] + l.to.p[b + x]) / 2;
      }
    }
  }

  near(c, r, n = null) {
    return this.clays.map((clay) => (clay ? { clay, ...clay.near(c, r, n) } : null)).filter((at) => at?.k.length);
  }

  update(ats) {
    this.sew();
    for (const at of ats) {
      const { box } = at, c = at.clay;
      // the normals across a moved edge belong to both faces
      c.update(c.links.length ? [Math.max(0, box[0] - 1), Math.min(c.nu - 1, box[1] + 1), Math.max(0, box[2] - 1), Math.min(c.nv - 1, box[3] + 1)] : box);
    }
  }

  // One touch of a brush at c (mm, on the surface). s: strength 0..1, sign: -1 pushes in, face: the unsculpted normal there.
  dab(brush, c, r, s, sign = 1, face = null) {
    const ats = this.near(c, r, face);
    if (!ats.length) return null;
    const n = [0, 0, 0], mid = [0, 0, 0];
    let W = 0;
    for (const at of ats) {
      const { clay } = at, { p, nv } = clay;
      at.normals = at.k.map((k) => clay.normalAt((k / nv) | 0, k % nv));
      at.k.forEach((k, m) => {
        const w = at.w[m]; W += w;
        for (let a = 0; a < 3; a++) { n[a] += w * at.normals[m][a]; mid[a] += w * p[k * 3 + a]; }
      });
    }
    const l = Math.hypot(...n) || 1;
    for (let a = 0; a < 3; a++) { n[a] /= l; mid[a] /= W || 1; }
    const step = 0.12 * r * s * sign;
    if (brush === 'smooth') this.relax(ats, s, 2, true);
    else for (const at of ats) {
      const { p, base } = at.clay;
      at.k.forEach((k, m) => {
        const w = at.w[m], q = k * 3;
        if (brush === 'clay') for (let a = 0; a < 3; a++) p[q + a] += w * step * n[a];
        else if (brush === 'inflate') for (let a = 0; a < 3; a++) p[q + a] += w * step * at.normals[m][a];
        else if (brush === 'flatten') {
          const h = (p[q] - mid[0]) * n[0] + (p[q + 1] - mid[1]) * n[1] + (p[q + 2] - mid[2]) * n[2];
          for (let a = 0; a < 3; a++) p[q + a] -= w * 0.5 * s * h * n[a];
        } else if (brush === 'crease') {      // pinch towards the middle and pull a ridge (sign -1: cut a groove)
          const d = [c[0] - p[q], c[1] - p[q + 1], c[2] - p[q + 2]], h = dot(d, n);
          for (let a = 0; a < 3; a++) p[q + a] += w * (0.12 * s * (d[a] - h * n[a]) + w * step * 0.6 * n[a]);
        } else if (brush === 'erase') for (let a = 0; a < 3; a++) p[q + a] += (base[q + a] - p[q + a]) * w * s * 0.4;
      });
    }
    this.sew();
    if (brush === 'clay' || brush === 'inflate') this.relax(ats, 0.25, 1, false);
    this.update(ats);
    return ats;
  }

  // Move points towards the middle of their neighbours: all of the way for the Smooth brush, or (full: false) only
  // along the surface, which spreads stretched points out again and keeps the shape.
  relax(ats, s, rounds, full) {
    for (let round = 0; round < rounds; round++) {
      const outs = ats.map((at) => {
        const { clay } = at, { p, base, nv } = clay, out = new Float64Array(at.k.length * 3);
        at.k.forEach((k, m) => {
          const q = k * 3;
          if (clay.average) {           // a region of triangles (meshclay.js)
            const d = clay.average(k, full), N = clay.normalAt(k), h = full ? 0 : dot(d, N);
            for (let a = 0; a < 3; a++) out[m * 3 + a] = p[q + a] + (d[a] - h * N[a]) * s * at.w[m];
            return;
          }
          const e = [0, 0, 0], round_ = [clay.beside(k, -1, 0), clay.beside(k, 1, 0), clay.beside(k, 0, -1), clay.beside(k, 0, 1)];
          if (round_.some((x) => !x)) { out.set([p[q], p[q + 1], p[q + 2]], m * 3); return; }
          // The unsculpted face's own bend (and the uneven spacing at clamped ends) is taken off, so smoothing leads back
          // to the face and not to a flat sheet. On an edge that may move it is not: there Smooth rounds the edge.
          const edge = full && clay.links.length && clay.sideOf(k);
          for (const [c, j] of round_) for (let a = 0; a < 3; a++) e[a] += (c.p[j * 3 + a] - (edge ? 0 : c.base[j * 3 + a])) / 4;
          for (let a = 0; a < 3; a++) e[a] -= p[q + a] - (edge ? 0 : base[q + a]);
          if (!full) {
            const N = clay.normalAt((k / nv) | 0, k % nv), h = dot(e, N);
            for (let a = 0; a < 3; a++) e[a] -= h * N[a];
          }
          for (let a = 0; a < 3; a++) out[m * 3 + a] = p[q + a] + e[a] * s * at.w[m];
        });
        return out;
      });
      ats.forEach((at, x) => at.k.forEach((k, m) => { for (let a = 0; a < 3; a++) at.clay.p[k * 3 + a] = outs[x][m * 3 + a]; }));
      this.sew();
    }
  }

  // Grab: take hold at c, then pull(d) moves what was held by d (from where it was at the start)
  hold(c, r, face = null) {
    const ats = this.near(c, r, face);
    for (const at of ats) at.from = at.k.map((k) => [at.clay.p[k * 3], at.clay.p[k * 3 + 1], at.clay.p[k * 3 + 2]]);
    return ats;
  }

  // several holds at once (mirrored): pulls = [[hold, d], ...]; their moves add up where they overlap
  pull(pulls) {
    for (const [h] of pulls) for (const at of h) at.k.forEach((k, m) => { for (let a = 0; a < 3; a++) at.clay.p[k * 3 + a] = at.from[m][a]; });
    for (const [h, d] of pulls) for (const at of h) at.k.forEach((k, m) => { for (let a = 0; a < 3; a++) at.clay.p[k * 3 + a] += at.w[m] * d[a]; });
    for (const [h] of pulls) this.update(h);
  }

  // the end of a grab: spread the stretched points out along the surface
  settle(h) {
    for (let i = 0; i < 4 && h.length; i++) { this.relax(h, 0.5, 1, false); this.update(h); }
  }

  snapshot() { return this.clays.map((c) => c?.snapshot()); }
  restore(all) { this.clays.forEach((c, k) => { if (!c) return; if (all[k]?.length === c.p.length) c.take(all[k]); else c.reset(); c.update(); }); }
}
