// The sculpting engine of the Organic shapes plugin: node tests/organic_clay.test.mjs
import { Body, Clay, basis, greville } from '../plugins/organic/ui/clay.js';

let failed = 0;
const check = (name, ok, info = '') => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : `   ${info}`)); if (!ok) failed++; };
const near = (a, b, t = 1e-6) => Math.abs(a - b) < t;
const lockRim = (nu, nv) => Array.from({ length: nu * nv }, (_, k) => +(k < nv || k >= nu * nv - nv || k % nv === 0 || k % nv === nv - 1));
const make = (nu = 43, nv = 27, size = [100, 60], lock = lockRim(nu, nv)) => new Clay({ grid: [nu, nv], size, lock });
const top = (c) => { let z = -1e9; for (let k = 2; k < c.pos.length; k += 3) z = Math.max(z, c.pos[k]); return z; };

const b = basis(2.5, 10);
check('B-spline weights add up to 1, slopes to 0', near(b.N.reduce((x, y) => x + y), 1) && near(b.D.reduce((x, y) => x + y), 0));
check('  and in the middle they are the uniform ones', near(b.N[0], 1 / 48) && near(b.N[1], 23 / 48));
const h = 1e-5, b0 = basis(0.4, 10), b1 = basis(0.4 + h, 10);
check('  slopes match the values next to a clamped end', b0.D.every((d, k) => near(d, (b1.N[k] - b0.N[k]) / h, 1e-3)));
check('the net of a flat face starts and ends on its sides', greville(9)[0] === 0 && greville(9)[8] === 6);

let c = make();
check('flat: drawn points are evenly spaced', near(c.pos[3 * c.mv], 100 / 40, 1e-4) && near(c.pos[c.pos.length - 3], 100, 1e-4) && near(top(c), 0));
check('flat: normals point out', near(c.nrm[2], 1) && near(c.nrm[c.nrm.length - 1], 1));
check('nothing sculpted is stored as nothing', c.encode().disp === '');
c.dab('smooth', [50, 30, 0], 30, 1);
check('smoothing a flat face leaves it flat', c.encode().disp === '' || c.encode().scale * 32767 < 1e-6, c.encode().scale);

for (const [name, sign] of [['clay', 1], ['inflate', 1], ['clay', -1], ['crease', 1]]) {
  c = make();
  for (let i = 0; i < 10; i++) c.dab(name, [50, 30, 0], 15, 0.5, sign);
  const k = ((c.mu >> 1) * c.mv + (c.mv >> 1)) * 3 + 2;
  check(`${name} ${sign > 0 ? 'pulls out' : 'pushes in'}`, c.pos[k] * sign > 1, c.pos[k]);
}
c = make();
for (let i = 0; i < 40; i++) c.dab('clay', [2, 30, 0], 25, 1);
let still = true;
for (let i = 0; i < c.mu; i++) for (let j = 0; j < c.mv; j++) {
  if (i && j && i < c.mu - 1 && j < c.mv - 1) continue;
  const k = (i * c.mv + j) * 3;
  still &&= near(c.pos[k], i * 2.5, 1e-4) && near(c.pos[k + 1], j * 2.5, 1e-4) && near(c.pos[k + 2], 0, 1e-6);
}
check('sculpting across the outline never moves it', still && top(c) > 3);

c = make();
let hold = c.hold([50, 30, 0], 20);
c.pull([[hold, [0, 0, 5]]]); c.pull([[hold, [10, 0, 25]]]);
const raised = top(c);
check('grab follows the pointer, not the sum of its moves', raised > 15 && raised < 25.01, raised);
const spread = (q) => { let m = 0; for (let i = 1; i < q.mu; i++) for (let j = 0; j < q.mv; j++) { const k = (i * q.mv + j) * 3, l = k - 3 * q.mv; m = Math.max(m, Math.hypot(q.pos[k] - q.pos[l], q.pos[k + 1] - q.pos[l + 1], q.pos[k + 2] - q.pos[l + 2])); } return m; };
const wide = spread(c);
c.settle(hold);
check('letting go evens out the stretched grid and keeps the height', spread(c) < wide && Math.abs(top(c) - raised) < 0.15 * raised, [wide, spread(c), top(c)]);

