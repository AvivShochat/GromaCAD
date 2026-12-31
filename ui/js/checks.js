// Check design: overlapping parts in a Part Design, interfering instances in an Assembly, failed features,
// bad geometry and mate mistakes (engine/analysis.py does the geometry).
// For people the result is a panel beside the model: every overlap is drawn as a red volume in the viewport
// (seen through the parts), and clicking a finding zooms to it, selects the parts and fades everything else.
// Agents get the same findings as plain flags from the check_design tool; nothing here changes those.
// It only ever runs when somebody asks for it: with many parts it can take a while.
// When something can move (joints in a Part Design, revolute / slider mates, whole instances with joints), a second
// pass moves each of them through its range (engine/motion.py) and lists the parts that collide on the way;
// clicking one of those shows the mechanism in the pose where they overlap most.
import * as THREE from 'three';
import { activeTab, app, engineFeatures, partName, rollbackIndex, tabById } from './state.js';
import { api, el, toast } from './util.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { canMoveMate, dofPut, flatInstances, liveJoints, mateDofs, nodeOf, solveAssembly, studioPoseMats } from './assembly.js';

const SEV = { error: '⛔', warning: '⚠', info: 'ℹ' };
const RED = 0xe0362c, RED_DARK = 0xa3140c;
const MOTION_CODES = new Set(['motion_collision', 'motion_unbounded', 'motion_incomplete', 'motion_errors']);

let cur = null;   // { tab, flags, meshes, sig, stale, focus, group, root, list, faded, motion: {state, motions, meshes, seconds} }

// opts.motions: check this motion instead of each joint on its own (the Animate panel's set-up:
// [{ label, drivers: [{ key, from, to }] }])
export async function runCheck(t, opts = {}) {
  if (!t) return;
  toast('Checking…', 30000);
  let flags = [], meshes = [];
  try {
    ({ flags, meshes } = t.type === 'assembly' ? await checkAssembly(t) : await checkStudio(t));
  } catch (e) { toast('Check failed: ' + e.message, 4000); return; }
  const moving = canMove(t);
  toast(flags.length ? `${flags.length} finding${flags.length > 1 ? 's' : ''}` : moving ? 'No problems at rest' : 'No problems found', 1500);
  app.checkFlags = { tab: t.id, flags };
  closeCheck();
  if (activeTab()?.id !== t.id) return;
  const mine = cur = { tab: t.id, flags, meshes, sig: signature(t), stale: false, focus: null, group: null, root: null, faded: [],
    motion: moving ? { state: 'running', motions: opts.motions || null, meshes: [] } : null };
  drawVolumes();
  renderPanel();
  if (moving) runMotion(t, mine);
}

// ------------------------------------------------------------ motion: collisions while joints and mates move
function canMove(t) {
  if (t.type === 'assembly') {
    return (t.mates || []).some((m) => !m.suppressed && canMoveMate(m)) ||
      t.instances.some((i) => i.whole && !i.suppressed && liveJoints(tabById(i.studio)).length);
  }
  return liveJoints(t).length > 0;
}

function motionRequest(t, motions) {
  if (t.type === 'assembly') {
    const bodies = flatInstances(t).filter((i) => !i.suppressed && tabById(i.studio)).map((i) => ({
      id: i.id, name: i.name, part: i.part, features: engineFeatures(tabById(i.studio).features) }));
    const studios = [...new Set(t.instances.filter((i) => i.whole).map((i) => i.studio))].filter((sid) => tabById(sid))
      .map((sid) => { const s = tabById(sid); return { id: sid, features: s.features, joints: s.joints || [] }; });
    return { bodies, studios, asm: { instances: t.instances, mates: t.mates || [], relations: t.relations || [] }, motions, meshes: true };
  }
  const res = app.results[t.id];
  const partNames = Object.fromEntries((res?.parts || []).map((p) => [p.id, partName(t, p.id, res)]));
  return { features: engineFeatures(t.features), rollback: rollbackIndex(t), partNames,
    studio: { id: t.id, features: t.features, joints: t.joints || [] }, motions, meshes: true };
}

