// Something to look at while a model is being built: never the real thing, so it can't be picked, mated or measured
// (it isn't in app.results, and vp.setStandins draws it faded and out of reach of the mouse).
//   1. the model an earlier version of GromaCAD built of the same features (/api/regen/look), right away
//   2. the open Part Design as far as it is built, feature by feature (/api/regen/progress)
//   3. for the other parts of an assembly: a box about their size, worked out from their first sketches
import { app, engineFeatures, neededIds, tabById } from './state.js';
import { api } from './util.js';

const looks = new Map();        // Part Design id -> { parts: [{ id, verts, idx, norms }] }
export const progress = {};     // Part Design id -> { i, n, feature } while the engine builds it
const boxes = new WeakMap();    // its features -> { feature id: [min, max] }

const ghosts = new Map();       // Part Design id -> the edges and faces of a file that is being imported, beside what is shown
export const ghostsOf = (id) => ghosts.get(id) || [];
export const lookOf = (id) => (app.results[id] ? null : looks.get(id) || null);
export function forgetLooks() { looks.clear(); ghosts.clear(); asked.clear(); for (const k of Object.keys(progress)) delete progress[k]; }
app.on('results', (id) => { if (app.results[id]) looks.delete(id); });

// ---- what an earlier version built
const asked = new Set();
/** ask once for each Part Design the open tab still misses; one after another, next to the rebuilds */
export async function findLooks() {
  const doc = app.doc;
  for (const id of neededIds()) {
    const st = tabById(id);
    if (!st?.features?.length || app.results[id] || asked.has(id)) continue;
    asked.add(id);
    try {
      const r = await api('/api/regen/look', { features: engineFeatures(st.features), rollback: st.rollback ?? st.features.length });
      if (app.doc !== doc) return;
      if (r.parts && !app.results[id]) { looks.set(id, r); app.emit('look', id); }
    } catch { return; }          // an engine that is busy or gone: only the look is missing
  }
}

// ---- the open Part Design while it is built
const watching = {};            // Part Design id -> its newest watchBuild
/** follow a rebuild until done() is called. grow: also show the parts so far */
export function watchBuild(id, key, grow, features) {
  let on = true, rev = 0, i0 = null;
  const me = watching[id] = {};
  const ask = async () => {
    if (!on) return;
    try {
      const p = await api(`/api/regen/progress?key=${encodeURIComponent(key)}&rev=${rev}`);
      if (!on) return;
      if (p.n || p.waiting || p.i != null) { if (p.n && i0 == null) i0 = p.i; progress[id] = { ...p, parts: null, key, i0: i0 || 0, features }; } else delete progress[id];
      if (p.parts && !(grow && !app.results[id])) {
        rev = p.rev;
        ghosts.set(id, p.fresh ? p.parts : [...ghostsOf(id), ...p.parts]);
        app.emit('ghost', id);
      } else if (p.parts) { rev = p.rev; looks.set(id, { parts: p.fresh ? p.parts : [...(looks.get(id)?.parts || []), ...p.parts] }); app.emit('look', id); }
    } catch (e) { if (!/fetch|engine/i.test(e.message)) console.error(e); }      // the rebuild itself reports a lost engine
    if (on) setTimeout(ask, 250);
  };
  setTimeout(ask, 300);
  // replaced by a newer rebuild: what is shown stays until that one has something
  return () => { on = false; if (watching[id] === me && ghosts.delete(id)) app.emit('ghost', id); if (progress[id]?.key === key) delete progress[id]; };
}

// ---- boxes
const AXES = { Top: [[1, 0, 0], [0, 1, 0], [0, 0, 1]], Front: [[1, 0, 0], [0, 0, 1], [0, -1, 0]], Right: [[0, 1, 0], [0, 0, 1], [1, 0, 0]] };
const at = (o, ...p) => [0, 1, 2].map((k) => o[k] + p.reduce((s, [v, t]) => s + v[k] * t, 0));

/** the rough size of each part a Part Design makes: { feature id: [min, max] }. Only sketches on the main planes and
 *  planes offset from them, extruded or lofted; anything else has no box. */
export function roughBoxes(features) {
  if (boxes.has(features)) return boxes.get(features);
  const frames = {}, sketches = {}, out = {};
  const frame = (ref) => { const n = typeof ref === 'string' ? ref : ref?.name || ref?.id; return frames[n] || (AXES[n] ? { o: [0, 0, 0], a: AXES[n] } : null); };
  const grow = (box, p) => { for (let k = 0; k < 3; k++) { box[0][k] = Math.min(box[0][k], p[k]); box[1][k] = Math.max(box[1][k], p[k]); } };
  let last = null;
  for (const f of engineFeatures(features)) {
    if (f.suppressed) continue;
    if (f.type === 'plane' && (f.planeType || 'offset') === 'offset') {
      const b = frame(f.ref), d = +f.offset * (f.flip ? -1 : 1);
      if (b && Number.isFinite(d)) frames[f.id] = { o: at(b.o, [b.a[2], d]), a: b.a };
    } else if (f.type === 'sketch') {
      const fr = frame(f.plane), r = [Infinity, Infinity, -Infinity, -Infinity];
      const add = (x, y, m = 0) => { r[0] = Math.min(r[0], x - m); r[1] = Math.min(r[1], y - m); r[2] = Math.max(r[2], x + m); r[3] = Math.max(r[3], y + m); };
      for (const e of f.entities || []) {
        if (e.construction) continue;
        for (const v of Object.values(e)) for (const p of Array.isArray(v?.[0]) ? v : [v]) if (Array.isArray(p) && p.length === 2 && p.every(Number.isFinite)) add(p[0], p[1], p === e.c && +e.r ? +e.r : 0);
      }
      if (fr && r[0] <= r[2]) sketches[f.id] = [[r[0], r[1]], [r[2], r[1]], [r[2], r[3]], [r[0], r[3]]].map(([x, y]) => at(fr.o, [fr.a[0], x], [fr.a[1], y])).map((p) => ({ p, n: fr.a[2] }));
    } else if ((f.type === 'extrude' || f.type === 'loft') && (f.op === 'new' || f.op === 'add')) {
      const used = [...new Set((f.regions || f.profiles || []).map((q) => q?.sketch))].map((s) => sketches[s]).filter(Boolean);
      if (!used.length) continue;
      const box = f.op === 'add' && last ? out[last] : (out[last = f.id] = [[Infinity, Infinity, Infinity], [-Infinity, -Infinity, -Infinity]]);
      const d = f.type === 'loft' ? 0 : Math.min(+f.depth || 0, 1e4) * (f.flip ? -1 : 1), back = f.endType === 'symmetric' ? -d / 2 : 0;
      for (const { p, n } of used.flat()) { grow(box, at(p, [n, back])); grow(box, at(p, [n, d + back])); }
    }
  }
  boxes.set(features, out);
  return out;
}

/** what to draw for an instance that isn't built yet: [{ data }] (an older model) or [{ box }]; empty when nothing is known */
export function standinsFor(inst) {
  const st = tabById(inst.studio);
  if (!st?.features || app.results[inst.studio]) return [];
  const mine = (id) => (inst.whole ? !st.hidden?.[id] : id === inst.part);
  const old = (looks.get(inst.studio)?.parts || []).filter((p) => mine(p.id));
  if (old.length) return old.map((data) => ({ data }));
  const all = roughBoxes(st.features);
  return Object.keys(all).filter((f) => inst.whole || f === String(inst.part || '').split('.')[0]).map((f) => ({ box: all[f] }));
}
