// Measure panel math (ui/js/measuremath.js): distances, angles, radius and totals on hand-made entities.
// Usage: node tests/measure.test.mjs   (no server needed)
import { measureRows, minDistance, maxDistance, primClosest } from '../ui/js/measuremath.js';
const assert = (c, m) => { if (!c) { console.error('FAIL', m); process.exitCode = 1; } else console.log('ok  ', m); };
const near = (a, b, t = 1e-6) => Math.abs(a - b) < t;
const row = (rows, label) => rows.find((r) => r.label === label);
const val = (rows, label) => row(rows, label)?.value;

// a w x h rectangle face at height z, as two triangles
const rect = (x0, y0, x1, y1, z, extra = {}) => {
  const a = [x0, y0, z], b = [x1, y0, z], c = [x1, y1, z], d = [x0, y1, z];
  return { kind: 'face', pts: [a, b, c, d], tris: [[a, b, c], [a, c, d]], plane: { o: a, n: [0, 0, 1] }, area: (x1 - x0) * (y1 - y0), ...extra };
};
const line = (a, b) => ({ kind: 'edge', pts: [a, b], segs: [[a, b]], line: { a, b }, len: Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]) });
const vertex = (p) => ({ kind: 'vertex', point: p, pts: [p] });
const circle = (c, r, n = 64) => {
  const pts = [];
  for (let i = 0; i <= n; i++) { const t = (2 * Math.PI * i) / n; pts.push([c[0] + r * Math.cos(t), c[1] + r * Math.sin(t), c[2]]); }
  const segs = pts.slice(1).map((p, i) => [pts[i], p]);
  return { kind: 'edge', pts, segs, circle: { center: c, axis: [0, 0, 1], r, arc: false }, len: 2 * Math.PI * r };
};

// primitives
let r = primClosest([[0, 0, 5]], [[-1, -1, 0], [1, -1, 0], [0, 1, 0]]);
assert(near(r[1][2], 0) && near(r[1][0], 0) && near(r[1][1], 0), 'point above a triangle drops straight down');
r = primClosest([[0, 0, -1], [0, 0, 1]], [[-1, -1, 0], [1, -1, 0], [0, 1, 0]]);
assert(near(Math.hypot(...r[0].map((v, k) => v - r[1][k])), 0), 'a segment through a triangle touches it');
r = primClosest([[-5, 0, 3], [5, 0, 3]], [[0, -5, 0], [0, 5, 0]]);
assert(near(r[0][2] - r[1][2], 3), 'crossing segments: 3 apart');

// two parallel faces, offset sideways: min distance is the gap where they overlap, max the far corners
const A = rect(0, 0, 40, 20, 0), B = rect(30, 0, 70, 20, 10);
let m = measureRows([A, B]);
assert(near(val(m.rows, 'Min distance'), 10), 'faces: min distance 10');
assert(near(val(m.rows, 'Parallel distance'), 10), 'faces: parallel distance 10');
assert(near(val(m.rows, 'Max distance'), Math.hypot(70, 20, 10)), 'faces: max distance between far corners');
assert(m.rows.filter((x) => x.kind === 'min' && x.sub).length === 3, 'faces: min distance has ΔX ΔY ΔZ');
assert(near(m.rows.find((x) => x.kind === 'min' && x.label === 'ΔZ').value, 10), 'faces: ΔZ of the min distance is 10');
assert(m.lines.min && m.lines.max, 'faces: min and max lines to draw');

// a face and an edge floating over its middle: the vertex-only estimate would be wrong here
const E = line([10, 10, 7], [30, 10, 7]);
m = measureRows([rect(0, 0, 40, 20, 0), E]);
assert(near(val(m.rows, 'Min distance'), 7), 'edge over the middle of a face: 7');
assert(near(val(m.rows, 'Parallel distance'), 7), 'edge parallel to face: parallel distance 7');

// angle between tilted faces
const tilted = { kind: 'face', pts: [[0, 0, 0], [10, 0, 10], [0, 10, 0]], tris: [[[0, 0, 0], [10, 0, 10], [0, 10, 0]]], plane: { o: [0, 0, 0], n: [-Math.SQRT1_2, 0, Math.SQRT1_2] } };
m = measureRows([rect(0, 0, 10, 10, 0), tilted]);
assert(near(val(m.rows, 'Angle'), 45, 1e-9), 'faces at 45°');
assert(!row(m.rows, 'Parallel distance'), 'no parallel distance for tilted faces');

