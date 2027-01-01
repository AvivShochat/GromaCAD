// Edit in place: a Part Design is edited while the rest of an assembly stays in view around it, and its features can refer
// to the faces, edges and corners of those neighbours (fitmath.js and engine/incontext.py say how that is stored and built).
//
// The neighbours stand where they were when the part was fitted to them. Moving the assembly afterwards never changes the
// part; the panel says that something moved and "Update positions" takes the new places. Changes to a neighbour's shape are
// followed by themselves (followFits).
//
// app.inPlace = { asm, inst, tab, fit, hide } while a part is edited in place. The fit is written to the Part Design with the
// first feature that uses it (keepFit, called by commit).
import * as THREE from 'three';
import { activeTab, app, baseId, commit, partName, regenStudio, resultCurrent, scheduleSave, tabById } from './state.js';
import { flatInstances, nodeOf, solveAssembly } from './assembly.js';
import { activeDialog } from './dialogs.js';
import { dependsOn, followCurve, followRef, IDENTITY, inverse, isAround, moved, movedRecord, projectEdge, refs, retarget, SEP, sourceOf, splitRef, stored, times, usedEdges, usedIds } from './fitmath.js';
import { solve } from './solver.js';
import { standinsFor } from './standins.js';
import { clone, el, ico, toast, uid } from './util.js';
import { vp } from './viewport.js';

const rowsOf = (M) => { const e = M.elements; return [e[0], e[4], e[8], e[12], e[1], e[5], e[9], e[13], e[2], e[6], e[10], e[14]]; };
const matrixOf = (m) => new THREE.Matrix4().set(...m, 0, 0, 0, 1);
const pending = () => app.inPlace?.fit || null;

// ------------------------------------------------------------ where everything is
/** every other part of the assembly as it stands now, seen from one instance: { flat instance id: 12 numbers } */
function posesNow(as, inst) {
  const { mats } = solveAssembly(as), base = mats.get(inst);
  if (!base) return {};
  const inv = inverse(rowsOf(base)), out = {};
  for (const i of flatInstances(as)) {
    const M = nodeOf(i.id) !== inst && (mats.get(i.id) || mats.get(nodeOf(i.id)));
    if (M) out[i.id] = stored(times(inv, rowsOf(M)));
  }
  return out;
}

/** the neighbours a Part Design's features use, for one fit: [flat instance ids] */
const usedOf = (st, fid) => [...new Set((st.features || []).flatMap((f) => [...usedIds(f)]))].map(splitRef).filter((x) => x[0] === fid).map((x) => x[1]);

const staleMemo = new Map();
/** the neighbours a part is fitted to that sit elsewhere now */
export function staleParts(st, fit) {
  const as = tabById(fit.asm), used = usedOf(st, fit.id);
  if (!as || !used.length || !as.instances.some((i) => i.id === fit.inst)) return [];
  const key = `${st.id}|${fit.id}`, sig = JSON.stringify([as.instances, as.mates, as.relations, fit.poses, used]), hit = staleMemo.get(key);
  if (hit?.sig === sig) return hit.list;
  const now = posesNow(as, fit.inst), list = used.filter((k) => now[k] && fit.poses[k] && moved(now[k], fit.poses[k]));
  staleMemo.set(key, { sig, list });
  return list;
}

// ------------------------------------------------------------ in and out
const turnCamera = (M) => {
  const q = new THREE.Quaternion().setFromRotationMatrix(M);
  vp.target.applyMatrix4(M);
  vp.placeCamera(q.multiply(vp.camera.quaternion));
};

/** can this instance be edited in place? (the parts of a Part Design can; Library models can't) */
export const canEditInPlace = (inst) => tabById(baseId(inst?.studio))?.type === 'partStudio';

