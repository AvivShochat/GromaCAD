// The Clay brush of the sculpting plugin on a grid of any size, twice: on the graphics card (WebGPU) and as a tight loop on
// the processor. Both do what Body.dab('clay') in plugins/organic/ui/clay.js does on one open face, step by step: weigh the
// points under the brush, move them along the mean normal, spread them out along the surface, work out the drawn surface.
// An experiment for measuring: see README.md here. Nothing in the app uses it.

// The part of the grid a brush can reach, [i0, i1, j0, j1]: looks at every 8th drawn point only, with room to spare.
export function boxOf(c, at, r, pos) {
  const S = 8, { mu, mv, nu, nv } = c, gap = (q, k) => Math.hypot(pos[q] - pos[k], pos[q + 1] - pos[k + 1], pos[q + 2] - pos[k + 2]);
  let i0 = mu, i1 = -1, j0 = mv, j1 = -1;
  for (let i = 0; i < mu; i += S) for (let j = 0; j < mv; j += S) {
    const k = (i * mv + j) * 3, a = (Math.min(mu - 1, i + S) * mv + j) * 3, b = (i * mv + Math.min(mv - 1, j + S)) * 3;
    const room = r + 1.5 * (gap(a, k) + gap(b, k));
    const x = pos[k] - at[0], y = pos[k + 1] - at[1], z = pos[k + 2] - at[2];
    if (x * x + y * y + z * z > room * room) continue;
    if (i < i0) i0 = i; if (i > i1) i1 = i; if (j < j0) j0 = j; if (j > j1) j1 = j;
  }
  if (i1 < 0) return null;
  return [Math.max(0, i0 - S), Math.min(nu - 1, i1 + S + 2), Math.max(0, j0 - S), Math.min(nv - 1, j1 + S + 2)];
}
const drawnBox = (c, b) => [Math.max(0, b[0] - 3), Math.min(c.mu - 1, b[1]), Math.max(0, b[2] - 3), Math.min(c.mv - 1, b[3])];

// ------------------------------------------------------------------ processor
export class CpuBrush {
  constructor(clay) { this.c = clay; this.w = new Float32Array(clay.nu * clay.nv); this.out = new Float64Array(clay.p.length); }

  dab(at, r, s, face) {
    const { c, w, out } = this, { p, base, n: fn, lock, nu, nv, mu, mv, nrm } = c, box = boxOf(c, at, r, c.pos);
    if (!box) return;
    const [i0, i1, j0, j1] = box, r2 = r * r;
    let X = 0, Y = 0, Z = 0;
    const normal = (i, j) => (Math.min(mu - 1, Math.max(0, i - 1)) * mv + Math.min(mv - 1, Math.max(0, j - 1))) * 3;
    for (let i = i0; i <= i1; i++) for (let j = j0; j <= j1; j++) {
      const m = i * nv + j, q = m * 3, x = p[q] - at[0], y = p[q + 1] - at[1], z = p[q + 2] - at[2], d2 = x * x + y * y + z * z;
      w[m] = 0;
      if (lock[m] || d2 >= r2) continue;
      const f = Math.min(1, (face[0] * fn[q] + face[1] * fn[q + 1] + face[2] * fn[q + 2] + 0.5) * 2);
      if (f <= 0) continue;
      const t = 1 - d2 / r2, v = f * t * t, k = normal(i, j);
      w[m] = v; X += v * nrm[k]; Y += v * nrm[k + 1]; Z += v * nrm[k + 2];
    }
    const l = Math.hypot(X, Y, Z) || 1, step = 0.12 * r * s;
    X *= step / l; Y *= step / l; Z *= step / l;
    for (let i = i0; i <= i1; i++) for (let j = j0; j <= j1; j++) {
      const m = i * nv + j, v = w[m], q = m * 3;
      if (v) { p[q] += v * X; p[q + 1] += v * Y; p[q + 2] += v * Z; }
    }
    for (let i = i0; i <= i1; i++) for (let j = j0; j <= j1; j++) {
      const m = i * nv + j, v = w[m], q = m * 3;
      if (!v || !i || !j || i === nu - 1 || j === nv - 1) continue;
      const a = q - nv * 3, b = q + nv * 3, k = normal(i, j);
      const ex = (p[a] + p[b] + p[q - 3] + p[q + 3] - base[a] - base[b] - base[q - 3] - base[q + 3]) / 4 - p[q] + base[q];
      const ey = (p[a + 1] + p[b + 1] + p[q - 2] + p[q + 4] - base[a + 1] - base[b + 1] - base[q - 2] - base[q + 4]) / 4 - p[q + 1] + base[q + 1];
      const ez = (p[a + 2] + p[b + 2] + p[q - 1] + p[q + 5] - base[a + 2] - base[b + 2] - base[q - 1] - base[q + 5]) / 4 - p[q + 2] + base[q + 2];
      const h = ex * nrm[k] + ey * nrm[k + 1] + ez * nrm[k + 2];
      out[q] = (ex - h * nrm[k]) * 0.25 * v; out[q + 1] = (ey - h * nrm[k + 1]) * 0.25 * v; out[q + 2] = (ez - h * nrm[k + 2]) * 0.25 * v;
    }
    for (let i = Math.max(1, i0); i <= Math.min(nu - 2, i1); i++) for (let j = Math.max(1, j0); j <= Math.min(nv - 2, j1); j++) {
      const m = i * nv + j, q = m * 3;
      if (w[m]) { p[q] += out[q]; p[q + 1] += out[q + 1]; p[q + 2] += out[q + 2]; }
    }
    c.update(box);
  }
}

