// 3D flow results in the window: movable slices, velocity arrows, streamlines with moving particles,
// iso-surfaces. Everything is computed here from the regular grid the engine keeps (result.flow), so
// dragging a slider redraws instantly without running OpenFOAM again.
import * as THREE from 'three';
import { simColor, vp } from './viewport.js';

// ------------------------------------------------------------ grid
const cache = new WeakMap();
const FINE = new WeakMap();     // coarse field array -> the same field on the fine grid

function decode(b64) {
  const bin = atob(b64);
  const buf = new ArrayBuffer(bin.length);
  const u8 = new Uint8Array(buf);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  return new Float32Array(buf);
}

export function flowGrid(flow) {
  if (!flow) return null;
  let g = cache.get(flow);
  if (g) return g;
  g = makeGrid(flow, flow);
  if (flow.fine) {
    // a finer grid close to the part: samples inside it come from it
    const f = makeGrid(flow, flow.fine);
    g.fine = f;
    g.pair = new Map([[g.U, f.U]]);
    FINE.set(g.U, f.U);
    const base = g.scalar;
    g.scalar = (name) => {
      const a = base(name);
      if (!g.pair.has(a)) { g.pair.set(a, f.scalar(name)); FINE.set(a, f.scalar(name)); }
      return a;
    };
  }
  cache.set(flow, g);
  return g;
}

function makeGrid(flow, sub) {
  const [nx, ny, nz] = sub.dims;
  const g = { flow, nx, ny, nz, h: sub.h, o: sub.origin, U: decode(sub.fields.U), p: decode(sub.fields.p),
    k: sub.fields.k ? decode(sub.fields.k) : null, Uinf: flow.Uinf || 1, dir: flow.dir || [1, 0, 0] };
  g.idx = (i, j, k) => (i * ny + j) * nz + k;
  g.max = [sub.origin[0] + (nx - 1) * g.h, sub.origin[1] + (ny - 1) * g.h, sub.origin[2] + (nz - 1) * g.h];
  // derived per-voxel scalars, made on first use
  g.scalar = (name) => {
    g._s ||= {};
    if (g._s[name]) return g._s[name];
    const N = nx * ny * nz, out = new Float32Array(N);
    const U = g.U;
    if (name === 'speed') for (let n = 0; n < N; n++) out[n] = Math.hypot(U[3 * n], U[3 * n + 1], U[3 * n + 2]);
    else if (name === 'ux' || name === 'uy' || name === 'uz') { const c = { ux: 0, uy: 1, uz: 2 }[name]; for (let n = 0; n < N; n++) out[n] = U[3 * n + c]; }
    else if (name === 'p') out.set(g.p);
    else if (name === 'cp') { const q = 0.5 * (flow.rho || 1.2) * g.Uinf * g.Uinf; for (let n = 0; n < N; n++) out[n] = g.p[n] / q; }
    else if (name === 'k') { if (g.k) out.set(g.k); else out.fill(NaN); }
    else if (name === 'vorticity' || name === 'q') {
      const hh = 2 * g.h / 1000;   // central differences, metres
      const at = (i, j, k, c) => U[3 * g.idx(Math.min(nx - 1, Math.max(0, i)), Math.min(ny - 1, Math.max(0, j)), Math.min(nz - 1, Math.max(0, k))) + c];
      for (let i = 0; i < nx; i++) for (let j = 0; j < ny; j++) for (let k = 0; k < nz; k++) {
        const G = [0, 1, 2].map((c) => [(at(i + 1, j, k, c) - at(i - 1, j, k, c)) / hh, (at(i, j + 1, k, c) - at(i, j - 1, k, c)) / hh, (at(i, j, k + 1, c) - at(i, j, k - 1, c)) / hh]);
        const w = [G[2][1] - G[1][2], G[0][2] - G[2][0], G[1][0] - G[0][1]];
        const n = g.idx(i, j, k);
        if (name === 'vorticity') out[n] = Math.hypot(...w);
        else {
          let S2 = 0, W2 = 0;
          for (let a = 0; a < 3; a++) for (let b = 0; b < 3; b++) {
            const s = 0.5 * (G[a][b] + G[b][a]), o = 0.5 * (G[a][b] - G[b][a]);
            S2 += s * s; W2 += o * o;
          }
          out[n] = 0.5 * (W2 - S2);
        }
      }
    }
    g._s[name] = out;
    return out;
  };
  return g;
}

