// Check design: overlapping parts in a Part Studio, interfering instances in an Assembly, failed features,
// bad geometry and mate mistakes (engine/analysis.py does the geometry).
// For people the result is a panel beside the model: every overlap is drawn as a red volume in the viewport
// (seen through the parts), and clicking a finding zooms to it, selects the parts and fades everything else.
// Agents get the same findings as plain flags from the check_design tool; nothing here changes those.
import * as THREE from 'three';
import { activeTab, app, engineFeatures, partName, rollbackIndex, tabById } from './state.js';
import { api, el, toast } from './util.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { flatInstances, nodeOf } from './assembly.js';

const SEV = { error: '⛔', warning: '⚠', info: 'ℹ' };
const RED = 0xe0362c, RED_DARK = 0xa3140c;

let cur = null;   // { tab, flags, meshes, sig, stale, focus, group, root, list, faded }

export async function runCheck(t) {
  if (!t) return;
  toast('Checking…', 30000);
  let flags = [], meshes = [];
  try {
    ({ flags, meshes } = t.type === 'assembly' ? await checkAssembly(t) : await checkStudio(t));
  } catch (e) { toast('Check failed: ' + e.message, 4000); return; }
  toast(flags.length ? `${flags.length} finding${flags.length > 1 ? 's' : ''}` : 'No problems found', 1500);
  app.checkFlags = { tab: t.id, flags };
  closeCheck();
  if (activeTab()?.id !== t.id) return;
  cur = { tab: t.id, flags, meshes, sig: signature(t), stale: false, focus: null, group: null, root: null, faded: [] };
  drawVolumes();
  renderPanel();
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
    if (!tabById(i.studio)) flags.push({ severity: 'error', code: 'missing_source', message: `${i.name}: its Part Studio or Library model was deleted`, insts: [i.id] });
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
  for (const m of cur.meshes) {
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
    vol.userData = { flag: cur.flags.find((f) => f.code === 'overlap' && f.a === m.a && f.b === m.b) };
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
  if (cur.focus === f) { cur.focus = null; unfade(); paintVolumes(); renderList(); return; }   // second click: back to all
  cur.focus = f;
  const ids = idsOf(f);
  if (t.type === 'assembly') {
    app.selection = ids.map((id) => ({ kind: 'instance', inst: id, key: 'I|' + id, label: t.instances.find((i) => i.id === id)?.name }));
  } else if (f.feature) {
    app.selection = [{ kind: 'feature', id: f.feature, key: 'F|' + f.feature, label: f.feature_name || f.feature }];
  } else {
    app.selection = ids.map((id) => ({ kind: 'part', part: id, key: 'P|' + id, label: partName(t, id) }));
  }
  app.emit('selection');
  if (ids.length) fade(new Set(ids)); else unfade();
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
  const rest = flags.filter((f) => f.code !== 'overlap');
  if (!flags.length) box.append(el('div', { class: 'check-ok' }, el('span', { class: 'sev' }, '✓'),
    el('span', {}, 'No problems found: no overlaps, failed features or broken geometry.')));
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
  if (rest.length) {
    if (ov.length) box.append(el('div', { class: 'check-group' }, el('span', {}, 'Other findings')));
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
