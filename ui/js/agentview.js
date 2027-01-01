// What an AI agent does in this window: read and set the view, select, play motion, press a toolbar button.
// The tools are in engine/agentview.py; a request comes with the window's poll (main.js pollEngine) as
// {id, op, args, doc} and the answer goes to /api/ui/answer. Everything here goes through the same functions as the
// user's own clicks, and nothing throws away a dialog or sketch the user has open.
import * as THREE from 'three';
import { activeTab, app, displayResult, loadDoc, neededIds, partName, planeShown, remember, scheduleSave, tabById, usedSketches } from './state.js';
import { api, el, modal } from './util.js';
import { sleep } from './ticker.js';
import { vp } from './viewport.js';
import { isAround } from './fitmath.js';
import { sketch, sketchState, sketchTool } from './sketch.js';
import { activeDialog, editFeature } from './dialogs.js';
import { activeMateDialog, nodeOf, startMate, subPart } from './assembly.js';
import { activeJointDialog, motionNow, startAnimate, startStudioMotion } from './motion.js';
import { explodeNow, setExplode } from './asmpattern.js';
import { frameOfHit, sectionDialog, sectionFromSpec, sectionOf, setSection } from './section.js';
import { findKey, partGroups } from './measure.js';
import { openLoadDialog, setSimView, simView } from './simulation.js';
import { editItem } from './libitems.js';
import { helpOpen } from './help.js';
import { PLUGIN_ACTIONS, TAB_KINDS } from './plugins.js';
import { commentsOpen, paintedNow, showComment } from './comments.js';
import { KEYMAP } from './shortcuts.js';
import { buildAgain, canBuildAgain, stopBuild, stoppedBuild } from './rebuildline.js';
import { TOOLSETS } from './toolbar.js';
import { openBackground } from './background.js';
import { openProjects } from './projects.js';

let h = {};           // from main.js: {switchTab, run, mode, contexts, onPick, itemOf, rename, toggleVersions}
let building = 0;
export function initAgentView(hooks) {
  h = hooks;
  app.on('busy', (on) => { building = Math.max(0, building + (on ? 1 : -1)); });
}

// ------------------------------------------------------------ requests, one after another
let line = Promise.resolve();
// The user's window stays at its document and tab, unless the request may move it (the user asked to see it, or follows this
// agent). Otherwise the answer is "elsewhere" and the engine uses the agent's background view (background.js).
let stay = false;
class Elsewhere extends Error {}
function mayGo() { if (stay) throw new Elsewhere(`The user is looking at “${activeTab().name}” in “${app.docName}”`); }
export function answerAsk(ask) {
  line = line.then(async () => {
    const body = { id: ask.id };
    const own = ['approve', 'rename', 'background'].includes(ask.op);
    stay = !ask.move && !app.background;
    app.byAgent = !!ask.move;
    try {
      if (!own && ask.doc && ask.doc !== app.docName) {
        mayGo();
        notBusy(`open “${ask.doc}”`);
        await scheduleSave.flush?.();
        await loadDoc(ask.doc);
        remember(ask.doc);
        vp.setView('iso', false); vp.fit(false);
      }
      body.result = await OPS[ask.op](ask.args || {});
    } catch (e) { body.error = String(e.message || e); body.elsewhere = e instanceof Elsewhere; }
    stay = app.byAgent = false;
    await api('/api/ui/answer', body).catch(() => {});
  });
  return line;
}
// The engine asks the user to allow something an agent wants to do. Returns { ok, hour }: the only thing it acts on.
// `hour` (what it covers) offers a yes for the next hour, so a long job doesn't ask at every step.
async function approve({ title, detail, program, claimed, project, hour }) {
  const body = el('div', { class: 'ask-agent' },
    project ? el('p', {}, 'In ', el('b', {}, project), ':') : '',
    el('p', { class: 'ask-what' }, detail || ''),
    program ? el('p', { class: 'muted' }, 'Program: ', el('code', {}, program), claimed ? `. It calls itself “${claimed}”.` : '') : '',
    hour ? el('p', { class: 'muted' }, `“Allow for an hour” covers ${hour} by this app. Change what AI agents may do under AI agent permissions in the ☰ menu.`)
      : el('p', { class: 'muted' }, 'Allow this only if you are working with an AI agent right now.'));
  const late = setTimeout(() => { body.closest('.modal-back')?.dispatchEvent(new MouseEvent('mousedown')); }, 118000);     // the engine stops waiting at 120 s: no answer is a no
  const r = await modal(title || 'Allow this?', body,
    [{ label: "Don't allow", value: 'no' }, ...(hour ? [{ label: 'Allow for an hour', value: 'hour' }] : []), { label: 'Allow', primary: true, value: 'yes' }]);
  clearTimeout(late);
  return { ok: r === 'yes' || r === 'hour', hour: r === 'hour' };
}

