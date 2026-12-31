// 2D geometric constraint solver for sketches.
// Model:
//   points:  { id: {x, y, fixed?} }      ('O' = origin, always fixed)
//   curves:  [{id, type:'line', p1, p2} | {id, type:'circle', c, r} | {id, type:'arc', c, s, e}
//             | {id, type:'ellipse', c, a (major-axis end point), r (minor radius)} | {id, type:'spline', pts:[...], closed}
//             | {id, type:'text', pts:[bottom left, bottom right, top right, top left], text, font, outline, mirror?}]
//   cons:    [{id, type, ...refs, value?, driven?}]   driven: a reference dimension; it shows a size and holds nothing
// Solve = damped Gauss-Newton (Levenberg-Marquardt) on weighted residuals:
//   constraints (weight 1) + weak "stay where you are" pulls + strong drag target pull.


export function curveById(sk, id) { return sk.curves.find((c) => c.id === id); }

// ------------------------------------------------------------ variable layout
function layout(sk) {
  const vars = [];          // [{kind:'x'|'y'|'r', ref}]
  const index = {};         // "p:id:x" -> i
  for (const [id, p] of Object.entries(sk.points)) {
    if (p.fixed || id === 'O') continue;
    index[`p:${id}:x`] = vars.length; vars.push({ kind: 'x', id });
    index[`p:${id}:y`] = vars.length; vars.push({ kind: 'y', id });
  }
  for (const c of sk.curves) {
    if ((c.type === 'circle' || c.type === 'ellipse') && !c.fixedR) { index[`r:${c.id}`] = vars.length; vars.push({ kind: 'r', id: c.id }); }
  }
  return { vars, index };
}

function readVars(sk, L) {
  return L.vars.map((v) => (v.kind === 'r' ? curveById(sk, v.id).r : sk.points[v.id][v.kind]));
}

function writeVars(sk, L, X) {
  L.vars.forEach((v, i) => {
    if (v.kind === 'r') curveById(sk, v.id).r = Math.max(X[i], 1e-6);
    else sk.points[v.id][v.kind] = X[i];
  });
}

// Accessor that reads a value either from X (if variable) or from the model
function makeGetter(sk, L, X) {
  const P = (id) => {
    const ix = L.index[`p:${id}:x`];
    if (ix === undefined) { const p = sk.points[id] || { x: 0, y: 0 }; return [p.x, p.y]; }
    return [X[ix], X[ix + 1]];
  };
  const R = (cid) => {
    const c = curveById(sk, cid);
    if (c.type === 'circle' || c.type === 'ellipse') { const i = L.index[`r:${cid}`]; return i === undefined ? c.r : X[i]; }
    const [cx, cy] = P(c.c), [sx, sy] = P(c.s);
    return Math.hypot(sx - cx, sy - cy);
  };
  return { P, R };
}

// Variables touched by a constraint (indices), for sparse finite differences
function consVars(sk, L, k) {
  const out = new Set();
  const addP = (id) => { const i = L.index[`p:${id}:x`]; if (i !== undefined) { out.add(i); out.add(i + 1); } };
  const addC = (cid) => {
    const c = curveById(sk, cid);
    if (!c) return;
    if (c.type === 'line') { addP(c.p1); addP(c.p2); }
    if (c.type === 'circle') { addP(c.c); const i = L.index[`r:${cid}`]; if (i !== undefined) out.add(i); }
    if (c.type === 'arc') { addP(c.c); addP(c.s); addP(c.e); }
    if (c.type === 'ellipse') { addP(c.c); addP(c.a); const i = L.index[`r:${cid}`]; if (i !== undefined) out.add(i); }
    if (c.type === 'spline' || c.type === 'text') c.pts.forEach(addP);
  };
  for (const key of ['p', 'q', 'p1', 'p2', 'pt']) if (k[key]) addP(k[key]);
  for (const key of ['l', 'l1', 'l2', 'c', 'c1', 'c2', 'curve']) if (k[key]) addC(k[key]);
  return [...out];
}

// ------------------------------------------------------------ residuals
const sub = (a, b) => [a[0] - b[0], a[1] - b[1]];
const len = (v) => Math.hypot(v[0], v[1]);
const cross = (a, b) => a[0] * b[1] - a[1] * b[0];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1];

function lineVec(sk, g, lid) {
  const l = curveById(sk, lid);
  const a = g.P(l.p1), b = g.P(l.p2);
  return { a, b, d: sub(b, a) };
}

