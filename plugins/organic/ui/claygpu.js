// The brushes of clay.js on the graphics card (WebGPU), for grids so fine that the processor would stutter. Same steps, same
// surface (tests/organic_gpu_smoke.py holds the two against each other); the processor stays the default and the fallback.
//
// While a stroke runs the control points live on the card. After every frame the drawn points come back into each Clay's pos
// and nrm, because the view (WebGL) and the search for the point under the brush use them; sync() fetches the control points
// at the end of the stroke. Faces that share an edge that may move stay on the processor.
import { Clay } from './clay.js';

const FROM = 40000;            // control points; below this the processor is as quick
const WGSL = /* wgsl */`
struct Job {
  at: vec4f,          // the brush: middle, radius
  face: vec4f,        // the unsculpted normal under it
  far: vec4f,         // pull: how far
  num: vec4f,         // step, strength, relax by, 1 = relax fully (Smooth)
  lo: vec4u, hi: vec4u,        // part of the grid: first point i, j, first drawn i, j; and the last ones
  grid: vec4u,        // points u, v, drawn u, v
  opt: vec4u,         // brush, 1 = first face of this touch, closed around u, v
}
struct Rest { base: vec4f, n: vec4f }              // unsculpted point, 1 = locked; the face's normal, the brush's weight
struct Row { N: vec4f, D: vec4f, k: vec4u }
struct Drawn { pos: vec4f, nrm: vec4f }
@group(0) @binding(0) var<storage, read_write> P: array<vec4f>;
@group(0) @binding(1) var<storage, read_write> R: array<Rest>;
@group(0) @binding(2) var<storage, read_write> T: array<vec4f>;      // relax: the new points; grab: the points as they were
@group(0) @binding(3) var<storage, read_write> G: array<Drawn>;
@group(0) @binding(4) var<storage, read_write> sums: array<vec4f>;   // per workgroup: normal and weight, middle
@group(0) @binding(5) var<storage, read> rows: array<Row>;
@group(0) @binding(6) var<storage, read_write> back: array<f32>;
@group(0) @binding(7) var<storage, read_write> total: array<vec4f, 2>;      // over all faces under the brush
@group(1) @binding(0) var<uniform> d: Job;
var<workgroup> pn: array<vec4f, 256>;
var<workgroup> pm: array<vec4f, 256>;

fn inside(i: u32, j: u32) -> bool { return i <= d.hi.x && j <= d.hi.y; }
fn normalAt(i: u32, j: u32) -> vec3f {
  let a = select(min(d.grid.z - 1u, max(i, 1u) - 1u), i, d.opt.z == 1u);
  let b = select(min(d.grid.w - 1u, max(j, 1u) - 1u), j, d.opt.w == 1u);
  return G[a * d.grid.w + b].nrm.xyz;
}
fn weight(p: vec3f, m: u32) -> f32 {
  let e = p - d.at.xyz; let q = dot(e, e) / (d.at.w * d.at.w);
  if (R[m].base.w != 0.0 || q >= 1.0) { return 0.0; }
  return clamp((dot(d.face.xyz, R[m].n.xyz) + 0.5) * 2.0, 0.0, 1.0) * (1.0 - q) * (1.0 - q);
}
@compute @workgroup_size(16, 16) fn weigh(@builtin(global_invocation_id) g: vec3u, @builtin(local_invocation_index) li: u32,
    @builtin(workgroup_id) wg: vec3u, @builtin(num_workgroups) nw: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y;
  var v = vec4f(0.0); var c = vec4f(0.0);
  if (inside(i, j)) {
    let m = i * d.grid.y + j; let w = weight(P[m].xyz, m);
    R[m].n.w = w;
    v = vec4f(w * normalAt(i, j), w); c = vec4f(w * (P[m].xyz - d.at.xyz), 0.0);
  }
  pn[li] = v; pm[li] = c;
  workgroupBarrier();
  if (li == 0u) {
    var a = vec4f(0.0); var b = vec4f(0.0);
    for (var k = 0u; k < 256u; k++) { a += pn[k]; b += pm[k]; }
    let k = (wg.x * nw.y + wg.y) * 2u;
    sums[k] = a; sums[k + 1u] = b;
  }
}
@compute @workgroup_size(256) fn add(@builtin(local_invocation_index) li: u32) {
  let n = ((d.hi.x - d.lo.x) / 16u + 1u) * ((d.hi.y - d.lo.y) / 16u + 1u);
  var a = vec4f(0.0); var b = vec4f(0.0);
  for (var k = li; k < n; k += 256u) { a += sums[k * 2u]; b += sums[k * 2u + 1u]; }
  pn[li] = a; pm[li] = b;
  workgroupBarrier();
  if (li == 0u) {
    a = vec4f(0.0); b = vec4f(0.0);
    for (var k = 0u; k < 256u; k++) { a += pn[k]; b += pm[k]; }
    if (d.opt.y == 1u) { total[0] = a; total[1] = b; } else { total[0] += a; total[1] += b; }
  }
}
@compute @workgroup_size(8, 8) fn push(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y; let m = i * d.grid.y + j;
  if (!inside(i, j)) { return; }
  let w = R[m].n.w;
  if (w == 0.0) { return; }
  let n = total[0].xyz / max(length(total[0].xyz), 1e-20); let p = P[m].xyz; let step = d.num.x; let s = d.num.y;
  var q = vec3f(0.0);
  switch (d.opt.x) {
    case 0u: { q = w * step * n; }                                                                    // clay
    case 1u: { q = w * step * normalAt(i, j); }                                                       // inflate
    case 2u: { q = -w * 0.5 * s * dot(p - d.at.xyz - total[1].xyz / max(total[0].w, 1e-20), n) * n; } // flatten
    case 3u: { let e = d.at.xyz - p; q = w * (0.12 * s * (e - dot(e, n) * n) + w * step * 0.6 * n); } // crease
    default: { q = (R[m].base.xyz - p) * w * s * 0.4; }                                               // erase
  }
  P[m] = vec4f(p + q, 0.0);
}
fn off(m: u32) -> vec3f { return P[m].xyz - R[m].base.xyz; }
@compute @workgroup_size(8, 8) fn relax(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y; let nu = d.grid.x; let nv = d.grid.y; let m = i * nv + j;
  if (!inside(i, j)) { return; }
  let w = R[m].n.w;
  T[m] = P[m];
  if (w == 0.0 || (d.opt.z == 0u && (i == 0u || i == nu - 1u)) || (d.opt.w == 0u && (j == 0u || j == nv - 1u))) { return; }
  var e = (off(((i + nu - 1u) % nu) * nv + j) + off(((i + 1u) % nu) * nv + j) + off(i * nv + (j + nv - 1u) % nv) + off(i * nv + (j + 1u) % nv)) * 0.25 - off(m);
  if (d.num.w == 0.0) { let n = normalAt(i, j); e -= dot(e, n) * n; }
  T[m] = vec4f(P[m].xyz + e * d.num.z * w, 0.0);
}
@compute @workgroup_size(8, 8) fn keep(@builtin(global_invocation_id) g: vec3u) {      // P from T: after relax, and before pull
  let i = d.lo.x + g.x; let j = d.lo.y + g.y; let m = i * d.grid.y + j;
  if (inside(i, j)) { P[m] = T[m]; }
}
@compute @workgroup_size(8, 8) fn pull(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y; let m = i * d.grid.y + j;
  if (inside(i, j)) { P[m] += vec4f(weight(T[m].xyz, m) * d.far.xyz, 0.0); }
}
@compute @workgroup_size(8, 8) fn loose(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y;
  if (inside(i, j)) { R[i * d.grid.y + j].n.w = 0.0; }
}
@compute @workgroup_size(8, 8) fn grip(@builtin(global_invocation_id) g: vec3u) {
  let i = d.lo.x + g.x; let j = d.lo.y + g.y; let m = i * d.grid.y + j;
  if (inside(i, j)) { R[m].n.w = max(R[m].n.w, weight(T[m].xyz, m)); }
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
const ENTRIES = ['weigh', 'add', 'push', 'relax', 'keep', 'pull', 'loose', 'grip', 'draw', 'pack'];
const BRUSH = { clay: 0, inflate: 1, flatten: 2, crease: 3, erase: 4 }, JOB = 128;
const wider = (a, b) => (!a ? b.slice() : [Math.min(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.max(a[3], b[3])]);
const span = (b) => [b[1] - b[0] + 1, b[3] - b[2] + 1];

// One face's buffers
class Face {
  constructor(gpu, clay) {
    const { dev, total } = gpu, { nu, nv, mu, mv, base, n: fn, lock, bu, bv } = clay, n = nu * nv, U = GPUBufferUsage, S = U.STORAGE | U.COPY_DST;
    this.clay = clay; this.dev = dev;
    const buf = (size, usage, data) => { const b = dev.createBuffer({ size, usage }); if (data) dev.queue.writeBuffer(b, 0, data); return b; };
    const rest = new Float32Array(n * 8);
    for (let k = 0; k < n; k++) {
      for (let a = 0; a < 3; a++) { rest[k * 8 + a] = base[k * 3 + a]; rest[k * 8 + 4 + a] = fn[k * 3 + a]; }
      rest[k * 8 + 3] = lock[k];
    }
    const rows = new ArrayBuffer((mu + mv) * 48), rf = new Float32Array(rows), ru = new Uint32Array(rows);
    [...bu, ...bv].forEach((r, i) => { rf.set(r.N, i * 12); rf.set(r.D, i * 12 + 4); ru.set(r.k, i * 12 + 8); });
    this.own = [buf(n * 16, S | U.COPY_SRC), buf(n * 32, S, rest), buf(n * 16, S), buf(mu * mv * 32, S), buf(((nu >> 4) + 2) * ((nv >> 4) + 2) * 32, S),
      buf(rows.byteLength, S, rows), buf(mu * mv * 24, S | U.COPY_SRC), buf(Math.max(mu * mv * 24, n * 16), U.COPY_DST | U.MAP_READ)];
    this.read = this.own[7];
    this.group = dev.createBindGroup({ layout: gpu.g0, entries: [...this.own.slice(0, 7), total].map((buffer, binding) => ({ binding, resource: { buffer } })) });
  }

  // the processor changed the points (undo, a stroke on a coarse part, another grid): send them all
  fill() {
    const { clay: c, dev } = this, n = c.nu * c.nv, P = new Float32Array(n * 4), G = new Float32Array(c.mu * c.mv * 8);
    for (let k = 0; k < n; k++) for (let a = 0; a < 3; a++) P[k * 4 + a] = c.p[k * 3 + a];
    for (let k = 0; k < c.mu * c.mv; k++) for (let a = 0; a < 3; a++) { G[k * 8 + a] = c.pos[k * 3 + a]; G[k * 8 + 4 + a] = c.nrm[k * 3 + a]; }
    dev.queue.writeBuffer(this.own[0], 0, P); dev.queue.writeBuffer(this.own[3], 0, G);
    this.rev = c.rev;
  }

  drop() { for (const b of this.own) b.destroy(); }
}

export class GpuBrushes {
  static frames = 0;         // drawn so far, for the tests
  // null where the browser or the computer has no graphics card for this. any: also one imitated by the processor (tests)
  static async start(any = false) {
    try {
      const a = await navigator.gpu?.requestAdapter({ powerPreference: 'high-performance' });
      if (!a || (!any && (a.info?.isFallbackAdapter || a.isFallbackAdapter))) return null;
      const { maxStorageBufferBindingSize, maxBufferSize } = a.limits;
      const dev = await a.requestDevice({ requiredLimits: { maxStorageBufferBindingSize, maxBufferSize } }), gpu = new GpuBrushes(dev);
      await gpu.compile();
      return gpu;
    } catch { return null; }
  }

  constructor(dev) {
    const C = GPUShaderStage.COMPUTE, U = GPUBufferUsage;
    this.dev = dev; this.faces = new Map(); this.lost = false;
    dev.lost.then(() => { this.lost = true; });
    dev.addEventListener('uncapturederror', (e) => { this.lost = true; this.error = e.error.message; });
    this.total = dev.createBuffer({ size: 32, usage: U.STORAGE });
    this.g0 = dev.createBindGroupLayout({ entries: Array.from({ length: 8 }, (_, binding) => ({ binding, visibility: C, buffer: { type: binding === 5 ? 'read-only-storage' : 'storage' } })) });
    this.g1 = dev.createBindGroupLayout({ entries: [{ binding: 0, visibility: C, buffer: { type: 'uniform', hasDynamicOffset: true } }] });
  }

  async compile() {
    const { dev } = this, layout = dev.createPipelineLayout({ bindGroupLayouts: [this.g0, this.g1] }), module = dev.createShaderModule({ code: WGSL });
    const made = await Promise.all(ENTRIES.map((entryPoint) => dev.createComputePipelineAsync({ layout, compute: { module, entryPoint } })));
    this.pipe = Object.fromEntries(ENTRIES.map((e, k) => [e, made[k]]));
  }

  // are these faces for the card?
  fits(clays) {
    const c = clays.filter(Boolean);
    return !this.lost && c.every((x) => x instanceof Clay && !x.links.length) && c.some((x) => x.nu * x.nv >= FROM);
  }

  face(clay) {
    let f = this.faces.get(clay);
    if (!f) this.faces.set(clay, f = new Face(this, clay));
    if (f.rev !== clay.rev) f.fill();
    return f;
  }

  // faces that are no longer sculpted (or had another grid) give their memory back
  only(clays) {
    for (const [c, f] of this.faces) if (!clays.includes(c)) { f.drop(); this.faces.delete(c); }
  }

  // What happened since the last frame, in order: { dab, p, r, s, sign, n }, { hold: [{ p, r, n }] }, { pull: [d, one per hold] }
  // or { settle: true }. Done when the drawn points are back.
  async run(clays, steps) {
    this.only(clays);
    const faces = clays.filter(Boolean).map((c) => this.face(c)), jobs = [], todo = [], seen = new Map();
    let room = 0;              // how far the earlier touches of this frame may have moved the surface
    const job = (f, box, { p = [0, 0, 0], r = 1, n = null, d = [0, 0, 0], num = [0, 0, 0, 0], brush = 0, first = 0 } = {}) => {
      const c = f.clay, q = [...c.drawn(box[0], box[1], c.nu, c.mu, c.wrap[0]), ...c.drawn(box[2], box[3], c.nv, c.mv, c.wrap[1])];
      const raw = new ArrayBuffer(JOB);
      // without a normal every point counts: 0.5 * 2 = 1 in weight()
      new Float32Array(raw, 0, 16).set([...p, r, ...(n || [0, 0, 0]), 0, ...d, 0, ...num]);
      new Uint32Array(raw, 64, 16).set([box[0], box[2], q[0], q[2], box[1], box[3], q[1], q[3], c.nu, c.nv, c.mu, c.mv, brush, first, +c.wrap[0], +c.wrap[1]]);
      jobs.push(raw);
      return { f, box, q, k: jobs.length - 1 };
    };
    const go = (j, ...names) => {
      for (const name of names) {
        const [a, b] = span(name === 'draw' || name === 'pack' ? j.q : j.box), z = name === 'weigh' ? 16 : 8;
        todo.push([name, j, name === 'add' ? [1, 1] : [Math.ceil(a / z), Math.ceil(b / z)]]);
        if (name === 'draw') seen.set(j.f, wider(seen.get(j.f), j.q));
      }
    };
    const near = (p, r) => faces.map((f) => [f, f.clay.reach(p, r)]).filter((x) => x[1]);
    for (const s of steps) {
      if (s.dab) {
        const step = 0.12 * s.r * s.s * s.sign, smooth = s.dab === 'smooth', soft = s.dab === 'clay' || s.dab === 'inflate';
        const js = near(s.p, s.r + room).map(([f, box], k) => job(f, box, { p: s.p, r: s.r, n: s.n, brush: BRUSH[s.dab] || 0, first: +!k,
          num: smooth ? [0, s.s, s.s, 1] : [step, s.s, 0.25, 0] }));
        for (const j of js) go(j, 'weigh', 'add');
        for (const j of js) go(j, ...(smooth ? ['relax', 'keep', 'relax', 'keep'] : soft ? ['push', 'relax', 'keep'] : ['push']), 'draw');
        room += 0.15 * s.r * s.s;
      } else if (s.hold) {
        todo.push(['copy']);
        this.holds = s.hold.map((h) => ({ ...h, on: near(h.p, h.r + room) }));
      } else if (s.pull) {
        const on = (this.holds || []).map((h, k) => h.on.map(([f, box]) => job(f, box, { ...h, d: s.pull[k] }))).flat();
        for (const j of on) go(j, 'keep');
        for (const j of on) go(j, 'pull');
        for (const j of on) go(j, 'draw');
      } else if (s.settle) {
        const num = [0, 0, 0.5, 0], on = (this.holds || []).map((h) => h.on.map(([f, box]) => job(f, box, h))).flat(), all = new Map();
        for (const j of on) { go(j, 'loose'); all.set(j.f, wider(all.get(j.f), j.box)); }
        for (const j of on) go(j, 'grip');
        for (const [f, box] of all) { const j = job(f, box, { num }); for (let k = 0; k < 4; k++) go(j, 'relax', 'keep', 'draw'); }
        this.holds = null;
      }
    }
    const out = [...seen].map(([f, q]) => { const j = job(f, [0, 0, 0, 0]); new Uint32Array(jobs[j.k], 64, 8).set([0, 0, q[0], q[2], 0, 0, q[1], q[3]]); j.q = q; go(j, 'pack'); return j; });
    if (!todo.length) return;
    const { dev } = this, gap = 256, all = new Uint8Array(jobs.length * gap);
    jobs.forEach((raw, k) => all.set(new Uint8Array(raw), k * gap));
    if (!this.uni || this.uni.size < all.length) {
      this.uni?.destroy();
      this.uni = dev.createBuffer({ size: Math.max(64 * gap, all.length * 2), usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
      this.group = dev.createBindGroup({ layout: this.g1, entries: [{ binding: 0, resource: { buffer: this.uni, size: JOB } }] });
    }
    if (all.length) dev.queue.writeBuffer(this.uni, 0, all);
    const enc = dev.createCommandEncoder();
    let pass = null;
    for (const [name, j, size] of todo) {
      if (name === 'copy') {
        pass?.end(); pass = null;
        for (const f of faces) enc.copyBufferToBuffer(f.own[0], 0, f.own[2], 0, f.own[0].size);
        continue;
      }
      pass ||= enc.beginComputePass();
      pass.setPipeline(this.pipe[name]); pass.setBindGroup(0, j.f.group); pass.setBindGroup(1, this.group, [j.k * gap]);
      pass.dispatchWorkgroups(...size);
    }
    pass?.end();
    for (const j of out) { const [a, b] = span(j.q); enc.copyBufferToBuffer(j.f.own[6], 0, j.f.read, 0, a * b * 24); }
    dev.queue.submit([enc.finish()]);
    GpuBrushes.frames++;
    await Promise.all(out.map(async ({ f, q }) => {
      const [a, b] = span(q), c = f.clay, { pos, nrm, mv } = c;
      await f.read.mapAsync(GPUMapMode.READ, 0, a * b * 24);
      const x = new Float32Array(f.read.getMappedRange(0, a * b * 24));
      for (let i = 0, k = 0; i < a; i++) for (let j = 0, m = ((q[0] + i) * mv + q[2]) * 3; j < b; j++, k += 6, m += 3) {
        pos[m] = x[k]; pos[m + 1] = x[k + 1]; pos[m + 2] = x[k + 2]; nrm[m] = x[k + 3]; nrm[m + 1] = x[k + 4]; nrm[m + 2] = x[k + 5];
      }
      f.read.unmap();
      f.moved = c.dirty = true;
      c.drew(q[0], q[1], q[2], q[3]);
    }));
    if (this.lost) throw new Error(this.error || 'the graphics card stopped answering');
  }

  // the control points back into the Clays, at the end of a stroke
  async sync() {
    const faces = [...this.faces.values()].filter((f) => f.moved), enc = this.dev.createCommandEncoder();
    if (!faces.length) return;
    for (const f of faces) enc.copyBufferToBuffer(f.own[0], 0, f.read, 0, f.own[0].size);
    this.dev.queue.submit([enc.finish()]);
    await Promise.all(faces.map(async (f) => {
      await f.read.mapAsync(GPUMapMode.READ, 0, f.own[0].size);
      f.clay.take(new Float32Array(f.read.getMappedRange(0, f.own[0].size)), 4);
      f.read.unmap();
      f.moved = false;
    }));
    if (this.lost) throw new Error(this.error || 'the graphics card stopped answering');
  }
}
