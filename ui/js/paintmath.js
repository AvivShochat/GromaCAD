// An area brushed or a line drawn on a part's surface, for comments: which bit of the surface it covers, what it lies on, and
// how it stays there when the model changes. No window, no three.js: tests/comments.test.mjs.
//
// A painted area is an anchor { kind: 'area', tool: 'brush'|'line', part, inst?, r (mm), strokes: [{ p: [x,y,z, x,y,z, ...], f: [...] }],
// faces: [{ at: signature, a: area of the face, s: share of the paint on it }], area (mm2) }, in the part's own coordinates. f names
// for each point the entry in faces it lies on.
import { locate, sigOf } from './commentmath.js';

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]], add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k, a[2] + b[2] * k];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2], len = (a) => Math.hypot(a[0], a[1], a[2]), dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const unit = (a) => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const mid = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
const MAX_POINTS = 400, MAX_FACES = 60;

// ------------------------------------------------------------ the surface
const boxes = new WeakMap();         // part -> [{ f, from, to, box }]: its faces' triangles, a few hundred at a time, with the box around them
function groupsOf(part) {
  let g = boxes.get(part);
  if (g) return g;
  const { verts: v, idx } = part;
  const runs = part.groups.flatMap(([start, count, f]) => [...Array(Math.ceil(count / 256))].map((_, i) => [start + i * 256, Math.min(256, count - i * 256), f]));
  g = runs.map(([start, count, f]) => {
    const b = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
    for (let i = start * 3; i < (start + count) * 3; i++) for (let k = 0; k < 3; k++) { const x = v[idx[i] * 3 + k]; if (x < b[k]) b[k] = x; if (x > b[k + 3]) b[k + 3] = x; }
    return { f, from: start, to: start + count, box: b };
  });
  boxes.set(part, g);
  return g;
}
const offBox = (p, b) => Math.hypot(Math.max(b[0] - p[0], 0, p[0] - b[3]), Math.max(b[1] - p[1], 0, p[1] - b[4]), Math.max(b[2] - p[2], 0, p[2] - b[5]));
export function sizeOf(part) {
  const b = groupsOf(part).reduce((m, g) => m.map((x, i) => (i < 3 ? Math.min(x, g.box[i]) : Math.max(x, g.box[i]))), [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity]);
  return Math.hypot(b[3] - b[0], b[4] - b[1], b[5] - b[2]) || 1;
}

function onTriangle(p, a, b, c) {        // the point of a triangle nearest to p
  const ab = sub(b, a), ac = sub(c, a), ap = sub(p, a), d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0 && d2 <= 0) return a;
  const bp = sub(p, b), d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0 && d4 <= d3) return b;
  const vc = d1 * d4 - d3 * d2;
  if (vc <= 0 && d1 >= 0 && d3 <= 0) return add(a, ab, d1 / (d1 - d3 || 1));
  const cp = sub(p, c), d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0 && d5 <= d6) return c;
  const vb = d5 * d2 - d1 * d6;
  if (vb <= 0 && d2 >= 0 && d6 <= 0) return add(a, ac, d2 / (d2 - d6 || 1));
  const va = d3 * d6 - d5 * d4;
  if (va <= 0 && d4 - d3 >= 0 && d5 - d6 >= 0) return add(b, sub(c, b), (d4 - d3) / (d4 - d3 + d5 - d6 || 1));
  const s = 1 / (va + vb + vc || 1);
  return add(add(a, ab, vb * s), ac, vc * s);
}

/** the point of the surface nearest to p, at most `max` away: { p, n, f, d } or null. only: look at this face alone */
export function closest(part, p, max = Infinity, only = null) {
  const { verts: v, idx } = part;
  let best = null, bd = max;
  for (const g of groupsOf(part)) {
    if ((only != null && g.f !== only) || offBox(p, g.box) > bd) continue;
    for (let t = g.from; t < g.to; t++) {
      const i = idx[t * 3] * 3, j = idx[t * 3 + 1] * 3, k = idx[t * 3 + 2] * 3;
      let far = false;
      for (let q = 0; q < 3 && !far; q++) { const x = p[q], a = v[i + q], b = v[j + q], c = v[k + q]; far = (a > x + bd && b > x + bd && c > x + bd) || (a < x - bd && b < x - bd && c < x - bd); }
      if (far) continue;
      const a = [v[i], v[i + 1], v[i + 2]], b = [v[j], v[j + 1], v[j + 2]], c = [v[k], v[k + 1], v[k + 2]], q = onTriangle(p, a, b, c), d = dist(p, q);
      if (d < bd || (!best && d <= bd)) { bd = d; best = { p: q, n: [a, b, c], f: g.f, d }; }
    }
  }
  if (best) best.n = unit(cross(sub(best.n[1], best.n[0]), sub(best.n[2], best.n[0])));
  return best;
}

export const pointsOf = (s) => { const out = []; for (let i = 0; i < s.p.length; i += 3) out.push([s.p[i], s.p[i + 1], s.p[i + 2]]); return out; };
export const lengthOf = (pts) => pts.reduce((s, p, i) => s + (i ? dist(p, pts[i - 1]) : 0), 0);
/** a stroke with fewer points: no closer than `step`, the ends kept */
function thin(list, step) {
  const out = [];
  list.forEach((x, i) => { if (!i || i === list.length - 1 || dist(x.p, out[out.length - 1].p) >= step) out.push(x); });
  return out;
}