const OPS = { background: openBackground, state: () => state(), view: setView, select, motion, command, commands: () => commands(), approve, comment: async ({ id }) => { await showComment(id); return state(); }, rename: async ({ name }) => { await h.rename(name); return state(); } };

// ------------------------------------------------------------ what the user is in the middle of
const dialogTitle = () => document.querySelector('#dialogHost .fdialog .fd-title')?.textContent || null;
function openWork() {
  if (sketchState()) return 'a sketch';
  const viewOnly = app.miniDialog?.viewOnly;
  if (activeDialog() || activeMateDialog() || activeJointDialog() || app.simDialog || (app.miniDialog && !viewOnly)) return `the “${dialogTitle() || 'feature'}” dialog`;
  return document.querySelector('.modal-back') ? 'a message that waits for an answer' : null;
}
function notBusy(what) {
  const w = openWork();
  if (w) throw new Error(`The window has ${w} open, and to ${what} would close it. If it is the user's, ask them to finish it; if you opened it, run_window_command 'accept' or 'escape' first`);
}

export async function showTab(id) {
  const it = tabById(id);
  const own = it?.lib && app.doc.tabs.find((t) => (t.items || []).some((i) => i.id === it.id));
  if (!it) throw new Error('That tab is not in the document this window shows');
  if (id === activeTab().id || (!own && id === app.activeTabId && !app.libEdit)) return false;
  mayGo();
  notBusy('switch tabs');
  if (own) {
    if (own.id !== app.activeTabId) h.switchTab(own.id);
    editItem(own, it);
  } else if (id === app.activeTabId) { app.libEdit = null; app.emit('tab'); }      // from a library model back to its Library
  else h.switchTab(id);
  await scheduleSave.flush?.();        // the agent's next edit goes by the open tab in the saved document
  return true;
}

// wait until what the tab shows is built, so that a fit or a selection meets the finished parts
async function settled(ms = 15000) {
  const t0 = performance.now();
  await sleep(30);
  const missing = () => [...neededIds()].some((id) => tabById(id)?.features && !app.results[id]);
  while ((building || missing()) && performance.now() - t0 < ms) await sleep(60);
  return !building && !missing();
}

// ------------------------------------------------------------ state
const r3 = (v) => (v.toArray ? v.toArray() : v).map((x) => +(+x).toFixed(3) || 0);
const VIEW_NAMES = ['iso', 'top', 'bottom', 'front', 'back', 'left', 'right'];
const keepCamera = () => ({ q: vp.camera.quaternion.clone(), t: vp.target.clone(), z: vp.camera.zoom });
function placeAt(c, q = c.q) {
  vp.target.copy(c.t); vp.camera.zoom = c.z;
  vp.camera.updateProjectionMatrix();
  vp.placeCamera(q);
}
let viewQs = null;
function viewName() {
  if (!viewQs) {
    const now = keepCamera();
    viewQs = VIEW_NAMES.map((n) => { vp.setView(n, false); return [n, vp.camera.quaternion.clone()]; });
    placeAt(now);
  }
  return viewQs.find(([, q]) => q.angleTo(vp.camera.quaternion) < 0.005)?.[0] || null;
}
const camera = () => ({ view: viewName(), direction: r3(vp.viewDir()), up: r3(new THREE.Vector3(0, 1, 0).applyQuaternion(vp.camera.quaternion)),
  center: r3(vp.target), height: +(vp.viewHeight / vp.camera.zoom).toFixed(3) });

