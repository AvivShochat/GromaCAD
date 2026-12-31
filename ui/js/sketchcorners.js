// Corner fillets and chamfers for sketches. Pure geometry on the constraint model ({points, curves, cons}):
// no DOM and no three.js, so tests/sketch_corners.test.mjs runs it in node.
//
// The corner point stays in the sketch as a "sharp" when anything is dimensioned or constrained to it (or for a
// chamfer, whose distances are measured from it): the two curves get new ends, and the sharp is held on both.
// A 100 mm side therefore stays 100 mm corner to corner when its corners are rounded.
import { curveById, solve } from './solver.js';

const uid = (p) => p + Math.random().toString(36).slice(2, 9);
const sub = (a, b) => [a[0] - b[0], a[1] - b[1]];
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1];
const cross = (a, b) => a[0] * b[1] - a[1] * b[0];
const len = (v) => Math.hypot(v[0], v[1]);
const unit = (v) => { const L = len(v) || 1; return [v[0] / L, v[1] / L]; };
const TAU = 2 * Math.PI;
const normA = (a) => { a %= TAU; return a < 0 ? a + TAU : a; };

const at = (sk, id) => [sk.points[id].x, sk.points[id].y];
const newPoint = (sk, p) => { const id = uid('p'); sk.points[id] = { x: p[0], y: p[1] }; return id; };
const endKeys = (c) => (c.type === 'line' ? ['p1', 'p2'] : c.type === 'arc' ? ['s', 'e'] : []);
const curveRefs = (c) => [c.p1, c.p2, c.c, c.s, c.e, c.a, ...(c.pts || [])].filter(Boolean);
const consRefs = (k) => ['p', 'q', 'p1', 'p2', 'pt'].map((f) => k[f]).concat(k.pts || []).filter(Boolean);

// all points held on top of pid by coincident constraints, pid first
function coincidentWith(sk, pid) {
  const out = [pid];
  for (let i = 0; i < out.length; i++) {
    for (const k of sk.cons) {
      if (k.type !== 'coincident' || k.driven) continue;
      const o = k.p === out[i] ? k.q : k.q === out[i] ? k.p : null;
      if (o && !out.includes(o)) out.push(o);
    }
  }
  return out;
}

/** The corner at a point: { p, ends: [{ c, key }, { c, key }] }, or null when it isn't two curves meeting. */
export function cornerAt(sk, pid) {
  if (!sk.points[pid]) return null;
  const same = coincidentWith(sk, pid);
  let ends = [];
  for (const c of sk.curves) for (const key of endKeys(c)) if (same.includes(c[key])) ends.push({ c, key });
  if (ends.length > 2) ends = ends.filter((e) => !e.c.construction);   // a rectangle's diagonals end in its corners
  if (ends.length !== 2 || ends[0].c === ends[1].c) return null;
  return { p: pid, ends };
}

/** The corner two picked curves make. near1 / near2: where they were clicked (the side to keep).
 * Lines that only cross, or would meet if extended, get { p: null, x, ends } : makeCorner joins them there. */
export function cornerBetween(sk, c1, near1, c2, near2) {
  if (!c1 || !c2 || c1 === c2) return null;
  let best = null, bd = Infinity;
  for (const k of endKeys(c1)) {
    const same = coincidentWith(sk, c1[k]);
    for (const j of endKeys(c2)) {
      if (!same.includes(c2[j])) continue;
      const X = at(sk, c1[k]), d = len(sub(X, near1)) + len(sub(X, near2));
      if (d < bd) { bd = d; best = { p: c1[k], ends: [{ c: c1, key: k }, { c: c2, key: j }] }; }
    }
  }
  if (best) return best;
  if (c1.type !== 'line' || c2.type !== 'line') return null;
  const A = at(sk, c1.p1), r = sub(at(sk, c1.p2), A), B = at(sk, c2.p1), s = sub(at(sk, c2.p2), B);
  const den = cross(r, s);
  if (Math.abs(den) < 1e-9 * len(r) * len(s)) return null;
  const x = add(A, r, cross(sub(B, A), s) / den);
  const cut = (c, near) => {
    const a = at(sk, c.p1), d = sub(at(sk, c.p2), a), L2 = dot(d, d) || 1;
    const tx = dot(sub(x, a), d) / L2, tn = dot(sub(near, a), d) / L2;
    if (tx <= 0) return 'p1';
    if (tx >= 1) return 'p2';
    return tn < tx ? 'p2' : 'p1';                 // they cross: the clicked side stays
  };
  return { p: null, x, ends: [{ c: c1, key: cut(c1, near1) }, { c: c2, key: cut(c2, near2) }] };
}