export function startInPlace(as, instId) {
  const inst = as.instances.find((i) => i.id === instId), st = inst && tabById(baseId(inst.studio));
  if (!canEditInPlace(inst)) { toast('Only parts of a Part Design can be edited in place', 4000); return; }
  if (inst.suppressed) { toast(`${inst.name} is suppressed`); return; }
  const M = app.activeTabId === as.id && solveAssembly(as).mats.get(inst.id);      // the view stays as it is
  app.asmPreview = null;
  app.switchTab(st.id, { keepView: true, before: () => {
    const had = (st.fits || []).find((f) => f.asm === as.id && f.inst === inst.id), now = posesNow(as, inst.id);
    const fit = had ? clone(had) : { id: uid('A'), asm: as.id, inst: inst.id, poses: now, parts: {} };
    // nothing depends on the old places yet: show the neighbours where they are
    if (had && !usedOf(st, had.id).length) fit.poses = now;
    fit.poses = { ...now, ...fit.poses };
    app.inPlace = { asm: as.id, inst: inst.id, tab: st.id, fit, hide: false };
    if (M) turnCamera(M.clone().invert());
  } });
}

/** back to the assembly, with the same view of the part */
export function stopInPlace() {
  const p = app.inPlace, as = p && tabById(p.asm);
  if (!p) return;
  if (!as) { app.inPlace = null; app.emit('doc'); return; }
  app.switchTab(as.id, { keepView: true, before: () => {
    const M = solveAssembly(as).mats.get(p.inst);
    if (M) turnCamera(M);
  } });
}

/** the place a Part Design is being edited in, when it is the open tab */
export const inPlaceOf = (st) => (app.inPlace && st?.id === app.inPlace.tab && app.activeTabId === st.id ? app.inPlace : null);

/** keep the open fit in step with the document: an AI agent or Undo may have changed it, parts may have been inserted */
function syncFit() {
  const p = app.inPlace;
  if (!p) return;
  const st = tabById(p.tab), as = tabById(p.asm);
  if (app.activeTabId !== p.tab || !st || !as?.instances.some((i) => i.id === p.inst)) { app.inPlace = null; return; }
  const had = (st.fits || []).find((f) => f.asm === p.asm && f.inst === p.inst);
  p.fit = had ? { ...clone(had), poses: { ...posesNow(as, p.inst), ...p.fit.poses, ...had.poses } } : { ...p.fit, poses: { ...posesNow(as, p.inst), ...p.fit.poses } };
}

/** part of every commit: the fit goes into the Part Design as soon as a feature uses it */
function keepFit() {
  const p = app.inPlace, st = p && tabById(p.tab);
  if (!st?.features) return;
  const used = usedOf(st, p.fit.id);
  if (!used.length) return;
  const fits = (st.fits ||= []), i = fits.findIndex((f) => f.id === p.fit.id), fit = clone(p.fit);
  fit.parts = { ...(i >= 0 ? fits[i].parts : {}) };
  for (const k of used) { const s = sourceOf(app.doc, p.fit.id + SEP + k, fit); if (s) fit.parts[k] = { studio: s.studio, part: s.part, name: s.name }; }
  if (i >= 0) fits[i] = fit; else fits.push(fit);
}

/** refit a part to where its neighbours are now */
export function updatePositions(st, fit) {
  const as = tabById(fit.asm), now = as && posesNow(as, fit.inst);
  if (!now) return;
  commit(() => {
    const s = tabById(st.id), f = (s.fits || []).find((x) => x.id === fit.id);
    if (!f) return;
    for (const [k, m] of Object.entries(now)) {
      const old = f.poses[k];
      if (old && moved(old, m)) for (const feat of s.features) retarget(feat, f.id + SEP + k, times(m, inverse(old)));
    }
    f.poses = { ...f.poses, ...now };
    if (app.inPlace?.fit.id === f.id) app.inPlace.fit = clone(f);
  });
  followFits();
  toast('The part fits the new positions');
}

