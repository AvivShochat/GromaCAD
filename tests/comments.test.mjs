// Comments: pins that follow the model, and merging with what an AI agent wrote.  node tests/comments.test.mjs
import assert from 'node:assert';
import { areaOf, closest, followArea, paint, strokesOn } from '../ui/js/paintmath.js';
import { locate, mergeComments, sigOf, sigsOf, vertexSig } from '../ui/js/commentmath.js';

const P = (c, n) => ({ c, n, planar: true }), C = (c, r) => ({ c, n: [1, 0, 0], r, surf: 'cylinder' });
// a 20 x 10 plate of height h from z = 0, with holes [x, r] and maybe a pocket in its top
const plate = (h, holes = [], pocket = 0) => ({
  faces: [P([pocket ? -0.4 : 0, 0, h], [0, 0, 1]), P([0, 0, 0], [0, 0, -1]), P([10, 0, h / 2], [1, 0, 0]), P([-10, 0, h / 2], [-1, 0, 0]), P([0, 5, h / 2], [0, 1, 0]), P([0, -5, h / 2], [0, -1, 0]),
    ...holes.map(([x, r]) => C([x, 0, h / 2], r)), ...(pocket ? [P([5, 0, h - pocket], [0, 0, 1])] : [])],
  edges: [{ kind: 'line', c: [0, 5, h], p: [-10, 5, h, 10, 5, h] }, { kind: 'line', c: [10, 0, h], p: [10, 5, h, 10, -5, h] }],
});
const faces = (p) => sigsOf(p, 'face');
const at = (p, i) => sigOf('face', p.faces[i]);
const go = (a, i, b, gone) => locate(at(a, i), faces(b), faces(a), gone);

const a = plate(10, [[-5, 2], [5, 2]]);
assert.equal(go(a, 0, a).state, 'ok');
// thicker: top moves up, bottom stays, a side stays the side that faces the same way
let r = go(a, 0, plate(30, [[-5, 2], [5, 2]]));
assert.deepEqual([r.state, r.sig.c], ['moved', [0, 0, 30]]);
assert.equal(go(a, 1, plate(30)).state, 'ok');
r = go(a, 2, plate(30));
assert.deepEqual([r.state, r.sig.n], ['moved', [1, 0, 0]]);
// a wider hole is the same hole; a deleted one is gone, not its neighbour
r = go(a, 6, plate(10, [[-5, 3], [5, 2]]));
assert.deepEqual([r.state, r.sig.r], ['moved', 3]);
assert.equal(go(a, 6, plate(10, [[5, 2]])).state, 'gone');
// ... also when the plate changes at the same time
assert.equal(go(a, 6, plate(12, [[5, 2]])).state, 'gone');
// the floor of a pocket that was deleted is not the face around it
const k = plate(10, [], 4);
assert.equal(go(k, 6, plate(10)).state, 'gone');
assert.equal(go(k, 0, plate(10)).state, 'moved');
// gone stays gone when something else like it appears, and comes back when it does itself (undo)
assert.equal(locate(at(a, 6), faces(plate(10, [[5, 2], [0, 1]])), faces(plate(10, [[5, 2]])), true).state, 'gone');
assert.equal(locate(at(a, 6), faces(a), faces(plate(10, [[5, 2]])), true).state, 'ok');
// not known how it was: a guess, and says so
assert.equal(locate(at(a, 0), faces(plate(30))).state, 'guess');
// corners and edges
const vs = (p) => sigsOf(p, 'vertex');
assert.equal(vs(a).length, 3);
r = locate(vertexSig([10, 5, 10]), vs(plate(12)), vs(a));
assert.deepEqual([r.state, r.sig.c], ['moved', [10, 5, 12]]);

