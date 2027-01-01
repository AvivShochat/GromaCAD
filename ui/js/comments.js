// Comments: select something, write what should change, and go on. They stay pinned to what was selected, are saved in the
// document (doc.comments, see engine/comments.py for what one holds) and wait there until an AI agent works through them
// (engine/commenttools.py) and answers each one.
import * as THREE from 'three';
import { activeTab, app, commentsChanged, partName, resultCurrent, resultLatest, tabById } from './state.js';
import { locate, sigsOf, vertexSig } from './commentmath.js';
import { api, el, ico, modal, toast, uid } from './util.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { sketch } from './sketch.js';
import { findKey } from './measure.js';
import { sectionOf, setSection } from './section.js';
import { explodeNow, setExplode } from './asmpattern.js';
import { nodeOf } from './assembly.js';
import { select, showTab } from './agentview.js';
import { TAB_KINDS } from './plugins.js';
import { isAround } from './fitmath.js';

const all = () => app.doc?.comments || [];
const isOpen = (c) => c.status !== 'done';
const byId = (id) => all().find((c) => c.id === id);
const nameOfTab = (c) => tabById(c.tab)?.name || 'a deleted tab';

// ------------------------------------------------------------ what is selected -> anchors
const GEO = ['face', 'edge', 'vertex'];
const at = (part, k, i) => sigsOf({ [k === 'edge' ? 'edges' : 'faces']: [(k === 'edge' ? part.edges : part.faces)[i]] }, k)[0]?.sig;

function anchorOf(s, t) {
  const label = s.label || s.kind, kind = s.sub?.kind || s.kind;
  if (isAround(s.part)) return { kind: 'other', label };      // a neighbour of the part that is edited in place: named, no pin in this tab
  if (GEO.includes(kind)) {
    const u = findKey(kind === 'vertex' ? s.edgeKey : s.key)?.userData;
    const own = { part: u?.part ?? s.part, ...(u?.inst ? { inst: u.inst } : {}) };
    const part = partOf(own, t), i = +String(s.key).split('|').pop();
    const sig = kind === 'vertex' ? vertexSig(s.local) : part && at(part, kind, i);
    return sig ? { kind, ...own, at: sig, label: sig.t === 'cylinder' ? label.replace(/^Face/, `Round face Ø${+(2 * sig.r).toFixed(2)}`) : label } : { kind: 'other', label };
  }
  switch (s.kind) {
    case 'instance': return { kind, inst: s.inst, label };
    case 'part': return { kind, part: s.part, label };
    case 'feature': return { kind, feature: s.id, label };
    case 'mate': return { kind, mate: s.id, label };
    case 'plane': return { kind, label, ...(s.datum ? { feature: s.datum } : { name: s.name }) };
    case 'region': return { kind, sketch: s.sketch, c: s.c, a: s.a, label };
    case 'skline': case 'skcurve': case 'skpoint':
      if (!t.features?.find((f) => f.id === s.sketch)?.sketch) return { kind: 'feature', feature: s.sketch, label };     // a curve in space
      return { kind: 'sketch', sketch: s.sketch, ent: (s.kind === 'skpoint' ? 'pt:' : 'cv:') + s.entity, label };
    default: return { kind: 'other', label };
  }
}

const SK_WORDS = { length: 'Length', distance: 'Distance', hDistance: 'Distance', vDistance: 'Distance', diameter: 'Diameter', radius: 'Radius', angle: 'Angle' };
/** anchors for what is selected now, in the 3D view or in the open sketch */
function selected() {
  const s = sketch.active;
  if (!s) return app.selection.map((x) => anchorOf(x, activeTab()));
  const sk = s.d.f.sketch;
  return [...s.selected].map((key) => {
    const id = key.slice(3), pre = key.slice(0, 2);
    const c = pre === 'cv' && sk.curves.find((x) => x.id === id), k = pre === 'cn' && sk.cons.find((x) => x.id === id);
    const what = c ? c.type[0].toUpperCase() + c.type.slice(1) : k ? (k.value != null ? `${SK_WORDS[k.type] || 'Dimension'} ${+(+k.value).toFixed(3)}` : `${k.type} constraint`) : 'Point';
    return { kind: 'sketch', sketch: s.d.f.id, ent: key, label: `${what} of ${s.d.f.name}` };
  });
}

