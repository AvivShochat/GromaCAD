// Sketch corner fillets and chamfers, tangent circles, reference dimensions and the text box, on the solver alone.
// Run: node tests/sketch_corners.test.mjs
import { analyze, curveById, emptySketch, solve } from '../ui/js/solver.js';
import { addChamfer, addFillet, chamferGeom, cornerAt, cornerBetween, cornersAmong, filletGeom, pruneSharps } from '../ui/js/sketchcorners.js';

let fails = 0;
const ok = (c, m) => { if (c) console.log('ok  ', m); else { fails++; console.error('FAIL', m); } };
const near = (a, b, t = 1e-5) => Math.abs(a - b) < t;
const v = (value) => ({ value });
const D = (sk, a, b) => Math.hypot(sk.points[a].x - sk.points[b].x, sk.points[a].y - sk.points[b].y);

// a W x H rectangle from the origin with lengths on its sides (as agents and people dimension it)
function rect(W = 100, H = 50) {
  const sk = emptySketch();
  Object.assign(sk.points, { b: { x: W, y: 0 }, c: { x: W, y: H }, d: { x: 0, y: H } });
  const P = ['O', 'b', 'c', 'd'];
  P.forEach((p, i) => sk.curves.push({ id: 'l' + (i + 1), type: 'line', p1: p, p2: P[(i + 1) % 4] }));
  sk.cons.push({ id: 'h1', type: 'horizontal', l: 'l1' }, { id: 'v2', type: 'vertical', l: 'l2' }, { id: 'h3', type: 'horizontal', l: 'l3' }, { id: 'v4', type: 'vertical', l: 'l4' },
    { id: 'w', type: 'length', l: 'l1', value: W }, { id: 'h', type: 'length', l: 'l2', value: H });
  return sk;
}
const all = (sk) => cornersAmong(sk, sk.curves.filter((c) => !c.construction));