// merging
const c = (id, n, more = {}) => ({ id, n, text: id, status: 'open', changed: 1, edited: 1, replies: [], anchors: [], ...more });
const D = (...ids) => new Map(ids.map((i) => [i, 1]));
// an agent finished A while B was being written here
let m = mergeComments([c('A', 1, { status: 'done', changed: 5, replies: [{ id: 'r', time: 5 }] })], [c('A', 1), c('B', 2)], D('B'));
assert.deepEqual(m.map((x) => [x.id, x.status]), [['A', 'done'], ['B', 'open']]);
// the same comment changed on both sides: both replies, the later status, this window's pins
m = mergeComments([c('A', 1, { status: 'done', changed: 5, replies: [{ id: 'r', time: 5 }] })], [c('A', 1, { text: 'new', edited: 3, anchors: [7], replies: [{ id: 'q', time: 3 }] })], D('A'));
assert.deepEqual([m[0].status, m[0].text, m[0].anchors, m[0].replies.map((x) => x.id)], ['done', 'new', [7], ['q', 'r']]);
// deleted here; deleted there
assert.deepEqual(mergeComments([c('A', 1)], [], D('A')), []);
assert.deepEqual(mergeComments([], [c('A', 1)], D()), []);
// two with the same number
assert.deepEqual(mergeComments([c('A', 1)], [c('B', 1)], D('B')).map((x) => x.n), [1, 2]);

// ---- painted areas: a box w x 10 x h (from x = 0, y = 0, z = 0) and a cylinder, as the engine sends them
const mesh = (quads, faces) => {
  const verts = [], idx = [], groups = [];
  quads.forEach((qs, f) => { groups.push([idx.length / 3, qs.length * 2, f]); for (const q of qs) { const o = verts.length / 3; verts.push(...q.flat()); idx.push(o, o + 1, o + 2, o, o + 2, o + 3); } });
  return { verts, idx, groups, faces, edges: [] };
};
const box = (w, h) => mesh([[[[0, 0, h], [w, 0, h], [w, 10, h], [0, 10, h]]], [[[0, 0, 0], [0, 10, 0], [w, 10, 0], [w, 0, 0]]], [[[w, 0, 0], [w, 10, 0], [w, 10, h], [w, 0, h]]], [[[0, 0, 0], [0, 0, h], [0, 10, h], [0, 10, 0]]],
  [[[0, 0, 0], [w, 0, 0], [w, 0, h], [0, 0, h]]], [[[0, 10, 0], [0, 10, h], [w, 10, h], [w, 10, 0]]]],
  [[[w / 2, 5, h], [0, 0, 1], w * 10], [[w / 2, 5, 0], [0, 0, -1], w * 10], [[w, 5, h / 2], [1, 0, 0], 10 * h], [[0, 5, h / 2], [-1, 0, 0], 10 * h], [[w / 2, 0, h / 2], [0, -1, 0], w * h], [[w / 2, 10, h / 2], [0, 1, 0], w * h]]
    .map(([c, n, area]) => ({ c, n, area, planar: true })));
const tube = (R, L = 20, N = 96) => mesh([[...Array(N)].map((_, i) => { const u = (k) => { const t = k / N * 2 * Math.PI; return [Math.cos(t) * R, Math.sin(t) * R]; }, [p, q] = [u(i), u(i + 1)]; return [[...p, 0], [...q, 0], [...q, L], [...p, L]]; })],
  [{ c: [0, 0, L / 2], n: [1, 0, 0], r: R, surf: 'cylinder', area: 2 * Math.PI * R * L }]);