// ------------------------------------------------------------ the paint
/** The bit of surface within r of the strokes ([[{ p, n }, ...], ...]): { pos: triangles as a flat list, faces: Map(face -> mm2), area } */
export function paint(part, strokes, r, fine = 0.35) {
  const { verts: v, idx } = part, pos = [], faces = new Map();
  const segs = strokes.flatMap((s) => (s.length > 1 ? s.slice(1).map((q, i) => ({ a: s[i].p, b: q.p, n: q.n, m: s[i].n, c: mid(s[i].p, q.p), h: dist(s[i].p, q.p) / 2 })) : s.map((q) => ({ a: q.p, b: q.p, n: q.n, m: q.n, c: q.p, h: 0 }))));
  if (!segs.length) return { pos, faces, area: 0 };
  const box = [0, 1, 2].map((k) => segs.reduce((m, s) => Math.min(m, s.a[k], s.b[k]), Infinity) - r).concat([0, 1, 2].map((k) => segs.reduce((m, s) => Math.max(m, s.a[k], s.b[k]), -Infinity) + r));
  const away = (p, list) => {
    let m = Infinity;
    for (const s of list) { const d = sub(s.b, s.a), l = dot(d, d), t = l ? Math.min(1, Math.max(0, dot(sub(p, s.a), d) / l)) : 0, q = dist(p, add(s.a, d, t)); if (q < m) m = q; }
    return m;
  };
  const edge = r * fine;
  let work = 300000;              // a mesh of endless slivers gets a rougher outline instead of a stuck window
  const emit = (f, pts) => {
    for (let i = 2; i < pts.length; i++) {
      pos.push(...pts[0], ...pts[i - 1], ...pts[i]);
      faces.set(f, (faces.get(f) || 0) + len(cross(sub(pts[i - 1], pts[0]), sub(pts[i], pts[0]))) / 2);
    }
  };
  const cut = (f, a, b, c, da, db, dc, list, depth) => {
    const o = [(a[0] + b[0] + c[0]) / 3, (a[1] + b[1] + c[1]) / 3, (a[2] + b[2] + c[2]) / 3], R = Math.max(dist(o, a), dist(o, b), dist(o, c));
    const near = list.filter((s) => dist(s.c, o) <= s.h + r + R);
    if (!near.length) return;
    // whole inside one piece of the stroke: nothing to cut
    if (da <= r && db <= r && dc <= r && near.some((s) => away(a, [s]) <= r && away(b, [s]) <= r && away(c, [s]) <= r)) { emit(f, [a, b, c]); return; }
    const ab = dist(a, b), bc = dist(b, c), ca = dist(c, a), L = Math.max(ab, bc, ca);
    if (L > edge && depth < 40 && work-- > 0) {
      const m = L === ab ? mid(a, b) : L === bc ? mid(b, c) : mid(c, a), dm = away(m, near);
      if (L === ab) { cut(f, a, m, c, da, dm, dc, near, depth + 1); cut(f, m, b, c, dm, db, dc, near, depth + 1); }
      else if (L === bc) { cut(f, a, b, m, da, db, dm, near, depth + 1); cut(f, a, m, c, da, dm, dc, near, depth + 1); }
      else { cut(f, a, b, m, da, db, dm, near, depth + 1); cut(f, m, b, c, dm, db, dc, near, depth + 1); }
      return;
    }
    const P = [a, b, c], D = [da, db, dc], out = [];
    for (let i = 0; i < 3; i++) {
      const j = (i + 1) % 3;
      if (D[i] <= r) out.push(P[i]);
      if ((D[i] <= r) !== (D[j] <= r)) out.push(add(P[i], sub(P[j], P[i]), (r - D[i]) / (D[j] - D[i])));
    }
    emit(f, out);
  };
  for (const g of groupsOf(part)) {
    if (g.box.some((x, i) => (i < 3 ? x > box[i + 3] : x < box[i - 3]))) continue;
    for (let t = g.from; t < g.to; t++) {
      const i = idx[t * 3] * 3, j = idx[t * 3 + 1] * 3, k = idx[t * 3 + 2] * 3;
      let off = false;
      for (let q = 0; q < 3 && !off; q++) off = Math.min(v[i + q], v[j + q], v[k + q]) > box[q + 3] || Math.max(v[i + q], v[j + q], v[k + q]) < box[q];
      if (off) continue;
      const a = [v[i], v[i + 1], v[i + 2]], b = [v[j], v[j + 1], v[j + 2]], c = [v[k], v[k + 1], v[k + 2]], n = unit(cross(sub(b, a), sub(c, a)));
      const ox = (a[0] + b[0] + c[0]) / 3, oy = (a[1] + b[1] + c[1]) / 3, oz = (a[2] + b[2] + c[2]) / 3, R = r + 2 * Math.hypot(a[0] - ox, a[1] - oy, a[2] - oz) + Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]);
      // round a corner, but not through a thin wall to its other side
      const list = segs.filter((s) => { const x = s.c[0] - ox, y = s.c[1] - oy, z = s.c[2] - oz, m = R + s.h; return x * x + y * y + z * z <= m * m && (dot(n, s.n) > -0.25 || dot(n, s.m) > -0.25); });
      if (list.length) cut(g.f, a, b, c, away(a, list), away(b, list), away(c, list), list, 0);
    }
  }
  let area = 0;
  for (const x of faces.values()) area += x;
  return { pos, faces, area };
}