// a selected thing, with a selector the other tools understand
function described(s, t = activeTab()) {
  const kind = s.sub?.kind || s.kind, out = { kind, label: s.label };
  const o = s.key && ['face', 'edge', 'region'].includes(kind) ? findKey(s.key) : null, d = o?.userData;
  const as = t.type === 'assembly' ? t : null;
  const sel = {};
  if (s.kind === 'instance') {
    sel.instance = as?.instances.find((i) => i.id === s.inst)?.name;
    const sub = d && subPart(d.inst);
    if (sub) sel.part = partName(tabById(d.studio), sub);
  } else if (s.part) sel.part = (isAround(s.part) ? 'around:' : '') + partName(t.type === 'simulation' ? tabById(t.studio) : t, s.part);
  if (kind === 'face' || kind === 'edge') {
    sel[kind] = r3(d?.c || s.c || []);
    if (d?.surf || d?.planar) out.shape = d.surf || 'plane';
    if (d?.planar && d.n) out.normal = r3(d.n);
    if (kind === 'edge' && d?.curve) out.shape = d.curve;
    if (d?.r) out.radius = +d.r.toFixed(4);
  }
  if (kind === 'vertex') sel.vertex = r3(s.local);
  if (kind === 'plane') sel.plane = s.datum ? s.label : s.name;
  if (kind === 'feature') sel.feature = s.label;
  if (kind === 'mate') sel.mate = s.label;
  if (kind === 'region') { sel.sketch = t.features?.find((f) => f.id === s.sketch)?.name; sel.region = d?.regionIndex; }
  if (['skline', 'skcurve', 'skpoint'].includes(kind)) { sel.sketch = t.features?.find((f) => f.id === s.sketch)?.name; out.curve = s.entity; }
  if (Object.keys(sel).length) out.selector = sel;
  return out;
}

const readings = () => {
  const box = document.getElementById('measure');
  return box && !box.hidden ? [...box.querySelectorAll('.mrow')].map((r) => [...r.children].map((c) => c.textContent.trim()).filter(Boolean).join(' ')) : [];
};

function state(extra = {}) {
  const t = activeTab(), sec = sectionOf(t.id), ss = sketchState(), kind = TAB_KINDS[t.type];
  const out = { window: app.clientId, document: app.docName, tab: { name: t.name, type: t.type, id: t.id } };
  if (!app.background) out.open_projects = [...openProjects()];
  if (app.following) out.following_agent = app.following.name;
  if (!kind?.ownsView) out.camera = camera();
  const at = app.inPlace && tabById(app.inPlace.asm);
  if (at) out.edited_in_place = { assembly: at.name, instance: at.instances.find((i) => i.id === app.inPlace.inst)?.name, others_hidden: app.inPlace.hide };
  if (sec) out.section = { plane: sec.label, origin: r3(sec.o), normal: r3(sec.n), offset: sec.offset, flip: sec.flip };
  if (explodeNow() != null) out.exploded_percent = explodeNow();
  const m = motionNow();
  if (m) out.motion = { playing: m.playing, position: +m.position.toFixed(3), moving: m.moving, ...(m.blocked ? { stuck: 'the mechanism cannot reach these values' } : {}) };
  if (t.type === 'simulation') out.result = simView();
  if (kind?.agentView) out.result = kind.agentView(t, null) || undefined;
  if (t.type === 'assembly') {
    const hid = t.instances.filter((i) => i.hidden).map((i) => i.name);
    if (hid.length) out.hidden = { instances: hid };
  } else if (t.type === 'partStudio') {
    const parts = Object.keys(t.hidden || {}).filter((p) => t.hidden[p]).map((p) => partName(t, p)), planes = ['Top', 'Front', 'Right'].filter((p) => !planeShown(t, p, displayResult(t.id)));
    const used = usedSketches(t, displayResult(t.id)?.errors);      // a sketch a feature uses is hidden until someone shows it
    const sk = t.features.filter((f) => f.visible === false || used.has(f.id)).map((f) => f.name);
    if (parts.length || planes.length || sk.length) out.hidden = { parts, planes, sketches_and_planes: sk };
  }
  out.selection = app.selection.map((s) => described(s, t));
  if (paintedNow().length) out.painted = paintedNow();        // brushed or drawn on a part, for what the user says next
  if (readings().length) out.measure_panel = readings();
  if (ss) out.sketch_open = { name: activeDialog()?.f.name, tool: ss.tool || null, selected: [...sketch.active.selected] };
  if (dialogTitle()) out.open_dialog = dialogTitle();
  if (helpOpen()) out.help_open = true;
  if (commentsOpen()) out.comments_open = true; else if (!document.getElementById('rightPanel').hidden) out.versions_open = true;
  const notes = (app.doc.comments || []).filter((c) => c.status === 'open').length;
  const looks = (app.doc.comments || []).filter((c) => c.status === 'look').length;
  if (looks) out.comments_waiting_for_user = looks;
  if (notes) out.open_comments = notes;      // list_comments
  if (building) out.still_building = true;
  if (stoppedBuild(t)) out.build_stopped = 'The build was stopped before its model was ready: run_window_command build.again builds it';
  if (document.hidden) out.window_minimized_or_covered = true;
  return { ...out, ...extra };
}