// lines
m = measureRows([line([0, 0, 0], [3, 4, 0])]);
assert(near(val(m.rows, 'Length'), 5) && near(val(m.rows, 'ΔX'), 3) && near(val(m.rows, 'ΔY'), 4), 'line: length 5 with ΔX 3, ΔY 4');
m = measureRows([line([0, 0, 0], [10, 0, 0]), line([20, 5, 0], [30, 5, 0])]);
assert(near(val(m.rows, 'Parallel distance'), 5), 'parallel lines: 5 apart');
assert(near(val(m.rows, 'Min distance'), Math.hypot(10, 5)), 'parallel lines: min distance between the nearest ends');
m = measureRows([line([0, 0, 0], [10, 0, 0]), line([0, 0, 0], [0, 10, 0])]);
assert(near(val(m.rows, 'Angle'), 90), 'perpendicular lines: 90°');

// circles: radius, diameter, center distance, axis distance
m = measureRows([circle([0, 0, 0], 6)]);
assert(near(val(m.rows, 'Radius'), 6) && near(val(m.rows, 'Diameter'), 12) && near(val(m.rows, 'Circumference'), 12 * Math.PI), 'circle: radius 6, diameter 12');
m = measureRows([circle([0, 0, 0], 6), circle([30, 40, 0], 4)]);
assert(near(val(m.rows, 'Center distance'), 50), 'circles: center distance 50');
assert(near(val(m.rows, 'Axis distance'), 50), 'circles: parallel axes 50 apart');
assert(near(val(m.rows, 'Min distance'), 40, 0.05), 'circles: min distance ≈ 50 − 6 − 4');
assert(row(m.rows, 'Min distance').approx, 'circles: min distance flagged as approximate');

// vertices
m = measureRows([vertex([1, 2, 3])]);
assert(near(val(m.rows, 'X'), 1) && near(val(m.rows, 'Z'), 3), 'vertex: its coordinates');
m = measureRows([vertex([0, 0, 0]), vertex([3, 4, 12])]);
assert(near(val(m.rows, 'Min distance'), 13) && !row(m.rows, 'Max distance'), 'two vertices: 13, no separate max');
m = measureRows([vertex([5, 5, 9]), rect(0, 0, 10, 10, 0)]);
assert(near(val(m.rows, 'Normal distance'), 9), 'vertex over a face: normal distance 9');

// an infinite datum plane
const plane = { kind: 'plane', plane: { o: [0, 0, 0], n: [0, 0, 1], infinite: true } };
assert(near(minDistance(rect(100, 100, 110, 110, 4), plane).d, 4), 'face to a datum plane far away sideways: 4');
assert(maxDistance(plane, vertex([0, 0, 1])) === null, 'no max distance to an infinite plane');

// hovering an X / Y / Z row: the path along the axes, this row's leg is path[axis] -> path[axis + 1]
const leg = (r) => [r.path[r.axis], r.path[r.axis + 1]].map((p) => p.join()).join(' > ');
m = measureRows([line([1, 2, 3], [4, 6, 3])]);
assert(leg(row(m.rows, 'ΔX')) === '1,2,3 > 4,2,3' && leg(row(m.rows, 'ΔY')) === '4,2,3 > 4,6,3', 'line: ΔX and ΔY legs join its ends');
m = measureRows([vertex([1, 2, 3])]);
assert(leg(row(m.rows, 'Z')) === '1,2,0 > 1,2,3', 'vertex: coordinates are measured from the origin');
m = measureRows([vertex([-4, 0, 0])]);
assert(near(val(m.rows, 'X'), -4), 'vertex: a negative coordinate keeps its sign');
m = measureRows([vertex([0, 0, 0]), vertex([5, 1, 0]), vertex([2, 8, 9])]);
assert(near(val(m.rows, 'Span Y'), 8) && leg(row(m.rows, 'Span Y')) === '5,0,0 > 5,8,0', 'span: legs along the bounding box');

// totals
m = measureRows([line([0, 0, 0], [1, 0, 0]), line([0, 0, 0], [0, 2, 0]), line([0, 0, 0], [0, 0, 3])]);
assert(near(val(m.rows, 'Total length'), 6), 'three edges: total length 6');
m = measureRows([rect(0, 0, 1, 1, 0), rect(0, 0, 2, 2, 5)]);
assert(near(val(m.rows, 'Total area'), 5), 'two faces: total area 5');

// a big mesh stays fast (the tree prunes): two 20k-triangle grids
const grid = (z, n = 100) => {
  const tris = [], pts = [];
  for (let i = 0; i < n; i++) for (let j = 0; j < n; j++) {
    const a = [i, j, z], b = [i + 1, j, z], c = [i + 1, j + 1, z], d = [i, j + 1, z];
    tris.push([a, b, c], [a, c, d]); pts.push(a);
  }
  return { kind: 'face', tris, pts, plane: { o: [0, 0, z], n: [0, 0, 1] } };
};
const t0 = Date.now();
const big = minDistance(grid(0), grid(2.5));
assert(near(big.d, 2.5) && Date.now() - t0 < 3000, `20k x 20k triangles: 2.5 in ${Date.now() - t0} ms`);