// trilinear sample of a per-voxel array with `comp` components; null inside the part / outside the grid
const inGrid = (g, x, y, z) => x >= g.o[0] && y >= g.o[1] && z >= g.o[2] && x <= g.max[0] && y <= g.max[1] && z <= g.max[2];

function sample(g, arr, comp, x, y, z, out) {
  if (g.fine && inGrid(g.fine, x, y, z)) {
    const fa = g.pair.get(arr);
    if (fa) return sample1(g.fine, fa, comp, x, y, z, out);
  }
  return sample1(g, arr, comp, x, y, z, out);
}

function sample1(g, arr, comp, x, y, z, out) {
  const fx = (x - g.o[0]) / g.h, fy = (y - g.o[1]) / g.h, fz = (z - g.o[2]) / g.h;
  if (fx < 0 || fy < 0 || fz < 0 || fx > g.nx - 1 || fy > g.ny - 1 || fz > g.nz - 1) return null;
  const i = Math.min(Math.floor(fx), g.nx - 2), j = Math.min(Math.floor(fy), g.ny - 2), k = Math.min(Math.floor(fz), g.nz - 2);
  const tx = fx - i, ty = fy - j, tz = fz - k;
  for (let c = 0; c < comp; c++) out[c] = 0;
  let ws = 0;
  for (let a = 0; a < 2; a++) for (let b = 0; b < 2; b++) for (let d = 0; d < 2; d++) {
    const w = (a ? tx : 1 - tx) * (b ? ty : 1 - ty) * (d ? tz : 1 - tz);
    const n = g.idx(i + a, j + b, k + d) * comp;
    if (Number.isNaN(arr[n])) { if (w > 0.35) return null; continue; }
    ws += w;
    for (let c = 0; c < comp; c++) out[c] += w * arr[n + c];
  }
  if (ws < 1e-6) return null;
  for (let c = 0; c < comp; c++) out[c] /= ws;
  return out;
}

export const FLOW_FIELDS = {
  speed: { label: 'Air speed', unit: 'm/s', digits: 2 },
  p: { label: 'Pressure', unit: 'Pa', digits: 1 },
  cp: { label: 'Pressure coefficient Cp', unit: '', digits: 2 },
  ux: { label: 'Speed along X', unit: 'm/s', digits: 2 },
  uy: { label: 'Speed along Y', unit: 'm/s', digits: 2 },
  uz: { label: 'Speed along Z', unit: 'm/s', digits: 2 },
  k: { label: 'Turbulence (k)', unit: 'm²/s²', digits: 3 },
  vorticity: { label: 'Vorticity (swirl)', unit: '1/s', digits: 1 },
  q: { label: 'Q-criterion (vortex cores)', unit: '1/s²', digits: 0 },
};

function range(arr, opts) {
  if (opts && opts.min != null && opts.max != null && opts.max > opts.min) return [opts.min, opts.max];
  let lo = Infinity, hi = -Infinity;
  const vals = [];
  for (const a of [arr, FINE.get(arr)]) {
    if (!a) continue;
    for (let n = 0; n < a.length; n += Math.max(1, Math.floor(a.length / 20000))) if (!Number.isNaN(a[n])) vals.push(a[n]);
  }
  vals.sort((a, b) => a - b);
  if (!vals.length) return [0, 1];
  lo = vals[Math.floor(vals.length * 0.01)]; hi = vals[Math.floor(vals.length * 0.99)];
  if (hi <= lo) hi = lo + 1e-6;
  return [lo, hi];
}

// ------------------------------------------------------------ scene
const group = new THREE.Group();
group.name = 'flowviz';
let anim = null;
export function clearFlow() {
  if (anim) { cancelAnimationFrame(anim.raf); anim = null; }
  for (const o of [...group.children]) { o.geometry?.dispose(); o.material?.dispose(); group.remove(o); }
  if (group.parent) group.parent.remove(group);
  vp.requestRender();
}

const AX = { x: 0, y: 1, z: 2 };

/**
 * Draw the flow layers. state: { slice: {on, axis, pos(0..1), field, vectors, density, scale, min, max},
 *   stream: {on, count, seed: 'upstream'|'slice', pos, field, animate}, iso: {on, field, level(0..1), opacity} }
 * Returns legend entries [{label, unit, min, max}].
 */
