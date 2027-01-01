// What a mesh import looks like while it is converted (engine/meshjobs.py): the mesh itself as soon as it is read, then
// the faces found in it, colored as they come, with the real figures below. None of it can be picked: the part is there
// when the rebuild answers. "Keep triangles" ends the search at any moment.
import * as THREE from 'three';
import { activeTab, app, commit, neededIds, tabById } from './state.js';
import { activeDialog } from './dialogs.js';
import { api, el } from './util.js';
import { vp } from './viewport.js';

const UNITS = { mm: 1, cm: 10, m: 1000, in: 25.4, ft: 304.8 };
const watches = new Set();       // rebuilds on their way that may wait for a mesh: { id, key, seq, features, seen }
const shown = new Map();         // conversion -> { group, mesh, kinds, pos, tri, parts }
let timer = 0, card = null;

const isMesh = (f) => f.type === 'import' && !f.suppressed && /\.(stl|obj|3mf|ply|off|amf)$/i.test(f.file || '');

/** follow a rebuild until done() is called; nothing to do for one without imported meshes */
export function watchMesh(id, body) {
  if (!body.features.slice(0, body.rollback ?? undefined).some(isMesh)) return null;
  const w = { id, key: body.key, seq: body.seq, features: body.features, t0: performance.now(), job: null };
  watches.add(w);
  if (!timer) timer = setTimeout(tick, 250);
  return () => { watches.delete(w); if (!watches.size) clear(); };
}

// a dialog was closed: nobody waits for its preview, so the engine can stop
app.on('dialog', (d) => {
  if (d) return;
  for (const w of watches) if (w.key.endsWith(':p') && w.job) api('/api/regen/drop', { key: w.key, seq: w.seq + 0.7 }).catch(() => {});
});

function clear() {
  clearTimeout(timer);
  timer = 0;
  for (const k of [...shown.keys()]) remove(k);
  card?.remove();
  card = null;
}

function remove(k) {
  const s = shown.get(k);
  shown.delete(k);
  if (!s?.group) return;
  for (const g of new Set(s.group.children.map((m) => m.geometry))) g.dispose();
  vp.meshLive.remove(s.group);
  vp.requestRender();
}

async function tick() {
  timer = 0;
  const all = new Map();
  for (const w of [...watches]) {
    if (!neededIds().has(w.id)) continue;
    try {
      const { jobs } = await api(`/api/mesh/live?key=${encodeURIComponent(w.key)}`);
      for (const j of jobs) { w.job = j; w.t0 = Math.min(w.t0, performance.now() - 1000 * j.seconds); all.set(j.job, { w, j }); }
      if (!jobs.length && w.job && !all.has(w.job.job)) all.set(w.job.job, { w, j: { ...w.job, stage: 'view' } });      // converted: the part is being built
    } catch { /* the rebuild itself reports a lost engine */ }
  }
  if (!watches.size) return clear();
  for (const k of [...shown.keys()]) if (!all.has(k)) remove(k);
  for (const [k, { w, j }] of all) {
    try { await draw(k, w, j); } catch { /* over meanwhile */ }
    if (!watches.size) return clear();
  }
  paintCard([...all.values()]);
  if (watches.size && !timer) timer = setTimeout(tick, 300);
}

const bytes = async (job, name) => {
  const r = await fetch(`/api/mesh/data?job=${job}&name=${name}`);
  if (!r.ok) throw new Error('over');
  return r.arrayBuffer();
};

async function draw(k, w, j) {
  let s = shown.get(k);
  if (!s) shown.set(k, s = { mesh: 0, kinds: 0 });
  if (!vp.meshLive) { vp.meshLive = new THREE.Group(); vp.scene.add(vp.meshLive); }
  if (j.stage !== 'view' && j.mesh && s.mesh !== j.mesh) {
    const buf = await bytes(k, 'mesh' + j.mesh);
    if (shown.get(k) !== s) return;
    const [n, m] = new Uint32Array(buf, 0, 2);
    const empty = !vp.parts.children.length && !vp.meshLive.children.length;
    if (s.group) { shown.delete(k); const old = s; shown.set(k, s = { mesh: 0, kinds: 0 }); for (const g of new Set(old.group.children.map((x) => x.geometry))) g.dispose(); vp.meshLive.remove(old.group); }
    s.pos = new Float32Array(buf, 8, 3 * n);
    s.tri = new Uint32Array(buf, 8 + 12 * n, 3 * m);
    s.mesh = j.mesh;
    build(s, m);
    color(s, new Uint8Array(m));
    vp.meshLive.add(s.group);
    place(s, w.features.find((f) => f.id === j.feature) || {}, j.find);
    if (empty && w.id === activeTab().id) vp.fit();
  }
  if (j.stage !== 'view' && s.group && j.kinds && j.kinds !== s.kinds) {
    const kinds = new Uint8Array(await bytes(k, 'kinds'));
    if (shown.get(k) !== s) return;
    if (kinds.length === s.tri.length / 3) { s.kinds = j.kinds; color(s, kinds); }
  }
  if (s.group) s.group.visible = w.id === activeTab().id;
  vp.requestRender();
}

