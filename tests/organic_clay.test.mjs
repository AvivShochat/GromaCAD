// The sculpting engine of the Organic shapes plugin: node tests/organic_clay.test.mjs
import { Clay, basis, greville } from '../plugins/organic/ui/clay.js';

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
c = make(); for (let i = 0; i < 8; i++) c.dab('clay', [50, 30, 0], 15, 0.5);
const high = top(c); for (let i = 0; i < 30; i++) c.dab('erase', [50, 30, high], 30, 1);
check('erase goes back to flat', top(c) < 0.05 * high, top(c));

const big = make(163, 103);
const t0 = performance.now(); for (let i = 0; i < 20; i++) big.dab('clay', [50, 30, 0], 25, 0.2);
const ms = (performance.now() - t0) / 20;
check(`a big brush on the finest grid takes ${ms.toFixed(1)} ms`, ms < 40);

console.log(failed ? `\n${failed} failed` : '\nall passed');
process.exit(failed ? 1 : 0);