async function runMotion(t, mine) {
  let r;
  try {
    r = await api('/api/check/motion', motionRequest(t, mine.motion.motions));
  } catch (e) {
    if (cur !== mine) return;
    mine.motion.state = 'failed';
    mine.motion.error = e.message;
    renderList();
    return;
  }
  if (cur !== mine) return;        // closed or checked again meanwhile
  const nodes = (f) => t.type === 'assembly' ? [...new Set([f.a, f.b].filter(Boolean).map(nodeOf))] : [f.a, f.b].filter(Boolean);
  // a collision through the whole motion between parts already listed as overlapping says nothing new
  const still = new Set(mine.flags.filter((f) => f.code === 'overlap').map((f) => [f.a, f.b].sort().join('|')));
  const fresh = (r.flags || []).filter((f) => !(f.whole_range && still.has([f.a, f.b].sort().join('|'))));
  mine.flags = [...mine.flags.filter((f) => !MOTION_CODES.has(f.code)), ...fresh.map((f) => ({ ...f, insts: nodes(f) }))];
  mine.motion.state = 'done';
  mine.motion.meshes = r.overlaps || [];
  mine.motion.seconds = (r.stats || []).reduce((s, x) => s + (x.seconds || 0), 0);
  mine.motion.count = (r.stats || []).length;
  app.checkFlags = { tab: t.id, flags: mine.flags };
  const n = mine.flags.filter((f) => f.code === 'motion_collision').length;
  toast(n ? `${n} collision${n > 1 ? 's' : ''} while moving` : 'No collisions while moving', 1800);
  if (cur.group) { vp.clearGroup(cur.group); vp.scene.remove(cur.group); }
  drawVolumes();
  renderList();
}

// joint / mate values of a motion finding's worst pose: [[driver key, value]]
function worstValues(f) {
  if (f.motion_key === 'anim') {
    const m = cur?.motion?.motions?.[0];
    return (m?.drivers || []).map((d) => [d.key, d.from + (d.to - d.from) * f.worst_t]);
  }
  return [[f.motion_key, f.worst]];
}

// display matrices with the mechanism in a finding's worst pose (nothing in the document changes)
function poseMats(t, f) {
  const vals = worstValues(f);
  if (t.type === 'assembly') {
    const as = { ...t, mates: (t.mates || []).map((m) => ({ ...m })), instances: t.instances.map((i) => ({ ...i, joints: { ...(i.joints || {}) } })) };
    for (const [key, v] of vals) {
      const [kind, a, b] = key.split('|');
      if (kind === 'M') { const m = as.mates.find((x) => x.id === a); if (m) { if (b) m.dofs = { ...(m.dofs || {}) }; dofPut(m, b || mateDofs(m)[0]?.[0], v); } }
      else { const i = as.instances.find((x) => x.id === a); if (i) i.joints[b] = v; }
    }
    return solveAssembly(as).mats;
  }
  return studioPoseMats(t, app.results[t.id]?.parts, Object.fromEntries(vals.map(([key, v]) => [key.split('|')[1], v])));
}

function showPose(f) {
  const t = tabById(cur?.tab);
  if (!t) return;
  const posed = f?.code === 'motion_collision';
  if (t.type === 'assembly') vp.moveAssembly(posed ? poseMats(t, f) : (app.asmMats || solveAssembly(t).mats));
  else vp.moveParts(posed ? poseMats(t, f) : studioPoseMats(t, app.results[t.id]?.parts));
  cur.posed = posed;
}

async function checkStudio(st) {
  const res = app.results[st.id];
  const partNames = Object.fromEntries((res?.parts || []).map((p) => [p.id, partName(st, p.id, res)]));
  const featureNames = Object.fromEntries(st.features.map((f) => [f.id, f.name]));
  const r = await api('/api/check', { features: engineFeatures(st.features), rollback: rollbackIndex(st), partNames, featureNames, meshes: true });
  return { flags: r.flags || [], meshes: r.overlaps || [] };
}