export function drawFlow(flow, state) {
  clearFlow();
  const g = flowGrid(flow);
  if (!g) return [];
  vp.scene.add(group);
  const legends = [];
  if (state.slice?.on) legends.push(...drawSlice(g, state.slice));
  if (state.stream?.on) legends.push(...drawStreamlines(g, state.stream, state.slice));
  if (state.iso?.on) legends.push(...drawIso(g, state.iso));
  vp.requestRender();
  return legends;
}

function colorOf(v, lo, hi, c) {
  return simColor(Math.min(1, Math.max(0, (v - lo) / (hi - lo))), c);
}

function slicePlane(g, s) {
  const a = AX[s.axis || 'y'];
  const n = [g.nx, g.ny, g.nz];
  const coord = g.o[a] + (n[a] - 1) * g.h * Math.min(1, Math.max(0, s.pos ?? 0.5));
  const [u, v] = [0, 1, 2].filter((x) => x !== a);
  return { a, u, v, coord };
}

function drawSlice(g, s) {
  const field = s.field || 'speed';
  const arr = g.scalar(field);
  const [lo, hi] = range(arr, s);
  const { a, u, v, coord } = slicePlane(g, s);
  const R = 2, hs = g.h / R;
  const F = g.fine && coord >= g.fine.o[a] && coord <= g.fine.max[a] ? g.fine : null;
  sliceMesh(g, arr, lo, hi, s, a, u, v, coord, F);
  if (F) sliceMesh(F, arr, lo, hi, s, a, u, v, coord, null, g);
  const out = [{ label: FLOW_FIELDS[field].label + ' (slice)', unit: FLOW_FIELDS[field].unit, min: lo, max: hi, digits: FLOW_FIELDS[field].digits }];
  if (s.vectors) {
    const nu = (g[['nx', 'ny', 'nz'][u]] - 1) * R + 1, nv = (g[['nx', 'ny', 'nz'][v]] - 1) * R + 1;
    const c = new THREE.Color(), P = [0, 0, 0];
    const step = Math.max(1, Math.round(s.density || 3)) * R;
    const sp = g.scalar('speed');
    const [slo, shi] = range(sp);
    const L = hs * step * 0.9 * (s.scale || 1);
    const segs = [], cols = [], Uv = [0, 0, 0], one = [0];
    for (let i = 0; i < nu; i += step) for (let j = 0; j < nv; j += step) {
      P[a] = coord; P[u] = g.o[u] + i * hs; P[v] = g.o[v] + j * hs;
      if (!sample(g, g.U, 3, P[0], P[1], P[2], Uv)) continue;
      const m = Math.hypot(...Uv);
      if (m < 1e-9) continue;
      // arrows show the flow in the slice plane: drop the component through it
      const d = [Uv[0], Uv[1], Uv[2]]; d[a] = 0;
      const dm = Math.hypot(...d);
      if (dm < 1e-9) continue;
      const len = L * Math.min(1.6, m / g.Uinf);
      const e = [P[0] + d[0] / dm * len, P[1] + d[1] / dm * len, P[2] + d[2] / dm * len];
      // arrow head: two short barbs
      const back = [-d[0] / dm, -d[1] / dm, -d[2] / dm];
      const perp = [0, 0, 0]; perp[u] = -back[v]; perp[v] = back[u];
      const hl = len * 0.3;
      const h1 = [e[0] + (back[0] * 0.8 + perp[0] * 0.45) * hl, e[1] + (back[1] * 0.8 + perp[1] * 0.45) * hl, e[2] + (back[2] * 0.8 + perp[2] * 0.45) * hl];
      const h2 = [e[0] + (back[0] * 0.8 - perp[0] * 0.45) * hl, e[1] + (back[1] * 0.8 - perp[1] * 0.45) * hl, e[2] + (back[2] * 0.8 - perp[2] * 0.45) * hl];
      segs.push(...P, ...e, ...e, ...h1, ...e, ...h2);
      sample(g, sp, 1, P[0], P[1], P[2], one);
      colorOf(one[0], slo, shi, c);
      for (let q = 0; q < 6; q++) cols.push(c.r * 0.55, c.g * 0.55, c.b * 0.55);
    }
    const ag = new THREE.BufferGeometry();
    ag.setAttribute('position', new THREE.Float32BufferAttribute(segs, 3));
    ag.setAttribute('color', new THREE.Float32BufferAttribute(cols, 3));
    const lines = new THREE.LineSegments(ag, new THREE.LineBasicMaterial({ vertexColors: true, depthTest: false, transparent: true }));
    lines.renderOrder = 6;
    group.add(lines);
  }
  return out;
}

