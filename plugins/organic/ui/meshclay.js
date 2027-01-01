// Sculpting a region of triangles: the free-form parts of figures, scans and other meshes (engine side: engine/trimesh.py).
// It has the methods of a Clay (clay.js) that Body and main.js use, so the same brushes work on both. Its points are the
// corners of the triangles themselves: what is drawn is what the engine builds.
//
// No three.js and no DOM in here (tests/organic_mesh.test.mjs).
const CHUNK = 64;          // triangles per box in the search under the brush
const smooth = (t) => { const s = Math.max(0, 1 - t * t); return s * s; };

function bytes(text) { return Uint8Array.from(atob(text), (c) => c.charCodeAt(0)).buffer; }
function text(array) {
  const b = new Uint8Array(array.buffer, array.byteOffset, array.byteLength);
  let s = '';
  for (let k = 0; k < b.length; k += 8192) s += String.fromCharCode(...b.subarray(k, k + 8192));
  return btoa(s);
}

export class MeshClay {
  // what the engine sent: points and tris (base64 or arrays), lock (1 for the points that must stay), key, box
  constructor({ points, tris, lock, key, box }) {
    const P = typeof points === 'string' ? new Float32Array(bytes(points)) : points;
    this.T = typeof tris === 'string' ? new Uint32Array(bytes(tris)) : Uint32Array.from(tris);
    const n = P.length / 3;
    this.lock = typeof lock === 'string' ? new Uint8Array(bytes(lock)) : Uint8Array.from(lock || new Array(n).fill(0));
    this.mesh = true; this.key = key; this.links = [];
    this.nu = this.mu = n; this.nv = this.mv = 1;
    this.wrap = [false, false];
    this.base = Float64Array.from(P);
    this.p = this.base.slice();
    this.pos = new Float32Array(n * 3); this.nrm = new Float32Array(n * 3);
    this.box = box || [0, 1].map((k) => [0, 1, 2].map((a) => { let m = k ? -Infinity : Infinity; for (let i = a; i < P.length; i += 3) m = k ? Math.max(m, P[i]) : Math.min(m, P[i]); return m; }));
    this.L = this.W = Math.max(...[0, 1, 2].map((a) => this.box[1][a] - this.box[0][a]));
    this.tu = new Float32Array(n * 3);
    for (let k = 0; k < n; k++) this.tu[k * 3] = 1;       // mirror planes lie along the world's axes
    this.around();
    this.tiles = new Float32Array(Math.ceil(this.T.length / 3 / CHUNK) * 6);
    this.mark = new Uint8Array(n); this.hot = new Uint8Array(this.T.length / 3);
    this.update();
    this.n = this.nrm.slice();
  }

  // the triangles and the neighbours of each point, one after the other: those of k are at[k] .. at[k + 1]
  around() {
    const { T, nu: n } = this, count = new Uint32Array(n + 1);
    for (const k of T) count[k + 1]++;
    for (let k = 0; k < n; k++) count[k + 1] += count[k];
    this.triAt = count; this.triOf = new Uint32Array(T.length);
    const fill = count.slice();
    T.forEach((k, i) => { this.triOf[fill[k]++] = (i / 3) | 0; });
    const at = new Uint32Array(n + 1), near = [];
    for (let k = 0; k < n; k++) {
      const mine = new Set();
      for (let i = count[k]; i < count[k + 1]; i++) for (let a = 0; a < 3; a++) mine.add(T[this.triOf[i] * 3 + a]);
      mine.delete(k);
      near.push(...mine);
      at[k + 1] = near.length;
    }
    this.nearAt = at; this.nearOf = Uint32Array.from(near);
  }

  reset() { this.p.set(this.base); }
  tv() { return [0, 1, 0]; }
  triangles() { return this.T; }
  normalAt(k) { return [this.nrm[k * 3], this.nrm[k * 3 + 1], this.nrm[k * 3 + 2]]; }
  baseNormal(k) { return [this.n[k * 3], this.n[k * 3 + 1], this.n[k * 3 + 2]]; }
  sideOf() { return null; }