// ------------------------------------------------------------ anchors -> where they are now
function studioOf(a, t) {
  if (!a.inst) return t?.type === 'simulation' ? t.studio : t?.id;
  return t?.instances?.find((i) => i.id === nodeOf(a.inst))?.studio;
}
const partOf = (a, t) => app.results[studioOf(a, t)]?.parts?.find((p) => p.id === a.part) || null;
const sigCache = new WeakMap();        // part -> its signatures
function sigs(part, k) {
  const c = sigCache.get(part) || sigCache.set(part, {}).get(part);
  return (c[k] ||= sigsOf(part, k));
}
const found = new WeakMap();           // anchor -> { part, state, i, sig }

const before = new Map();              // "Part Design|part|kind" -> { part, sigs }: how it was when the anchors were last right
let kept = null;                       // { tab, anchors }: the selection while an AI agent's change is being built

/** After a rebuild: put every pin back on its face, edge or corner, and note which ones are gone. */
function follow() {
  const changed = new Set(), jobs = new Map(), fine = new Map();
  const list = all().map((c) => ({ id: c.id, tab: c.tab, anchors: c.anchors || [] }));
  if (kept) list.push({ id: null, ...kept });
  for (const { id, tab, anchors } of list) {
    const t = tabById(tab);
    for (const a of anchors) {
      if (!a.at) continue;
      const part = partOf(a, t);
      if (!part || found.get(a)?.part === part) continue;
      const sid = studioOf(a, t), key = `${sid}|${a.part}|${a.at.k}`;
      if (!fine.has(sid)) fine.set(sid, resultCurrent(sid));
      if (id ? !fine.get(sid) : !resultLatest(sid)) continue;       // rolled back, or a feature failed: not the time to move pins
      if (!jobs.has(key)) jobs.set(key, { part, whole: fine.get(sid), anchors: [] });
      jobs.get(key).anchors.push([a, id]);
    }
  }
  for (const [key, { part, whole, anchors }] of jobs) {
    const k = key.split('|').pop(), now = sigs(part, k), was = before.get(key)?.sigs || null;
    for (const [a, id] of anchors) {
      const r = locate(a.at, now, was, a.gone);
      if (r.state === 'moved') { a.at = r.sig; r.state = 'ok'; if (id) changed.add(id); }
      if (r.state === 'gone' && was && !a.gone) { a.gone = true; if (id) changed.add(id); }
      if (r.state === 'ok' && a.gone) { delete a.gone; if (id) changed.add(id); }
      found.set(a, { part, ...r });
    }
    if (whole) before.set(key, { part, sigs: now });
  }
  if (changed.size) commentsChanged(...changed);
}

/** { state: 'ok' | 'guess' | 'gone' | 'unknown', i? } */
function stateOf(a, t) {
  if (!t) return { state: 'gone' };
  if (a.inst && !t.instances?.some((i) => i.id === nodeOf(a.inst))) return { state: 'gone' };
  const feature = (id) => ({ state: id && !t.features?.some((f) => f.id === id) && sketch.active?.d.f.id !== id ? 'gone' : 'ok' });
  if (a.kind === 'mate') return { state: t.mates?.some((m) => m.id === a.mate) ? 'ok' : 'gone' };
  if (a.kind === 'sketch') {
    const sk = sketch.active?.d.f.id === a.sketch ? sketch.active.d.f.sketch : t.features?.find((f) => f.id === a.sketch)?.sketch;
    const id = a.ent.slice(3);
    return { state: !sk ? 'gone' : a.ent[0] === 'p' ? (sk.points[id] ? 'ok' : 'gone') : (a.ent.startsWith('cv') ? sk.curves : sk.cons).some((x) => x.id === id) ? 'ok' : 'gone' };
  }
  if (['feature', 'plane', 'region'].includes(a.kind)) return feature(a.feature || a.sketch);
  if (!a.part) return { state: 'ok' };
  const part = partOf(a, t);
  if (!part) { const sid = studioOf(a, t); return { state: app.results[sid] && resultCurrent(sid) ? 'gone' : 'unknown' }; }
  if (!a.at) return { state: 'ok', part };
  let f = found.get(a);
  if (f?.part !== part) found.set(a, f = { part, ...locate(a.at, sigs(part, a.at.k), null, a.gone) });
  return f;
}