/** Corners between the given curves: every point where two of them meet (a rounded rectangle in one go). */
export function cornersAmong(sk, curves) {
  const ids = new Set(curves.map((c) => c.id)), done = new Set(), out = [];
  for (const c of curves) {
    for (const key of endKeys(c)) {
      if (done.has(c[key])) continue;
      coincidentWith(sk, c[key]).forEach((p) => done.add(p));
      const k = cornerAt(sk, c[key]);
      if (k && k.ends.every((e) => ids.has(e.c.id))) out.push(k.p);
    }
  }
  return out;
}

// curve end as geometry: X the corner, u the direction the curve leaves it
function endGeom(sk, { c, key }, X, atX) {
  const P = (id) => at(sk, id);
  if (c.type === 'line') {
    const far = P(c[key === 'p1' ? 'p2' : 'p1']);
    const u = unit(sub(far, X));
    return { line: true, far, L: len(sub(far, X)), u };
  }
  const C = P(c.c), R = len(sub(P(c.s), C)), rad = unit(sub(atX || X, C));
  const a0 = Math.atan2(P(c.s)[1] - C[1], P(c.s)[0] - C[0]);
  const span = normA(Math.atan2(P(c.e)[1] - C[1], P(c.e)[0] - C[0]) - a0) || TAU;
  return { line: false, C, R, a0, span, key, u: key === 's' ? [-rad[1], rad[0]] : [rad[1], -rad[0]], rad };
}
// is p on the curve, away from both ends?
function within(g, X, p) {
  if (g.line) { const t = dot(sub(p, X), g.u); return t > 1e-9 && t < g.L - 1e-9; }
  const t = normA(Math.atan2(p[1] - g.C[1], p[0] - g.C[0]) - g.a0);
  return t > 1e-9 && t < g.span - 1e-9;
}
function meetCircles(c1, r1, c2, r2) {
  const d = len(sub(c2, c1));
  if (d < 1e-12 || d > r1 + r2 || d < Math.abs(r1 - r2)) return [];
  const a = (r1 * r1 - r2 * r2 + d * d) / (2 * d), h = Math.sqrt(Math.max(r1 * r1 - a * a, 0));
  const u = unit(sub(c2, c1)), m = add(c1, u, a);
  return [add(m, [-u[1], u[0]], h), add(m, [u[1], -u[0]], h)];
}
function meetLineCircle(p, u, c, r) {
  const f = sub(p, c), b = dot(f, u), q = b * b - (dot(f, f) - r * r);
  return q < 0 ? [] : [add(p, u, -b - Math.sqrt(q)), add(p, u, -b + Math.sqrt(q))];
}

const FLAT = 'Those two run straight into each other: there is no corner to work on';
function cornerGeom(sk, corner) {
  const X = corner.p ? at(sk, corner.p) : corner.x;
  // ends that only meet by a constraint may be a hair apart: the arc's own end gives its direction
  const g = corner.ends.map((e) => endGeom(sk, e, X, corner.p ? at(sk, e.c[e.key]) : null));
  const turn = cross(g[0].u, g[1].u);
  return { X, g, turn, flat: Math.abs(turn) < 1e-4 };
}