function residuals(sk, g, k) {
  switch (k.type) {
    case 'coincident': { const a = g.P(k.p), b = g.P(k.q); return [a[0] - b[0], a[1] - b[1]]; }
    case 'horizontal': {
      if (k.l) { const { d } = lineVec(sk, g, k.l); return [d[1]]; }
      return [g.P(k.p)[1] - g.P(k.q)[1]];
    }
    case 'vertical': {
      if (k.l) { const { d } = lineVec(sk, g, k.l); return [d[0]]; }
      return [g.P(k.p)[0] - g.P(k.q)[0]];
    }
    case 'parallel': {
      const a = lineVec(sk, g, k.l1).d, b = lineVec(sk, g, k.l2).d;
      return [cross(a, b) / Math.max(len(a) * len(b), 1e-9) * Math.max(len(a), 1)];
    }
    case 'perpendicular': {
      const a = lineVec(sk, g, k.l1).d, b = lineVec(sk, g, k.l2).d;
      return [dot(a, b) / Math.max(len(a) * len(b), 1e-9) * Math.max(len(a), 1)];
    }
    case 'equal': {
      const c1 = curveById(sk, k.c1), c2 = curveById(sk, k.c2);
      const size = (c) => (c.type === 'line' ? len(lineVec(sk, g, c.id).d) : g.R(c.id));
      return [size(c1) - size(c2)];
    }
    case 'midpoint': { // point pt at middle of line l (or of points p1,p2)
      let a, b;
      if (k.l) { const v = lineVec(sk, g, k.l); a = v.a; b = v.b; } else { a = g.P(k.p1); b = g.P(k.p2); }
      const m = g.P(k.pt);
      return [m[0] - (a[0] + b[0]) / 2, m[1] - (a[1] + b[1]) / 2];
    }
    case 'onLine': { // point on (infinite) line
      const { a, d } = lineVec(sk, g, k.l);
      const p = g.P(k.pt);
      return [cross(d, sub(p, a)) / Math.max(len(d), 1e-9)];
    }
    case 'onCircle': {
      const c = curveById(sk, k.c);
      return [len(sub(g.P(k.pt), g.P(c.c))) - g.R(k.c)];
    }
    case 'concentric': {
      const a = g.P(curveById(sk, k.c1).c), b = g.P(curveById(sk, k.c2).c);
      return [a[0] - b[0], a[1] - b[1]];
    }
    case 'equalDistance': return [len(sub(g.P(k.p), g.P(k.q))) - len(sub(g.P(k.p1), g.P(k.p2)))];
    case 'tangent': { // line l tangent to circle/arc c, or two circles/arcs c1, c2 tangent to each other
      if (k.c1) {
        const c1 = curveById(sk, k.c1), c2 = curveById(sk, k.c2);
        const A = g.P(c1.c), B = g.P(c2.c);
        const shared = c1.type === 'arc' && c2.type === 'arc' && [c1.s, c1.e].find((p) => p === c2.s || p === c2.e);
        if (shared) { // tangent where they meet: that point and both centres lie on one line
          const P = g.P(shared), u = sub(A, P), v = sub(B, P);
          return [cross(u, v) / Math.max(len(u), len(v), 1e-9)];
        }
        const r1 = g.R(k.c1), r2 = g.R(k.c2);
        return [len(sub(A, B)) - (k.inside ? Math.abs(r1 - r2) : r1 + r2)];
      }
      const { a, d } = lineVec(sk, g, k.l);
      const c = curveById(sk, k.c);
      // line and arc share an endpoint: tangent <=> radius at that point is perpendicular to the line.
      // (Same solution set, but well-conditioned: the plain distance form has a zero gradient for
      // the endpoint sliding along the arc, which left slots and tangent arcs "under-defined".)
      if (c.type === 'arc') {
        const l = curveById(sk, k.l);
        const shared = [l.p1, l.p2].find((p) => p === c.s || p === c.e);
        if (shared) return [dot(sub(g.P(shared), g.P(c.c)), d) / Math.max(len(d), 1e-9)];
      }
      const dist = Math.abs(cross(d, sub(g.P(c.c), a))) / Math.max(len(d), 1e-9);
      return [dist - g.R(k.c)];
    }
    case 'symmetric': { // p and q mirror each other about line l
      const { a, d } = lineVec(sk, g, k.l);
      const p = g.P(k.p), q = g.P(k.q), m = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
      const L = Math.max(len(d), 1e-9);
      return [cross(d, sub(m, a)) / L, dot(sub(q, p), d) / L];
    }
    case 'normal': { // line l passes through the centre of circle/arc c
      const { a, d } = lineVec(sk, g, k.l);
      return [cross(d, sub(g.P(curveById(sk, k.c).c), a)) / Math.max(len(d), 1e-9)];
    }
    case 'textBox': { // implicit: the box around a sketch text keeps the text's proportions
      const c = curveById(sk, k.c);
      const [A, B, C, D] = c.pts.map(g.P);
      const up = sub(D, A), q = textRatio(c) * (c.mirror ? -1 : 1);
      return [B[0] - A[0] - q * up[1], B[1] - A[1] + q * up[0], C[0] - B[0] - up[0], C[1] - B[1] - up[1]];
    }
    case 'arcRadius': { // implicit: arc start/end equidistant from center
      const c = curveById(sk, k.c);
      const C = g.P(c.c);
      return [len(sub(g.P(c.s), C)) - len(sub(g.P(c.e), C))];
    }
    // ---- dimensions
    case 'distance': return [len(sub(g.P(k.p), g.P(k.q))) - k.value];
    case 'hDistance': return [Math.abs(g.P(k.q)[0] - g.P(k.p)[0]) - k.value];
    case 'vDistance': return [Math.abs(g.P(k.q)[1] - g.P(k.p)[1]) - k.value];
    case 'length': return [len(lineVec(sk, g, k.l).d) - k.value];
    case 'pointLineDistance': {
      const { a, d } = lineVec(sk, g, k.l);
      return [Math.abs(cross(d, sub(g.P(k.pt), a))) / Math.max(len(d), 1e-9) - k.value];
    }
    case 'lineDistance': { // parallel lines
      const { a, d } = lineVec(sk, g, k.l1);
      const b = lineVec(sk, g, k.l2).a;
      return [Math.abs(cross(d, sub(b, a))) / Math.max(len(d), 1e-9) - k.value];
    }
    case 'diameter': return [2 * g.R(k.c) - k.value];
    case 'radius': return [g.R(k.c) - k.value];
    case 'angle': {
      const a = lineVec(sk, g, k.l1).d, b = lineVec(sk, g, k.l2).d;
      const ang = Math.atan2(Math.abs(cross(a, b)), dot(a, b));
      const target = k.value * Math.PI / 180;
      return [(Math.min(ang, Math.PI - ang) - Math.min(target, Math.PI - target)) * 20];
    }
    default: return [];
  }
}

