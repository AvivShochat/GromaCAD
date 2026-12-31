// Measure: the math behind the Measure panel, without three.js (tests/measure.test.mjs runs it in node).
//
// An entity is one picked thing in world coordinates (mm):
//   { kind: 'vertex'|'edge'|'face'|'part'|'plane', name,
//     pts:  [[x,y,z]...]            its vertices (max distance, and min distance to an infinite plane)
//     segs: [[a,b]...]              an edge as a polyline
//     tris: [[a,b,c]...]            a face or part as triangles
//     point, line {a,b}, circle {center, axis, r, arc, len}, plane {o, n, infinite}, cyl {pt, axis, r},
//     sphere {center, r}, cone, len, area, volume }
// Every field but kind is optional. measureRows() turns a list of them into the panel's rows.

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const add = (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
const mul = (a, k) => [a[0] * k, a[1] * k, a[2] * k];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const len = (a) => Math.hypot(a[0], a[1], a[2]);
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const unit = (a) => { const l = len(a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };
const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
const clamp01 = (t) => (t < 0 ? 0 : t > 1 ? 1 : t);
const PAR = 1e-6;            // |sin| below which two directions count as parallel
const DEG = 180 / Math.PI;

// ------------------------------------------------------------ closest points between primitives (Ericson)
export function closestOnSeg(p, a, b) {
  const ab = sub(b, a), L = dot(ab, ab);
  return L < 1e-30 ? a : lerp(a, b, clamp01(dot(sub(p, a), ab) / L));
}

export function closestOnTri(p, a, b, c) {
  const ab = sub(b, a), ac = sub(c, a), ap = sub(p, a);
  const d1 = dot(ab, ap), d2 = dot(ac, ap);
  if (d1 <= 0 && d2 <= 0) return a;
  const bp = sub(p, b), d3 = dot(ab, bp), d4 = dot(ac, bp);
  if (d3 >= 0 && d4 <= d3) return b;
  const vc = d1 * d4 - d3 * d2;
  if (vc <= 0 && d1 >= 0 && d3 <= 0) return add(a, mul(ab, d1 / (d1 - d3)));
  const cp = sub(p, c), d5 = dot(ab, cp), d6 = dot(ac, cp);
  if (d6 >= 0 && d5 <= d6) return c;
  const vb = d5 * d2 - d1 * d6;
  if (vb <= 0 && d2 >= 0 && d6 <= 0) return add(a, mul(ac, d2 / (d2 - d6)));
  const va = d3 * d6 - d5 * d4;
  if (va <= 0 && d4 - d3 >= 0 && d5 - d6 >= 0) return add(b, mul(sub(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6))));
  const den = 1 / (va + vb + vc);
  if (!Number.isFinite(den)) return closestOnSeg(p, a, dist(a, b) > dist(a, c) ? b : c);   // a sliver triangle
  return add(a, add(mul(ab, vb * den), mul(ac, vc * den)));
}

// closest points of segments p1q1 and p2q2: [c1, c2]
export function segSeg(p1, q1, p2, q2) {
  const d1 = sub(q1, p1), d2 = sub(q2, p2), r = sub(p1, p2);
  const a = dot(d1, d1), e = dot(d2, d2), f = dot(d2, r);
  let s, t;
  if (a < 1e-30 && e < 1e-30) return [p1, p2];
  if (a < 1e-30) { s = 0; t = clamp01(f / e); }
  else {
    const c = dot(d1, r);
    if (e < 1e-30) { t = 0; s = clamp01(-c / a); }
    else {
      const b = dot(d1, d2), den = a * e - b * b;
      s = den > 1e-30 ? clamp01((b * f - c * e) / den) : 0;
      t = (b * s + f) / e;
      if (t < 0) { t = 0; s = clamp01(-c / a); }
      else if (t > 1) { t = 1; s = clamp01((b - c) / a); }
    }
  }
  return [lerp(p1, q1, s), lerp(p2, q2, t)];
}

// where segment pq passes through triangle abc, or null
function segHitsTri(p, q, a, b, c) {
  const d = sub(q, p), e1 = sub(b, a), e2 = sub(c, a);
  const h = cross(d, e2), det = dot(e1, h);
  if (Math.abs(det) < 1e-14) return null;
  const s = sub(p, a), u = dot(s, h) / det;
  if (u < 0 || u > 1) return null;
  const qv = cross(s, e1), v = dot(d, qv) / det;
  if (v < 0 || u + v > 1) return null;
  const t = dot(e2, qv) / det;
  return t >= 0 && t <= 1 ? lerp(p, q, t) : null;
}

function segTri(p, q, a, b, c) {
  const x = segHitsTri(p, q, a, b, c);
  if (x) return [x, x];
  let best = [p, closestOnTri(p, a, b, c)];
  let bd = dist(best[0], best[1]);
  const tryPair = (pr) => { const dd = dist(pr[0], pr[1]); if (dd < bd) { bd = dd; best = pr; } };
  tryPair([q, closestOnTri(q, a, b, c)]);
  tryPair(segSeg(p, q, a, b)); tryPair(segSeg(p, q, b, c)); tryPair(segSeg(p, q, c, a));
  return best;
}

function triTri(A, B) {
  let best = null, bd = Infinity;
  const tryPair = (pr) => { const dd = dist(pr[0], pr[1]); if (dd < bd) { bd = dd; best = pr; } };
  for (let i = 0; i < 3; i++) tryPair(segTri(A[i], A[(i + 1) % 3], B[0], B[1], B[2]));
  for (let i = 0; i < 3; i++) { const r = segTri(B[i], B[(i + 1) % 3], A[0], A[1], A[2]); tryPair([r[1], r[0]]); }
  return best;
}

// closest points of two primitives (1, 2 or 3 points: point, segment, triangle): [on a, on b]
export function primClosest(a, b) {
  if (a.length > b.length) { const r = primClosest(b, a); return [r[1], r[0]]; }
  if (a.length === 1) {
    if (b.length === 1) return [a[0], b[0]];
    if (b.length === 2) return [a[0], closestOnSeg(a[0], b[0], b[1])];
    return [a[0], closestOnTri(a[0], b[0], b[1], b[2])];
  }
  if (a.length === 2) return b.length === 2 ? segSeg(a[0], a[1], b[0], b[1]) : segTri(a[0], a[1], b[0], b[1], b[2]);
  return triTri(a, b);
}

// ------------------------------------------------------------ bounding volume tree over primitives
function bvh(prims) {
  const items = prims.map((p) => {
    const mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity];
    for (const v of p) for (let k = 0; k < 3; k++) { if (v[k] < mn[k]) mn[k] = v[k]; if (v[k] > mx[k]) mx[k] = v[k]; }
    return { p, mn, mx, c: [(mn[0] + mx[0]) / 2, (mn[1] + mx[1]) / 2, (mn[2] + mx[2]) / 2] };
  });
  const build = (list) => {
    const mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity];
    for (const it of list) for (let k = 0; k < 3; k++) { if (it.mn[k] < mn[k]) mn[k] = it.mn[k]; if (it.mx[k] > mx[k]) mx[k] = it.mx[k]; }
    if (list.length <= 6) return { mn, mx, leaf: list, n: list.length };
    const ext = sub(mx, mn), ax = ext[0] >= ext[1] && ext[0] >= ext[2] ? 0 : ext[1] >= ext[2] ? 1 : 2;
    list.sort((u, v) => u.c[ax] - v.c[ax]);
    const h = list.length >> 1;
    return { mn, mx, l: build(list.slice(0, h)), r: build(list.slice(h)), n: list.length };
  };
  return items.length ? build(items) : null;
}

