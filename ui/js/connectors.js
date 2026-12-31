// Mate connectors: where a mate sits on a part, read from the picked face or edge, and kept on that face or edge
// when the part changes size. Twin of engine/connectors.py.
//
// A connector is { inst, o, z, label, ref, surf? }: its point and Z axis in the part's coordinates, ref = the face or
// edge it came from as a geometric signature (matched to the nearest one of its kind, never by index), and for a
// tangent mate surf = what touches (see matesolver.js).
import { app, engineFeatures, resultCurrent, rollbackIndex, scheduleSave, tabById } from './state.js';
import { api } from './util.js';

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const norm = (a) => Math.sqrt(dot(a, a));
const unit = (a) => { const l = norm(a) || 1; return a.map((x) => x / l); };
const RAD = Math.PI / 180;

// the engine's face and edge records and the viewport's userData name a few fields differently
const ent = (kind, d) => ({ kind, c: d.c, n: d.n, planar: !!d.planar, axis: d.axis, axisPt: d.axisPt, surf: d.surf, r: d.r, center: d.center, inner: !!d.inner,
  angle: d.angle ?? d.cone, curve: d.curve ?? (kind === 'edge' ? d.kind : undefined), a: d.a, b: d.b });
const typeOf = (e) => (e.kind === 'edge' ? e.curve || 'curve' : e.planar ? 'plane' : e.surf || 'free');

/** { o, z, label } of a face or edge, or null where a mate can't sit */
function frameOf(e) {
  if (e.kind === 'edge') {
    if (e.curve === 'circle') return { o: e.center, z: e.axis, label: 'Circular edge' };
    if (e.curve === 'line' && e.a && e.b) return { o: e.a.map((x, i) => (x + e.b[i]) / 2), z: unit(sub(e.b, e.a)), label: 'Edge midpoint' };
    return null;
  }
  if (!e.c || !e.n) return null;
  if (e.planar) return { o: e.c, z: e.n, label: 'Face center' };
  if (e.axis && e.axisPt) {
    const t = dot(sub(e.c, e.axisPt), e.axis);
    return { o: e.axisPt.map((x, i) => x + t * e.axis[i]), z: e.axis, label: 'Cylinder axis' };
  }
  if (e.surf === 'sphere' && e.center) return { o: e.center, z: e.n, label: 'Ball center' };
  return { o: e.c, z: e.n, label: 'Face' };
}

/** the same for a tangent mate: { o, z, label, surf } (surf null: only its outline can touch), or null */
function touchOf(e) {
  if (e.kind === 'edge') {
    const f = e.curve === 'line' && frameOf(e);
    return f ? { ...f, label: 'Straight edge', surf: { t: 'cyl', r: 0 } } : null;
  }
  const f = frameOf(e);
  if (!f) return null;
  if (e.planar) return { ...f, label: 'Flat face', surf: { t: 'plane' } };
  if (e.surf === 'cylinder') return { ...f, label: 'Round face', surf: { t: 'cyl', r: e.inner ? -e.r : e.r } };
  if (e.surf === 'sphere') return { ...f, label: 'Ball face', surf: { t: 'sph', r: e.inner ? -e.r : e.r } };
  if (e.surf === 'cone') return { o: e.axisPt, z: unit(e.axis).map((x) => (dot(sub(e.c, e.axisPt), e.axis) < 0 ? -x : x)), label: 'Cone', surf: { t: 'cone', a: Math.abs(e.angle) * RAD } };
  return { ...f, surf: null };
}

const refOf = (e) => ({ k: e.kind, t: typeOf(e), c: e.kind === 'edge' ? frameOf(e).o : e.c, ...(e.kind === 'face' ? { n: e.n } : {}), ...(e.r != null ? { r: e.r } : {}) });

export function connectorFromHit(hit) {
  const d = hit?.data;
  if (!d || !d.inst || (d.kind !== 'face' && d.kind !== 'edge')) return null;
  const e = ent(d.kind, d), f = frameOf(e);
  return f && { inst: d.inst, ...f, ref: refOf(e) };
}
export function touchFromHit(hit) {
  const d = hit?.data;
  if (!d || !d.inst || (d.kind !== 'face' && d.kind !== 'edge')) return null;
  const e = ent(d.kind, d), f = touchOf(e);
  return f && { inst: d.inst, ...f, ref: refOf(e) };
}