{ // rounded rectangle: stays fully defined, keeps its size corner to corner, one radius drives all four
  const sk = rect();
  const cs = all(sk);
  ok(cs.length === 4, 'a rectangle has 4 corners');
  let first = null;
  for (const p of cs) { const r = addFillet(sk, cornerAt(sk, p), v(8), first); if (r.error) console.error(r.error); first ||= r.curve; }
  const arcs = sk.curves.filter((c) => c.type === 'arc');
  ok(arcs.length === 4 && arcs.every((a) => near(D(sk, a.c, a.s), 8)), 'four R8 arcs');
  const an = analyze(sk);
  ok(an.dof === 0 && !an.overdefined, `still fully defined (dof ${an.dof})`);
  ok(near(D(sk, 'O', 'b'), 100) && near(D(sk, 'b', 'c'), 50), 'still 100 x 50 corner to corner');
  ok(near(D(sk, 'l1' && curveById(sk, 'l1').p1, curveById(sk, 'l1').p2), 84), 'the straight part is 84 long');
  sk.cons.find((k) => k.type === 'radius').value = 12;
  sk.cons.find((k) => k.id === 'w').value = 120;
  ok(solve(sk).ok && arcs.every((a) => near(D(sk, a.c, a.s), 12)) && near(sk.points.b.x, 120), 'radius and width both still drive it');
}
{ // centred square with equal sides: the equal constraint survives
  const sk = rect(40, 40);
  sk.cons = sk.cons.filter((k) => k.id !== 'h');
  sk.cons.push({ id: 'eq', type: 'equal', c1: 'l1', c2: 'l2' });
  const r = addFillet(sk, cornerAt(sk, 'c'), v(5));
  sk.cons.find((k) => k.id === 'w').value = 60;
  ok(!r.error && solve(sk).ok && near(sk.points.c.x, 60) && near(sk.points.c.y, 60), 'equal sides stay equal after one corner is rounded');
}
{ // a free corner: nothing measures it, so no leftover point
  const sk = emptySketch();
  Object.assign(sk.points, { a: { x: 0, y: 30 }, x: { x: 0, y: 1 }, b: { x: 40, y: 1 } });
  sk.curves.push({ id: 'l1', type: 'line', p1: 'a', p2: 'x' }, { id: 'l2', type: 'line', p1: 'x', p2: 'b' });
  const d0 = analyze(sk).dof;
  const r = addFillet(sk, cornerAt(sk, 'x'), v(5));
  ok(!r.error && !sk.points.x, 'an unused corner point goes away');
  ok(analyze(sk).dof === d0, 'the freedom of the sketch is unchanged');
}
{ // too big, straight-through and over-constrained corners are refused and leave the sketch alone
  const sk = rect(100, 10);
  const before = JSON.stringify(sk);
  ok(/too big/.test(addFillet(sk, cornerAt(sk, 'c'), v(11)).error) && JSON.stringify(sk) === before, 'radius bigger than the side is refused');
  ok(/too big/.test(addChamfer(sk, cornerAt(sk, 'c'), { d1: v(11) }).error) && JSON.stringify(sk) === before, 'chamfer bigger than the side is refused');
  const f = emptySketch();
  Object.assign(f.points, { a: { x: -10, y: 5 }, x: { x: 0, y: 5 }, b: { x: 10, y: 5 } });
  f.curves.push({ id: 'l1', type: 'line', p1: 'a', p2: 'x' }, { id: 'l2', type: 'line', p1: 'x', p2: 'b' });
  ok(/no corner/.test(addFillet(f, cornerAt(f, 'x'), v(2)).error), 'two lines in a row have no corner');
}
{ // line and arc, arc and arc
  const sk = emptySketch();
  // a half disc: arc of radius 20 over the line from (-20,5) to (20,5)
  Object.assign(sk.points, { a: { x: -20, y: 5 }, b: { x: 20, y: 5 }, m: { x: 0, y: 5 } });
  sk.curves.push({ id: 'l', type: 'line', p1: 'a', p2: 'b' }, { id: 'arc', type: 'arc', c: 'm', s: 'b', e: 'a' });
  const g = filletGeom(sk, cornerAt(sk, 'b'), 3);
  ok(!g.error && near(g.C[1], 8) && near(Math.hypot(g.C[0], g.C[1] - 5), 17), 'line-arc fillet centre is 3 from the line and inside the arc');
  let r = addFillet(sk, cornerAt(sk, 'b'), v(3));
  ok(!r.error, 'line-arc fillet ' + (r.error || ''));
  r = addFillet(sk, cornerAt(sk, 'a'), v(3), r.curve);
  ok(!r.error, 'second line-arc fillet ' + (r.error || ''));
  const f = curveById(sk, r.curve), P = sk.points;
  ok(near(D(sk, f.c, 'm'), D(sk, 'm', curveById(sk, 'arc').s) - 3), 'it touches the arc from inside');
  const lens = emptySketch(); // two arcs of radius 25 meeting at (0,±15)
  Object.assign(lens.points, { t: { x: 0, y: 15 }, u: { x: 0, y: -15 }, c1: { x: -20, y: 0 }, c2: { x: 20, y: 0 } });
  lens.curves.push({ id: 'r', type: 'arc', c: 'c1', s: 'u', e: 't' }, { id: 'q', type: 'arc', c: 'c2', s: 't', e: 'u' });
  r = addFillet(lens, cornerAt(lens, 't'), v(2));
  const ff = curveById(lens, r.curve);
  ok(!r.error && near(D(lens, ff.c, 'c1'), 23) && near(D(lens, ff.c, 'c2'), 23) && near(lens.points[ff.c].x, 0), 'arc-arc fillet ' + (r.error || ''));
}
{ // chamfers
  const sk = rect();
  let r = addChamfer(sk, cornerAt(sk, 'c'), { d1: v(6) });
  const L = curveById(sk, r.curve);
  ok(!r.error && near(D(sk, L.p1, 'c'), 6) && near(D(sk, L.p2, 'c'), 6), 'equal chamfer');
  ok(analyze(sk).dof === 0, 'chamfered rectangle is fully defined');
  const r2 = addChamfer(sk, cornerAt(sk, 'b'), { d1: v(6) }, r.curve);
  sk.cons.find((k) => k.type === 'distance' && k.value === 6).value = 9;
  ok(!r2.error && solve(sk).ok && near(D(sk, curveById(sk, r2.curve).p2, 'b'), 9), 'the next chamfer follows the first');
  const s2 = rect();
  r = addChamfer(s2, cornerAt(s2, 'c'), { d1: v(4), d2: v(10) });
  let q = curveById(s2, r.curve);
  ok(!r.error && near(D(s2, q.p1, 'c'), 4) && near(D(s2, q.p2, 'c'), 10), 'two-distance chamfer');
  const s3 = rect();
  r = addChamfer(s3, cornerAt(s3, 'c'), { d1: v(10), angle: v(30) });
  q = curveById(s3, r.curve);
  ok(!r.error && near(D(s3, q.p2, 'c'), 10 * Math.tan(Math.PI / 6)) && analyze(s3).dof === 0, 'distance + angle chamfer ' + (r.error || ''));
  ok(chamferGeom(s3, cornerAt(s3, 'b'), { d1: 5, angle: 95 }).error, 'an angle that misses the corner is refused');
}
{ // lines that cross, and lines that stop short
  const sk = emptySketch();
  Object.assign(sk.points, { a: { x: -20, y: 5 }, b: { x: 20, y: 5 }, c: { x: 3, y: -20 }, d: { x: 3, y: 30 } });
  sk.curves.push({ id: 'h', type: 'line', p1: 'a', p2: 'b' }, { id: 'v', type: 'line', p1: 'c', p2: 'd' });
  const k = cornerBetween(sk, sk.curves[0], [15, 5], sk.curves[1], [3, 20]);
  const r = addFillet(sk, k, v(4));
  const f = curveById(sk, r.curve);
  ok(!r.error && near(sk.points[f.c].x, 7) && near(sk.points[f.c].y, 9), 'crossing lines: the clicked sides stay');
  ok(!sk.points.a && !sk.points.c, 'the cut-off ends are gone');
  const g = emptySketch();
  Object.assign(g.points, { a: { x: 10, y: 0.5 }, b: { x: 30, y: 0.5 }, c: { x: 1, y: 10 }, d: { x: 1, y: 30 } });
  g.curves.push({ id: 'h', type: 'line', p1: 'a', p2: 'b' }, { id: 'v', type: 'line', p1: 'c', p2: 'd' });
  const e = addFillet(g, cornerBetween(g, g.curves[0], [20, 0.5], g.curves[1], [1, 20]), v(4));
  ok(!e.error && near(g.points[curveById(g, e.curve).c].x, 5), 'lines that stop short are extended to the corner');
}
{ // corners held by a coincident constraint, and a rectangle's diagonals
  const sk = emptySketch();
  Object.assign(sk.points, { a: { x: 2, y: 30 }, x: { x: 2, y: 1 }, x2: { x: 2, y: 1 }, b: { x: 40, y: 1 } });
  sk.curves.push({ id: 'l1', type: 'line', p1: 'a', p2: 'x' }, { id: 'l2', type: 'line', p1: 'x2', p2: 'b' });
  sk.cons.push({ id: 'k', type: 'coincident', p: 'x', q: 'x2' });
  ok(!addFillet(sk, cornerAt(sk, 'x'), v(5)).error && !sk.cons.some((k) => k.type === 'coincident'), 'ends joined by a constraint are a corner');
  const c = rect();
  c.curves.push({ id: 'd1', type: 'line', p1: 'O', p2: 'c', construction: true });
  ok(!addFillet(c, cornerAt(c, 'c'), v(5)).error && curveById(c, 'd1').p2 === 'c' && near(c.points.c.x, 100), 'construction diagonals keep their corner');
}
{ // sharps go when their dimensions go
  const sk = rect();
  addFillet(sk, cornerAt(sk, 'c'), v(5));
  sk.cons = sk.cons.filter((k) => k.id !== 'h');
  pruneSharps(sk);
  ok(!sk.points.c && analyze(sk).dof === 1, 'a corner point nothing measures any more is dropped');
}
{ // tangent circles
  const sk = emptySketch();
  sk.points.p = { x: 31, y: 2 };
  sk.curves.push({ id: 'a', type: 'circle', c: 'O', r: 10 }, { id: 'b', type: 'circle', c: 'p', r: 15 });
  sk.cons.push({ id: 't', type: 'tangent', c1: 'a', c2: 'b' });
  ok(solve(sk).ok && near(D(sk, 'O', 'p'), sk.curves[0].r + sk.curves[1].r), 'circles tangent from outside');
  sk.points.p = { x: 4, y: 0 };
  sk.cons[0].inside = true;
  ok(solve(sk).ok && near(D(sk, 'O', 'p'), Math.abs(sk.curves[0].r - sk.curves[1].r)), 'circles tangent from inside');
}
{ // reference dimensions hold nothing
  const sk = rect();
  sk.cons.push({ id: 'r', type: 'length', l: 'l3', value: 5, driven: true });
  ok(solve(sk).ok && near(sk.points.c.x, 100) && !analyze(sk).overdefined, 'a reference dimension does not move the sketch');
}
{ // text box: position, size and angle are free, the proportions are not
  const sk = emptySketch();
  Object.assign(sk.points, { a: { x: 1, y: 1 }, b: { x: 30, y: 2 }, c: { x: 30, y: 11 }, d: { x: 1, y: 11 } });
  sk.curves.push({ id: 't', type: 'text', pts: ['a', 'b', 'c', 'd'], outline: { w: 3000, h: 700, c: [] } },
    { id: 'base', type: 'line', p1: 'a', p2: 'b', construction: true }, { id: 'side', type: 'line', p1: 'a', p2: 'd', construction: true });
  ok(solve(sk).ok && analyze(sk).dof === 4, 'a text has 4 freedoms (got ' + analyze(sk).dof + ')');
  sk.cons.push({ id: 'h', type: 'horizontal', l: 'base' }, { id: 's', type: 'length', l: 'side', value: 14 });
  ok(solve(sk).ok && near(D(sk, 'a', 'b'), 60) && sk.points.d.y > sk.points.a.y, 'a 14 mm high text is 60 wide');
}
if (fails) { console.error(`${fails} failed`); process.exit(1); }
console.log('all sketch corner checks passed');