const mat = (color, more) => Object.assign(new THREE.MeshLambertMaterial({ color, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1, ...more }), { shared: true });
let M = null;
function build(s, m) {
  M ||= { left: mat(0xc9ced4, { flatShading: true }), flat: mat(0x6ea3e8, { flatShading: true }), round: mat(0x6cc08b),
    wire: Object.assign(new THREE.MeshBasicMaterial({ color: 0x7d8793, wireframe: true, transparent: true, opacity: 0.45, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }), { shared: true }) };
  const pos = new THREE.BufferAttribute(s.pos, 3);
  const mesh = (material) => {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', pos);
    return new THREE.Mesh(g, material);
  };
  s.parts = [mesh(M.left), mesh(M.flat), mesh(M.round)];
  s.parts[2].geometry.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(s.pos.length), 3));
  s.group = new THREE.Group();
  s.group.add(...s.parts);
  if (m <= 150000) s.group.add(new THREE.Mesh(s.parts[0].geometry, M.wire));      // the triangles that are still loose
  for (const x of s.group.children) x.frustumCulled = false;
}

/** kinds: per triangle 0 still a triangle, 1 flat, 2 round */
function color(s, kinds) {
  const n = [0, 0, 0], t = s.tri, p = s.pos;
  for (let i = 0; i < kinds.length; i++) n[kinds[i]]++;
  const idx = n.map((c) => new Uint32Array(3 * c)), at = [0, 0, 0];
  const nrm = s.parts[2].geometry.attributes.normal;
  nrm.array.fill(0);
  for (let i = 0; i < kinds.length; i++) {
    const k = kinds[i], a = t[3 * i], b = t[3 * i + 1], c = t[3 * i + 2];
    idx[k][at[k]++] = a; idx[k][at[k]++] = b; idx[k][at[k]++] = c;
    if (k !== 2) continue;            // round areas are shaded smoothly
    const x = 3 * a, y = 3 * b, z = 3 * c;
    const ux = p[y] - p[x], uy = p[y + 1] - p[x + 1], uz = p[y + 2] - p[x + 2], vx = p[z] - p[x], vy = p[z + 1] - p[x + 1], vz = p[z + 2] - p[x + 2];
    const nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
    for (const q of [x, y, z]) { nrm.array[q] += nx; nrm.array[q + 1] += ny; nrm.array[q + 2] += nz; }
  }
  nrm.needsUpdate = true;
  s.parts.forEach((m, k) => { m.geometry.setIndex(new THREE.BufferAttribute(idx[k], 1)); m.visible = n[k] > 0; });
  if (s.group.children[3]) s.group.children[3].visible = n[0] > 0;
  s.parts[2].geometry.normalizeNormals();
}

/** where the Import feature puts it: the same steps as f_import in engine/regen.py */
function place(s, f, mm) {
  const k = mm ? 1 : UNITS[f.units] || 1, p = s.pos;
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  for (const i of s.tri) for (let c = 0; c < 3; c++) { const v = p[3 * i + c]; if (v < lo[c]) lo[c] = v; if (v > hi[c]) hi[c] = v; }
  const m = new THREE.Matrix4().makeScale(k, k, k), rad = Math.PI / 180;
  const then = (x) => m.premultiply(x), T = (x, y, z) => new THREE.Matrix4().makeTranslation(x, y, z);
  if (f.placement === 'center' || f.placement === 'floor') {
    then(T(-k * (lo[0] + hi[0]) / 2, -k * (lo[1] + hi[1]) / 2, f.placement === 'floor' ? -k * lo[2] : -k * (lo[2] + hi[2]) / 2));
  }
  const r = f.rotation || [0, 0, 0], d = f.position || [0, 0, 0];
  then(new THREE.Matrix4().makeRotationX((+r[0] || 0) * rad));
  then(new THREE.Matrix4().makeRotationY((+r[1] || 0) * rad));
  then(new THREE.Matrix4().makeRotationZ((+r[2] || 0) * rad));
  then(T(+d[0] || 0, +d[1] || 0, +d[2] || 0));
  s.group.matrixAutoUpdate = false;
  s.group.matrix.copy(m);
  s.group.matrixWorldNeedsUpdate = true;
}