c = make();
const l = c.hold([30, 30, 0], 15), r = c.hold([70, 30, 0], 15);
c.pull([[l, [-3, 0, 8]], [r, [3, 0, 8]]]);
let even = true;
for (let i = 0; i < c.mu; i++) for (let j = 0; j < c.mv; j++) even &&= near(c.pos[(i * c.mv + j) * 3 + 2], c.pos[((c.mu - 1 - i) * c.mv + j) * 3 + 2], 1e-4);
check('two mirrored grabs stay symmetric', even);

// ---- saving
const saved = { ...c.encode(), grid: [43, 27], size: [100, 60] };
const d = make(); d.load(saved);
check('saved and opened again: the same shape', d.p.every((x, k) => near(x, c.p[k], 2e-3)));
const wideFace = make(43, 27, [200, 60]); wideFace.load(saved);
check('a longer face stretches it, as high as before', near(top(wideFace), top(c), 1e-3));
const fine = make(83, 51); fine.load(saved);
check('a finer grid keeps the shape', Math.abs(top(fine) - top(c)) < 0.35, [top(fine), top(c)]);
const before = c.snapshot();
c.dab('erase', [30, 30, 5], 40, 1); c.restore(before);
check('undo puts it back', c.p.every((x, k) => x === before[k]));
const bare = make(44, 29, [33.3, 17.7]), f32 = Float32Array.from(bare.p); bare.dab('clay', [15, 9, 0], 6, 1); bare.take(f32);
check('  also from 32-bit numbers, and an untouched face then counts as untouched', bare.p.every((x, k) => near(x, f32[k], 1e-5)) && bare.encode().disp === '');
c = make(); for (let i = 0; i < 8; i++) c.dab('clay', [50, 30, 0], 15, 0.5);
const high = top(c); for (let i = 0; i < 30; i++) c.dab('erase', [50, 30, high], 30, 1);
check('erase goes back to flat', top(c) < 0.05 * high, top(c));

// ---- a tube: closed around u, 24 points at 1 cell each, radius 10
const tube = () => {
  const nu = 24, nv = 15, n = nu * nv, pts = new Float32Array(n * 9), gv = greville(nv), lock = [];
  for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) {
    const k = i * nv + j, a = i / nu * 2 * Math.PI;
    pts.set([10 * Math.cos(a), 10 * Math.sin(a), gv[j] * 2.5], k * 3);
    pts.set([-Math.sin(a), Math.cos(a), 0], (n + k) * 3);
    pts.set([Math.cos(a), Math.sin(a), 0], (2 * n + k) * 3);
    lock.push(+(j === 0 || j === nv - 1));
  }
  return new Clay({ grid: [nu, nv], wrap: [true, false], size: [62.8, 30], lock, points: pts });
};
let t = tube();
const at = (q, i, j) => { const k = (i * q.mv + j) * 3; return [...q.pos.subarray(k, k + 3)]; };
check('tube: it closes without a gap', at(t, 0, 5).every((x, a) => near(x, at(t, 24, 5)[a], 1e-5)));
for (let i = 0; i < 6; i++) t.dab('inflate', [10, 0, 15], 8, 0.5, 1, [1, 0, 0]);
check('tube: a brush on the seam works on both sides of it', at(t, 0, 6)[0] > 11 && near(at(t, 1, 6)[0], at(t, 23, 6)[0], 1e-4) && near(at(t, 0, 6)[0], at(t, 24, 6)[0], 1e-5), at(t, 0, 6));
t = tube();
t.dab('inflate', [10, 0, 15], 40, 0.5, 1, [1, 0, 0]);
check('tube: a brush wider than the tube leaves its far side alone', near(Math.hypot(...at(t, 12, 6).slice(0, 2)), Math.hypot(...at(tube(), 12, 6).slice(0, 2)), 1e-6) && at(t, 0, 6)[0] > 10.5);
t = tube(); t.dab('smooth', [10, 0, 15], 12, 1);
check('tube: smoothing it leaves it round', t.encode().scale * 32767 < 1e-4, t.encode().scale * 32767);