// ------------------------------------------------------------ references -> what is drawn
function hitsOf(ref) {
  const gone = (what) => new Error(`${what} is not on screen: it may be hidden (set_visibility shows it), suppressed, or still being built`);
  if (ref.keys) {
    const out = ref.keys.map(findKey).filter(Boolean);
    if (!out.length) throw gone(`That ${ref.kind}`);
    return out;
  }
  if (ref.kind === 'part' || ref.kind === 'instance') {
    const gs = ref.kind === 'instance' ? partGroups({ kind: 'instance', inst: ref.inst })
      : [...vp.parts.children, ...vp.asm.children, ...vp.around.children].filter((g) => g.userData.kind === 'partGroup' && (g.userData.inst || g.userData.part) === ref.owner);
    if (!gs.length) throw gone(ref.label || 'That part');
    return gs;
  }
  if (ref.kind === 'plane' || ref.kind === 'region') {
    const o = findKey(ref.key);
    if (!o) throw gone(ref.label || 'That plane');
    return [o];
  }
  if (ref.kind === 'feature') {
    const g = [...vp.sketches.children].filter((x) => x.userData.sketch === ref.id);
    const own = g.length ? g : [...vp.parts.children].filter((x) => String(x.userData.part || '').startsWith(ref.id + '.'));
    if (!own.length) throw new Error(`${ref.label} has nothing of its own on screen; name the part or a face of it`);
    return own;
  }
  if (ref.kind === 'vertex') return [cornerNear(ref).obj];
  throw new Error('That has no place in the 3D view');
}

// the end of an edge nearest to a point (in the part's own coordinates)
function cornerNear(ref) {
  const studio = ref.owner === ref.part ? displayResult(activeTab().type === 'simulation' ? activeTab().studio : activeTab().id) : null;
  const g = [...vp.parts.children, ...vp.asm.children, ...vp.around.children].find((x) => (x.userData.inst || x.userData.part) === ref.owner);
  const near = g?.userData.around;         // a part of the assembly around the one that is edited in place
  const p = near ? app.results[near.studio]?.parts?.find((x) => x.id === near.part) : (studio || app.results[g?.userData.studio])?.parts?.find((x) => x.id === ref.part);
  const at = (q) => (near ? new THREE.Vector3(...q).applyMatrix4(g.userData.at).toArray() : q);
  let best = null;
  (p?.edges || []).forEach((e, i) => {
    for (const q of [e.p.slice(0, 3), e.p.slice(-3)]) {
      const w = at(q), d = Math.hypot(w[0] - ref.p[0], w[1] - ref.p[1], w[2] - ref.p[2]);
      if (!best || d < best.d) best = { d, i, local: q };
    }
  });
  const obj = best && findKey(`e|${ref.owner}|${best.i}`);
  if (!obj) throw new Error('No corner there on screen');
  return { ...best, obj };
}