async function checkAssembly(as) {
  const flags = [];
  const fixed = as.instances.filter((i) => i.fixed);
  if (fixed.length > 1) flags.push({ severity: 'warning', code: 'several_fixed', message: `${fixed.length} instances are fixed (${fixed.map((i) => i.name).join(', ')}). Fix only one and mate the rest.`, insts: fixed.map((i) => i.id) });
  const mated = new Set();
  for (const m of as.mates || []) if (!m.suppressed) { mated.add(nodeOf(m.a?.inst)); mated.add(nodeOf(m.b?.inst)); }
  for (const i of as.instances) {
    if (!i.fixed && !mated.has(i.id)) flags.push({ severity: 'info', code: 'floating', message: `${i.name} is neither fixed nor mated`, insts: [i.id] });
    if (!tabById(i.studio)) flags.push({ severity: 'error', code: 'missing_source', message: `${i.name}: its Part Design or Library model was deleted`, insts: [i.id] });
  }
  const bodies = flatInstances(as).filter((i) => !i.suppressed && tabById(i.studio)).map((i) => ({
    id: i.id, name: i.name, part: i.part, features: engineFeatures(tabById(i.studio).features),
    matrix: app.asmMats?.get?.(i.id)?.elements ? Array.from(app.asmMats.get(i.id).elements) : null,
  }));
  const r = await api('/api/check', { bodies, meshes: true });
  for (const f of r.flags || []) flags.push({ ...f, insts: [...new Set([f.a, f.b].filter(Boolean).map(nodeOf))] });
  return { flags, meshes: r.overlaps || [] };
}

// What the check depends on, to notice when the model has changed since.
function signature(t) {
  if (t.type === 'assembly') {
    const mats = flatInstances(t).map((i) => app.asmMats?.get?.(i.id)?.elements ? Array.from(app.asmMats.get(i.id).elements).map((v) => +v.toFixed(4)) : i.placement);
    return JSON.stringify([t.instances.map((i) => [i.id, i.part, i.suppressed, i.joints, tabById(i.studio)?.features, tabById(i.studio)?.joints]), t.mates, mats]);
  }
  return JSON.stringify([t.features, rollbackIndex(t)]);
}

export function closeCheck() {
  if (!cur) return;
  if (cur.posed) showPose(null);
  unfade();
  if (cur.group) { vp.clearGroup(cur.group); vp.scene.remove(cur.group); }
  cur.root?.remove();
  cur = null;
  vp.requestRender();
}

// ------------------------------------------------------------ viewport: red overlap volumes
function drawVolumes() {
  const g = new THREE.Group();
  g.name = 'checkOverlaps';
  const clip = vp.clipList ? vp.clipList() : [];
  for (const m of [...cur.meshes, ...(cur.motion?.meshes || [])]) {
    if (!m.verts?.length) continue;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(m.verts), 3));
    geo.setIndex(m.idx);
    geo.computeVertexNormals();
    // drawn on top of everything (an overlap is always inside the parts), so it shows through them like an x-ray
    const fill = new THREE.Mesh(geo, new THREE.MeshPhongMaterial({ color: RED, emissive: 0x5a0000, shininess: 10, transparent: true, opacity: 0.62,
      depthTest: false, depthWrite: false, side: THREE.DoubleSide, clippingPlanes: clip }));
    fill.renderOrder = 20;
    const lines = new THREE.LineSegments(new THREE.EdgesGeometry(geo, 25), new THREE.LineBasicMaterial({ color: RED_DARK, transparent: true,
      depthTest: false, clippingPlanes: clip }));
    lines.renderOrder = 21;
    const vol = new THREE.Group();
    vol.add(fill, lines);
    // a collision while moving sits where the parts are in its worst pose: drawn only while that pose is shown
    vol.userData = m.motion_key
      ? { flag: cur.flags.find((f) => f.code === 'motion_collision' && f.a === m.a && f.b === m.b && f.motion_key === m.motion_key), motion: true }
      : { flag: cur.flags.find((f) => f.code === 'overlap' && f.a === m.a && f.b === m.b) };
    g.add(vol);
  }
  cur.group = g;
  vp.scene.add(g);
  paintVolumes();
}