// ------------------------------------------------------------------ graphics card
const WGSL = /* wgsl */`
struct Dab { at: vec4f, face: vec4f, lo: vec4u, hi: vec4u, grid: vec4u, step: vec4f }   // at.w: radius; lo: i0, j0 (points), i0, j0 (drawn); hi the same
struct Row { N: vec4f, D: vec4f, k: vec4u }
struct Drawn { pos: vec4f, nrm: vec4f }
@group(0) @binding(0) var<storage, read_write> P: array<vec4f>;       // w: 1 = locked
@group(0) @binding(1) var<storage, read> B: array<vec4f>;
@group(0) @binding(2) var<storage, read_write> F: array<vec4f>;       // the face's normal; w: the brush's weight
@group(0) @binding(3) var<storage, read_write> T: array<vec4f>;
@group(0) @binding(4) var<storage, read_write> G: array<Drawn>;
@group(0) @binding(5) var<storage, read_write> sums: array<vec4f>;    // [0]: the mean normal, then one per workgroup
@group(0) @binding(6) var<storage, read> rows: array<Row>;            // along u, then along v
@group(0) @binding(7) var<storage, read_write> back: array<f32>;
@group(1) @binding(0) var<uniform> d: Dab;
var<workgroup> part: array<vec4f, 256>;

fn normalAt(i: u32, j: u32) -> vec3f {
  let a = min(d.grid.z - 1u, max(i, 1u) - 1u); let b = min(d.grid.w - 1u, max(j, 1u) - 1u);
  return G[a * d.grid.w + b].nrm.xyz;
}
fn total() -> vec4f {
  var s = vec4f(0.0);
  for (var k = 0u; k < 256u; k++) { s += part[k]; }
  return s;
}
@compute @workgroup_size(16, 16) fn weigh(@builtin(global_invocation_id) g: vec3u, @builtin(local_invocation_index) li: u32,
    @builtin(workgroup_id) wg: vec3u, @builtin(num_workgroups) nw: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y;
  var v = vec4f(0.0);
  if (i <= d.hi.x && j <= d.hi.y) {
    let m = i * d.grid.y + j; let p = P[m]; let e = p.xyz - d.at.xyz; let q = dot(e, e) / (d.at.w * d.at.w);
    var w = 0.0;
    if (p.w == 0.0 && q < 1.0) { w = clamp((dot(d.face.xyz, F[m].xyz) + 0.5) * 2.0, 0.0, 1.0) * (1.0 - q) * (1.0 - q); }
    F[m].w = w;
    v = vec4f(w * normalAt(i, j), w);
  }
  part[li] = v;
  workgroupBarrier();
  if (li == 0u) { sums[1u + wg.x * nw.y + wg.y] = total(); }
}
@compute @workgroup_size(256) fn add(@builtin(local_invocation_index) li: u32) {
  let n = ((d.hi.x - d.lo.x) / 16u + 1u) * ((d.hi.y - d.lo.y) / 16u + 1u);
  var v = vec4f(0.0);
  for (var k = li; k < n; k += 256u) { v += sums[1u + k]; }
  part[li] = v;
  workgroupBarrier();
  if (li == 0u) { let s = total(); sums[0] = vec4f(s.xyz / max(length(s.xyz), 1e-20), s.w); }
}
@compute @workgroup_size(8, 8) fn push(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y;
  if (i > d.hi.x || j > d.hi.y) { return; }
  let m = i * d.grid.y + j;
  P[m] += vec4f(F[m].w * d.step.x * sums[0].xyz, 0.0);
}
@compute @workgroup_size(8, 8) fn relax(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y; let nv = d.grid.y;
  if (i > d.hi.x || j > d.hi.y) { return; }
  let m = i * nv + j; let p = P[m];
  T[m] = p;
  if (F[m].w == 0.0 || i == 0u || j == 0u || i == d.grid.x - 1u || j == nv - 1u) { return; }
  let e = ((P[m - nv] - B[m - nv]) + (P[m + nv] - B[m + nv]) + (P[m - 1u] - B[m - 1u]) + (P[m + 1u] - B[m + 1u])).xyz * 0.25 - (p - B[m]).xyz;
  let n = normalAt(i, j);
  T[m] = vec4f(p.xyz + (e - dot(e, n) * n) * 0.25 * F[m].w, p.w);
}
@compute @workgroup_size(8, 8) fn keep(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y;
  if (i > d.hi.x || j > d.hi.y) { return; }
  let m = i * d.grid.y + j; P[m] = T[m];
}
@compute @workgroup_size(8, 8) fn draw(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.z + g.x; let j = d.lo.w + g.y;
  if (i > d.hi.z || j > d.hi.w) { return; }
  let a = rows[i]; let b = rows[d.grid.z + j];
  var p = vec3f(0.0); var u = vec3f(0.0); var v = vec3f(0.0);
  for (var x = 0u; x < 4u; x++) { for (var y = 0u; y < 4u; y++) {
    let q = P[a.k[x] * d.grid.y + b.k[y]].xyz;
    p += a.N[x] * b.N[y] * q; u += a.D[x] * b.N[y] * q; v += a.N[x] * b.D[y] * q;
  } }
  let n = cross(u, v);
  G[i * d.grid.w + j] = Drawn(vec4f(p, 0.0), vec4f(n / max(length(n), 1e-20), 0.0));
}
@compute @workgroup_size(8, 8) fn pack(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.z + g.x; let j = d.lo.w + g.y;
  if (i > d.hi.z || j > d.hi.w) { return; }
  let q = G[i * d.grid.w + j]; let k = (g.x * (d.hi.w - d.lo.w + 1u) + g.y) * 6u;
  for (var x = 0u; x < 3u; x++) { back[k + x] = q.pos[x]; back[k + 3u + x] = q.nrm[x]; }
}`;
const STEPS = ['weigh', 'add', 'push', 'relax', 'keep', 'draw'], MAX_DABS = 64;