function frameOfRef(ref) {
  const o = hitsOf(Array.isArray(ref) ? ref[0] : ref)[0];
  if (o.userData.kind === 'sketchGroup') {
    const sk = displayResult(activeTab().id)?.sketches?.find((s) => s.id === o.userData.sketch);
    return { o: sk.frame.o, n: sk.frame.n, y: sk.frame.y, label: 'Sketch plane' };
  }
  o.updateWorldMatrix(true, false);
  const fr = o.userData.kind === 'region' ? { o: o.userData.c, n: o.userData.n, label: 'Sketch plane' } : frameOfHit({ obj: o, data: o.userData });
  if (!fr) throw new Error('That face is not flat');
  return { ...fr, y: o.userData.frame?.y };
}

// ------------------------------------------------------------ set_view
async function setView(a) {
  const moved = a.tab ? await showTab(a.tab) : false;
  const t = activeTab(), kind = TAB_KINDS[t.type];
  const ready = await settled();
  const extra = ready ? {} : { note: 'Parts are still being built; the view may need another fit when they are there' };
  const cam = ['view', 'direction', 'normal_to', 'turn', 'zoom', 'zoom_to', 'fit', 'center', 'height'].filter((k) => a[k] != null);
  if (a.result) {
    if (t.type === 'simulation') { setSimView(a.result); app.emit('simjob'); await sleep(50); }
    else if (kind?.agentView) kind.agentView(t, { result: a.result });
    else throw new Error('result is for Simulation and Generative Part tabs');
  }
  if (kind?.ownsView) {
    if (a.explode != null || a.section) throw new Error(`A ${kind.label || t.type} has no exploded or section view`);
    const own = cam.filter((k) => !['zoom', 'center', 'fit'].includes(k));
    if (own.length || (cam.length && !kind.agentView)) throw new Error(`A ${kind.label || t.type} can only be zoomed, centered and fitted, not ${own.join(', ') || cam.join(', ')}`);
    for (let i = 0; i < 100 && kind.agentView?.(t, null)?.note; i++) await sleep(100);      // the sheet is being drawn
    if (cam.length) kind.agentView(t, { zoom: a.zoom, center: a.center, fit: a.fit });
    return state(extra);
  }
  if (a.explode != null) {
    if (t.type !== 'assembly') throw new Error('The exploded view is for assemblies: give tab, an assembly');
    notBusy('change the exploded view');
    setExplode(t, a.explode / 100);
  }
  if (a.section) {
    if (!['partStudio', 'assembly'].includes(t.type)) throw new Error('Section view works in Part Designs and Assemblies');
    if (sectionDialog()) sectionDialog().ok();
    let sec = null;
    if (a.section !== 'off') {
      const fr = a.section.item && frameOfRef(a.section.item);
      sec = fr ? { o: fr.o, n: fr.n, label: fr.label, offset: +a.section.offset || 0, flip: !!a.section.flip } : sectionFromSpec(a.section, t);
    }
    setSection(t, sec);
  }
  if (cam.length || a.explode || (moved && t.type !== 'simulation')) await moveCamera(a, moved || a.explode);
  return state(extra);
}