function paintVolumes(hover = null) {
  if (!cur?.group) return;
  const on = hover || cur.focus;
  for (const vol of cur.group.children) {
    if (vol.userData.motion) {
      vol.visible = !!cur.posed && cur.focus === vol.userData.flag;
      if (!vol.visible) continue;
    } else vol.visible = !cur.posed;         // the parts are elsewhere while a moving pose is shown
    const active = !on || on === vol.userData.flag;
    const [fill, lines] = vol.children;
    fill.material.opacity = cur.stale ? 0.15 : active ? (on ? 0.8 : 0.62) : 0.14;
    lines.material.opacity = cur.stale ? 0.2 : active ? 1 : 0.2;
  }
  vp.requestRender();
}

// ------------------------------------------------------------ viewport: focus on one finding
const groupsOf = () => [...vp.parts.children, ...vp.asm.children];
const idOf = (g) => g.userData.inst || g.userData.part;
const idsOf = (f) => (f.insts || [f.a, f.b, f.part]).filter(Boolean);

function fade(keep) {
  unfade();
  // the parts involved stay solid-looking but see-through (the red volume is inside them); everything else nearly vanishes
  for (const g of groupsOf()) {
    const mine = keep.has(idOf(g));
    g.traverse((o) => {
      const m = o.material;
      if (!m || o.userData.checkFade) return;
      o.userData.checkFade = { transparent: m.transparent, opacity: m.opacity, depthWrite: m.depthWrite };
      m.transparent = true; m.opacity = mine ? (o.isMesh ? 0.45 : 0.9) : (o.isMesh ? 0.08 : 0.15); m.depthWrite = false; m.needsUpdate = true;
      cur.faded.push(o);
    });
  }
  vp.requestRender();
}

function unfade() {
  if (!cur) return;
  for (const o of cur.faded) {
    const s = o.userData.checkFade;
    if (s && o.material) { Object.assign(o.material, s); o.material.needsUpdate = true; }
    delete o.userData.checkFade;
  }
  cur.faded = [];
  vp.requestRender();
}

function focusFlag(f) {
  const t = tabById(cur.tab);
  if (!t) return;
  if (cur.focus === f) {                       // second click: back to all (and back to the pose as modelled)
    cur.focus = null;
    if (cur.posed) showPose(null);
    unfade(); paintVolumes(); renderList(); return;
  }
  cur.focus = f;
  if (f.code === 'motion_collision' || cur.posed) showPose(f);
  const ids = idsOf(f);
  if (t.type === 'assembly') {
    app.selection = ids.map((id) => ({ kind: 'instance', inst: id, key: 'I|' + id, label: t.instances.find((i) => i.id === id)?.name }));
  } else if (f.feature) {
    app.selection = [{ kind: 'feature', id: f.feature, key: 'F|' + f.feature, label: f.feature_name || f.feature }];
  } else {
    app.selection = ids.map((id) => ({ kind: 'part', part: id, key: 'P|' + id, label: partName(t, id) }));
  }
  app.emit('selection');
  // parts of a whole instance are drawn on their own: keep the exact bodies as well as their instances
  if (ids.length) fade(new Set([...ids, f.a, f.b].filter(Boolean))); else unfade();
  paintVolumes();
  renderList();
  if (ids.length) zoomTo(f, ids);
}

function zoomTo(f, ids) {
  const box = new THREE.Box3();
  for (const g of groupsOf()) if (ids.includes(idOf(g))) box.expandByObject(g);
  if (f.region_min && f.region_max) {
    // frame the overlap itself, with enough of the two parts around it to see where it is
    const r = new THREE.Box3(new THREE.Vector3(...f.region_min), new THREE.Vector3(...f.region_max));
    const rs = r.getSize(new THREE.Vector3()).length();
    const pair = box.isEmpty() ? rs : box.getSize(new THREE.Vector3()).length();
    const s = Math.min(pair, Math.max(rs * 2.5, pair * 0.25));
    box.setFromCenterAndSize(r.getCenter(new THREE.Vector3()), new THREE.Vector3(s, s, s)).union(r);
  }
  if (!box.isEmpty()) fitBox(box);
}

