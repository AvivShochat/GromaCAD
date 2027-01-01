// Comments: pins that follow the model, and merging with what an AI agent wrote.  node tests/comments.test.mjs
import assert from 'node:assert';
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
console.log('comments: all passed');