// The whole move is worked out first and then shown as one glide, so a turn, a fit and a zoom don't fight each other.
async function moveCamera(a, fresh) {
  h.freeCamera();                          // no automatic fit after this one
  const from = keepCamera();
  if (a.view) vp.setView(a.view, false);
  if (a.direction) {
    const dir = new THREE.Vector3(...a.direction);
    if (dir.lengthSq() < 1e-12) throw new Error('direction must not be zero');
    vp.setView({ dir, up: new THREE.Vector3(...(a.up || (Math.abs(dir.clone().normalize().z) > 0.99 ? [0, 1, 0] : [0, 0, 1]))) }, false);
  }
  if (a.normal_to) {
    const fr = frameOfRef(a.normal_to), n = new THREE.Vector3(...fr.n);
    vp.setView({ dir: n.clone().negate(), up: new THREE.Vector3(...(fr.y || (Math.abs(n.z) > 0.9 ? [0, 1, 0] : [0, 0, 1]))) }, false);
  }
  if (a.turn) { const k = Math.PI / 180 / 0.006; vp.rotateBy(a.turn[0] * k, -a.turn[1] * k, vp.target.clone()); }
  const exact = a.zoom != null || a.center || a.height != null;
  if (a.zoom_to) {
    const objs = a.zoom_to === 'selection' ? app.selection.flatMap((s) => (['part', 'instance'].includes(s.kind) && !s.sub ? partGroups(s) : [findKey(s.edgeKey || s.key)]).filter(Boolean)) : a.zoom_to.flatMap(hitsOf);
    if (!objs.length) { placeAt(from); throw new Error('Nothing is selected on screen'); }
    vp.fit(false, objs);
    if (!objs.every((o) => o.userData.kind === 'partGroup')) vp.camera.zoom *= 0.6;       // a face or edge: some of what is round it too
  } else if (a.fit ?? (fresh || ((a.view || a.direction || a.normal_to) && !exact))) vp.fit(false);
  if (a.height != null) vp.camera.zoom = vp.viewHeight / a.height;
  if (a.zoom != null) vp.camera.zoom *= a.zoom;
  if (a.center) vp.target.set(...a.center);
  vp.camera.zoom = Math.min(Math.max(vp.camera.zoom, 0.002), 5000);
  vp.camera.updateProjectionMatrix();
  vp.placeCamera(vp.camera.quaternion);
  const to = keepCamera();
  if (document.hidden) return;
  let stop = false;
  const grab = () => { stop = true; };                        // the user takes the camera: it is theirs
  vp.canvas.addEventListener('pointerdown', grab, { once: true });
  vp.canvas.addEventListener('wheel', grab, { once: true });
  const t0 = performance.now(), ms = 380;
  for (let k = 0; k < 1 && !stop;) {
    k = Math.min(1, (performance.now() - t0) / ms);
    const e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
    placeAt({ t: from.t.clone().lerp(to.t, e), z: from.z * (to.z / from.z) ** e }, from.q.clone().slerp(to.q, e));
    if (k < 1) await Promise.race([new Promise(requestAnimationFrame), sleep(50)]);
  }
  vp.canvas.removeEventListener('pointerdown', grab);
  vp.canvas.removeEventListener('wheel', grab);
}