// one slice patch over grid gg (sampled at twice its resolution); skip the part covered by `hole` (the fine grid)
function sliceMesh(gg, arr, lo, hi, s, a, u, v, coord, hole, parent) {
  const g = parent || gg;
  const R = 2, hs = gg.h / R;
  const dimsArr = [gg.nx, gg.ny, gg.nz];
  const nu = (dimsArr[u] - 1) * R + 1, nv = (dimsArr[v] - 1) * R + 1;
  const pos = new Float32Array(nu * nv * 3), col = new Float32Array(nu * nv * 3), ok = new Uint8Array(nu * nv);
  const c = new THREE.Color(), tmp = [0], P = [0, 0, 0];
  for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) {
    P[a] = coord; P[u] = gg.o[u] + i * hs; P[v] = gg.o[v] + j * hs;
    const n = i * nv + j;
    pos.set(P, 3 * n);
    const r = sample(g, arr, 1, P[0], P[1], P[2], tmp);
    if (r && !Number.isNaN(r[0])) { ok[n] = 1; colorOf(r[0], lo, hi, c); col.set([c.r, c.g, c.b], 3 * n); }
  }
  // drop a triangle only when all its corners are under the fine patch (a little overlap, no gaps)
  const under = (q) => pos[3 * q + u] >= hole.o[u] && pos[3 * q + u] <= hole.max[u] && pos[3 * q + v] >= hole.o[v] && pos[3 * q + v] <= hole.max[v];
  const inHole = (q, r, t) => !!hole && under(q) && under(r) && under(t);
  const idx = [];
  for (let i = 0; i + 1 < nu; i++) for (let j = 0; j + 1 < nv; j++) {
    const q = i * nv + j, r = q + nv;
    if (ok[q] && ok[r] && ok[q + 1] && !inHole(q, r, q + 1)) idx.push(q, r, q + 1);
    if (ok[r] && ok[r + 1] && ok[q + 1] && !inHole(r, r + 1, q + 1)) idx.push(r, r + 1, q + 1);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  geo.setIndex(idx);
  const mesh = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ vertexColors: true, side: THREE.DoubleSide, transparent: true, opacity: s.opacity ?? 0.92, depthWrite: false }));
  mesh.renderOrder = 3;
  group.add(mesh);
}