// ------------------------------------------------------------ where a pin is drawn
const spots = new WeakMap();      // signature holder -> point on the surface, in the part's coordinates
function spotOf(f, a) {
  let p = spots.get(f);
  if (p) return p;
  p = f.sig.c;
  if (a.kind === 'face') {        // the middle of a ring or a hole is not on it: the triangle nearest to it is
    const g = f.part.groups?.find((x) => x[2] === f.i), { verts: v, idx } = f.part;
    let bd = Infinity, best = null;
    const step = g ? Math.max(1, Math.floor(g[1] / 2000)) : 1;
    for (let n = 0; g && n < g[1]; n += step) {
      const q = [0, 1, 2].map((k) => (v[idx[(g[0] + n) * 3] * 3 + k] + v[idx[(g[0] + n) * 3 + 1] * 3 + k] + v[idx[(g[0] + n) * 3 + 2] * 3 + k]) / 3);
      const d = (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + (q[2] - p[2]) ** 2;
      if (d < bd) { bd = d; best = q; }
    }
    if (best && (!f.sig.n || f.sig.t !== 'plane' || bd > 1e-6) && !(f.sig.t === 'plane' && inside(f.part, g, p))) p = best;
  }
  spots.set(f, p);
  return p;
}
function inside(part, g, p) {      // is p on one of the face's triangles?
  const { verts: v, idx } = part, V = (i) => new THREE.Vector3(v[i * 3], v[i * 3 + 1], v[i * 3 + 2]), q = new THREE.Vector3(...p), tri = new THREE.Triangle();
  if (!g || g[1] > 5000) return false;
  for (let n = g[0]; n < g[0] + g[1]; n++) { tri.set(V(idx[n * 3]), V(idx[n * 3 + 1]), V(idx[n * 3 + 2])); if (tri.containsPoint(q)) return true; }
  return false;
}
const boxMid = (o) => { const b = new THREE.Box3().setFromObject(o); return b.isEmpty() ? null : b.getCenter(new THREE.Vector3()); };
const groupOf = (owner) => [...vp.parts.children, ...vp.asm.children].find((g) => g.userData.kind === 'partGroup' && (g.userData.inst || g.userData.part) === owner);

function worldOf(a, t) {
  const f = stateOf(a, t);
  if (f.state === 'gone' || f.state === 'unknown') return null;
  if (a.kind === 'part' || a.at) {
    const g = groupOf(a.inst || a.part);
    if (!g) return null;
    const b = f.part.bbox;
    const p = a.at ? spotOf(f, a) : b ? [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2] : null;
    g.updateWorldMatrix(true, false);
    return p ? new THREE.Vector3(...p).applyMatrix4(g.matrixWorld) : boxMid(g);
  }
  if (a.kind === 'instance') { const g = groupOf(a.inst) || vp.asm.children.find((x) => nodeOf(x.userData.inst) === a.inst); return g ? boxMid(g) : null; }
  if (a.kind === 'region') return new THREE.Vector3(...a.c);
  if (a.kind === 'plane') { const g = [...vp.planes.children, ...vp.datums.children].find((x) => x.children[0]?.userData.key === 'p|' + (a.feature || a.name)); return g?.userData.labelAt?.clone?.() || null; }
  if (a.kind === 'sketch' && sketch.active?.d.f.id === a.sketch) {
    const sk = sketch.active.d.f.sketch, id = a.ent.slice(3), c = sk.curves.find((x) => x.id === id), k = sk.cons.find((x) => x.id === id);
    const ps = c ? ['p1', 'p2', 's', 'e', 'c'].map((n) => sk.points[c[n]]).filter(Boolean).slice(0, 2) : sk.points[id] ? [sk.points[id]] : [];
    const q = k?.pos || (ps.length && [ps.reduce((s, p) => s + p.x, 0) / ps.length, ps.reduce((s, p) => s + p.y, 0) / ps.length]);
    return q ? vp.sk2w(sketch.active.frame, q) : null;
  }
  if (a.kind === 'sketch') {
    const o = findKey(`l|${a.sketch}|${a.ent.slice(3)}`) || vp.sketches.children.find((g) => g.userData.sketch === a.sketch);
    return o ? boxMid(o) : null;
  }
  if (a.kind === 'feature') {
    const g = vp.sketches.children.find((x) => x.userData.sketch === a.feature) || vp.parts.children.find((x) => String(x.userData.part || '').startsWith(a.feature + '.'));
    return g ? boxMid(g) : null;
  }
  return null;
}

let pinHost = null, active = null;        // active: id of the comment the panel stands at
const pins = new Map();                   // comment id -> button
function layoutPins() {
  if (!pinHost) return;
  const t = activeTab(), live = new Set(), used = new Map(), own = TAB_KINDS[t?.type]?.ownsView;
  for (const c of own ? [] : all()) {
    if (c.tab !== t.id || (!isOpen(c) && c.id !== active)) continue;
    let w = null;
    for (const a of c.anchors || []) if ((w = worldOf(a, t))) break;
    if (!w) continue;
    const p = vp.project(w), slot = `${Math.round(p.x / 12)},${Math.round(p.y / 12)}`, n = used.get(slot) || 0;
    used.set(slot, n + 1);
    live.add(c.id);
    let b = pins.get(c.id);
    if (!b) {
      b = el('button', { class: 'cm-pin', onclick: () => { openComments(c.id); jump(c.id); } });
      pins.set(c.id, b);
      pinHost.append(b);
    }
    const text = String(c.n), cls = 'cm-pin' + (c.id === active ? ' on' : '') + (isOpen(c) ? '' : ' done'), tr = `translate(${Math.round(p.x + n * 20)}px, ${Math.round(p.y)}px)`;
    if (b.textContent !== text) b.textContent = text;
    if (b.className !== cls) b.className = cls;
    if (b.style.transform !== tr) b.style.transform = tr;
    if (b.title !== c.text) b.title = c.text;
  }
  for (const [id, b] of pins) if (!live.has(id)) { b.remove(); pins.delete(id); }
}

// ------------------------------------------------------------ the picture: what the user saw, selection circled
function picture(anchors) {
  const t = activeTab();
  if (TAB_KINDS[t.type]?.ownsView || !vp.canvas.width || !vp.canvas.height) return null;
  try {
    vp.renderer.render(vp.scene, vp.camera);
    const w = Math.min(1000, vp.canvas.width), k = w / vp.canvas.clientWidth, h = Math.round(w * vp.canvas.height / vp.canvas.width);
    const c = el('canvas', { width: w, height: h }), g = c.getContext('2d');
    g.fillStyle = '#fff'; g.fillRect(0, 0, w, h);
    g.drawImage(vp.canvas, 0, 0, w, h);
    g.lineWidth = 3; g.strokeStyle = '#e8590c';
    for (const a of anchors) {
      const p = worldOf(a, t);
      if (!p) continue;
      const q = vp.project(p);
      g.beginPath(); g.arc(q.x * k, q.y * k, 22, 0, 7); g.stroke();
    }
    return c.toDataURL('image/jpeg', 0.82);
  } catch { return null; }
}
const round = (v, n = 5) => v.map((x) => +x.toFixed(n));
function viewNow(t) {
  if (TAB_KINDS[t.type]?.ownsView) return null;
  const sec = sectionOf(t.id), ex = explodeNow();
  return { q: round(vp.camera.quaternion.toArray(), 6), t: round(vp.target.toArray(), 4), h: +(vp.viewHeight / vp.camera.zoom).toFixed(4), ...(sec ? { section: { ...sec } } : {}), ...(ex ? { explode: ex } : {}) };
}

// ------------------------------------------------------------ writing
const mine = new Map();      // "id|text" -> was it typed on this computer?
const sigKey = (e) => `${e.id}|${e.text}`;
/** e: a comment or a reply the user wrote just now (or approved). Signed by the engine, so that agents know it is theirs. */
async function own(e, c) {
  const text = e.text;
  mine.set(sigKey(e), true);
  const sig = (await api('/api/comments/sign', { items: [{ id: e.id, text }] })).sigs[0];
  // a save or an agent's answer may have replaced the object meanwhile
  const now = byId(c.id), x = e === c || e.id === c.id ? now : now?.replies?.find((r) => r.id === e.id);
  if (x && x.text === text) { x.sig = sig; commentsChanged(c.id); }
}

function add(text) {
  const t = activeTab(), anchors = selected(), now = Date.now();
  const c = { id: uid('N'), n: Math.max(0, ...all().map((x) => x.n || 0)) + 1, text, time: now, tab: t.id, anchors, view: viewNow(t), picture: null,
    status: 'open', by: 'user', replies: [], changed: now, edited: now };
  const jpeg = picture(anchors);
  mine.set(sigKey(c), true);
  (app.doc.comments ||= []).push(c);
  follow();                       // remembers the part as it is now, so the pin can follow it
  active = null;
  commentsChanged(c.id);
  own(c, c).catch(() => {});
  if (jpeg) api('/api/comments/picture', { jpeg }).then((r) => { const x = byId(c.id); if (x) { x.picture = r.file; commentsChanged(c.id); } }).catch(() => {});
  // ready for the next one
  if (sketch.active) sketch.active.selected.clear();
  else { app.selection = []; app.emit('selection'); }
  vp.requestRender();
  return c;
}

function setStatus(c, status) { Object.assign(c, { status, changed: Date.now() }); commentsChanged(c.id); }
function reply(c, text) {
  const r = { id: uid('R'), by: 'user', text, time: Date.now() };
  mine.set(sigKey(r), true);
  (c.replies ||= []).push(r);
  if (!isOpen(c)) Object.assign(c, { status: 'open', changed: Date.now() });       // "still too thin": there is something left to do
  commentsChanged(c.id);
  own(r, c).catch(() => {});
}
async function editText(c) {
  const ta = el('textarea', { class: 'cm-text', rows: 4 });
  ta.value = c.text;
  const r = await modal(`Comment ${c.n}`, ta, [{ label: 'Cancel', value: null }, { label: 'Save', primary: true, value: 'ok' }]);
  const x = byId(c.id), text = ta.value.trim();
  if (r !== 'ok' || !x || !text || text === x.text) return;
  Object.assign(x, { text, edited: Date.now() });
  mine.set(sigKey(x), true);
  commentsChanged(x.id);
  own(x, x).catch(() => {});
}
async function remove(c) {
  const r = await modal(`Delete comment ${c.n}`, el('div', {}, 'It is deleted with its answers. This can’t be undone.'), [{ label: 'Cancel', value: null }, { label: 'Delete', primary: true, value: 'ok' }]);
  if (r !== 'ok') return;
  app.doc.comments = all().filter((x) => x.id !== c.id);
  commentsChanged(c.id);
}

// ------------------------------------------------------------ going to one
const refOf = (a, t) => {
  const f = stateOf(a, t), owner = a.inst || a.part;
  if (f.state === 'gone' || f.state === 'unknown') return null;
  switch (a.kind) {
    case 'face': case 'edge': return { kind: a.kind, part: a.part, owner, keys: [`${a.kind[0]}|${owner}|${f.i}`], label: a.label };
    case 'vertex': return { kind: 'vertex', part: a.part, owner, p: f.sig.c, label: a.inst ? t.instances.find((i) => i.id === nodeOf(a.inst))?.name : partName(t, a.part) };
    case 'part': return { kind: 'part', part: a.part, owner, label: a.label };
    case 'instance': return { kind: 'instance', inst: a.inst, label: a.label };
    case 'feature': return { kind: 'feature', id: a.feature, label: a.label };
    case 'mate': return { kind: 'mate', id: a.mate, label: a.label };
    case 'plane': return { kind: 'plane', key: 'p|' + (a.feature || a.name), label: a.label };
    case 'region': {
      const rs = app.results[t.id]?.sketches?.find((s) => s.id === a.sketch)?.regions || [];
      const d = (r) => Math.hypot(r.c[0] - a.c[0], r.c[1] - a.c[1], r.c[2] - a.c[2]);
      const i = rs.reduce((m, r, k) => (m < 0 || d(r) < d(rs[m]) ? k : m), -1);
      return i < 0 ? null : { kind: 'region', key: `r|${a.sketch}|${i}`, label: a.label };
    }
    case 'sketch': return { kind: 'feature', id: a.sketch, label: a.label };
    default: return null;
  }
};
async function selectAnchors(anchors) {
  const t = activeTab();
  // one that is hidden now must not keep the others from being shown
  app.selection = []; app.emit('selection');
  for (const r of anchors.map((a) => refOf(a, t)).filter(Boolean)) await select({ items: [r], add: true }).catch(() => {});
}

/** show a comment: its tab, the view it was written in, and what it is pinned to, selected */
async function jump(id) {
  const c = byId(id), t = c && tabById(c.tab);
  if (!c) return;
  setActive(id);
  if (!t) { toast('The tab this comment was on was deleted'); return; }
  if (app.isEditing()) {
    if (t.id !== activeTab().id) toast('Finish the open dialog or sketch first to go to this comment');
    return;
  }
  await showTab(t.id);
  const v = c.view;
  if (v && !TAB_KINDS[t.type]?.ownsView) {
    if (v.section) setSection(t, { ...v.section });
    if (v.explode && t.type === 'assembly') setExplode(t, v.explode / 100);
    vp.onViewChange.forEach((f) => f('user'));
    hooks.freeCamera();
    vp.target.set(...v.t);
    vp.camera.zoom = vp.viewHeight / v.h;
    vp.camera.updateProjectionMatrix();
    vp.placeCamera(new THREE.Quaternion(...v.q));
  }
  await selectAnchors(c.anchors || []);
  vp.requestRender();
}
/** an AI agent shows the user a comment */
export async function showComment(id) {
  if (!byId(id)) throw new Error('That comment is not in the document this window shows');
  openComments(id);
  await jump(id);
}

// ------------------------------------------------------------ the panel
const side = () => document.getElementById('rightPanel');
export const commentsOpen = () => !side().hidden && side().dataset.panel === 'comments';
let box = null;                    // the input at the top stays the same element, so nothing typed is lost when the list changes
const replies = new Map();         // comment id -> reply being typed
let showDone = false, news = false;

export function toggleComments() { if (commentsOpen()) { side().hidden = true; setActive(null); vp.resize(); } else openComments(); }
export function openComments(id = null) {
  const was = commentsOpen();
  side().hidden = false; side().dataset.panel = 'comments';
  news = false;
  if (id) { active = id; if (byId(id) && !isOpen(byId(id))) showDone = true; }
  render();
  if (!was) vp.resize();
  if (id) side().querySelector(`[data-comment="${id}"]`)?.scrollIntoView({ block: 'nearest' });
  else box.ta.focus();
}
/** "Comment…" in a menu: on this, or on everything selected when it is part of that */
export function commentOn(item) {
  if (item && !app.selection.some((s) => s.key === item.key || (item.kind === 'instance' && s.inst === item.inst))) { app.selection = [item]; app.emit('selection'); }
  openComments();
}
function setActive(id) { active = id; if (commentsOpen()) render(); vp.requestRender(); }

function makeBox() {
  const ta = el('textarea', { class: 'cm-text', rows: 3, placeholder: 'What should change here?' }), on = el('div', { class: 'cm-on' });
  const send = () => { const text = ta.value.trim(); if (!text) { ta.focus(); return; } ta.value = ''; add(text); ta.focus(); };
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
    if (e.key === 'Escape') { e.stopPropagation(); ta.blur(); }
  });
  const btn = el('button', { class: 'btn primary', onclick: send, title: 'Enter. Shift+Enter starts a new line' }, 'Add comment');
  box = { root: el('div', { class: 'cm-new' }, on, ta, btn), ta, on };
}
function paintOn() {
  if (!box) return;
  const list = selected();
  box.on.replaceChildren(...(list.length ? [el('span', { class: 'cm-dim' }, 'On '), ...list.slice(0, 6).map((a) => el('span', { class: 'cm-chip' }, a.label)), list.length > 6 ? el('span', { class: 'cm-dim' }, `and ${list.length - 6} more`) : '']
    : [el('span', { class: 'cm-dim' }, `Click what you mean in the model, one thing or several. With nothing selected the comment is about ${activeTab().name}.`)]));
}