// width / height of a text's box: from its baseline to the top of its capital letters
export const textRatio = (c) => (c.outline && c.outline.h > 0 && c.outline.w > 0 ? c.outline.w / c.outline.h : 1);

// Constraints that hold implicitly (arcs keep their radius consistent, texts keep their proportions)
function allConstraints(sk) {
  const extra = sk.curves.filter((c) => c.type === 'arc').map((c) => ({ id: '_arc' + c.id, type: 'arcRadius', c: c.id }));
  for (const c of sk.curves) if (c.type === 'text') extra.push({ id: '_text' + c.id, type: 'textBox', c: c.id });
  return [...sk.cons.filter((k) => !k.disabled && !k.driven), ...extra];
}

// ------------------------------------------------------------ dense linear algebra
function solveSPD(A, b) {
  // Gaussian elimination with partial pivoting (A is n x n, small)
  const n = b.length;
  const M = A.map((row, i) => [...row, b[i]]);
  for (let c = 0; c < n; c++) {
    let piv = c;
    for (let r = c + 1; r < n; r++) if (Math.abs(M[r][c]) > Math.abs(M[piv][c])) piv = r;
    if (Math.abs(M[piv][c]) < 1e-14) continue;
    [M[c], M[piv]] = [M[piv], M[c]];
    for (let r = c + 1; r < n; r++) {
      const f = M[r][c] / M[c][c];
      if (!f) continue;
      for (let k = c; k <= n; k++) M[r][k] -= f * M[c][k];
    }
  }
  const x = new Array(n).fill(0);
  for (let r = n - 1; r >= 0; r--) {
    if (Math.abs(M[r][r]) < 1e-14) { x[r] = 0; continue; }
    let s = M[r][n];
    for (let k = r + 1; k < n; k++) s -= M[r][k] * x[k];
    x[r] = s / M[r][r];
  }
  return x;
}