function boxDist(A, B) {
  let s = 0;
  for (let k = 0; k < 3; k++) {
    const g = Math.max(0, A.mn[k] - B.mx[k], B.mn[k] - A.mx[k]);
    s += g * g;
  }
  return Math.sqrt(s);
}

// ------------------------------------------------------------ min / max distance between entities
const prims = (e) => (e.tris?.length ? e.tris : e.segs?.length ? e.segs : (e.pts || []).map((p) => [p]));

// {d, a, b}: the shortest distance and the closest points on each entity
export function minDistance(A, B) {
  if (A.plane?.infinite && B.plane?.infinite) return planePlane(A.plane, B.plane);
  if (A.plane?.infinite || B.plane?.infinite) {
    const [P, E, flip] = A.plane?.infinite ? [A.plane, B, true] : [B.plane, A, false];
    const r = toInfinitePlane(P, E);
    return r && (flip ? { d: r.d, a: r.b, b: r.a } : r);
  }
  const ta = bvh(prims(A)), tb = bvh(prims(B));
  if (!ta || !tb) return null;
  let best = { d: Infinity, a: null, b: null };
  const visit = (x, y) => {
    if (boxDist(x, y) >= best.d) return;
    if (x.leaf && y.leaf) {
      for (const p of x.leaf) for (const q of y.leaf) {
        if (boxDist(p, q) >= best.d) continue;
        const [u, v] = primClosest(p.p, q.p), d = dist(u, v);
        if (d < best.d) best = { d, a: u, b: v };
      }
      return;
    }
    if (y.leaf || (!x.leaf && x.n >= y.n)) {
      const [m, n] = boxDist(x.l, y) <= boxDist(x.r, y) ? [x.l, x.r] : [x.r, x.l];
      visit(m, y); visit(n, y);
    } else {
      const [m, n] = boxDist(x, y.l) <= boxDist(x, y.r) ? [y.l, y.r] : [y.r, y.l];
      visit(x, m); visit(x, n);
    }
  };
  visit(ta, tb);
  return best.a ? best : null;
}