// ------------------------------------------------------------ select
export async function select(a) {
  const inSketch = a.items.filter((r) => String(r.kind).startsWith('sketch_'));
  if (inSketch.length) {
    const s = sketch.active, sk = activeDialog()?.f.sketch;
    if (!s) throw new Error("No sketch is open. run_window_command 'edit' with {'feature': sketch name} opens it");
    if (inSketch.length !== a.items.length) throw new Error('While a sketch is open, select only its own curves, points and constraints');
    const keys = inSketch.map((r) => {
      const [pre, have] = r.kind === 'sketch_curve' ? ['cv:', sk.curves.some((c) => c.id === r.id)] : r.kind === 'sketch_point' ? ['pt:', !!sk.points[r.id]] : ['cn:', sk.cons.some((c) => c.id === r.id)];
      if (!have) throw new Error(`The open sketch has no ${r.kind.slice(7)} ${r.id}`);
      return pre + r.id;
    });
    if (!a.add) s.selected.clear();
    keys.forEach((k) => s.selected.add(k));
    sketchTool('__redraw');
    return state();
  }
  const dlg = openWork();
  if (a.tab) await showTab(a.tab);
  await settled();
  const t = activeTab();
  if (TAB_KINDS[t.type]?.ownsView) throw new Error(`Nothing can be selected this way in a ${TAB_KINDS[t.type].label || t.type}`);
  const list = [];
  for (const r of a.items) {
    if (r.kind === 'feature') list.push({ item: { kind: 'feature', id: r.id, key: 'F|' + r.id, label: r.label } });
    else if (r.kind === 'mate') list.push({ item: { kind: 'mate', id: r.id, key: 'M|' + r.id, label: r.label } });
    else if (r.kind === 'instance') list.push({ item: { kind: 'instance', inst: r.inst, key: 'I|' + r.inst, label: r.label }, obj: hitsOf(r)[0] });
    else if (r.kind === 'part' && t.type !== 'assembly') list.push({ item: { kind: 'part', part: r.part, key: 'P|' + r.part, label: partName(t, r.part) }, obj: hitsOf(r)[0] });
    else if (r.kind === 'part') list.push({ item: { kind: 'instance', inst: nodeOf(r.owner), key: 'I|' + nodeOf(r.owner), label: r.label } });
    else if (r.kind === 'vertex') {
      const c = cornerNear(r), key = `v|${r.owner}|${c.local.map((v) => v.toFixed(4)).join(',')}`, base = { key, edgeKey: c.obj.userData.key, local: c.local };
      list.push({ obj: c.obj, item: t.type === 'assembly' ? { ...base, kind: 'instance', inst: nodeOf(r.owner), sub: { kind: 'vertex' }, label: `Vertex of ${r.label}` }
        : { ...base, kind: 'vertex', part: r.part, label: `Vertex of ${partName(t, r.part)}` } });
    } else for (const obj of hitsOf(r)) list.push({ obj, item: h.itemOf(vp.hitOf(obj), t) });
  }
  if (dlg && !dlg.includes('sketch')) {
    // like clicks while the dialog is open: into its active field
    for (const { obj, item } of list) {
      const d = activeDialog();
      if (d?.acceptRef && item && ['part', 'plane', 'feature'].includes(item.kind)) { d.acceptRef(item); continue; }
      const o = obj?.userData.kind === 'partGroup' ? obj.children.find((x) => x.userData.kind === 'face') : obj;
      if (!o) throw new Error(`${item?.label || 'That'} cannot be picked into the open dialog`);
      o.updateWorldMatrix(true, false);
      const c = o.userData.c, point = c ? new THREE.Vector3(...c).applyMatrix4(o.matrixWorld) : new THREE.Box3().setFromObject(o).getCenter(new THREE.Vector3());
      h.onPick({ clientX: -1e6, clientY: -1e6, shiftKey: false, ctrlKey: false }, vp.hitOf(o, point));
    }
    return state();
  }
  if (sketch.active) throw new Error('A sketch is open in the window: only its own curves and points can be selected now');
  const items = list.map((x) => x.item).filter(Boolean);
  app.selection = a.add ? [...app.selection, ...items.filter((i) => !app.selection.some((s) => s.key === i.key))] : items;
  app.emit('selection');
  if (a.zoom && items.length) await moveCamera({ zoom_to: 'selection' });
  await sleep(200);            // the Measure panel fills in
  return state();
}

// ------------------------------------------------------------ play_motion
async function motion(a) {
  if (a.action === 'stop' || a.action === 'keep' || a.action === 'pause') {
    const m = motionNow();
    if (!m) { if (a.action === 'stop') return state(); throw new Error('Nothing is playing'); }
    if (a.action === 'pause') m.play(false); else m.close(a.action === 'keep');
    return state();
  }
  if (a.tab) await showTab(a.tab);
  const t = activeTab();
  let m = motionNow();
  if (!m) notBusy('play the motion');
  await settled();
  m = motionNow();
  if (!m) {
    if (t.type === 'assembly') startAnimate(t); else if (t.type === 'partStudio') startStudioMotion(t); else throw new Error('Motion plays in an assembly or a Part Design with joints');
    m = motionNow();
    if (!m) throw new Error(t.type === 'assembly' ? 'Nothing here can move: add a mate with a free motion (revolute, slider, ...), or insert a whole Part Design that has joints' : `${t.name} has no joints`);
  }
  m.setup({ drivers: a.drivers, seconds: a.seconds, repeat: a.repeat });
  if (a.action === 'show') m.seek(Math.min(1, Math.max(0, a.position ?? 0)));
  else m.play(true, a.position);
  await sleep(120);
  return state();
}