const when = (ms) => { const d = new Date(ms), today = new Date().toDateString() === d.toDateString(); return d.toLocaleString([], today ? { timeStyle: 'short' } : { dateStyle: 'medium', timeStyle: 'short' }); };
const foreign = (e) => e.by !== 'agent' && mine.get(sigKey(e)) === false;
let asking = false;
async function checkMine() {
  const items = all().flatMap((c) => [c, ...(c.replies || [])]).filter((e) => e.by !== 'agent' && !mine.has(sigKey(e)));
  if (!items.length || asking) return;
  asking = true;
  try {
    const { here } = await api('/api/comments/check', { items: items.map(({ id, text, sig }) => ({ id, text, sig })) });
    items.forEach((e, i) => { if (!mine.has(sigKey(e))) mine.set(sigKey(e), here[i]); });
    if (commentsOpen()) render();
  } catch { /* the engine is restarting: next time */ } finally { asking = false; }
}
function approve(c) {
  for (const e of [c, ...(c.replies || [])]) if (foreign(e)) own(e, c).catch(() => {});
  render();
}

function card(c) {
  const t = tabById(c.tab), states = (c.anchors || []).map((a) => stateOf(a, t).state), here = c.tab === activeTab().id;
  const link = (label, fn, title) => el('a', { title, onclick: (e) => { e.stopPropagation(); fn(); } }, label);
  const ta = el('textarea', { class: 'cm-text', rows: 1, placeholder: isOpen(c) ? 'Add to this…' : 'Not right yet? Say what is missing', 'data-reply': c.id });
  ta.value = replies.get(c.id) || '';
  ta.addEventListener('input', () => replies.set(c.id, ta.value));
  ta.addEventListener('click', (e) => e.stopPropagation());
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); const v = ta.value.trim(); replies.delete(c.id); ta.value = ''; if (v) reply(byId(c.id) || c, v); }
    if (e.key === 'Escape') { e.stopPropagation(); ta.blur(); }
  });
  const others = [c, ...(c.replies || [])].some(foreign);
  return el('div', { class: 'cm-card' + (c.id === active ? ' on' : '') + (isOpen(c) ? '' : ' done'), 'data-comment': c.id, onclick: () => jump(c.id) },
    el('div', { class: 'cm-top' }, el('span', { class: 'cm-num' }, c.n), el('span', { class: 'cm-dim' }, `${c.by === 'agent' ? 'AI agent, ' : ''}${here ? '' : nameOfTab(c) + ', '}${when(c.time)}`)),
    el('div', { class: 'cm-body' }, c.text),
    c.anchors?.length ? el('div', { class: 'cm-on' }, c.anchors.slice(0, 6).map((a, i) => el('span', { class: 'cm-chip' + (states[i] === 'gone' ? ' gone' : ''), title: states[i] === 'gone' ? 'No longer in the model'
      : states[i] === 'guess' ? 'The model changed while it was closed: this is the nearest one' : null }, a.label + (states[i] === 'gone' ? ' (gone)' : states[i] === 'guess' ? ' (nearest)' : ''))),
    c.anchors.length > 6 ? el('span', { class: 'cm-dim' }, `and ${c.anchors.length - 6} more`) : null) : null,
    c.picture && c.id === active ? el('img', { class: 'cm-pic', src: `/api/comments/picture?file=${c.picture}`, alt: 'The view when this was written', onclick: (e) => { e.stopPropagation(); bigPicture(c); } }) : null,
    (c.replies || []).map((r) => el('div', { class: 'cm-reply' + (r.by === 'agent' ? ' ai' : '') }, el('b', {}, r.by === 'agent' ? 'AI agent' : foreign(r) ? 'Someone else' : 'You'), ' ', r.text, el('span', { class: 'cm-dim' }, ' ' + when(r.time)))),
    others ? el('div', { class: 'cm-foreign' }, 'Written on another computer. An AI agent asks you before it acts on it. ', link('It’s fine, allow it', () => approve(c))) : null,
    c.id === active ? ta : null,
    el('div', { class: 'cm-acts' }, isOpen(c) ? link('Mark done', () => setStatus(c, 'done')) : link('Reopen', () => setStatus(c, 'open')), c.by === 'agent' ? null : link('Edit', () => editText(c)), link('Delete', () => remove(c))));
}
function bigPicture(c) { modal(`Comment ${c.n}`, el('img', { class: 'cm-big', src: `/api/comments/picture?file=${c.picture}` })); }