// vp.fit() for a given box (same framing maths, so it feels the same)
function fitBox(box) {
  const center = box.getCenter(new THREE.Vector3());
  const inv = vp.camera.quaternion.clone().invert();
  const pts = [];
  for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z])
    pts.push(new THREE.Vector3(x, y, z).sub(center).applyQuaternion(inv));
  const w = Math.max(...pts.map((p) => Math.abs(p.x))) * 2;
  const h = Math.max(...pts.map((p) => Math.abs(p.y))) * 2;
  // frame it in the part of the viewport the panel doesn't cover
  const panelW = cur?.root ? cur.root.offsetWidth + 16 : 0;
  const cw = Math.max(vp.canvas.clientWidth - panelW, 100), ch = Math.max(vp.canvas.clientHeight, 1);
  const zoom = 0.8 * Math.min(vp.viewHeight * (cw / ch) / Math.max(w, 1e-3), vp.viewHeight / Math.max(h, 1e-3));
  const right = new THREE.Vector3(1, 0, 0).applyQuaternion(vp.camera.quaternion);
  center.addScaledVector(right, (panelW / 2) * vp.viewHeight / (zoom * ch));
  const z0 = vp.camera.zoom, c0 = vp.target.clone(), t0 = performance.now();
  const step = () => {
    const t = Math.min(1, (performance.now() - t0) / 300);
    const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    vp.camera.zoom = z0 + (zoom - z0) * e;
    vp.target.lerpVectors(c0, center, e);
    vp.camera.updateProjectionMatrix();
    vp.placeCamera(vp.camera.quaternion);
    if (t < 1) requestAnimationFrame(step);
  };
  step();
}

// ------------------------------------------------------------ panel
function renderPanel() {
  const head = el('div', { class: 'fd-head' },
    el('span', { class: 'ico', html: icons.inspect }), el('div', { class: 'fd-title' }, 'Check design'),
    el('button', { class: 'fd-btn again', title: 'Check again', onclick: () => runCheck(tabById(cur.tab)) }, '↻'),
    el('button', { class: 'fd-btn cancel', title: 'Close (Esc)', html: icons.x, onclick: closeCheck }));
  cur.list = el('div', { class: 'check-list' });
  cur.root = el('div', { class: 'fdialog check-panel', id: 'checkPanel' }, head, el('div', { class: 'fd-body' }, cur.list));
  document.getElementById('viewport').append(cur.root);
  renderList();
}

const ORDER = { error: 0, warning: 1, info: 2 };