function seeds(g, st, slice) {
  const n = Math.max(4, Math.min(2000, st.count || 250));
  const pts = [];
  const d = g.dir;
  const fa = [0, 1, 2].reduce((b, x) => (Math.abs(d[x]) > Math.abs(d[b]) ? x : b), 0);
  const [u, v] = [0, 1, 2].filter((x) => x !== fa);
  const dims = [g.nx, g.ny, g.nz];
  if (st.seed === 'slice' && slice) {
    const { a, coord } = slicePlane(g, slice);
    const [su, sv] = [0, 1, 2].filter((x) => x !== a);
    const m = Math.ceil(Math.sqrt(n));
    for (let i = 0; i < m; i++) for (let j = 0; j < m; j++) {
      const P = [0, 0, 0]; P[a] = coord;
      P[su] = g.o[su] + (dims[su] - 1) * g.h * (i + 0.5) / m; P[sv] = g.o[sv] + (dims[sv] - 1) * g.h * (j + 0.5) / m;
      pts.push(P);
    }
    return pts;
  }
  if ((st.seed === 'part' || st.seed === 'inlet' || !st.seed) && g.flow.internal) {
    // flow inside: start just inside the inlet(s), spread over the opening
    const cand = inletCells(g);
    if (cand.length) {
      const stride = cand.length / n;
      for (let s = 0; s < n && s * stride < cand.length; s++) pts.push(cand[Math.floor(s * stride + stride * 0.37) % cand.length]);
      return pts;
    }
  }
  if (st.seed === 'part' || !st.seed) {
    // grid points just outside the part (a neighbour is inside it), spread evenly; traced both ways
    const near = nearPart(g);
    if (near.length) {
      const stride = near.length / n;
      for (let s = 0; s < n && s * stride < near.length; s++) {
        const q = near[Math.floor(s * stride + stride * 0.37) % near.length];
        const G = g.fine || g;
        const k = q % G.nz, j = Math.floor(q / G.nz) % G.ny, i = Math.floor(q / (G.nz * G.ny));
        pts.push([G.o[0] + i * G.h, G.o[1] + j * G.h, G.o[2] + k * G.h]);
      }
      pts.both = true;
      return pts;
    }
  }
  // upstream rake across the part's frontal area plus a margin, just after the inlet edge of the grid
  const bb = g.flow.part_bb;
  const spread = st.spread ?? 0.3;
  let cu, cv, hu, hv;
  if (bb) {
    cu = (bb[u] + bb[u + 3]) / 2; cv = (bb[v] + bb[v + 3]) / 2;
    const L = Math.max(bb[3] - bb[0], bb[4] - bb[1], bb[5] - bb[2]);
    hu = (bb[u + 3] - bb[u]) / 2 + spread * L; hv = (bb[v + 3] - bb[v]) / 2 + spread * L;
  } else {
    cu = g.o[u] + (dims[u] - 1) * g.h / 2; cv = g.o[v] + (dims[v] - 1) * g.h / 2;
    hu = (dims[u] - 1) * g.h * Math.min(0.5, spread); hv = (dims[v] - 1) * g.h * Math.min(0.5, spread);
  }
  const xa = d[fa] > 0 ? g.o[fa] + 1.5 * g.h + (st.pos || 0) * (dims[fa] - 1) * g.h : g.max[fa] - 1.5 * g.h - (st.pos || 0) * (dims[fa] - 1) * g.h;
  const ratio = hu / Math.max(hv, 1e-9);
  const mv = Math.max(1, Math.round(Math.sqrt(n / ratio))), mu = Math.max(1, Math.round(n / mv));
  for (let i = 0; i < mu; i++) for (let j = 0; j < mv; j++) {
    const P = [0, 0, 0]; P[fa] = xa;
    P[u] = cu + hu * (2 * (i + 0.5) / mu - 1); P[v] = cv + hv * (2 * (j + 0.5) / mv - 1);
    pts.push(P);
  }
  return pts;
}

function inletCells(g) {
  if (g._inlet) return g._inlet;
  const out = [];
  const ops = (g.flow.openings || []).filter((o) => o.role === 'inlet');
  for (let i = 0; i < g.nx; i++) for (let j = 0; j < g.ny; j++) for (let k = 0; k < g.nz; k++) {
    if (Number.isNaN(g.U[3 * g.idx(i, j, k)])) continue;
    const P = [g.o[0] + i * g.h, g.o[1] + j * g.h, g.o[2] + k * g.h];
    for (const o of ops) {
      const v = [P[0] - o.c[0], P[1] - o.c[1], P[2] - o.c[2]];
      const t = v[0] * o.n[0] + v[1] * o.n[1] + v[2] * o.n[2];
      if (t < 0 || t > 2.5 * g.h) continue;
      const r2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2] - t * t;
      if (r2 <= o.r * o.r) { out.push(P); break; }
    }
  }
  g._inlet = out;
  return out;
}

function nearPart(g0) {
  const g = g0.fine || g0;
  if (g._near) return g._near;
  const { nx, ny, nz } = g, U = g.U, out = [];
  const bad = (n) => Number.isNaN(U[3 * n]);
  for (let i = 1; i < nx - 1; i++) for (let j = 1; j < ny - 1; j++) for (let k = 1; k < nz - 1; k++) {
    const n = g.idx(i, j, k);
    if (bad(n)) continue;
    if (bad(n + nz * ny) || bad(n - nz * ny) || bad(n + nz) || bad(n - nz) || bad(n + 1) || bad(n - 1)) out.push(n);
  }
  g._near = out;
  return out;
}

function trace(g, P0, maxSteps, back = false) {
  const pts = [P0.slice()], spd = [];
  const U1 = [0, 0, 0], U2 = [0, 0, 0];
  let P = P0.slice();
  const sgn = back ? -0.5 : 0.5;
  for (let s = 0; s < maxSteps; s++) {
    const ds = (g.fine && inGrid(g.fine, P[0], P[1], P[2]) ? g.fine.h : g.h) * sgn;
    if (!sample(g, g.U, 3, P[0], P[1], P[2], U1)) break;
    const m1 = Math.hypot(...U1);
    if (s === 0) spd.push(m1);
    if (m1 < g.Uinf * 1e-3) break;
    const Pm = [P[0] + U1[0] / m1 * ds * 0.5, P[1] + U1[1] / m1 * ds * 0.5, P[2] + U1[2] / m1 * ds * 0.5];
    if (!sample(g, g.U, 3, Pm[0], Pm[1], Pm[2], U2)) break;
    const m2 = Math.hypot(...U2);
    if (m2 < g.Uinf * 1e-3) break;
    P = [P[0] + U2[0] / m2 * ds, P[1] + U2[1] / m2 * ds, P[2] + U2[2] / m2 * ds];
    pts.push(P);
    spd.push(m2);
  }
  return { pts, spd };
}