function render() {
  const rp = side();
  if (!commentsOpen()) return;
  if (!box) makeBox();
  const list = all(), open = list.filter(isOpen), done = list.filter((c) => !isOpen(c)).sort((a, b) => b.changed - a.changed);
  const typing = document.activeElement, rid = typing?.dataset?.reply, sel = rid && [typing.selectionStart, typing.selectionEnd], inBox = typing === box.ta, top = rp.scrollTop;
  paintOn();
  const ask = `Work through my open comments in GromaCAD (document "${app.docName}").`;
  rp.replaceChildren(
    el('div', { class: 'panel-head' }, el('span', {}, 'Comments', el('span', { class: 'count' }, `(${open.length})`)), el('button', { class: 'icon-btn', title: 'Close', html: icons.xs, onclick: toggleComments })),
    box.root,
    ...(open.length ? [el('div', { class: 'cm-ask' }, `Tell your AI: “${ask}”`, el('button', { class: 'btn', onclick: () => navigator.clipboard?.writeText(ask).then(() => toast('Copied. Paste it to your AI'), () => toast('Could not copy')) }, 'Copy'))] : []),
    ...open.map(card),
    ...(done.length ? [el('button', { class: 'cm-more', onclick: () => { showDone = !showDone; render(); } }, `${showDone ? 'Hide' : 'Show'} done (${done.length})`), ...(showDone ? done.map(card) : [])] : []));
  rp.scrollTop = top;
  if (inBox) box.ta.focus();
  if (rid) { const ta = rp.querySelector(`[data-reply="${rid}"]`); if (ta) { ta.focus(); ta.setSelectionRange(...sel); } }
  checkMine();
}
function badge() {
  const b = document.getElementById('commentsBtn'), n = all().filter(isOpen).length;
  b.replaceChildren(ico('comment', 'ico'), el('span', {}, n ? `Comments (${n})` : 'Comments'));
  b.classList.toggle('news', news);
}