export class GpuBrush {
  // null when this browser or computer has no usable GPU: the caller stays on the processor
  static async device(force) {
    const a = await navigator.gpu?.requestAdapter({ powerPreference: 'high-performance' }).catch(() => null);
    if (!a || (!force && (a.info?.isFallbackAdapter || a.isFallbackAdapter))) return null;
    const L = a.limits;
    const device = await a.requestDevice({ requiredLimits: { maxStorageBufferBindingSize: L.maxStorageBufferBindingSize, maxBufferSize: L.maxBufferSize } });
    return { device, name: [a.info?.vendor, a.info?.architecture, a.info?.description].filter(Boolean).join(' ') || 'unknown' };
  }

  constructor(device, clay) {
    this.dev = device; this.c = clay;
    const { nu, nv, mu, mv, p, base, n: fn, lock, bu, bv } = clay, n = nu * nv, U = GPUBufferUsage;
    const four = (src, w) => { const o = new Float32Array(n * 4); for (let k = 0; k < n; k++) { o[k * 4] = src[k * 3]; o[k * 4 + 1] = src[k * 3 + 1]; o[k * 4 + 2] = src[k * 3 + 2]; o[k * 4 + 3] = w ? w[k] : 0; } return o; };
    const buf = (size, usage, data) => { const b = device.createBuffer({ size: Math.max(32, size), usage }); if (data) device.queue.writeBuffer(b, 0, data); return b; };
    const drawn = new Float32Array(mu * mv * 8);
    for (let k = 0; k < mu * mv; k++) for (let a = 0; a < 3; a++) { drawn[k * 8 + a] = clay.pos[k * 3 + a]; drawn[k * 8 + 4 + a] = clay.nrm[k * 3 + a]; }
    const rows = new ArrayBuffer((mu + mv) * 48), rf = new Float32Array(rows), ru = new Uint32Array(rows);
    [...bu, ...bv].forEach((r, i) => { rf.set(r.N, i * 12); rf.set(r.D, i * 12 + 4); ru.set(r.k, i * 12 + 8); });
    const st = U.STORAGE | U.COPY_DST;
    this.bufs = [buf(n * 16, st | U.COPY_SRC, four(p, lock)), buf(n * 16, st, four(base)), buf(n * 16, st, four(fn)), buf(n * 16, st), buf(mu * mv * 32, st, drawn),
      buf((((nu >> 4) + 2) * ((nv >> 4) + 2) + 1) * 16, st), buf(rows.byteLength, st, rows), buf(mu * mv * 24, st | U.COPY_SRC)];
    this.read = buf(mu * mv * 24, U.COPY_DST | U.MAP_READ);
    this.uni = buf(256 * (MAX_DABS + 1), U.UNIFORM | U.COPY_DST);
    const C = GPUShaderStage.COMPUTE;
    const g0 = device.createBindGroupLayout({ entries: this.bufs.map((_, binding) => ({ binding, visibility: C, buffer: { type: binding === 1 || binding === 6 ? 'read-only-storage' : 'storage' } })) });
    const g1 = device.createBindGroupLayout({ entries: [{ binding: 0, visibility: C, buffer: { type: 'uniform', hasDynamicOffset: true } }] });
    const layout = device.createPipelineLayout({ bindGroupLayouts: [g0, g1] }), module = device.createShaderModule({ code: WGSL });
    this.pipe = Object.fromEntries([...STEPS, 'pack'].map((entryPoint) => [entryPoint, device.createComputePipeline({ layout, compute: { module, entryPoint } })]));
    this.g0 = device.createBindGroup({ layout: g0, entries: this.bufs.map((buffer, binding) => ({ binding, resource: { buffer } })) });
    this.g1 = device.createBindGroup({ layout: g1, entries: [{ binding: 0, resource: { buffer: this.uni, size: 96 } }] });
  }