// ---- the card with the figures
const num = (n) => (+n || 0).toLocaleString('en-US');
const STEPS = { faces: 'Writing the faces', triangles: 'Joining the triangles', checks: 'Checking the edges' };
export function saying(j) {
  switch (j.stage) {
    case 'wait': return 'Waiting for another mesh to finish';
    case 'start': return 'Starting';
    case 'read': return 'Reading the file';
    case 'simplify': return `Simplifying ${num(j.before)} triangles to ${num(j.to)}`;
    case 'repair': return 'Repairing flaws in the mesh';
    case 'view': return 'Preparing the 3D view';
    case 'find': return 'Looking for flat and round faces' + (j.turn > 1 ? `, pass ${j.turn}` : '');
    default:
      if (j.step && j.n > 1) return `${STEPS[j.step] || 'Building'}: ${j.i ? `${num(j.i)} of ${num(j.n)}` : num(j.n)}`;
      return j.good ? `Building the part: ${num(j.good)} of ${num(j.of)} faces fit so far` : 'Building the part';
  }
}

function paintCard(list) {
  if (!list.length) { card?.remove(); card = null; return; }
  if (!card) document.getElementById('viewport').append(card = el('div', { id: 'meshLive' }));
  const rows = list.map(({ w, j }) => {
    const f = w.features.find((x) => x.id === j.feature) || {}, pct = (x) => `${Math.min(100, 100 * (x || 0)).toFixed(1)}%`;
    let row = card.querySelector(`[data-job="${j.job}"]`);
    if (!row) {
      row = el('div', { class: 'ml-row', 'data-job': j.job },
        el('div', { class: 'ml-head' }, el('b', {}), el('span', { class: 'ml-time' })),
        el('div', { class: 'ml-say' }), el('div', { class: 'ml-bar' }, el('i', { class: 'flat' }), el('i', { class: 'round' })),
        el('div', { class: 'ml-foot' }, el('span', { class: 'ml-found' }),
          j.find ? el('button', { class: 'btn', title: 'Stop looking for faces and import the mesh as it is', onclick: () => keepTriangles(w, j.feature) }, 'Keep triangles') : null));
    }
    row.querySelector('b').textContent = f.label || f.file || 'Imported mesh';
    row.querySelector('.ml-time').textContent = `${Math.round((performance.now() - w.t0) / 1000)} s`;
    row.querySelector('.ml-say').textContent = saying(j);
    const [a, b] = row.querySelectorAll('.ml-bar i');
    // the surface found so far; where there is nothing of it, how far the step is that runs
    const some = j.find && (j.flatArea || 0) + (j.roundArea || 0) > 0.03;
    a.style.width = some ? pct(j.flatArea) : j.stage === 'view' ? '100%' : pct(j.n ? j.i / j.n : 0);
    b.style.width = some ? pct(j.roundArea) : '0';
    row.querySelector('.ml-found').textContent = j.find && j.flat
      ? `${num(j.flat)} flat and ${num(j.round)} round faces, ${Math.floor(100 * ((j.flatArea || 0) + (j.roundArea || 0)))}% of the surface`
      : j.tris ? `${num(j.tris)} triangles` : '';
    const btn = row.querySelector('button');
    if (btn) btn.hidden = j.stage === 'view';
    return row;
  });
  for (const r of [...card.children]) if (!rows.includes(r)) r.remove();
  for (const r of rows) if (!r.parentElement) card.append(r);
}

function keepTriangles(w, id) {
  const d = activeDialog();
  if (d?.f.id === id && d.studio.id === w.id) { d.set('meshFaces', 'triangles', { rebuild: true }); return; }
  const f = tabById(w.id)?.features?.find((x) => x.id === id);
  if (f) commit(() => { f.meshFaces = 'triangles'; });
}