/** Fillet of radius r on a corner: { C, T: [on curve 1, on curve 2], X } or { error }. */
export function filletGeom(sk, corner, r) {
  const { X, g, turn, flat } = cornerGeom(sk, corner);
  if (flat) return { error: FLAT };
  if (!(r > 0)) return { error: 'The radius must be more than 0' };
  const big = { error: 'That radius is too big for this corner' };
  // the centre lies r away from both curves, on the inside of the corner: where the two offset curves meet
  const off = g.map((c, i) => {
    const o = g[1 - i].u;
    if (c.line) { const n = [-c.u[1], c.u[0]]; return { line: true, p: add(X, n, dot(n, o) > 0 ? r : -r), u: c.u }; }
    const R = dot(o, c.rad) > 0 ? c.R + r : c.R - r;
    return R > 1e-9 ? { C: c.C, R } : null;
  });
  if (!off[0] || !off[1]) return big;
  let cs;
  if (off[0].line && off[1].line) cs = [add(off[0].p, off[0].u, cross(sub(off[1].p, off[0].p), off[1].u) / turn)];
  else if (off[0].line) cs = meetLineCircle(off[0].p, off[0].u, off[1].C, off[1].R);
  else if (off[1].line) cs = meetLineCircle(off[1].p, off[1].u, off[0].C, off[0].R);
  else cs = meetCircles(off[0].C, off[0].R, off[1].C, off[1].R);
  let best = null, bd = Infinity;
  for (const C of cs) {
    const T = g.map((c) => (c.line ? add(X, c.u, dot(sub(C, X), c.u)) : add(c.C, unit(sub(C, c.C)), c.R)));
    if (!T.every((t, i) => within(g[i], X, t))) continue;
    const d = len(sub(C, X));
    if (d < bd) { bd = d; best = { C, T, X }; }
  }
  return best || big;
}

/** Chamfer: spec = { d1, d2 } or { d1, angle } (degrees, against the first curve); d2 defaults to d1.
 * -> { T: [t1, t2], X } or { error } */
export function chamferGeom(sk, corner, spec) {
  const { X, g, turn, flat } = cornerGeom(sk, corner);
  if (flat) return { error: FLAT };
  const d1 = spec.d1;
  let d2 = spec.d2 ?? d1;
  if (spec.angle != null) {
    if (!g[0].line || !g[1].line) return { error: 'A chamfer with an angle needs two straight lines' };
    const th = Math.atan2(Math.abs(turn), dot(g[0].u, g[1].u)), a = spec.angle * Math.PI / 180;
    if (!(a > 1e-3) || th + a > Math.PI - 1e-3) return { error: 'That angle does not cut this corner' };
    d2 = d1 * Math.sin(a) / Math.sin(th + a);
  }
  if (!(d1 > 0) || !(d2 > 0)) return { error: 'The distance must be more than 0' };
  const T = g.map((c, i) => {
    const d = i ? d2 : d1;
    if (c.line) return add(X, c.u, d);
    return meetCircles(c.C, c.R, X, d).find((p) => dot(sub(p, X), c.u) > 0) || null;
  });
  if (!T.every((t, i) => t && within(g[i], X, t))) return { error: 'That distance is too big for this corner' };
  return { T, X };
}

// ---- changing the model

// replace point `drop` with `keep` everywhere
function mergePoints(sk, keep, drop) {
  for (const c of sk.curves) {
    for (const f of ['p1', 'p2', 'c', 's', 'e', 'a']) if (c[f] === drop) c[f] = keep;
    if (c.pts) c.pts = c.pts.map((p) => (p === drop ? keep : p));
  }
  for (const k of sk.cons) {
    for (const f of ['p', 'q', 'p1', 'p2', 'pt']) if (k[f] === drop) k[f] = keep;
    if (k.pts) k.pts = k.pts.map((p) => (p === drop ? keep : p));
  }
  sk.cons = sk.cons.filter((k) => !(k.p && k.p === k.q));
  const o = sk.points[drop];
  if (o?.standalone) sk.points[keep].standalone = true;
  if (o?.fixed) sk.points[keep].fixed = true;
  delete sk.points[drop];
}