const r3 = (x) => Math.round(x * 1e3) / 1e3;
/** the anchor for strokes ([[{ p, n, f }, ...], ...]; f: the face each point is on, null when it isn't on one) */
export function areaOf(part, base, strokes, r, whole = false) {       // whole: keep every point, also those with nothing under them
  const total = strokes.reduce((s, x) => s + lengthOf(x.map((q) => q.p)), 0), step = Math.max(r / 2, total / MAX_POINTS);
  const list = whole ? strokes : strokes.map((s) => thin(s, step)), { faces, area } = paint(part, list.map((s) => s.filter((q) => q.n)).filter((s) => s.length), r);
  const under = new Set(list.flat().map((q) => q.f).filter((f) => f != null));
  const order = [...new Set([...under, ...faces.keys()])].map((f) => ({ f, s: (faces.get(f) || 0) / (area || 1) })).filter((x) => x.s > 0.01 || under.has(x.f)).sort((a, b) => b.s - a.s).slice(0, MAX_FACES);
  return { ...base, kind: 'area', r: r3(r), area: r3(area), strokes: list.map((s) => ({ p: s.flatMap((q) => q.p.map(r3)), f: s.map((q) => order.findIndex((x) => x.f === q.f)) })),
    faces: order.map(({ f, s }) => ({ at: sigOf('face', part.faces[f]), ...(part.faces[f].area ? { a: part.faces[f].area } : {}), s: r3(s) })) };
}
/** an anchor's strokes with the surface under each point, as paint() takes them */
export function strokesOn(part, a) {
  const tol = Math.max(a.r, sizeOf(part) * 2e-3);
  return a.strokes.map((s) => pointsOf(s).map((p) => { const q = closest(part, p, tol); return q && { p, n: q.n, f: q.f }; }).filter(Boolean)).filter((s) => s.length);
}

/**
 * Where a painted area is after a rebuild. Paint that still lies on the surface stays; the rest goes with the face it was on, when
 * that one only moved or changed size. now / before: as for locate(). { state: 'ok'|'moved'|'guess'|'gone', anchor? }
 */
export function followArea(part, a, now, before = null) {
  const tol = 0.02 + sizeOf(part) * 1e-3, where = new Map();
  let lost = 0, n = 0, guess = false;
  const shift = (i) => {        // where face i of the anchor is now, and how far it went
    if (where.has(i)) return where.get(i);
    const was = a.faces[i], r = was ? locate(was.at, now, before) : { state: 'gone' };
    let out = null;
    if (r.state !== 'gone') {
      const d = sub(r.sig.c, was.at.c), size = part.faces[r.i].area, whole = was.a && size && Math.abs(size - was.a) < 1e-2 * was.a;      // (0.37 and a rough first look have areas up to 1 % off)
      out = { f: r.i, guess: r.state === 'guess', d: whole ? d : was.at.n && was.at.t === 'plane' ? was.at.n.map((x) => x * dot(d, was.at.n)) : [0, 0, 0] };
    }
    where.set(i, out);
    return out;
  };
  const strokes = a.strokes.map((s) => pointsOf(s).map((p, i) => {
    n++;
    const here = closest(part, p, tol);
    if (here) return { p, n: here.n, f: here.f };
    const w = shift(s.f[i]);
    if (!w) { lost++; return { p, n: null, f: null }; }
    const q = add(p, w.d), c = closest(part, q, Infinity, w.f), off = c ? sub(q, c.p) : null;
    // straight up or down to the face. Sideways would be off its end, or over a new hole in it: that bit has nothing under it
    if (c && (c.d < tol || Math.abs(dot(off, c.n)) > 0.95 * c.d)) { guess ||= w.guess; return { p: c.p, n: c.n, f: c.f }; }
    lost++;
    return { p, n: null, f: null };
  }));
  if (lost === n) return { state: 'gone' };
  const next = areaOf(part, a, strokes, a.r, true);
  // a bit that has nothing under it now keeps knowing its old face
  const old = new Map();
  next.strokes.forEach((s, i) => s.f.forEach((f, k) => {
    const was = a.faces[a.strokes[i].f[k]];
    if (f >= 0 || !was) return;
    if (!old.has(was)) { old.set(was, next.faces.length); next.faces.push({ ...was, s: 0 }); }
    s.f[k] = old.get(was);
  }));
  if (guess) return { state: 'guess', anchor: next };
  return JSON.stringify([next.strokes, next.faces]) === JSON.stringify([a.strokes, a.faces]) ? { state: 'ok', anchor: a } : { state: 'moved', anchor: next };
}