function planePlane(P, Q) {
  if (len(cross(P.n, Q.n)) > PAR) return { d: 0, a: P.o, b: P.o };
  const s = dot(P.n, sub(Q.o, P.o));
  return { d: Math.abs(s), a: P.o, b: sub(P.o, mul(P.n, -s)) };
}

function toInfinitePlane(P, E) {
  const pts = E.pts?.length ? E.pts : E.point ? [E.point] : [];
  if (!pts.length) return null;
  let lo = Infinity, hi = -Infinity, best = null;
  for (const p of pts) {
    const s = dot(P.n, sub(p, P.o));
    lo = Math.min(lo, s); hi = Math.max(hi, s);
    if (!best || Math.abs(s) < Math.abs(best.s)) best = { s, p };
  }
  if (lo <= 0 && hi >= 0) {     // it crosses the plane
    const p = best.p, q = sub(p, mul(P.n, best.s));
    return { d: 0, a: q, b: q };
  }
  return { d: Math.abs(best.s), a: best.p, b: sub(best.p, mul(P.n, best.s)) };
}

// the largest distance between the two entities' vertices (exact for flat faces and straight edges)
export function maxDistance(A, B) {
  if (A.plane?.infinite || B.plane?.infinite) return null;
  let pa = extremes(A.pts || (A.point ? [A.point] : [])), pb = extremes(B.pts || (B.point ? [B.point] : []));
  if (!pa.length || !pb.length) return null;
  let best = { d: -1, a: null, b: null };
  for (const a of pa) for (const b of pb) {
    const d = dist(a, b);
    if (d > best.d) best = { d, a, b };
  }
  return best;
}

// The farthest pair of two point sets lies on their convex hulls: keep a big set's points that are
// extreme along many directions (a few hundred points instead of tens of thousands)
function extremes(pts) {
  if (pts.length <= 1500) return pts;
  const out = new Set();
  const N = 400, ga = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < N; i++) {
    const z = 1 - (2 * i + 1) / N, r = Math.sqrt(1 - z * z), d = [Math.cos(ga * i) * r, Math.sin(ga * i) * r, z];
    let bi = 0, bv = -Infinity;
    for (let k = 0; k < pts.length; k++) { const v = dot(pts[k], d); if (v > bv) { bv = v; bi = k; } }
    out.add(bi);
  }
  return [...out].map((k) => pts[k]);
}

// ------------------------------------------------------------ directions and axes
const dirOf = (e) => (e.line ? unit(sub(e.line.b, e.line.a)) : null);
const normalOf = (e) => (e.plane ? unit(e.plane.n) : null);
const axisOf = (e) => (e.circle ? { p: e.circle.center, d: unit(e.circle.axis) } : e.cyl ? { p: e.cyl.pt, d: unit(e.cyl.axis) } : null);
const centerOf = (e) => e.point || e.circle?.center || e.sphere?.center || null;

function lineLineDist(p, d, q, e) {            // infinite lines (parallel ones too)
  const n = cross(d, e);
  if (len(n) < PAR) return len(cross(sub(q, p), d));
  return Math.abs(dot(sub(q, p), unit(n)));
}

const angleBetween = (u, v) => Math.acos(Math.min(1, Math.abs(dot(u, v)))) * DEG;   // 0..90

// ------------------------------------------------------------ rows
// a row: { label, value, unit?, sub?, kind?, axis?, path? } — sub rows are the indented ΔX ΔY ΔZ under a distance;
// kind 'min'|'max'|'center' says which overlay line goes with it (the panel shows it on hover). A row that
// measures along X, Y or Z has the axis (0..2) and the path [a, a+x, a+x+y, b]: its own leg is path[axis] to
// path[axis + 1], which the panel draws on hover together with the two others.
const legs = (a, b) => [a, [b[0], a[1], a[2]], [b[0], b[1], a[2]], b];
const axisRows = (names, a, b, extra = {}) => {
  const path = legs(a, b);
  return names.map((label, axis) => ({ label, value: extra.signed ? b[axis] - a[axis] : Math.abs(b[axis] - a[axis]), unit: 'mm', axis, path,
    ...(extra.kind ? { kind: extra.kind, sub: true } : {}) }));
};
const deltas = (a, b, kind) => axisRows(['ΔX', 'ΔY', 'ΔZ'], a, b, { kind });
const O = [0, 0, 0];         // coordinates are measured from the origin