function drawStreamlines(g, st, slice) {
  const field = st.field || 'speed';
  const arr = g.scalar(field);
  const [lo, hi] = range(arr, st);
  const maxSteps = Math.ceil(2.5 * (g.nx + g.ny + g.nz)) + (g.fine ? Math.ceil(2.5 * (g.fine.nx + g.fine.ny + g.fine.nz)) : 0);
  const sd = seeds(g, st, slice);
  const lines = sd.map((P) => {
    const f = trace(g, P, maxSteps);
    if (!sd.both) return f;
    const b = trace(g, P, maxSteps, true);     // join: upstream part reversed, then downstream
    return { pts: b.pts.slice(1).reverse().concat(f.pts), spd: b.spd.slice(1).reverse().concat(f.spd) };
  }).filter((l) => l.pts.length > 3);
  const pos = [], col = [], c = new THREE.Color(), one = [0];
  for (const l of lines) {
    for (let i = 0; i + 1 < l.pts.length; i++) {
      for (const P of [l.pts[i], l.pts[i + 1]]) {
        pos.push(...P);
        const r = sample(g, arr, 1, P[0], P[1], P[2], one);
        colorOf(r ? r[0] : lo, lo, hi, c);
        col.push(c.r, c.g, c.b);
      }
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  const mesh = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: st.animate ? 0.6 : 0.95 }));
  mesh.renderOrder = 4;
  group.add(mesh);
  if (st.animate && lines.length) animateParticles(g, lines, st);
  return [{ label: FLOW_FIELDS[field].label + ' (streamlines)', unit: FLOW_FIELDS[field].unit, min: lo, max: hi, digits: FLOW_FIELDS[field].digits }];
}

// particles riding the streamlines at the local flow speed
function animateParticles(g, lines, st) {
  const per = Math.max(1, Math.round(st.particles || 4));
  const parts = [];
  for (const l of lines) for (let k = 0; k < per; k++) parts.push({ l, t: (k / per) * (l.pts.length - 1) });
  const geo = new THREE.BufferGeometry();
  const pos = new Float32Array(parts.length * 3);
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  const mat = new THREE.PointsMaterial({ color: 0x111111, size: 3, sizeAttenuation: false, depthTest: false, transparent: true });
  const pts = new THREE.Points(geo, mat);
  pts.renderOrder = 7;
  group.add(pts);
  let last = performance.now();
  const speedUp = st.playback || 1;
  const tick = (now) => {
    // (the first frame can carry a time from just before the start: never run backwards)
    const dt = Math.max(0, Math.min(0.05, (now - last) / 1000)); last = now;
    for (let n = 0; n < parts.length; n++) {
      const p = parts[n], L = p.l, i = Math.floor(p.t);
      const sp = L.spd[Math.min(i, L.spd.length - 1)] || g.Uinf;
      // steps are h/2 mm long: advance by speed (m/s -> mm/s) scaled so the free stream crosses the grid in ~4 s
      const scale = (Math.max(g.nx, g.ny, g.nz) * g.h) / (4 * g.Uinf);
      p.t += sp * scale * dt * speedUp / (g.h * 0.5);
      if (p.t >= L.pts.length - 1) p.t = 0;
      const a = L.pts[Math.floor(p.t)], b = L.pts[Math.min(Math.floor(p.t) + 1, L.pts.length - 1)], f = p.t - Math.floor(p.t);
      pos[3 * n] = a[0] + (b[0] - a[0]) * f; pos[3 * n + 1] = a[1] + (b[1] - a[1]) * f; pos[3 * n + 2] = a[2] + (b[2] - a[2]) * f;
    }
    geo.attributes.position.needsUpdate = true;
    vp.requestRender();
    anim.raf = requestAnimationFrame(tick);
  };
  anim = { raf: requestAnimationFrame(tick) };
}

