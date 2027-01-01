// Parts that are fitted to their neighbours in an assembly ("Edit in place"): what a reference to a neighbour means, what the
// engine is sent for it, and how it stays on its face or edge. Twin of engine/incontext.py, which explains the format:
//   tab.fits = [{ id, asm, inst, poses: { instance: [12 numbers] }, parts: { instance: { studio, part, name } } }]
//   a reference: { kind, part: '<fit id>^<instance>', c, n } in the coordinates of the Part Design that is edited
// Plain functions without the app or three.js, so they can be tested on their own. The window's side of it: fits.js.

const uid = (p) => p + Math.random().toString(36).slice(2, 9);      // as in util.js, which needs a window

export const SEP = '^';
const DEPTH = 5;          // how many Part Designs may be fitted to one another in a row
export const isAround = (pid) => typeof pid === 'string' && pid.includes(SEP);
export const splitRef = (pid) => { const i = pid.indexOf(SEP); return [pid.slice(0, i), pid.slice(i + 1)]; };

/** every reference to a neighbour in a feature, as the objects themselves (a sketch's curves are not looked at) */
export function refs(x, out = []) {
  if (Array.isArray(x)) { for (const v of x) if (v && typeof v === 'object') refs(v, out); } else if (x && typeof x === 'object') {
    if (isAround(x.part)) out.push(x);
    for (const [k, v] of Object.entries(x)) if (v && typeof v === 'object' && k !== 'sketch' && k !== 'entities') refs(v, out);
  }
  return out;
}
/** the curves of a sketch that were projected from a neighbour's edges */
export const usedEdges = (f) => (f.type === 'sketch' ? (f.sketch?.curves || []).filter((c) => isAround(c.src?.part)) : []);
export const usedIds = (f) => new Set([...refs(f).map((r) => r.part), ...usedEdges(f).map((c) => c.src.part)]);

/** the fit with this id. pending: one that is open in the window and may not be in the document yet */
export function findFit(doc, id, pending = null) {
  if (pending?.id === id) return pending;
  for (const t of doc?.tabs || []) for (const x of t.fits || []) if (x.id === id) return x;
  return null;
}

/** { studio, part, name, m } of a neighbour: what its instance shows now, where it was when the part was fitted */
export function sourceOf(doc, pid, pending = null) {
  const [fid, key] = splitRef(pid), fit = findFit(doc, fid, pending), m = fit?.poses?.[key];
  if (!m) return null;
  const at = key.indexOf('/'), iid = at < 0 ? key : key.slice(0, at), sub = at < 0 ? null : key.slice(at + 1);
  const i = doc.tabs.find((t) => t.id === fit.asm)?.instances?.find((x) => x.id === iid);
  const kept = i ? { studio: i.studio, part: sub || i.part, name: i.name } : fit.parts?.[key];
  return kept?.studio ? { ...kept, m } : null;
}

function hash(s) {        // only has to tell one list of features from another
  let a = 0xdeadbeef, b = 0x41c6ce57;
  for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); a = Math.imul(a ^ c, 2654435761); b = Math.imul(b ^ c, 1597334677); }
  a = Math.imul(a ^ (a >>> 16), 2246822507) ^ Math.imul(b ^ (b >>> 13), 3266489909);
  b = Math.imul(b ^ (b >>> 16), 2246822507) ^ Math.imul(a ^ (a >>> 13), 3266489909);
  return (b >>> 0).toString(16).padStart(8, '0') + (a >>> 0).toString(16).padStart(8, '0') + s.length.toString(16);
}
const readsDocuments = (f) => f.type === 'derived' || Object.values(f.__around || {}).some((a) => a.live);

let depth = 0;
/** The features with the neighbours they refer to, as the engine wants them.
 *  ctx: { doc, pending, studio(id), engine(features) } engine turns stored sketches into plain curves (and calls this again). */
export function expand(features, ctx) {
  const sent = new Map();
  return features.map((f) => {
    const ids = f && !f.__around ? [...new Set(refs(f).map((r) => r.part))].sort() : [];
    if (!ids.length) return f;
    const around = {}, src = {};
    for (const pid of ids) {
      const s = ctx.doc ? sourceOf(ctx.doc, pid, ctx.pending) : null, st = s && ctx.studio(s.studio);
      if (!st?.features || depth >= DEPTH) { around[pid] = { lost: s?.name || 'A part' }; continue; }
      if (!sent.has(s.studio)) {
        depth++;
        try {
          const feats = ctx.engine(st.rollback == null ? st.features : st.features.slice(0, st.rollback));
          const h = hash(JSON.stringify(feats));
          sent.set(s.studio, { h, live: feats.some(readsDocuments) });
          src[h] = feats;
        } finally { depth--; }
      }
      const { h, live } = sent.get(s.studio);
      around[pid] = { h, part: s.part, m: s.m, ...(live ? { live: true } : {}) };
    }
    return { ...f, __around: around, ...(Object.keys(src).length ? { __src: src } : {}) };
  });
}