// ---- two faces of a box with the edge y = 0, z = 0 between them: a is the top (z = 0), b goes down from it (y = 0)
const pair = (free) => {
  const nu = 23, nv = 13, n = nu * nv, gu = greville(nu), gv = greville(nv);
  const face = (f, tu, nn, row) => {
    const pts = new Float32Array(n * 9), lock = [];
    for (let i = 0; i < nu; i++) for (let j = 0; j < nv; j++) {
      const k = i * nv + j;
      pts.set(f(gu[i], gv[j]), k * 3); pts.set(tu, (n + k) * 3); pts.set(nn, (2 * n + k) * 3);
      lock.push(+(i === 0 || i === nu - 1 || j === (row ? 0 : nv - 1) || (!free && j === (row ? nv - 1 : 0))));
    }
    return new Clay({ grid: [nu, nv], size: [40, 20], lock, points: pts });
  };
  const body = new Body([face((x, y) => [x * 2, y * 2, 0], [1, 0, 0], [0, 0, 1], 0), face((x, y) => [x * 2, 0, y * 2 - 20], [1, 0, 0], [0, -1, 0], 1)]);
  if (free) body.link([[0, 2, 1, 3, false]]);
  return body;
};
const edge = (q) => { const [a, b] = q.clays; return [at(a, 10, 0), at(b, 10, b.mv - 1)]; };
let two = pair(false);
for (let i = 0; i < 6; i++) two.dab('clay', [20, 0, 0], 10, 0.5, 1, [0, 0, 1]);
check('across a locked edge both faces are sculpted and the edge stays', two.clays.every((x) => x.encode().disp) && edge(two).flat().every((x, k) => near(x, [20, 0, 0][k % 3])));
two = pair(true);
for (let i = 0; i < 6; i++) two.dab('clay', [20, 0, 0], 10, 0.5, 1, [0, 0, 1]);
let [ea, eb] = edge(two);
check('across an edge that may move it moves, with no gap', ea[2] > 0.5 && ea[1] < -0.5 && ea.every((x, a) => near(x, eb[a], 1e-5)), [ea, eb]);
two = pair(true);
for (let i = 0; i < 6; i++) two.dab('smooth', [20, 0, 0], 10, 1, 1, [0, 0, 1]);
[ea, eb] = edge(two);
check('Smooth rounds an edge that may move', ea[2] < -0.3 && ea[1] > 0.3 && ea.every((x, a) => near(x, eb[a], 1e-5)), [ea, eb]);
two.restore([]);
check('back to the original surfaces', two.clays.every((x) => !x.encode().disp));

// ---- what the brush finds: the ray through a hilly grid against trying every triangle, and the points near a place
c = make(83, 51); for (const [x, y] of [[30, 20], [60, 40], [75, 15]]) for (let i = 0; i < 9; i++) c.dab('clay', [x, y, 0], 14, 1);
const tri = c.triangles(), P = (k) => [...c.pos.subarray(k * 3, k * 3 + 3)], sub = (a, b) => a.map((x, k) => x - b[k]), cr = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]], dt = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
let same = true, met = 0;
for (let m = 0; m < 60; m++) {
  const o = [(m * 37) % 110 - 5, (m * 23) % 66 - 3, 60], d = [Math.sin(m) * 0.6, Math.cos(m * 1.7) * 0.6, -1];
  let best = Infinity;
  for (let k = 0; k < tri.length; k += 3) {
    const [A, B, C] = [P(tri[k]), P(tri[k + 1]), P(tri[k + 2])], e = sub(B, A), f = sub(C, A), h = cr(d, f), q = dt(e, h), s = sub(o, A), u = dt(s, h) / q, w = cr(s, e), v = dt(d, w) / q, t = dt(f, w) / q;
    if (u >= 0 && v >= 0 && u + v <= 1 && t > 0) best = Math.min(best, t);
  }
  const hit = c.hit(o, d); met += best < Infinity;
  same &&= best === Infinity ? !hit : hit && near(hit.t, best, 1e-4);
}
check('the ray meets the surface where trying every triangle does', same && met > 20 && met < 60, met);
check('  and a place outside the outline can be turned down', c.hit([30, 20, 60], [0, 0, -1], () => false) === null);
const all = []; c.p.forEach((x, k) => { if (k % 3 === 0 && !c.lock[k / 3] && Math.hypot(x - 60, c.p[k + 1] - 40, c.p[k + 2] - 3) < 12) all.push(k / 3); });
check('the points near a place are all found', c.near([60, 40, 3], 12).k.join() === all.join() && all.length > 20, all.length);

const big = make(163, 103);
const t0 = performance.now(); for (let i = 0; i < 20; i++) big.dab('clay', [50, 30, 0], 25, 0.2);
const ms = (performance.now() - t0) / 20;
check(`a big brush on the finest grid takes ${ms.toFixed(1)} ms`, ms < 40);

console.log(failed ? `\n${failed} failed` : '\nall passed');
process.exit(failed ? 1 : 0);