  // All the touches of one frame in one go: [[at, r, s, face], ...]. Comes back once the drawn points are in clay.pos / nrm.
  // (The control points stay on the card: points() fetches them, at the end of a stroke.)
  async dabs(list, readBack = true) {
    const { dev, c } = this, { nu, nv, mu, mv } = c, raw = new ArrayBuffer(256 * (list.length + 1)), all = [mu, -1, mv, -1], runs = [];
    const put = (k, at, r, s, face, b, q) => {
      new Float32Array(raw, k * 256, 8).set([...at, r, ...face, 0]);
      new Uint32Array(raw, k * 256 + 32, 12).set([b[0], b[2], q[0], q[2], b[1], b[3], q[1], q[3], nu, nv, mu, mv]);
      new Float32Array(raw, k * 256 + 80, 4).set([0.12 * r * s, 0, 0, 0]);
    };
    for (const [at, r, s, face] of list) {
      const b = boxOf(c, at, r, c.pos);
      if (!b) continue;
      const q = drawnBox(c, b);
      put(runs.length, at, r, s, face, b, q);
      runs.push([b, q]);
      all[0] = Math.min(all[0], q[0]); all[1] = Math.max(all[1], q[1]); all[2] = Math.min(all[2], q[2]); all[3] = Math.max(all[3], q[3]);
    }
    if (!runs.length) return;
    put(runs.length, [0, 0, 0], 1, 0, [0, 0, 1], [0, 0, 0, 0], all);
    dev.queue.writeBuffer(this.uni, 0, raw);
    const enc = dev.createCommandEncoder(), pass = enc.beginComputePass();
    pass.setBindGroup(0, this.g0);
    runs.forEach(([b, q], k) => {
      pass.setBindGroup(1, this.g1, [k * 256]);
      for (const s of STEPS) {
        const x = s === 'draw' ? q : b, z = s === 'weigh' ? 16 : 8;
        pass.setPipeline(this.pipe[s]);
        if (s === 'add') pass.dispatchWorkgroups(1);
        else pass.dispatchWorkgroups(Math.ceil((x[1] - x[0] + 1) / z), Math.ceil((x[3] - x[2] + 1) / z));
      }
    });
    const A = all[1] - all[0] + 1, W = all[3] - all[2] + 1, bytes = A * W * 24;
    if (readBack) {
      pass.setBindGroup(1, this.g1, [runs.length * 256]); pass.setPipeline(this.pipe.pack);
      pass.dispatchWorkgroups(Math.ceil(A / 8), Math.ceil(W / 8));
    }
    pass.end();
    if (!readBack) { dev.queue.submit([enc.finish()]); await dev.queue.onSubmittedWorkDone(); return; }
    enc.copyBufferToBuffer(this.bufs[7], 0, this.read, 0, bytes);
    dev.queue.submit([enc.finish()]);
    await this.read.mapAsync(GPUMapMode.READ, 0, bytes);
    const f = new Float32Array(this.read.getMappedRange(0, bytes)), { pos, nrm } = c;
    for (let i = 0, k = 0; i < A; i++) for (let j = 0, q = ((all[0] + i) * mv + all[2]) * 3; j < W; j++, k += 6, q += 3) {
      pos[q] = f[k]; pos[q + 1] = f[k + 1]; pos[q + 2] = f[k + 2]; nrm[q] = f[k + 3]; nrm[q + 1] = f[k + 4]; nrm[q + 2] = f[k + 5];
    }
    this.read.unmap();
  }

  destroy() { for (const b of [...this.bufs, this.read, this.uni]) b.destroy(); }
}