/** is the Part Design sid fitted to target, directly or through others? (then target can't be fitted to sid) */
export function dependsOn(doc, sid, target, studio, pending = null, seen = new Set()) {
  const base = String(sid).split('@')[0];
  if (base === String(target).split('@')[0]) return true;
  if (seen.has(base)) return false;
  seen.add(base);
  for (const f of studio(base)?.features || []) for (const pid of usedIds(f)) {
    const s = sourceOf(doc, pid, pending);
    if (s && dependsOn(doc, s.studio, target, studio, pending, seen)) return true;
  }
  return false;
}

/** a copied Part Design with fit ids of its own, so that each copy keeps its own positions */
export function renamed(st) {
  let text = JSON.stringify(st);
  const ids = (st.fits || []).map(() => uid('A'));
  (st.fits || []).forEach((x, i) => { text = text.split(`"${x.id}${SEP}`).join(`"${ids[i]}${SEP}`); });
  const out = JSON.parse(text);
  (out.fits || []).forEach((x, i) => { x.id = ids[i]; });
  return out;
}

// ---- 3x4 matrices as 12 numbers, row by row
const rnd = (x, d) => { const k = 10 ** d; return Math.round(x * k) / k + 0; };
export const point = (m, p) => [0, 1, 2].map((i) => m[4 * i] * p[0] + m[4 * i + 1] * p[1] + m[4 * i + 2] * p[2] + m[4 * i + 3]);
export const turn = (m, d) => [0, 1, 2].map((i) => m[4 * i] * d[0] + m[4 * i + 1] * d[1] + m[4 * i + 2] * d[2]);
export function inverse(m) {
  const r = [m[0], m[4], m[8], 0, m[1], m[5], m[9], 0, m[2], m[6], m[10], 0], t = turn(r, [m[3], m[7], m[11]]);
  r[3] = -t[0]; r[7] = -t[1]; r[11] = -t[2];
  return r;
}
export function times(a, b) {
  const out = [];
  for (let i = 0; i < 3; i++) for (let j = 0; j < 4; j++) out.push(a[4 * i] * b[j] + a[4 * i + 1] * b[4 + j] + a[4 * i + 2] * b[8 + j] + (j === 3 ? a[4 * i + 3] : 0));
  return out;
}
/** rounded the way it is stored */
export const stored = (m) => m.map((x, i) => rnd(x, i % 4 === 3 ? 6 : 9));
export const moved = (a, b) => a.some((x, i) => Math.abs(x - b[i]) > (i % 4 === 3 ? 1e-4 : 1e-6));
export const IDENTITY = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0];

const POINTS = ['c', 'center', 'axisPt', 'a', 'b', 'm'], DIRS = ['n', 'axis'];
const is3 = (v) => Array.isArray(v) && v.length === 3;
/** a face or edge record of a rebuilt part, put where the part sits */
export function movedRecord(r, m) {
  const out = { ...r };
  for (const k of POINTS) if (is3(r[k])) out[k] = point(m, r[k]).map((x) => rnd(x, 4));
  for (const k of DIRS) if (is3(r[k])) out[k] = turn(m, r[k]).map((x) => rnd(x, 6));
  return out;
}
/** move a feature's references to one neighbour by m (it sits somewhere else now) */
export function retarget(f, pid, m) {
  for (const r of refs(f)) {
    if (r.part !== pid) continue;
    for (const k of ['c', 'p']) if (is3(r[k])) r[k] = point(m, r[k]).map((x) => rnd(x, 4));
    if (is3(r.n)) r.n = turn(m, r.n).map((x) => rnd(x, 6));
  }
}

// ---- keeping the references on their face or edge when the neighbour changes
const dist = (a, b) => Math.hypot(...a.map((x, i) => x - b[i]));
const dot = (a, b) => a.reduce((s, x, i) => s + x * b[i], 0);
const unit = (a) => { const n = Math.hypot(...a) || 1; return a.map((x) => x / n); };
const reach = (part) => { const b = part.bbox || [0, 0, 0, 0, 0, 0]; return Math.max(5, dist(b.slice(0, 3), b.slice(3))); };

/** what an edge is recognised by, in its part's own coordinates */
export function edgeSign(e) {
  if (e.kind === 'circle') return { t: e.arc ? 'arc' : 'circle', c: e.center, r: e.r, d: e.axis };
  if (e.kind === 'line' && e.a && e.b) return { t: 'line', c: e.c, d: unit(e.b.map((x, i) => x - e.a[i])) };
  return { t: 'curve', c: e.c };
}
function findEdge(part, s) {
  let best = null, bd = reach(part);
  for (const e of part.edges || []) {
    const q = edgeSign(e);
    if (q.t !== s.t || (s.d && Math.abs(dot(q.d, s.d)) < 0.99)) continue;
    const d = dist(q.c, s.c) + Math.abs((q.r || 0) - (s.r || 0));
    if (d <= bd) { best = e; bd = d; }
  }
  return best;
}

/** Put a feature's reference back on the face, edge or corner it means. part: the neighbour as it is built now; m: where it
 *  sits. True when the reference changed. */