export function singleRows(e) {
  const rows = [];
  const r = (label, value, u = 'mm', extra = {}) => { if (value != null && Number.isFinite(value)) rows.push({ label, value, unit: u, ...extra }); };
  if (e.kind === 'vertex') {
    return axisRows(['X', 'Y', 'Z'], O, e.point, { signed: true });
  }
  if (e.circle) {
    const c = e.circle;
    r('Radius', c.r); r('Diameter', 2 * c.r);
    if (c.arc) { r('Arc length', e.len); r('Arc angle', e.len / c.r * DEG, '°'); }
    else r('Circumference', e.len ?? 2 * Math.PI * c.r);
    rows.push(...axisRows(['Center X', 'Center Y', 'Center Z'], O, c.center, { signed: true }));
    return rows;
  }
  if (e.line) {
    const d = sub(e.line.b, e.line.a);
    r('Length', e.len ?? len(d));
    rows.push(...deltas(e.line.a, e.line.b, 'self'));
    return rows;
  }
  if (e.kind === 'edge') { r('Length', e.len); return rows; }
  if (e.kind === 'face') {
    if (e.cyl) { r('Radius', e.cyl.r); r('Diameter', 2 * e.cyl.r); }
    if (e.sphere) { r('Radius', e.sphere.r); r('Diameter', 2 * e.sphere.r); }
    if (e.cone != null) r('Cone half-angle', e.cone, '°');
    r('Area', e.area, 'mm²');
    if (e.plane && !e.plane.infinite) {
      const n = e.plane.n;
      rows.push({ label: 'Normal', text: n.map((v) => +v.toFixed(4)).join(', ') });
    }
    return rows;
  }
  if (e.kind === 'part') {
    r('Volume', e.volume, 'mm³'); r('Surface area', e.area, 'mm²');
    if (e.pts?.length) {
      const mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity];
      for (const p of e.pts) for (let k = 0; k < 3; k++) { mn[k] = Math.min(mn[k], p[k]); mx[k] = Math.max(mx[k], p[k]); }
      rows.push(...axisRows(['Size X', 'Size Y', 'Size Z'], mn, mx));
    }
    return rows;
  }
  return rows;
}