// ------------------------------------------------------------ the neighbours in the view
/** what vp.setAround draws for the open Part Design, and which of its own parts sit elsewhere in the assembly */
export function aroundView(t) {
  const p = inPlaceOf(t), as = p && tabById(p.asm), list = [], standins = [], elsewhere = {};
  if (!as) return { list, standins, elsewhere };
  const here = new Set(), away = new Set();
  const own = as.instances.find((i) => i.id === p.inst);
  if (own && !own.whole) here.add(own.part);
  for (const i of flatInstances(as)) {
    if (nodeOf(i.id) === p.inst) { if (own.whole) here.add(i.part); continue; }
    const m = p.fit.poses[i.id];
    if (!m) continue;
    const mine = baseId(i.studio) === t.id;
    if (mine && !moved(m, IDENTITY)) { here.add(i.part); continue; }      // the model itself shows it
    if (mine) away.add(i.part);
    if (i.hidden || p.hide) continue;
    const data = app.results[i.studio]?.parts?.find((x) => x.id === i.part), id = p.fit.id + SEP + i.id, M = matrixOf(m);
    if (data) list.push({ id, data, m: M, color: tabById(i.studio)?.partColors?.[i.part], studio: i.studio, part: i.part });
    else if (!app.results[i.studio]) for (const s of standinsFor(i)) standins.push({ ...s, id: `${id}/${s.data?.id}`, m: M });
  }
  for (const pid of away) if (!here.has(pid)) elsewhere[pid] = true;
  return { list, standins, elsewhere };
}

/** a neighbour as its own Part Design built it, and where it sits: { part, m } or null */
function neighbour(pid) {
  const s = app.doc && sourceOf(app.doc, pid, pending()), part = s && app.results[s.studio]?.parts?.find((x) => x.id === s.part);
  return part ? { part, m: s.m, studio: s.studio } : null;
}
let movedParts = new WeakMap();
/** the same with its faces and edges in the coordinates of the Part Design that is edited (like a part of a result) */
export function aroundPart(pid) {
  if (!isAround(pid)) return null;
  const n = neighbour(pid);
  if (!n) return null;
  const hit = movedParts.get(n.part);
  if (hit?.m === n.m.join() && hit.out.id === pid) return hit.out;
  const out = { id: pid, faces: (n.part.faces || []).map((f) => movedRecord(f, n.m)), edges: (n.part.edges || []).map((e) => movedRecord(e, n.m)) };
  movedParts.set(n.part, { m: n.m.join(), out });
  return out;
}

// ------------------------------------------------------------ what may refer to a neighbour
// fields that only look at a face, edge or point. Everything else would change the neighbour.
const FIELDS = {
  sketch: ['planeRef'], extrude: ['regions', 'direction', 'endRef', 'endRef2'], plane: ['ref', 'ref2', 'point', 'line', 'points'],
  mirror: ['plane'], linearPattern: ['direction', 'direction2'], circularPattern: ['axis'], curvePattern: ['path'], sketchPattern: ['from'],
  fillPattern: ['area'], transform: ['direction', 'axis'], draft: ['neutral'], hole: ['locations'], helix: ['base'], curvePoints: ['points', 'startDir', 'endDir'],
  projectCurve: ['curves', 'faces', 'direction'], intersectCurve: ['a', 'b'], sweep: ['regions', 'path'], loft: ['profiles', 'guides'], split: ['tool'],
  trimSurface: ['tool'], thicken: ['surfaces'], offsetSurface: ['surfaces'], fillSurface: ['edges'], moveFace: ['direction', 'axis'],
};
export const takesAround = (type, key) => !!FIELDS[type]?.includes(key);

/** why this neighbour can't be used at all, or null */
export function whyNot(pid, st = activeTab()) {
  const s = sourceOf(app.doc, pid, pending());
  if (!s) return 'That part is no longer in the assembly';
  if (baseId(s.studio) === st.id) return `${s.name} is made in this same Part Design, so it can't be fitted to itself`;
  if (dependsOn(app.doc, s.studio, st.id, tabById, pending())) return `${s.name} is fitted to this part already. Two parts can't follow each other`;
  return null;
}

/** Use in a sketch: project the edge of a neighbour that was clicked. Returns an error to show, or null. */
export function useAroundEdge(sk, d, frame) {
  const why = whyNot(d.part), n = !why && neighbour(d.part), e = n && n.part.edges[d.edgeIndex];
  if (why || !e) return why || 'That part is being built again. Try once more in a moment';
  return projectEdge(sk, d.part, e, n.m, frame) ? null : 'That circle is not parallel to the sketch plane';
}

// ------------------------------------------------------------ following the shape of the neighbours
/** After a rebuild: references go back on their face or edge, and edges projected into sketches move with theirs. Only from
 *  parts that are shown as the document has them now. Returns true when something changed. */