const on = (part, pts) => pts.map((p) => { const q = closest(part, p); return { p: q.p, n: q.n, f: q.f }; });
const near = (x, y, tol, what) => assert.ok(Math.abs(x - y) <= tol, `${what ?? ''} ${x} should be ${y}`);
const b10 = box(40, 10), stroke = on(b10, [[10, 5, 10], [20, 5, 10], [30, 5, 10]]);
// a 20 mm stroke of 2 mm radius: a strip with round ends, on the top alone
let pa = paint(b10, [stroke], 2);
near(pa.area, 20 * 4 + Math.PI * 4, 1.5, 'painted area');
assert.deepEqual([...pa.faces.keys()], [0]);
// over an edge it goes on along the side; through a thin wall it does not come out at the back
pa = paint(b10, [on(b10, [[10, 9, 10], [30, 9, 10]])], 2);
assert.deepEqual([...pa.faces.keys()].sort(), [0, 5]);
pa = paint(box(40, 0.5), [on(box(40, 0.5), [[10, 5, 0.5], [30, 5, 0.5]])], 2);
assert.deepEqual([...pa.faces.keys()], [0]);
// thicker, longer, turned into something else
let ar = areaOf(b10, { part: 'p', label: 'x' }, [stroke], 2);
assert.deepEqual([ar.faces.length, ar.faces[0].at.c, ar.strokes[0].f], [1, [20, 5, 10], [0, 0, 0]]);
const fol = (a, was, is) => followArea(is, a, faces(is), was && faces(was));
assert.equal(fol(ar, b10, b10).state, 'ok');
let fo = fol(ar, b10, box(40, 30));
assert.equal(fo.state, 'moved'); assert.deepEqual(fo.anchor.strokes[0].p, [10, 5, 30, 20, 5, 30, 30, 5, 30]); near(fo.anchor.area, ar.area, 0.1);
assert.deepEqual(fol(fo.anchor, box(40, 30), b10).anchor.strokes, ar.strokes);                 // and back with Undo
fo = fol(ar, b10, box(60, 10));
assert.deepEqual([fo.state, fo.anchor.strokes[0].p], ['moved', ar.strokes[0].p]);               // longer: the paint stays in place, on the new face
assert.deepEqual(fo.anchor.faces[0].at.c, [30, 5, 10]);
fo = fol(ar, b10, box(25, 10));                                                                // shorter: a bit has nothing under it
assert.equal(fo.state, 'moved'); assert.ok(fo.anchor.area < ar.area - 15);
fo = fol(fo.anchor, box(25, 10), b10);                                                          // and comes back
near(fo.anchor.area, ar.area, 0.1);
assert.equal(fol(ar, null, box(40, 30)).state, 'guess');
assert.equal(fol(ar, b10, tube(300)).state, 'gone');
// on a round face: its radius grows, the paint goes out with it
const t10 = tube(10), round = on(t10, [[10, 0, 5], [10, 0, 15]]);
ar = areaOf(t10, { part: 'p' }, [round], 3);
fo = fol(ar, t10, tube(14));
assert.equal(fo.state, 'moved'); near(fo.anchor.strokes[0].p[0], 14, 0.02); near(fo.anchor.strokes[0].p[2], 5, 1e-6);
assert.equal(strokesOn(tube(14), fo.anchor)[0].length, 2);
// quick enough to do while the mouse moves, on a big mesh too
const grid = (R, L, N, M) => { const u = (i, j) => [Math.cos(i / N * 2 * Math.PI) * R, Math.sin(i / N * 2 * Math.PI) * R, j / M * L];
  return mesh([[...Array(N * M)].map((_, k) => { const i = k % N, j = Math.floor(k / N); return [u(i, j), u(i + 1, j), u(i + 1, j + 1), u(i, j + 1)]; })], [{ c: [0, 0, L / 2], n: [1, 0, 0], r: R, surf: 'cylinder' }]); };
const fineTube = grid(50, 200, 300, 200), T = performance.now(), wavy = on(fineTube, [...Array(60)].map((_, i) => [50 * Math.cos(i / 40), 50 * Math.sin(i / 40), 20 + i * 2.5]));
const T1 = performance.now(); pa = paint(fineTube, [wavy], 4); console.log(`paint on ${fineTube.idx.length / 3} triangles: points ${Math.round(T1 - T)} ms, paint ${Math.round(performance.now() - T1)} ms, ${pa.pos.length / 9} triangles`);
const T2 = performance.now(); paint(tube(50, 200, 60000), [wavy], 4); console.log(`slivers: ${Math.round(performance.now() - T2)} ms`);
console.log('comments: all passed');