// Build residual vector + sparse Jacobian rows for constraints
function evalSystem(sk, L, X, cons) {
  const g = makeGetter(sk, L, X);
  const r = [], rows = [];
  const h = 1e-7;
  for (const k of cons) {
    let f0;
    try { f0 = residuals(sk, g, k); } catch { continue; }
    const vars = consVars(sk, L, k);
    const J = f0.map(() => new Map());
    for (const i of vars) {
      const save = X[i];
      X[i] = save + h;
      const f1 = residuals(sk, makeGetter(sk, L, X), k);
      X[i] = save;
      f0.forEach((v, j) => { const d = (f1[j] - v) / h; if (d) J[j].set(i, d); });
    }
    f0.forEach((v, j) => { r.push(v); rows.push(J[j]); });
  }
  return { r, rows };
}

/**
 * Solve the sketch in place (minimum-change Newton, like SolveSpace).
 * opts.drag = { pointId, x, y } | { points: [[id,x,y]...] } | { radiusOf: curveId, r }
 * Dragged variables are moved to the target first and weighted heavily so the
 * rest of the sketch adapts around them.
 * Returns { ok, residual }.
 */
export function solve(sk, opts = {}) {
  const L = layout(sk);
  const n = L.vars.length;
  if (!n) return { ok: true, residual: 0 };
  const X = readVars(sk, L);
  const X0 = X.slice();
  const cons = allConstraints(sk);
  const wt = new Float64Array(n).fill(1);   // larger = stiffer (moves less)
  const setT = (i, v) => { X[i] = v; wt[i] = 1e4; };
  const d = opts.drag;
  if (d?.pointId) { const ix = L.index[`p:${d.pointId}:x`]; if (ix !== undefined) { setT(ix, d.x); setT(ix + 1, d.y); } }
  if (d?.points) for (const [pid, x, y] of d.points) { const ix = L.index[`p:${pid}:x`]; if (ix !== undefined) { setT(ix, x); setT(ix + 1, y); } }
  if (d?.radiusOf) { const i = L.index[`r:${d.radiusOf}`]; if (i !== undefined) setT(i, d.r); }

  const norm = (r) => Math.sqrt(r.reduce((s, v) => s + v * v, 0));
  let sys = evalSystem(sk, L, X, cons);
  let res = norm(sys.r);
  for (let it = 0; it < 50 && res > 1e-10; it++) {
    const m = sys.r.length;
    // A = J W^-1 J^T + lambda I  (m x m)
    const A = Array.from({ length: m }, () => new Array(m).fill(0));
    const rowsArr = sys.rows.map((row) => [...row]);
    for (let a = 0; a < m; a++) {
      for (let b = a; b < m; b++) {
        let s = 0;
        const ra = rowsArr[a], rb = sys.rows[b];
        for (const [i, v] of ra) { const u = rb.get(i); if (u) s += v * u / wt[i]; }
        A[a][b] = A[b][a] = s;
      }
      A[a][a] += 1e-9;
    }
    const y = solveSPD(A, sys.r.map((v) => -v));
    const dx = new Float64Array(n);
    rowsArr.forEach((row, j) => { for (const [i, v] of row) dx[i] += v * y[j] / wt[i]; });
    // backtracking line search
    let step = 1, improved = false;
    for (let k = 0; k < 12; k++) {
      const Xn = X.map((v, i) => v + step * dx[i]);
      const sysN = evalSystem(sk, L, Xn, cons);
      const rn = norm(sysN.r);
      if (rn < res) { X.splice(0, n, ...Xn); sys = sysN; res = rn; improved = true; break; }
      step /= 2;
    }
    if (!improved) break;
  }
  const scale = Math.max(1, ...X.map(Math.abs));
  const ok = res < 1e-7 * scale;
  if (ok || d) writeVars(sk, L, X);
  else writeVars(sk, L, X0);
  return { ok, residual: res };
}

/**
 * Degrees-of-freedom analysis. Returns a Set of point ids and curve ids (radius) that are
 * fully determined by constraints (drawn black, the rest blue).
 */