// ------------------------------------------------------------ iso-surface (marching tetrahedra)
const TETS = [[0, 5, 1, 6], [0, 1, 2, 6], [0, 2, 3, 6], [0, 3, 7, 6], [0, 7, 4, 6], [0, 4, 5, 6]];
const CORNER = [[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]];

export function isoDefault(g, field) {
  const arr = g.scalar(field);
  const [lo, hi] = range(arr);
  if (field === 'speed') return Math.min(1, Math.max(0, (0.6 * g.Uinf - lo) / (hi - lo)));
  if (field === 'q') return 0.75;
  return 0.5;
}

function isoCubes(g, arr, level, pos, hole) {
  const val = new Float32Array(8), P = new Array(8);
  const lerp = (a, b) => {
    const va = val[a], vb = val[b], t = (level - va) / (vb - va || 1e-12);
    return [P[a][0] + (P[b][0] - P[a][0]) * t, P[a][1] + (P[b][1] - P[a][1]) * t, P[a][2] + (P[b][2] - P[a][2]) * t];
  };
  for (let i = 0; i + 1 < g.nx; i++) for (let j = 0; j + 1 < g.ny; j++) for (let k = 0; k + 1 < g.nz; k++) {
    let bad = false, above = 0;
    for (let c = 0; c < 8; c++) {
      const [a, b, d] = CORNER[c];
      const v = arr[g.idx(i + a, j + b, k + d)];
      if (Number.isNaN(v)) { bad = true; break; }
      val[c] = v; if (v > level) above++;
    }
    if (bad || above === 0 || above === 8) continue;
    if (hole) {
      const cx = g.o[0] + (i + 0.5) * g.h, cy = g.o[1] + (j + 0.5) * g.h, cz = g.o[2] + (k + 0.5) * g.h;
      if (inGrid(hole, cx, cy, cz)) continue;
    }
    for (let c = 0; c < 8; c++) { const [a, b, d] = CORNER[c]; P[c] = [g.o[0] + (i + a) * g.h, g.o[1] + (j + b) * g.h, g.o[2] + (k + d) * g.h]; }
    for (const t of TETS) {
      const ins = t.filter((q) => val[q] > level), outs = t.filter((q) => val[q] <= level);
      if (ins.length === 0 || ins.length === 4) continue;
      if (ins.length === 1 || ins.length === 3) {
        const [one, rest] = ins.length === 1 ? [ins[0], outs] : [outs[0], ins];
        pos.push(...lerp(one, rest[0]), ...lerp(one, rest[1]), ...lerp(one, rest[2]));
      } else {
        const [a, b] = ins, [c, d] = outs;
        const p1 = lerp(a, c), p2 = lerp(a, d), p3 = lerp(b, d), p4 = lerp(b, c);
        pos.push(...p1, ...p2, ...p3, ...p1, ...p3, ...p4);
      }
    }
  }
}

function drawIso(g, s) {
  const field = s.field || 'speed';
  const arr = g.scalar(field);
  const [lo, hi] = range(arr);
  const level = lo + (hi - lo) * (s.level ?? isoDefault(g, field));
  const pos = [];
  isoCubes(g, arr, level, pos, g.fine || null);
  if (g.fine) isoCubes(g.fine, g.pair.get(arr), level, pos, null);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.computeVertexNormals();
  const c = colorOf(level, lo, hi, new THREE.Color());
  const mesh = new THREE.Mesh(geo, new THREE.MeshLambertMaterial({ color: c, transparent: true, opacity: s.opacity ?? 0.45, side: THREE.DoubleSide, depthWrite: false }));
  mesh.renderOrder = 5;
  group.add(mesh);
  return [{ label: `${FLOW_FIELDS[field].label} = ${fmtNum(level, FLOW_FIELDS[field].digits)} ${FLOW_FIELDS[field].unit} (surface)`, iso: true }];
}

const fmtNum = (v, d) => (Math.abs(v) >= 1000 ? v.toFixed(0) : Math.abs(v) < 0.01 && v !== 0 ? v.toExponential(2) : v.toFixed(d));

// value of a flow field at a world point (agent probes, hover)
export function flowAt(flow, field, P) {
  const g = flowGrid(flow);
  if (!g) return null;
  const r = sample(g, g.scalar(field), 1, P[0], P[1], P[2], [0]);
  return r ? r[0] : null;
}
