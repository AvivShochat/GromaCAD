// Sculpting a region of triangles (Organic shapes plugin): node tests/organic_mesh.test.mjs
import { Body } from '../plugins/organic/ui/clay.js';
import { MeshClay } from '../plugins/organic/ui/meshclay.js';

let failed = 0;
const check = (name, ok, info = '') => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : `   ${info}`)); if (!ok) failed++; };

// a ball of triangles, radius 20; the points below z = -15 are locked, as next to an exact face
function ball(n = 48, m = 24, r = 20) {
  const P = [0, 0, r], T = [];
  for (let j = 1; j < m; j++) for (let i = 0; i < n; i++) { const a = Math.PI * j / m, b = 2 * Math.PI * i / n; P.push(r * Math.sin(a) * Math.cos(b), r * Math.sin(a) * Math.sin(b), r * Math.cos(a)); }
  P.push(0, 0, -r);
  const at = (j, i) => 1 + (j - 1) * n + (i % n), end = P.length / 3 - 1;
  for (let i = 0; i < n; i++) { T.push(0, at(1, i), at(1, i + 1)); T.push(end, at(m - 1, i + 1), at(m - 1, i)); }
  for (let j = 1; j < m - 1; j++) for (let i = 0; i < n; i++) T.push(at(j, i), at(j + 1, i), at(j + 1, i + 1), at(j, i), at(j + 1, i + 1), at(j, i + 1));
  const lock = Array.from({ length: P.length / 3 }, (_, k) => +(P[k * 3 + 2] < -15));
  return { points: new Float32Array(P), tris: new Uint32Array(T), lock, key: 'ball' };
}
const make = () => { const c = new MeshClay(ball()); return [c, new Body([c])]; };
const volume = (c) => { let v = 0; const { T, p } = c; for (let i = 0; i < T.length; i += 3) { const [a, b, d] = [T[i] * 3, T[i + 1] * 3, T[i + 2] * 3]; v += p[a] * (p[b + 1] * p[d + 2] - p[b + 2] * p[d + 1]) + p[a + 1] * (p[b + 2] * p[d] - p[b] * p[d + 2]) + p[a + 2] * (p[b] * p[d + 1] - p[b + 1] * p[d]); } return v / 6; };

let [c, body] = make();
const v0 = volume(c);
check('normals point out', c.nrm[2] > 0.99 && c.nrm[c.nrm.length - 1] < -0.99);
let h = c.hit([100, 0.5, 0.5], [-1, 0, 0]);
check('a ray meets the near side', h && Math.abs(h.t - 80) < 0.3, h?.t);
check('  and misses next to it', c.hit([100, 30, 0], [-1, 0, 0]) === null);
check('nothing sculpted is stored as nothing', c.encode().disp === '');
for (const [name, sign] of [['clay', 1], ['clay', -1], ['inflate', 1], ['crease', 1]]) {
  [c, body] = make();
  for (let i = 0; i < 8; i++) body.dab(name, [20, 0, 0], 8, 0.6, sign, [1, 0, 0]);
  const v = volume(c);
  check(`${name} ${sign > 0 ? 'adds' : 'takes away'}`, (v - v0) * sign > 20 && c.p.every(Number.isFinite), v - v0);
}
[c, body] = make();
for (let i = 0; i < 20; i++) body.dab('clay', [15, 0, -14], 12, 1, 1, [1, 0, 0]);
check('locked points hold still', c.lock.every((l, k) => !l || [0, 1, 2].every((a) => c.p[k * 3 + a] === c.base[k * 3 + a])));
check('the search boxes follow the sculpt', c.hit([100, 0, -12], [-1, 0, 0]).t < 82);

[c, body] = make();
for (let k = 0; k < c.nu; k++) if (!c.lock[k] && k % 3 === 0) for (let a = 0; a < 3; a++) c.p[k * 3 + a] *= 1.06;
c.update();
const rough = () => { let s = 0; for (let k = 0; k < c.nu; k++) if (!c.lock[k] && c.p[k * 3] > 15) s += Math.hypot(...c.average(k, true)); return s; };
const r0 = rough();
for (let i = 0; i < 10; i++) body.dab('smooth', [20, 0, 0], 14, 1, 1, [1, 0, 0]);
check('Smooth evens out bumps', rough() < r0 * 0.7, [r0, rough()]);
body.dab('erase', [20, 0, 0], 14, 1, 1, [1, 0, 0]);

[c, body] = make();
const held = body.hold([20, 0, 0], 8, [1, 0, 0]);
body.pull([[held, [6, 0, 0]]]);
check('Grab pulls', c.hit([100, 0, 0], [-1, 0, 0]).t < 77, c.hit([100, 0, 0], [-1, 0, 0]).t);
const kept = c.encode(), d = new MeshClay(ball());
d.load(kept);
check('saved and loaded again', d.p.every((x, i) => Math.abs(x - c.p[i]) < 1e-3));
const snap = c.snapshot();
c.reset(); c.update(); c.restore(snap);
check('undo brings it back', c.p.every((x, i) => Math.abs(x - d.p[i]) < 1e-3));
c.sent();
c.update([5]);
check('only changed points go to the screen', c.sent()[1] < c.nu / 2 && c.sent() === null);
console.log(failed ? `${failed} failed` : 'all passed');
process.exit(failed ? 1 : 0);