/** Sizes of a whole line (length, equal, midpoint) no longer mean what they did once one of its ends is cut. */
export function dropSizeCons(sk, lineId) {
  sk.cons = sk.cons.filter((k) => !((k.type === 'length' || k.type === 'midpoint') && k.l === lineId)
    && !(k.type === 'equal' && (k.c1 === lineId || k.c2 === lineId) && curveById(sk, lineId)?.type === 'line'));
}

// one shared point for the corner; lines that cross are cut (or extended) to where they meet
function makeCorner(sk, corner) {
  if (corner.p) {
    const ids = coincidentWith(sk, corner.p).sort((a, b) => (b === 'O') - (a === 'O') || !!sk.points[b].fixed - !!sk.points[a].fixed);
    for (const d of ids.slice(1)) mergePoints(sk, ids[0], d);
    return ids[0];
  }
  const X = newPoint(sk, corner.x);
  for (const { c, key } of corner.ends) {
    const old = c[key];
    c[key] = X;
    dropSizeCons(sk, c.id);
    if (old !== 'O' && !sk.points[old].standalone && !sk.curves.some((o) => curveRefs(o).includes(old))) {
      delete sk.points[old];
      sk.cons = sk.cons.filter((k) => !consRefs(k).includes(old));
    }
  }
  return X;
}

// Sizes written on a line itself are kept as sizes between its two corner points, so cutting the corner
// off does not change them.
function sizesToCorners(sk, line) {
  if (line.type !== 'line') return;
  sk.cons = sk.cons.map((k) => {
    if (k.type === 'length' && k.l === line.id) { const { l, ...o } = k; return { ...o, type: 'distance', p: line.p1, q: line.p2 }; }
    if (k.type === 'midpoint' && k.l === line.id) { const { l, ...o } = k; return { ...o, p1: line.p1, p2: line.p2 }; }
    if (k.type === 'equal' && (k.c1 === line.id || k.c2 === line.id)) {
      const a = curveById(sk, k.c1), b = curveById(sk, k.c2);
      const { c1, c2, ...o } = k;
      return { ...o, type: 'equalDistance', p: a.p1, q: a.p2, p1: b.p1, p2: b.p2 };
    }
    return k;
  });
}

const hold = (pt, c) => (c.type === 'line' ? { id: uid('k'), type: 'onLine', pt, l: c.id, quiet: true } : { id: uid('k'), type: 'onCircle', pt, c: c.id, quiet: true });

// cut both curves back to T; returns the ids of the new ends and whether the sharp stays
function cutBack(sk, X, ends, T, keepSharp) {
  for (const { c } of ends) sizesToCorners(sk, c);
  const ids = ends.map(({ c, key }, i) => (c[key] = newPoint(sk, T[i])));
  const keep = keepSharp || X === 'O' || sk.points[X].fixed || sk.points[X].standalone
    || sk.curves.some((c) => curveRefs(c).includes(X)) || sk.cons.some((k) => consRefs(k).includes(X));
  if (keep) {
    if (X !== 'O') sk.points[X].sharp = true;
    for (const { c } of ends) sk.cons.push(hold(X, c));
  } else delete sk.points[X];
  return ids;
}

// run `fn`; when it fails or the sketch can't be solved afterwards, the sketch is left as it was
function attempt(sk, fn) {
  const before = JSON.stringify(sk);
  const restore = (error) => { const b = JSON.parse(before); sk.points = b.points; sk.curves = b.curves; sk.cons = b.cons; return { error }; };
  let r;
  try { r = fn(); } catch (e) { restore(); throw e; }
  if (r.error) return restore(r.error);
  if (!solve(sk).ok) return restore('The sketch’s dimensions and constraints leave no room for that here');
  return r;
}

/** Round a corner. value: { value, expr } of the radius; like: the arc of an earlier fillet to stay equal to.
 * Changes the sketch in place. -> { curve } or { error } (sketch unchanged) */