  // drawn points, normals and search boxes; only around the points ks when given
  update(ks = null) {
    const { p, pos, nrm, T, triAt, triOf, tiles, mark, hot, nu: n } = this, pts = [], chunks = new Set();
    this.dirty = true;
    this.rev = (this.rev || 0) + 1;
    if (ks) {
      for (const k of ks) for (let i = triAt[k]; i < triAt[k + 1]; i++) {
        const t = triOf[i];
        if (hot[t]) continue;
        hot[t] = 1; chunks.add((t / CHUNK) | 0);
        for (let a = 0; a < 3; a++) { const q = T[t * 3 + a]; if (!mark[q]) { mark[q] = 1; pts.push(q); } }
      }
      for (const k of pts) { mark[k] = 0; for (let i = triAt[k]; i < triAt[k + 1]; i++) hot[triOf[i]] = 0; }
      if (!pts.length) return;
    } else {
      for (let k = 0; k < n; k++) pts.push(k);
      for (let c = 0; c < tiles.length / 6; c++) chunks.add(c);
    }
    let first = n, last = 0;
    for (const k of pts) {
      let x = 0, y = 0, z = 0;
      for (let i = triAt[k]; i < triAt[k + 1]; i++) {
        const t = triOf[i] * 3, a = T[t] * 3, b = T[t + 1] * 3, c = T[t + 2] * 3;
        const ux = p[b] - p[a], uy = p[b + 1] - p[a + 1], uz = p[b + 2] - p[a + 2], vx = p[c] - p[a], vy = p[c + 1] - p[a + 1], vz = p[c + 2] - p[a + 2];
        x += uy * vz - uz * vy; y += uz * vx - ux * vz; z += ux * vy - uy * vx;       // larger triangles count for more
      }
      const l = Math.hypot(x, y, z) || 1, q = k * 3;
      nrm[q] = x / l; nrm[q + 1] = y / l; nrm[q + 2] = z / l;
      pos[q] = p[q]; pos[q + 1] = p[q + 1]; pos[q + 2] = p[q + 2];
      if (k < first) first = k; if (k > last) last = k;
    }
    for (const c of chunks) {
      const box = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
      for (let i = c * CHUNK * 3; i < Math.min(T.length, (c + 1) * CHUNK * 3); i++) for (let a = 0; a < 3; a++) {
        const x = pos[T[i] * 3 + a];
        if (x < box[a]) box[a] = x; if (x > box[a + 3]) box[a + 3] = x;
      }
      tiles.set(box, c * 6);
    }
    this.fresh = this.fresh ? [Math.min(this.fresh[0], first), Math.max(this.fresh[1], last)] : [first, last];
  }

  // the drawn points to send to the screen since the last time: [first, how many], or null
  sent() {
    const f = this.fresh;
    this.fresh = null;
    return f && [f[0], f[1] - f[0] + 1];
  }

  // Unlocked points within r of c: { k, w, box: what update() wants }, see Clay.near
  near(c, r, n = null) {
    const { p, lock, n: N } = this, k = [], w = [], r2 = r * r;
    for (let m = 0, q = 0; m < lock.length; m++, q += 3) {
      const dx = p[q] - c[0], dy = p[q + 1] - c[1], dz = p[q + 2] - c[2], d2 = dx * dx + dy * dy + dz * dz;
      if (d2 >= r2 || lock[m]) continue;
      const f = n ? Math.min(1, (n[0] * N[q] + n[1] * N[q + 1] + n[2] * N[q + 2] + 0.5) * 2) : 1;
      if (f <= 0) continue;
      k.push(m); w.push(f * smooth(Math.sqrt(d2) / r));
    }
    return { k, w, box: k };
  }

  // From point k to the middle of its neighbours. full: as the shape is now, so that Smooth evens out the mesh's own bumps
  // too. Otherwise only what the sculpt has changed, so that the brushes don't slide an uneven mesh about.
  average(k, full) {
    const { p, base, nearAt, nearOf } = this, e = [0, 0, 0], a = nearAt[k], b = nearAt[k + 1], q = k * 3;
    if (a === b) return e;
    for (let i = a; i < b; i++) { const m = nearOf[i] * 3; for (let x = 0; x < 3; x++) e[x] += p[m + x] - (full ? 0 : base[m + x]); }
    for (let x = 0; x < 3; x++) e[x] = e[x] / (b - a) - p[q + x] + (full ? 0 : base[q + x]);
    return e;
  }