export function analyze(sk) {
  const L = layout(sk);
  const n = L.vars.length;
  const determined = new Set();
  const X = readVars(sk, L);
  const { rows } = evalSystem(sk, L, X, allConstraints(sk));
  // RREF of Jacobian
  const M = rows.map((row) => { const a = new Float64Array(n); for (const [i, v] of row) a[i] = v; return a; });
  const pivots = [];
  let r = 0;
  for (let c = 0; c < n && r < M.length; c++) {
    let piv = -1, best = 1e-8;
    for (let k = r; k < M.length; k++) if (Math.abs(M[k][c]) > best) { best = Math.abs(M[k][c]); piv = k; }
    if (piv < 0) continue;
    [M[r], M[piv]] = [M[piv], M[r]];
    const pv = M[r][c];
    for (let k = 0; k < n; k++) M[r][k] /= pv;
    for (let k = 0; k < M.length; k++) {
      if (k === r || !M[k][c]) continue;
      const f = M[k][c];
      for (let j = 0; j < n; j++) M[k][j] -= f * M[r][j];
    }
    pivots.push(c);
    r++;
  }
  const pivotSet = new Set(pivots);
  const free = [...Array(n).keys()].filter((c) => !pivotSet.has(c));
  // variable c (pivot of row i) is determined iff row i has no entries on free columns
  const det = new Array(n).fill(false);
  pivots.forEach((c, i) => { det[c] = free.every((f) => Math.abs(M[i][f]) < 1e-7); });
  const pts = {};
  L.vars.forEach((v, i) => {
    if (v.kind === 'r') { if (det[i]) determined.add(v.id); }
    else (pts[v.id] ||= []).push(det[i]);
  });
  for (const [id, d] of Object.entries(pts)) if (d.every(Boolean)) determined.add(id);
  for (const [id, p] of Object.entries(sk.points)) if (p.fixed || id === 'O') determined.add(id);
  return { determined, dof: free.length, overdefined: rows.length > pivots.length && solveResidual(sk) > 1e-5 };
}

function solveResidual(sk) {
  const L = layout(sk);
  const X = readVars(sk, L);
  const { r } = evalSystem(sk, L, X, allConstraints(sk));
  return Math.sqrt(r.reduce((s, v) => s + v * v, 0));
}

export function curveDetermined(sk, c, det) {
  if (c.type === 'line') return det.has(c.p1) && det.has(c.p2);
  if (c.type === 'circle') return det.has(c.c) && (c.fixedR || det.has(c.id));
  if (c.type === 'arc') return det.has(c.c) && det.has(c.s) && det.has(c.e);
  if (c.type === 'ellipse') return det.has(c.c) && det.has(c.a) && (c.fixedR || det.has(c.id));
  if (c.type === 'spline' || c.type === 'text') return c.pts.every((p) => det.has(p));
  return false;
}

// ------------------------------------------------------------ conversion for the engine
export function toEngineEntities(sk) {
  const P = (id) => { const p = sk.points[id] || { x: 0, y: 0 }; return [p.x, p.y]; };
  const out = [];
  for (const c of sk.curves) {
    const base = { id: c.id, construction: c.construction || undefined };
    if (c.type === 'line') out.push({ ...base, type: 'line', a: P(c.p1), b: P(c.p2) });
    if (c.type === 'circle') out.push({ ...base, type: 'circle', c: P(c.c), r: c.r });
    if (c.type === 'ellipse') out.push({ ...base, type: 'ellipse', c: P(c.c), a: P(c.a), r: c.r });
    if (c.type === 'spline') out.push({ ...base, type: 'spline', pts: c.pts.map(P), closed: !!c.closed });
    if (c.type === 'text' && c.outline?.c?.length) {
      const [A, B, , D] = c.pts.map(P), { w, h } = c.outline;
      // outline units -> sketch: A + x * u + y * v
      out.push({ ...base, type: 'text', o: A, u: [(B[0] - A[0]) / w, (B[1] - A[1]) / w], v: [(D[0] - A[0]) / h, (D[1] - A[1]) / h], outline: c.outline });
    }
    if (c.type === 'arc') {
      const C = P(c.c), S = P(c.s), E = P(c.e);
      const r = Math.hypot(S[0] - C[0], S[1] - C[1]);
      let a0 = Math.atan2(S[1] - C[1], S[0] - C[0]);
      let a1 = Math.atan2(E[1] - C[1], E[0] - C[0]);
      while (a1 <= a0) a1 += 2 * Math.PI;
      out.push({ ...base, type: 'arc', c: C, r, a0, a1 });
    }
  }
  for (const [id, p] of Object.entries(sk.points)) {      // points drawn on their own (hole positions, pattern points)
    if (p.standalone) out.push({ id, type: 'point', p: [p.x, p.y] });
  }
  return out;
}

export function emptySketch() {
  return { points: { O: { x: 0, y: 0, fixed: true } }, curves: [], cons: [] };
}