export function addFillet(sk, corner, value, like) {
  return attempt(sk, () => {
    const g = filletGeom(sk, corner, value.value);
    if (g.error) return g;
    const construction = corner.ends.every((e) => e.c.construction) || undefined;
    const ends = corner.ends;
    const X = makeCorner(sk, corner);
    const [a, b] = cutBack(sk, X, ends, g.T);
    const c = newPoint(sk, g.C);
    const ccw = cross(sub(g.T[0], g.C), sub(g.T[1], g.C)) > 0;
    const arc = { id: uid('c'), type: 'arc', c, s: ccw ? a : b, e: ccw ? b : a, construction };
    sk.curves.push(arc);
    for (const { c: o } of ends) sk.cons.push(o.type === 'line' ? { id: uid('k'), type: 'tangent', l: o.id, c: arc.id } : { id: uid('k'), type: 'tangent', c1: o.id, c2: arc.id });
    if (like && curveById(sk, like)?.type === 'arc') sk.cons.push({ id: uid('k'), type: 'equal', c1: like, c2: arc.id });
    else sk.cons.push({ id: uid('k'), type: 'radius', c: arc.id, ...value, pos: add(g.X, sub(g.X, g.C), 0.35) });
    return { curve: arc.id };
  });
}

/** Cut a corner off. spec: { d1: {value, expr}, d2?, angle? }; like: the line of an earlier chamfer to stay equal to.
 * Changes the sketch in place. -> { curve } or { error } (sketch unchanged) */
export function addChamfer(sk, corner, spec, like) {
  return attempt(sk, () => {
    const g = chamferGeom(sk, corner, { d1: spec.d1.value, d2: spec.d2?.value, angle: spec.angle?.value });
    if (g.error) return g;
    const construction = corner.ends.every((e) => e.c.construction) || undefined;
    const ends = corner.ends;
    const X = makeCorner(sk, corner);
    const [a, b] = cutBack(sk, X, ends, g.T, true);
    const line = { id: uid('c'), type: 'line', p1: a, p2: b, construction, corner: X };
    sk.curves.push(line);
    const out = unit(add(sub(g.X, g.T[0]), sub(g.X, g.T[1])));
    const lab = (i) => add(add(g.X, sub(g.T[i], g.X), 0.5), out, Math.max(len(sub(g.T[i], g.X)) * 0.6, 1));
    const k = (o) => sk.cons.push({ id: uid('k'), ...o });
    const first = like && curveById(sk, like);
    const same = first?.corner && sk.points[first.corner];
    if (same) k({ type: 'equalDistance', p: first.corner, q: first.p1, p1: X, p2: a });
    else k({ type: 'distance', p: X, q: a, ...spec.d1, pos: lab(0) });
    if (spec.angle) k({ type: 'angle', l1: ends[0].c.id, l2: line.id, ...spec.angle, pos: add(g.T[0], sub(g.T[0], g.X), 0.8) });
    else if (!spec.d2) k({ type: 'equalDistance', p: X, q: a, p1: X, p2: b });
    else if (same) k({ type: 'equalDistance', p: first.corner, q: first.p2, p1: X, p2: b });
    else k({ type: 'distance', p: X, q: b, ...spec.d2, pos: lab(1) });
    return { curve: line.id };
  });
}

/** Drop sharps nothing uses any more (their dimensions were deleted, or a curve they sat on is gone). */
export function pruneSharps(sk) {
  for (const [id, p] of Object.entries(sk.points)) {
    if (!p.sharp || p.fixed) continue;
    const mine = sk.cons.filter((k) => consRefs(k).includes(id));
    if (sk.curves.some((c) => curveRefs(c).includes(id)) || mine.some((k) => !(k.quiet && (k.type === 'onLine' || k.type === 'onCircle')))) continue;
    delete sk.points[id];
    sk.cons = sk.cons.filter((k) => !mine.includes(k));
  }
}