  // where the ray from o along d first meets it: { t (in lengths of d), uv, a (the nearest corner) } or null
  hit(o, d) {
    const { tiles, T, pos } = this;
    let best = null;
    for (let c = 0; c < tiles.length / 6; c++) {
      let t0 = 0, t1 = best ? best.t : Infinity;
      for (let x = 0; x < 3 && t0 <= t1; x++) {
        const lo = tiles[c * 6 + x] - 1e-5 - o[x], hi = tiles[c * 6 + 3 + x] + 1e-5 - o[x];
        if (!d[x]) { if (lo > 0 || hi < 0) t1 = -1; continue; }
        const a = lo / d[x], b = hi / d[x];
        t0 = Math.max(t0, Math.min(a, b)); t1 = Math.min(t1, Math.max(a, b));
      }
      if (t0 > t1) continue;
      for (let i = c * CHUNK * 3; i < Math.min(T.length, (c + 1) * CHUNK * 3); i += 3) {
        const p = T[i] * 3, q = T[i + 1] * 3, r = T[i + 2] * 3;
        const ax = pos[q] - pos[p], ay = pos[q + 1] - pos[p + 1], az = pos[q + 2] - pos[p + 2], bx = pos[r] - pos[p], by = pos[r + 1] - pos[p + 1], bz = pos[r + 2] - pos[p + 2];
        const hx = d[1] * bz - d[2] * by, hy = d[2] * bx - d[0] * bz, hz = d[0] * by - d[1] * bx, det = ax * hx + ay * hy + az * hz;
        if (!det) continue;
        const sx = o[0] - pos[p], sy = o[1] - pos[p + 1], sz = o[2] - pos[p + 2], u = (sx * hx + sy * hy + sz * hz) / det;
        if (u < -1e-6 || u > 1 + 1e-6) continue;
        const qx = sy * az - sz * ay, qy = sz * ax - sx * az, qz = sx * ay - sy * ax, v = (d[0] * qx + d[1] * qy + d[2] * qz) / det;
        if (v < -1e-6 || u + v > 1 + 1e-6) continue;
        const t = (bx * qx + by * qy + bz * qz) / det;
        if (t < 0 || (best && t >= best.t)) continue;
        best = { t, uv: { x: 0, y: 0 }, a: T[i + (u > 0.5 ? 1 : v > 0.5 ? 2 : 0)] };
      }
    }
    return best;
  }

  // ---- the document's form: see engine/trimesh.py
  encode() {
    const { p, base, nearAt, nearOf } = this, keep = new Set();
    let m = 0;
    for (let k = 0; k < this.nu; k++) {
      const far = Math.max(Math.abs(p[k * 3] - base[k * 3]), Math.abs(p[k * 3 + 1] - base[k * 3 + 1]), Math.abs(p[k * 3 + 2] - base[k * 3 + 2]));
      if (far < 1e-6) continue;
      m = Math.max(m, far);
      keep.add(k);
      for (let i = nearAt[k]; i < nearAt[k + 1]; i++) keep.add(nearOf[i]);
    }
    const head = { mesh: true, key: this.key, box: this.box };
    if (!keep.size) return { disp: '', scale: 0, ...head };
    const idx = Uint32Array.from(keep).sort(), at = new Float32Array(idx.length * 3), disp = new Int16Array(idx.length * 3), scale = m / 32767;
    idx.forEach((k, i) => { for (let a = 0; a < 3; a++) { at[i * 3 + a] = base[k * 3 + a]; disp[i * 3 + a] = Math.round((p[k * 3 + a] - base[k * 3 + a]) / scale); } });
    return { disp: text(disp), scale, idx: text(idx), at: text(at), ...head };
  }

  // from: what encode() gave. Only for the same points; for others the engine carries the sculpt over (`eased`).
  load(from) {
    this.reset();
    if (from?.disp && from.mesh && from.key === this.key) {
      const d = new Int16Array(bytes(from.disp));
      new Uint32Array(bytes(from.idx)).forEach((k, i) => { if (!this.lock[k]) for (let a = 0; a < 3; a++) this.p[k * 3 + a] += d[i * 3 + a] * from.scale; });
    }
    this.update();
  }

  snapshot() { return Float32Array.from(this.p); }
  // points that did not move keep their exact place
  take(p, every = 3) {
    for (let k = 0; k < this.nu; k++) for (let a = 0; a < 3; a++) { const x = p[k * every + a], q = k * 3 + a; this.p[q] = this.lock[k] || x === Math.fround(this.base[q]) ? this.base[q] : x; }
  }
  restore(p) { this.take(p); this.update(); }
}