function renderList() {
  if (!cur?.list) return;
  const t = tabById(cur.tab);
  const name = (id) => t?.type === 'assembly' ? (t.instances.find((i) => i.id === id)?.name || id) : partName(t, id);
  const box = cur.list;
  box.innerHTML = '';
  if (cur.stale) box.append(el('div', { class: 'check-stale' }, 'The model changed since this check. ',
    el('a', { onclick: () => runCheck(tabById(cur.tab)) }, 'Check again')));
  const flags = [...cur.flags].sort((a, b) => ORDER[a.severity] - ORDER[b.severity]);
  const ov = flags.filter((f) => f.code === 'overlap');
  const mv = flags.filter((f) => f.code === 'motion_collision');
  const rest = flags.filter((f) => f.code !== 'overlap' && f.code !== 'motion_collision');
  const m = cur.motion;
  if (!flags.length) box.append(el('div', { class: 'check-ok' }, el('span', { class: 'sev' }, '✓'),
    el('span', {}, m?.state === 'done' ? 'No problems found: no overlaps, failed features or broken geometry, and nothing collides while it moves.'
      : 'No problems found: no overlaps, failed features or broken geometry.')));
  if (ov.length) {
    box.append(el('div', { class: 'check-group' }, el('span', {}, `Overlaps (${ov.length})`), el('span', { class: 'check-hint' }, 'shown in red')));
    for (const f of ov) {
      const row = el('div', { class: 'check-row overlap' + (cur.focus === f ? ' on' : ''), title: cur.focus === f ? 'Click again to show everything' : 'Zoom to this overlap' },
        el('span', { class: 'swatch' }),
        el('div', { class: 'what' },
          el('div', { class: 'pair' }, el('b', {}, f.a_name || name(f.a)), el('span', { class: 'amp' }, ' and '), el('b', {}, f.b_name || name(f.b))),
          el('div', { class: 'meta' }, `${fmtVol(f.volume_mm3)} mm³ shared, ${fmtLen(f.depth_mm)} mm deep`)));
      row.addEventListener('click', () => focusFlag(f));
      row.addEventListener('mouseenter', () => paintVolumes(f));
      row.addEventListener('mouseleave', () => paintVolumes());
      box.append(row);
    }
  }
  if (m?.state === 'running') {
    box.append(el('div', { class: 'check-row check-moving' }, el('span', { class: 'check-spin' }),
      el('span', {}, m.motions ? 'Running the animation and checking for collisions…' : 'Moving each joint through its range and checking for collisions…')));
  } else if (m?.state === 'failed') {
    box.append(el('div', { class: 'check-row warning' }, el('span', { class: 'sev' }, '⚠'),
      el('span', {}, 'The check through motion failed: ' + (m.error || 'unknown error'))));
  }
  if (mv.length) {
    box.append(el('div', { class: 'check-group' }, el('span', {}, `Collisions while moving (${mv.length})`),
      el('span', { class: 'check-hint' }, 'click to see the pose')));
    for (const f of mv) {
      const where = f.whole_range ? 'through the whole motion'
        : f.ranges.map(([a, b]) => a === b ? fmtVal(a, f.unit) : `${fmtVal(a, f.unit)} to ${fmtVal(b, f.unit)}`).join(', ');
      const row = el('div', { class: 'check-row overlap' + (cur.focus === f ? ' on' : ''),
        title: cur.focus === f ? 'Click again to go back to the pose as modelled' : 'Show the mechanism where these collide most' },
        el('span', { class: 'swatch' }),
        el('div', { class: 'what' },
          el('div', { class: 'pair' }, el('b', {}, f.a_name || name(f.a)), el('span', { class: 'amp' }, ' and '), el('b', {}, f.b_name || name(f.b))),
          el('div', { class: 'meta' }, `while ${f.motion} moves: ${where}`),
          el('div', { class: 'meta' }, `up to ${fmtVol(f.volume_mm3)} mm³ at ${fmtVal(f.worst, f.unit)}`)));
      row.addEventListener('click', () => focusFlag(f));
      box.append(row);
    }
  }
  if (rest.length) {
    if (ov.length || mv.length) box.append(el('div', { class: 'check-group' }, el('span', {}, 'Other findings')));
    for (const f of rest) {
      const can = idsOf(f).length || f.feature;
      const row = el('div', { class: 'check-row ' + f.severity + (cur.focus === f ? ' on' : ''), title: can ? 'Select what this is about' : null },
        el('span', { class: 'sev' }, SEV[f.severity] || '•'), el('span', {}, f.message));
      if (can) row.addEventListener('click', () => focusFlag(f));
      box.append(row);
    }
  }
}

const fmtVol = (v) => v >= 100 ? Math.round(v).toLocaleString('en-US') : String(+(+v).toPrecision(3));
const fmtVal = (v, unit) => unit === 'deg' ? `${+(+v).toFixed(1)}°` : unit === '%' ? `${+(+v).toFixed(1)}%` : `${+(+v).toFixed(2)} mm`;
const fmtLen = (v) => v >= 10 ? (+v).toFixed(1) : String(+(+v).toPrecision(2));

// ------------------------------------------------------------ keep it in step with the model
function refresh() {
  if (!cur) return;
  const t = activeTab();
  if (!t || t.id !== cur.tab) { closeCheck(); return; }
  if (!cur.stale && signature(t) !== cur.sig) {
    cur.stale = true; cur.focus = null; unfade(); paintVolumes(); renderList();
    return;
  }
  // the viewport may have rebuilt its meshes after these events: fade the new ones again
  if (cur.focus) requestAnimationFrame(() => { if (cur?.focus) fade(new Set(idsOf(cur.focus))); });
}

app.on('tab', () => closeCheck());
for (const ev of ['doc', 'results', 'external']) app.on(ev, () => setTimeout(refresh, 0));
window.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape' || !cur) return;
  if (document.querySelector('#dialogHost .fdialog, .modal-back, .ctxmenu')) return;
  if (e.target.closest?.('input, textarea')) return;
  closeCheck();
});