const partOf = (as, c) => {
  const [id, sub_] = String(c?.inst ?? '').split(/\/(.*)/s);
  const inst = as.instances.find((i) => i.id === id);
  return inst && { inst, part: app.results[inst.studio]?.parts?.find((p) => p.id === (sub_ ?? inst.part)) };
};
const same = (r, e) => {
  const q = refOf(e);
  return q.t === r.t && norm(sub(q.c, r.c)) < 2e-3 && (!r.n || dot(q.n, r.n) > 0.9999) && Math.abs((q.r ?? 0) - (r.r ?? 0)) < 2e-3;
};
// the entity a signature means now: itself, else the nearest of its kind facing the same way
function find(part, r) {
  const list = (r.k === 'edge' ? part.edges : part.faces) || [];
  let best = -1, bd = Infinity;
  for (let i = 0; i < list.length; i++) {
    const e = ent(r.k, list[i]);
    if (typeOf(e) !== r.t || (r.k === 'edge' && !frameOf(e))) continue;
    if (same(r, e)) return { i, e, exact: true };
    if (r.t === 'plane' && dot(e.n, r.n) < 0.99) continue;
    const d = norm(sub(refOf(e).c, r.c)) + Math.abs((e.r ?? 0) - (r.r ?? 0));
    if (d < bd) { bd = d; best = i; }
  }
  return best < 0 ? null : { i: best, e: ent(r.k, list[best]), exact: false };
}
// connectors made before signatures were kept: recognised only while they still sit exactly on something
function guess(part, c) {
  const k = { 'Face center': 'face', 'Circular edge': 'edge', 'Edge midpoint': 'edge' }[c.label];
  for (const x of (k === 'edge' ? part.edges : k === 'face' ? part.faces : null) || []) {
    const e = ent(k, x), f = frameOf(e);
    if (f?.label === c.label && norm(sub(f.o, c.o)) < 2e-3 && dot(unit(f.z), unit(c.z)) > 0.9999) return refOf(e);
  }
  return null;
}

/** The smooth outline through the picked face, for a tangent mate: { o, z, surf, faces } or null (engine work) */
export async function fetchOutline(as, c) {
  const { inst, part } = partOf(as, c) || {};
  const hit = part && c.ref?.k === 'face' && find(part, c.ref);
  if (!hit) return null;
  const st = tabById(inst.studio);
  try {
    const r = await api('/api/outline', { features: engineFeatures(st.features), rollback: rollbackIndex(st), part: part.id, index: hit.i, c: hit.e.c });
    return r.outline || null;
  } catch { return null; }
}
/** the analytic surface (flat, round, ball) under a tangent mate's face, or null */
export function plainTouch(as, c) {
  const part = partOf(as, c)?.part, f = part && find(part, c.ref), t = f && touchOf(f.e);
  return t?.surf ? { o: t.o, z: t.z, surf: t.surf } : null;
}
export const shapeStamp = (as, c) => { const p = partOf(as, c)?.part; return p ? `${p.volume}|${(p.bbox || []).map((x) => (+x).toFixed(4)).join()}` : ''; };

/** After parts rebuilt: put every connector back on its face or edge. Only where the window shows the part as the
 *  document has it now (built without errors, not rolled back). Returns true when something moved. */
export function followConnectors() {
  let moved = false;
  const known = new Map();
  const current = (id) => { if (!known.has(id)) known.set(id, resultCurrent(id)); return known.get(id); };
  for (const as of app.doc?.tabs || []) {
    if (as.type !== 'assembly') continue;
    for (const m of as.mates || []) for (const w of ['a', 'b']) {
      const c = m[w], p = c && partOf(as, c);
      if (!p?.part || !current(p.inst.studio)) continue;
      if (!c.ref) { const r = guess(p.part, c); if (r) c.ref = r; continue; }
      const hit = find(p.part, c.ref);
      if (!hit) continue;
      if (!hit.exact) {
        const f = m.type === 'tangent' ? touchOf(hit.e) : frameOf(hit.e);
        c.ref = refOf(hit.e);
        moved = true;
        if (c.surf?.t !== 'prof' && f && f.surf !== null) {
          const flip = c.ref.t !== 'plane' && f.surf?.t !== 'cone' && dot(f.z, c.z) < 0;       // axes and edges keep their direction
          Object.assign(c, { ...f, z: flip ? f.z.map((x) => -x) : f.z });
        }
      }
      if (c.surf?.t === 'prof' && c.stamp !== shapeStamp(as, c)) {
        const stamp = c.stamp = shapeStamp(as, c), mid = m.id, aid = as.id;
        fetchOutline(as, c).then((o) => {
          const now = tabById(aid)?.mates?.find((x) => x.id === mid)?.[w];
          if (!o || now?.stamp !== stamp || JSON.stringify(now.surf) === JSON.stringify(o.surf)) return;
          Object.assign(now, { o: o.o, z: o.z, surf: o.surf });
          scheduleSave();
          app.emit('results', aid);
        });
      }
    }
  }
  if (moved) scheduleSave();
  return moved;
}
