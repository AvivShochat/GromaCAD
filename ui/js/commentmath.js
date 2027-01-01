// Comments pinned to faces, edges and corners: how a pin is kept on its place when the model changes, and how the
// comments of this window and of the saved document are put together. No window, no three.js: tests/comments.test.mjs.
//
// A pin's signature is { k: 'face'|'edge'|'vertex', t: type, c: point, n?, r? }, read from the engine's face and edge
// records. Twin of the lookup in engine/comments.py.

const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

const typeOf = (k, e) => (k === 'edge' ? e.kind || 'curve' : e.planar ? 'plane' : e.surf || 'free');
export const vertexSig = (p) => ({ k: 'vertex', t: 'vertex', c: [...p] });
export function sigOf(k, e) {
  const s = { k, t: typeOf(k, e), c: e.c };
  if (k === 'face' && e.n) s.n = e.n;
  if (e.r != null) s.r = e.r;
  return s;
}

/** every signature of one kind in a part: [{ i, sig }] (i: the face or edge index; for a corner an edge it is on) */
export function sigsOf(part, k) {
  if (k === 'vertex') {
    const out = [], seen = new Set();
    (part?.edges || []).forEach((e, i) => {
      for (const p of [e.p.slice(0, 3), e.p.slice(-3)]) {
        const id = p.map((v) => Math.round(v * 1e3)).join();
        if (!seen.has(id)) { seen.add(id); out.push({ i, sig: vertexSig(p) }); }
      }
    });
    return out;
  }
  return ((k === 'edge' ? part?.edges : part?.faces) || []).map((e, i) => ({ i, sig: sigOf(k, e) })).filter((x) => x.sig.c);
}

export const same = (a, b) => a.t === b.t && dist(a.c, b.c) < 2e-3 && (!a.n || !b.n || dot(a.n, b.n) > 0.9999) && Math.abs((a.r ?? 0) - (b.r ?? 0)) < 2e-3;
// quick "is this one in the list": points in boxes of 0.01 mm
const cell = (v) => Math.floor(v / 0.01);
function finder(list) {
  const at = new Map();
  for (const x of list) { const k = x.sig.c.map(cell).join(); at.has(k) ? at.get(k).push(x.sig) : at.set(k, [x.sig]); }
  return (s) => {
    const [xs, ys, zs] = s.c.map((v) => [...new Set([cell(v - 2e-3), cell(v + 2e-3)])]);
    return xs.some((x) => ys.some((y) => zs.some((z) => at.get(`${x},${y},${z}`)?.some((q) => same(s, q)))));
  };
}
const like = (a, b) => a.t === b.t && (a.t !== 'plane' || dot(a.n, b.n) > 0.99);      // flat faces keep the way they face
const far = (a, b) => dist(a.c, b.c) + Math.abs((a.r ?? 0) - (b.r ?? 0));
const nearest = (sig, list) => list.reduce((m, x) => { const d = far(sig, x.sig); return like(sig, x.sig) && d < (m?.d ?? Infinity) ? { ...x, d } : m; }, null);

/**
 * Where a signature is now. now / before: sigsOf the part as it is and as it was when the signature was right (before: null when
 * that isn't known, e.g. the document was just opened). Returns { state, i, sig }:
 *   ok     it is still there, as it was
 *   moved  it changed (the part got thicker) and this is it now
 *   guess  it isn't there and nobody saw it change: the nearest one of its kind
 *   gone   it was removed
 */
export function locate(sig, now, before = null, wasGone = false) {
  const hit = now.find((x) => same(sig, x.sig));
  if (hit) return { state: 'ok', ...hit };
  if (wasGone) return { state: 'gone' };
  if (!before?.some((x) => same(sig, x.sig))) {
    const g = nearest(sig, now);
    return g ? { state: 'guess', i: g.i, sig: g.sig } : { state: 'gone' };
  }
  // what is new since then, against what went away since then: ours moved to a new one only if that one isn't a better match
  // for something else that went away (the floor of a deleted pocket must not become the face around it)
  const was = finder(before), is = finder(now);
  const fresh = now.filter((x) => like(sig, x.sig) && !was(x.sig)), lost = before.filter((y) => like(sig, y.sig) && !is(y.sig));
  const moved = (x) => ({ state: 'moved', i: x.i, sig: x.sig });
  if (fresh.length * lost.length > 40000) {        // a part with thousands of faces: the two must be nearest to each other
    const x = nearest(sig, fresh), y = x && nearest(x.sig, lost);
    return y && same(y.sig, sig) ? moved(x) : { state: 'gone' };
  }
  const pairs = lost.flatMap((y) => fresh.map((x) => ({ x, y, d: far(x.sig, y.sig) }))).sort((p, q) => p.d - q.d), taken = new Set();
  for (const { x, y } of pairs) {
    if (taken.has(x) || taken.has(y)) continue;
    if (same(y.sig, sig)) return moved(x);
    taken.add(x); taken.add(y);
  }
  return { state: 'gone' };
}

/** The saved document's comments with what this window changed and hasn't saved yet. dirty: ids changed here. */
export function mergeComments(saved = [], mine = [], dirty = new Map()) {
  const out = [], have = new Set();
  for (const s of saved || []) {
    have.add(s.id);
    if (!dirty.has(s.id)) { out.push(s); continue; }
    const m = (mine || []).find((x) => x.id === s.id);
    if (!m) continue;                          // deleted here
    const replies = [...(s.replies || []), ...(m.replies || []).filter((r) => !(s.replies || []).some((x) => x.id === r.id))].sort((a, b) => a.time - b.time);
    const st = (s.changed || 0) > (m.changed || 0) ? s : m, tx = (s.edited || 0) > (m.edited || 0) ? s : m;
    out.push({ ...s, ...m, status: st.status, changed: st.changed, text: tx.text, edited: tx.edited, sig: tx.sig, replies });
  }
  for (const m of mine || []) if (!have.has(m.id) && dirty.has(m.id)) out.push(m);
  // two that were written at the same moment in different places may have got the same number
  const used = new Set();
  return out.map((c) => { let n = c.n; if (used.has(n)) n = Math.max(0, ...out.map((x) => x.n || 0), ...used) + 1; used.add(n); return n === c.n ? c : { ...c, n }; });
}