export function followFits() {
  let any = false;
  const known = new Map();
  const ready = (pid) => {
    const n = neighbour(pid);
    if (!n) return null;
    if (!known.has(n.studio)) known.set(n.studio, resultCurrent(n.studio));
    return known.get(n.studio) ? n : null;
  };
  for (const st of app.doc?.tabs || []) {
    if (!st.fits?.length || !st.features) continue;
    const open = activeDialog()?.studio?.id === st.id ? activeDialog().f.id : null;      // the dialog has its own copy
    let changed = false;
    for (const f of st.features) {
      if (f.suppressed || f.id === open) continue;
      for (const r of refs(f)) { const n = ready(r.part); if (n && followRef(r, n.part, n.m)) changed = true; }
    }
    // the sketches' planes are right only once the features before them are
    if (!changed) for (const f of st.features) {
      const used = f.suppressed || f.id === open ? [] : usedEdges(f), frame = used.length && app.results[st.id]?.sketches?.find((s) => s.id === f.id)?.frame;
      if (!frame) continue;
      const sk = clone(f.sketch), ids = new Set();
      for (const c of usedEdges({ type: 'sketch', sketch: sk })) { const n = ready(c.src.part); if (n) for (const x of followCurve(sk, c, n.part, n.m, frame)) ids.add(x); }
      if (!ids.size) continue;
      if (sk.cons?.length) solve(sk);
      f.sketch = sk;
      changed = true;
    }
    if (changed) { any = true; regenStudio(st); }
  }
  if (any) scheduleSave();
  return any;
}

// ------------------------------------------------------------ in the panel
const button = (label, title, onclick, primary) => el('button', { class: 'btn' + (primary ? ' primary' : ''), title, onclick }, label);

/** above the feature list: the way back to the assembly, and what the part is fitted to */
export function fitBanner(t) {
  const here = inPlaceOf(t), out = [];
  if (here) {
    const as = tabById(here.asm), inst = as?.instances.find((i) => i.id === here.inst);
    out.push(el('div', { class: 'lib-banner inplace' }, el('span', {}, ico('inPlace'), ' ', el('b', {}, inst?.name || ''), ` in ${as?.name || ''}`),
      el('span', { class: 'inplace-btns' },
        button(here.hide ? 'Show others' : 'Hide others', 'The other parts of the assembly', () => { here.hide = !here.hide; app.emit('doc'); }),
        button('Done', 'Back to the assembly', () => { activeDialog()?.cancel(); stopInPlace(); }, true))));
  }
  for (const fit of t.fits || []) {
    const used = usedOf(t, fit.id);
    if (!used.length || (here && here.fit.id !== fit.id)) continue;
    const as = tabById(fit.asm), names = [...new Set(used.map((k) => partName(t, fit.id + SEP + k)))], stale = staleParts(t, fit);
    const canOpen = !here && as?.instances.some((i) => i.id === fit.inst);
    out.push(el('div', { class: 'fit-row' }, el('span', { title: names.join(', ') }, `Fitted to ${names.slice(0, 3).join(', ')}${names.length > 3 ? ` and ${names.length - 3} more` : ''}`),
      canOpen ? button('Edit in place', `Open it inside ${as.name}`, () => startInPlace(as, fit.inst)) : null));
    if (stale.length) out.push(el('div', { class: 'fit-row moved' },
      el('span', {}, `${stale.length === 1 ? `${partName(t, fit.id + SEP + stale[0])} has` : `${stale.length} of them have`} moved in the assembly since. The part kept its shape.`),
      button('Update positions', 'Fit the part to where they are now', () => updatePositions(t, fit))));
  }
  return out;
}

export function initFits() {
  app.keepFit = keepFit;
  app.on('doc', syncFit);
  app.on('tab', syncFit);
  app.on('newdoc', () => { app.inPlace = null; staleMemo.clear(); movedParts = new WeakMap(); });
  // which parts the mouse reaches first: a field or tool that takes a neighbour takes what is in front; else the part itself
  vp.aroundFirst = () => {
    const d = activeDialog();
    if (!d) return false;
    if (d.f.editing) return true;
    return !!d.activeField && takesAround(d.f.type, d.activeField.key);
  };
}
export { isAround };