export function followRef(r, part, m) {
  const key = r.kind === 'vertex' ? 'p' : 'c', inv = inverse(m);
  if (!is3(r[key])) return false;
  const at = point(inv, r[key]);
  let best = null, bd = reach(part);
  const look = (q) => { const d = dist(q, at); if (d < bd) { best = q; bd = d; } };
  if (r.kind === 'face') {
    const n = r.n ? turn(inv, r.n) : null;
    for (const f of part.faces || []) if (!((n && dot(f.n, n) < 0.98) || (r.planar != null && !!r.planar !== !!f.planar))) look(f.c);
  } else for (const e of part.edges || []) { if (r.kind === 'vertex') { look(e.p.slice(0, 3)); look(e.p.slice(-3)); } else look(e.c); }
  if (!best || bd < 2e-3) return false;
  r[key] = point(m, best).map((x) => rnd(x, 4));
  return true;
}

/** an edge of a neighbour at m, projected into a sketch; null for a circle that is not parallel to it */
export function flatEdge(e, m, frame) {
  const to2 = (p) => { const q = point(m, p).map((x, i) => x - frame.o[i]); return [dot(q, frame.x), dot(q, frame.y)]; };
  const { t } = edgeSign(e);
  if (t === 'line') return { line: [to2(e.a), to2(e.b)] };
  if (t === 'circle' || t === 'arc') {
    if (Math.abs(dot(unit(turn(m, e.axis)), frame.n)) < 0.999) return null;
    return t === 'circle' ? { circle: [to2(e.center), e.r] } : { arc: [to2(e.a), to2(e.b), to2(e.m), to2(e.center)] };
  }
  const pts = [];
  for (let i = 0; i < e.p.length; i += 3) pts.push(to2(e.p.slice(i, i + 3)));
  return { pts };
}

/** Put a curve that was projected from a neighbour's edge where that edge is now. Returns the ids of what moved. */
export function followCurve(sk, c, part, m, frame) {
  const e = findEdge(part, c.src.s), g = e && flatEdge(e, m, frame), out = new Set();
  if (!g) return out;
  c.src.s = edgeSign(e);
  const P = sk.points;
  const put = (id, q) => { const p = P[id]; if (p && id !== 'O' && dist([p.x, p.y], q) > 1e-4) { [p.x, p.y] = q; out.add(id); } };
  const put2 = (i, j, a, b) => {
    const p = [P[i].x, P[i].y], q = [P[j].x, P[j].y];
    if (dist(p, a) + dist(q, b) > dist(p, b) + dist(q, a) + 1e-9) [a, b] = [b, a];
    put(i, a); put(j, b);
  };
  if (c.type === 'line' && g.line) put2(c.p1, c.p2, ...g.line);
  else if (c.type === 'line' && g.pts && c.src.i != null && c.src.of === g.pts.length) { put(c.p1, g.pts[c.src.i]); put(c.p2, g.pts[c.src.i + 1]); } else if (c.type === 'circle' && g.circle) {
    put(c.c, g.circle[0]);
    if (Math.abs(c.r - g.circle[1]) > 1e-4) { c.r = g.circle[1]; out.add(c.id); }
  } else if (c.type === 'arc' && g.arc) { put(c.c, g.arc[3]); put2(c.s, c.e, g.arc[0], g.arc[1]); }
  return out;
}

/** Add a neighbour's edge to a sketch as fixed curves that follow it. False when it can't be projected. */
export function projectEdge(sk, pid, e, m, frame) {
  const g = flatEdge(e, m, frame);
  if (!g) return false;
  const pt = (q) => {
    for (const [id, p] of Object.entries(sk.points)) if (Math.abs(p.x - q[0]) + Math.abs(p.y - q[1]) < 1e-6) return id;
    const id = uid('p');
    sk.points[id] = { x: q[0], y: q[1], fixed: true };
    return id;
  };
  const src = { part: pid, s: edgeSign(e) };
  const add = (c) => sk.curves.push({ id: uid('c'), used: true, ...c });
  if (g.line) {
    const [a, b] = g.line.map(pt);
    if (a === b) return false;
    add({ type: 'line', p1: a, p2: b, src });
  } else if (g.circle) add({ type: 'circle', c: pt(g.circle[0]), r: g.circle[1], fixedR: true, src });
  else if (g.arc) {
    const [a, b, mid, c] = g.arc, ccw = (b[0] - a[0]) * (mid[1] - a[1]) - (b[1] - a[1]) * (mid[0] - a[0]) < 0;
    const s = pt(a), t = pt(b);
    add({ type: 'arc', c: pt(c), s: ccw ? s : t, e: ccw ? t : s, src });
  } else {
    const ids = g.pts.map(pt);
    for (let i = 0; i + 1 < ids.length; i++) if (ids[i] !== ids[i + 1]) add({ type: 'line', p1: ids[i], p2: ids[i + 1], src: { ...src, i, of: ids.length } });
  }
  return true;
}