// rows for two entities, and the lines to draw: { rows, lines: {min:[a,b], max:[a,b], center:[a,b]} }
export function pairRows(A, B, exactMin = null) {
  const rows = [], lines = {};
  const mn = exactMin || minDistance(A, B);
  if (mn) {
    rows.push({ label: 'Min distance', value: mn.d, unit: 'mm', kind: 'min', approx: !exactMin && curved(A, B) });
    if (mn.d > 1e-9) rows.push(...deltas(mn.a, mn.b, 'min'));
    lines.min = [mn.a, mn.b];
  }
  // a distance that does not depend on where along the faces or edges you look
  const nA = normalOf(A), nB = normalOf(B), dA = dirOf(A), dB = dirOf(B), xA = axisOf(A), xB = axisOf(B);
  const cA = centerOf(A), cB = centerOf(B);
  let par = null, ang = null;
  if (nA && nB) {
    if (len(cross(nA, nB)) < PAR) par = { label: 'Parallel distance', value: Math.abs(dot(nA, sub(B.plane.o, A.plane.o))) };
    else ang = angleBetween(nA, nB);
  } else if ((nA && dB) || (dA && nB)) {
    const [n, P, L] = nA ? [nA, A.plane, B.line] : [nB, B.plane, A.line];
    const dd = dA || dB;
    if (Math.abs(dot(n, dd)) < PAR) par = { label: 'Parallel distance', value: Math.abs(dot(n, sub(L.a, P.o))) };
    else ang = 90 - angleBetween(n, dd);
  } else if (dA && dB) {
    if (len(cross(dA, dB)) < PAR) par = { label: 'Parallel distance', value: lineLineDist(A.line.a, dA, B.line.a, dB) };
    else ang = angleBetween(dA, dB);
  } else if (xA && xB) {
    if (len(cross(xA.d, xB.d)) < PAR) par = { label: 'Axis distance', value: lineLineDist(xA.p, xA.d, xB.p, xB.d) };
    else ang = angleBetween(xA.d, xB.d);
  } else if ((xA && (nB || dB)) || (xB && (nA || dA))) {
    const ax = xA || xB, other = xA ? B : A, n = normalOf(other), d = dirOf(other);
    if (n && len(cross(ax.d, n)) < PAR) ang = 90;      // an axis square to the face
    else if (n && Math.abs(dot(ax.d, n)) < PAR) par = { label: 'Axis to face', value: Math.abs(dot(n, sub(ax.p, other.plane.o))) };
    else if (d && len(cross(ax.d, d)) < PAR) par = { label: 'Axis to line', value: lineLineDist(ax.p, ax.d, other.line.a, d) };
    else ang = n ? 90 - angleBetween(ax.d, n) : angleBetween(ax.d, d);
  } else if ((cA && nB) || (cB && nA)) {
    const [p, P] = cA && nB ? [cA, B.plane] : [cB, A.plane];
    par = { label: A.kind === 'vertex' || B.kind === 'vertex' ? 'Normal distance' : 'Center to face', value: Math.abs(dot(unit(P.n), sub(p, P.o))) };
  } else if ((cA && dB) || (cB && dA)) {
    const [p, L] = cA && dB ? [cA, B.line] : [cB, A.line];
    par = { label: 'Distance to line', value: len(cross(sub(p, L.a), unit(sub(L.b, L.a)))) };
  }
  if (par && Number.isFinite(par.value)) rows.push({ ...par, unit: 'mm' });
  if (ang != null && Number.isFinite(ang)) rows.push({ label: 'Angle', value: ang, unit: '°' });
  if (cA && cB && !(A.kind === 'vertex' && B.kind === 'vertex')) {
    rows.push({ label: 'Center distance', value: dist(cA, cB), unit: 'mm', kind: 'center' }, ...deltas(cA, cB, 'center'));
    lines.center = [cA, cB];
  }
  const mx = maxDistance(A, B);
  if (mx && mx.d > 0 && !(mn && Math.abs(mx.d - mn.d) < 1e-9)) {
    rows.push({ label: 'Max distance', value: mx.d, unit: 'mm', kind: 'max', approx: curved(A, B) }, ...deltas(mx.a, mx.b, 'max'));
    lines.max = [mx.a, mx.b];
  }
  return { rows, lines };
}

// a curved face or edge is measured on its mesh: the value can be a little off until the engine answers
const curved = (A, B) => [A, B].some((e) => (e.kind === 'face' && !e.plane) || (e.kind === 'edge' && !e.line) || e.kind === 'part');

// three or more, or totals of a few of one kind
export function totalRows(list) {
  const rows = [];
  const edges = list.filter((e) => e.kind === 'edge'), faces = list.filter((e) => e.kind === 'face'), parts = list.filter((e) => e.kind === 'part');
  if (edges.length > 1 && edges.length === list.length && edges.every((e) => e.len != null)) rows.push({ label: 'Total length', value: edges.reduce((s, e) => s + e.len, 0), unit: 'mm' });
  if (faces.length > 1 && faces.length === list.length && faces.every((e) => e.area != null)) rows.push({ label: 'Total area', value: faces.reduce((s, e) => s + e.area, 0), unit: 'mm²' });
  if (parts.length > 1 && parts.length === list.length && parts.every((e) => e.volume != null)) rows.push({ label: 'Total volume', value: parts.reduce((s, e) => s + e.volume, 0), unit: 'mm³' });
  if (list.length > 2) {    // the points of several vertices: their bounding size, like a quick caliper
    const pts = list.map((e) => centerOf(e)).filter(Boolean);
    if (pts.length === list.length) {
      const mn = [0, 1, 2].map((k) => Math.min(...pts.map((p) => p[k]))), mx = [0, 1, 2].map((k) => Math.max(...pts.map((p) => p[k])));
      rows.push(...axisRows(['Span X', 'Span Y', 'Span Z'], mn, mx));
    }
  }
  return rows;
}

// everything the panel shows for a selection: { rows, lines }
export function measureRows(list, exactMin = null) {
  if (!list.length) return { rows: [], lines: {} };
  if (list.length === 1) return { rows: singleRows(list[0]), lines: {} };
  if (list.length === 2) {
    const p = pairRows(list[0], list[1], exactMin);
    return { rows: [...p.rows, ...totalRows(list)], lines: p.lines };
  }
  return { rows: totalRows(list), lines: {} };
}
