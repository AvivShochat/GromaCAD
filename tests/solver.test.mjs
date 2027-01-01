import { solve, analyze, emptySketch, toEngineEntities } from '../ui/js/solver.js';
const assert = (c, m) => { if (!c) { console.error('FAIL', m); process.exitCode = 1; } else console.log('ok  ', m); };
const near = (a, b, t = 1e-4) => Math.abs(a - b) < t;

// rectangle: 4 points, 4 lines, H/V, corner on origin, width 40 height 20
const sk = emptySketch();
Object.assign(sk.points, { a: { x: 0.3, y: -0.2 }, b: { x: 33, y: 1 }, c: { x: 31, y: 18 }, d: { x: -1, y: 22 } });
sk.curves.push({ id: 'l1', type: 'line', p1: 'a', p2: 'b' }, { id: 'l2', type: 'line', p1: 'b', p2: 'c' },
  { id: 'l3', type: 'line', p1: 'c', p2: 'd' }, { id: 'l4', type: 'line', p1: 'd', p2: 'a' });
sk.cons.push({ id: 'k1', type: 'horizontal', l: 'l1' }, { id: 'k2', type: 'vertical', l: 'l2' },
  { id: 'k3', type: 'horizontal', l: 'l3' }, { id: 'k4', type: 'vertical', l: 'l4' });
let r = solve(sk);
assert(r.ok, 'rect H/V solves');
let an = analyze(sk);
assert(an.dof === 4, 'rect has 4 dof (got ' + an.dof + ')');
sk.cons.push({ id: 'k5', type: 'coincident', p: 'a', q: 'O' }, { id: 'k6', type: 'length', l: 'l1', value: 40 }, { id: 'k7', type: 'length', l: 'l2', value: 20 });
r = solve(sk);
assert(r.ok, 'dimensioned rect solves');
assert(near(sk.points.c.x, 40) && near(sk.points.c.y, 20), `corner at 40,20 (${sk.points.c.x.toFixed(4)},${sk.points.c.y.toFixed(4)})`);
an = analyze(sk);
assert(an.dof === 0, 'fully defined (dof ' + an.dof + ')');
assert(['a', 'b', 'c', 'd'].every((p) => an.determined.has(p)), 'all points determined');

// drag under-defined rect: remove width -> drag b
sk.cons = sk.cons.filter((k) => k.id !== 'k6');
solve(sk, { drag: { pointId: 'b', x: 60, y: 5 } });
assert(near(sk.points.b.x, 60, 0.5) && near(sk.points.b.y, 0, 1e-3), `drag keeps horizontal (${sk.points.b.x.toFixed(3)},${sk.points.b.y.toFixed(5)})`);
assert(near(sk.points.c.x, sk.points.b.x, 1e-4), 'vertical side follows drag');

// circle diameter + concentric arc + tangent line
const s2 = emptySketch();
Object.assign(s2.points, { c: { x: 5, y: 5 }, p: { x: -30, y: 12 }, q: { x: 30, y: 14 } });
s2.curves.push({ id: 'ci', type: 'circle', c: 'c', r: 7 }, { id: 'ln', type: 'line', p1: 'p', p2: 'q' });
s2.cons.push({ id: 'a', type: 'coincident', p: 'c', q: 'O' }, { id: 'b', type: 'diameter', c: 'ci', value: 20 },
  { id: 't', type: 'tangent', l: 'ln', c: 'ci' }, { id: 'h', type: 'horizontal', l: 'ln' });
r = solve(s2);
assert(r.ok && near(s2.curves[0].r, 10), 'circle diameter 20');
assert(near(Math.abs(s2.points.p.y), 10, 1e-4), 'line tangent at y=±10 (' + s2.points.p.y.toFixed(4) + ')');
const ents = toEngineEntities(s2);
assert(ents.length === 2 && ents[0].type === 'circle', 'engine conversion');

// arc
const s3 = emptySketch();
Object.assign(s3.points, { c: { x: 0, y: 0 }, s: { x: 10, y: 0 }, e: { x: 0, y: 12 } });
s3.curves.push({ id: 'ar', type: 'arc', c: 'c', s: 's', e: 'e' });
s3.cons.push({ id: 'r', type: 'radius', c: 'ar', value: 15 });
r = solve(s3);
const R = (p) => Math.hypot(s3.points[p].x - s3.points.c.x, s3.points[p].y - s3.points.c.y);
assert(r.ok && near(R('s'), 15) && near(R('e'), 15), 'arc radius 15');

// performance: 60 rectangles
const big = emptySketch();
for (let i = 0; i < 60; i++) {
  const p = ['a', 'b', 'c', 'd'].map((n) => n + i);
  big.points[p[0]] = { x: i * 50, y: 0 }; big.points[p[1]] = { x: i * 50 + 30, y: 1 }; big.points[p[2]] = { x: i * 50 + 31, y: 20 }; big.points[p[3]] = { x: i * 50, y: 21 };
  for (let k = 0; k < 4; k++) big.curves.push({ id: `l${i}_${k}`, type: 'line', p1: p[k], p2: p[(k + 1) % 4] });
  big.cons.push({ id: `h${i}`, type: 'horizontal', l: `l${i}_0` }, { id: `v${i}`, type: 'vertical', l: `l${i}_1` },
    { id: `h2${i}`, type: 'horizontal', l: `l${i}_2` }, { id: `v2${i}`, type: 'vertical', l: `l${i}_3` });
}
let t0 = performance.now();
r = solve(big);
let t1 = performance.now();
solve(big, { drag: { pointId: 'b5', x: 300, y: 3 } });
let t2 = performance.now();
analyze(big);
let t3 = performance.now();
console.log(`480 vars: solve ${(t1 - t0).toFixed(0)}ms, drag ${(t2 - t1).toFixed(0)}ms, analyze ${(t3 - t2).toFixed(0)}ms`);
assert(r.ok, 'big sketch solves');

// parts of a sketch that don't touch are solved on their own: dragging one leaves the others exactly where they are
const two = JSON.parse(JSON.stringify(big)), was = { ...two.points.a9 };
solve(two, { drag: { pointId: 'b5', x: 300, y: 3 } });
assert(two.points.a9.x === was.x && two.points.a9.y === was.y && near(two.points.b5.x, 300), 'a drag moves only its own part');

// one large connected part (more than 100 constraints, one of them said twice) goes through the sparse solver
const chain = emptySketch();
chain.points.p0 = { x: 0, y: 0, fixed: true };
for (let i = 1; i <= 150; i++) {
  chain.points[`p${i}`] = { x: Math.ceil(i / 2) * 10 + 0.3, y: Math.floor(i / 2) * 5 - 0.2 };
  chain.curves.push({ id: `s${i}`, type: 'line', p1: `p${i - 1}`, p2: `p${i}` });
  chain.cons.push({ id: `c${i}`, type: i % 2 ? 'horizontal' : 'vertical', l: `s${i}` });
}
chain.cons.push({ id: 'again', type: 'horizontal', l: 's1' }, { id: 'len', type: 'distance', p: 'p0', q: 'p1', value: 12 });
r = solve(chain);
assert(r.ok && near(chain.points.p1.x, 12) && near(chain.points.p1.y, 0), 'a long chain solves');
let crooked = 0;
for (let i = 1; i <= 150; i++) { const k = i % 2 ? 'y' : 'x'; if (!near(chain.points[`p${i}`][k], chain.points[`p${i - 1}`][k])) crooked++; }
assert(!crooked, 'every step stays level or upright');
const an2 = analyze(chain);
assert(an2.dof === 149, 'a chain of 150 steps with one length can move in 149 ways');
console.log('all passed');