let hooks = {};
export function initComments(h) {
  hooks = h;
  pinHost = el('div', { id: 'pins' });
  document.getElementById('labels').after(pinHost);
  vp.afterRender = layoutPins;
  document.getElementById('commentsBtn').addEventListener('click', toggleComments);
  const paint = () => { badge(); render(); vp.requestRender(); };
  let answers = 0;
  const count = () => all().reduce((s, c) => s + (c.replies || []).filter((r) => r.by === 'agent').length + (c.by === 'agent' ? 1 : 0), 0);
  const heard = () => {          // an agent said something
    const n = count();
    if (n > answers) { if (!commentsOpen()) news = true; toast('An AI agent answered in Comments'); }
    answers = n;
  };
  app.on('newdoc', () => { before.clear(); replies.clear(); kept = null; active = null; news = false; showDone = false; if (box) box.ta.value = ''; });
  app.on('tab', () => { answers = count(); paint(); });
  app.on('doc', () => { follow(); heard(); paint(); });
  app.on('comments', (fromEngine) => { if (fromEngine) { follow(); heard(); } paint(); });
  app.on('results', () => { follow(); restoreSelection(); if (commentsOpen()) render(); });
  app.on('selection', () => { if (kept && app.selection.length) kept = null; if (commentsOpen()) paintOn(); });
  app.on('sketch:tool', () => { if (commentsOpen()) paintOn(); });
  for (const e of ['sketch:enter', 'sketch:exit:done']) app.on(e, () => { if (commentsOpen()) render(); });
  // what the user had selected stays selected through an AI agent's change, so that "a bit more" still has something to point at
  app.on('external:before', () => { kept = app.selection.length ? { tab: activeTab().id, anchors: selected() } : null; if (kept) follow(); });
  badge();
}
function restoreSelection() {
  if (!kept || app.selection.length) return;
  const t = activeTab();
  if (t.id !== kept.tab) { kept = null; return; }
  const ids = new Set(kept.anchors.filter((a) => a.part || a.inst).map((a) => studioOf(a, t)).filter((id) => tabById(id)));
  if (![...ids].every(resultLatest)) return;
  const { anchors } = kept;
  kept = null;
  selectAnchors(anchors.filter((a) => a.kind !== 'sketch'));
}