// ------------------------------------------------------------ toolbar buttons, menus and shortcuts
const EXTRA = { 'inPlace.done': 'Back to the assembly from a part that is edited in place',  'build.stop': 'Stop what is being built for this tab', 'build.again': 'Build a feature again that was stopped', 'panel.versions': 'Open / close the Versions panel', edit: 'Open the dialog of a feature, mate or load (give item)' };
async function command(a) {
  const c = a.command;
  if (a.tab) await showTab(a.tab);
  const t = activeTab();
  if (!known().some((x) => x.command === c)) throw new Error(`No command “${c}” in this tab (${h.mode()}). list_window_commands shows what there is`);
  if (c === 'build.stop') {
    if (!stopBuild()) throw new Error('Nothing is being built for this tab');
    await settled(5000);
    return state();
  }
  if (c === 'build.again') {
    const r = app.results[t.id];              // none: stopped before the first result
    if (building) throw new Error('This tab is being built now. Call get_view until still_building is gone, then try again if the feature is marked as stopped');
    const again = stoppedBuild(t);
    if (again) { again(); return state(); }
    if (r && !Object.values(r.errors || {}).some(canBuildAgain)) throw new Error('No feature of this tab was stopped');
    buildAgain(t);
    return state();
  }
  if (c === 'panel.versions') { h.toggleVersions(); return state(); }
  if (c === 'edit') {
    notBusy('open another dialog');
    await settled();
    if (a.item.kind === 'load') openLoadDialog(t, a.item.type, a.item.index);
    else if (a.item.kind === 'mate') { const m = t.mates.find((x) => x.id === a.item.id); startMate(t, m.type, m); }
    else {
      const i = t.features.findIndex((f) => f.id === a.item.id);
      if (i < 0) throw new Error('That feature is not in the open tab');
      editFeature(t, i);
    }
    await sleep(100);
    return state();
  }
  const keeps = /^(sk|view|rotate)\.|^(accept|escape|fit|normalTo|help|save|comments|project\.(next|previous|close)|toggle\.planes)$/.test(c);      // what leaves an open dialog alone, or is about it
  if (!keeps) { if (!['undo', 'redo'].includes(c) || !sketchState()) notBusy(`run ${c}`); }
  await settled();
  if (h.run(c) === false) throw new Error(`“${c}” does nothing here now (tab ${t.name}, ${h.mode()})`);
  await sleep(150);
  return state();
}

// the commands of the tab on screen: its toolbar, its shortcuts, the global shortcuts, and EXTRA
function known() {
  const out = new Map(), keys = {};
  for (const ctx of h.contexts()) for (const [k, id] of Object.entries(KEYMAP[ctx] || {})) keys[id] ||= k;
  const add = (id, what) => { if (!out.has(id)) out.set(id, { command: id, what, ...(keys[id] ? { shortcut: keys[id] } : {}) }); };
  for (const g of (TOOLSETS[h.mode()] || [])) for (const t of g.group || [g]) if (Array.isArray(t) && t[0] !== 'soon') add(t[0], t[2]);
  for (const id of Object.keys(keys)) add(id, NAMES[id] || id);
  for (const id of Object.keys(PLUGIN_ACTIONS)) add(id, id);
  for (const [id, what] of Object.entries(EXTRA)) add(id, what);
  return [...out.values()];
}
const NAMES = { accept: 'Accept the open dialog or sketch', escape: 'Cancel the open dialog, or clear the selection', fit: 'Zoom to fit', normalTo: 'Look straight at the selected face or plane',
  help: 'Open / close Help', comments: 'Open / close the Comments panel', save: 'Save now', 'project.next': 'Go to the next open project', 'project.previous': 'Go to the previous open project', 'project.close': 'Close the tab of this project (it stays saved)', 'toggle.planes': 'Show / hide Top, Front and Right', undo: 'Undo', redo: 'Redo', 'sk.undo': 'Undo in the sketch', 'sk.redo': 'Redo in the sketch' };
const commands = () => ({ document: app.docName, tab: { name: activeTab().name, type: activeTab().type, id: activeTab().id }, toolset: h.mode(), commands: known() });
