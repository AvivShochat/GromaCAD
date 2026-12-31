// Organic shapes plugin, window side: the "Edit organically" dialog. Pick a flat face, then sculpt it in the 3D view.
//
// While the dialog is open the feature carries live: true: the engine sends back where the grid lies on the face and
// which points must stay (result.patterns[feature id], from engine/builder.py), checks the sculpt, and leaves the part as
// it was. The face is hidden and drawn here from the sculpting engine (clay.js). OK saves the grid in the feature and the
// engine builds the real thing.
import * as THREE from '../../../vendor/three/three.module.js';
import { el, ico, vp } from '/js/plugin-sdk.js';
import { Clay } from './clay.js';

const BRUSHES = [
  ['grab', 'Grab', 'Take hold of the surface and drag it'],
  ['clay', 'Clay', 'Build up material (Ctrl: push in)'],
  ['inflate', 'Inflate', 'Swell outwards (Ctrl: shrink)'],
  ['smooth', 'Smooth', 'Even out bumps (also Shift with any brush)'],
  ['flatten', 'Flatten', 'Press towards a flat area'],
  ['crease', 'Crease', 'Pull a sharp ridge (Ctrl: cut a groove)'],
  ['erase', 'Erase', 'Bring the surface back to the flat face'],
];
// remembered while the app is open, not saved in documents. size: brush radius as a part of the face's longer side
const brush = { id: 'clay', size: 0.18, strength: 0.5, symU: false, symV: false };
const UNDO_MAX = 60;
let S = null;      // the sculpting session of the open dialog

const V3 = (a) => new THREE.Vector3(...a);
const radius = () => brush.size * Math.max(S.clay.L, S.clay.W);

// ------------------------------------------------------------------ session
function start(d, lay) {
  const from = S?.from || (d.f.disp ? { disp: d.f.disp, scale: d.f.scale, grid: d.f.grid, size: d.f.size } : null);
  stop();
  S = { d, lay, clay: new Clay(lay), undo: [], redo: [], key: keyOf(lay), drag: null };
  S.clay.load(lay.eased ? { ...lay.eased, size: lay.size } : from);
  const { clay } = S;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(clay.pos, 3).setUsage(THREE.DynamicDrawUsage));
  geo.setAttribute('normal', new THREE.BufferAttribute(clay.nrm, 3).setUsage(THREE.DynamicDrawUsage));
  const uv = new Float32Array(clay.mu * clay.mv * 2);
  for (let i = 0, k = 0; i < clay.mu; i++) for (let j = 0; j < clay.mv; j++) { uv[k++] = i / (clay.mu - 1); uv[k++] = j / (clay.mv - 1); }
  geo.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  geo.setIndex(new THREE.BufferAttribute(clay.triangles(), 1));
  S.mask = outlineMask(lay);
  const mat = new THREE.MeshPhongMaterial({ color: 0xb8c4d0, shininess: 25, specular: 0x1a1a1a, side: THREE.DoubleSide,
    polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1, alphaMap: S.mask.map, alphaTest: 0.5 });
  S.mesh = new THREE.Mesh(geo, mat);
  S.mesh.frustumCulled = false;
  const [u, v, n] = [V3(lay.u), V3(lay.v), V3(lay.n)];
  S.axes = [u, v, n]; S.o = V3(lay.o);
  S.group = new THREE.Group();
  S.group.matrixAutoUpdate = false;
  S.group.matrix.makeBasis(u, v, n).setPosition(S.o);
  S.ring = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(Array.from({ length: 64 }, (_, k) =>
    new THREE.Vector3(Math.cos(k * Math.PI / 32), Math.sin(k * Math.PI / 32), 0))),
  new THREE.LineBasicMaterial({ color: 0x1f5bbf, depthTest: false, transparent: true }));
  S.ring.renderOrder = 10; S.ring.visible = false;
  S.group.add(S.mesh, S.ring);
  vp.scene.add(S.group);
  S.oldHandlers = vp.handlers;
  vp.setHover(null);
  vp.handlers = { down, move, up, leave: () => { if (!S?.drag) ringAt(null); } };
  document.addEventListener('keydown', onKey, true);
  save();
  watch();
  paintButtons();
}

function stop() {
  if (!S?.mesh) { S = null; return; }
  clearTimeout(S.timer);
  cancelAnimationFrame(S.raf);
  document.removeEventListener('keydown', onKey, true);
  vp.scene.remove(S.group);
  S.mesh.geometry.dispose(); S.mesh.material.dispose(); S.mask.map?.dispose();
  S.ring.geometry.dispose(); S.ring.material.dispose();
  if (S.hidden) S.hidden.visible = true;
  vp.handlers = S.oldHandlers || null;
  vp.canvas.style.cursor = 'default';
  S = null;
  vp.requestRender();
}

const keyOf = (lay) => JSON.stringify([lay.part, lay.o, lay.u, lay.n, lay.size, lay.grid, lay.lock]);

// the outline as an image: where the grid is not on the face, nothing is drawn. A plain rectangle needs none.
function outlineMask(lay) {
  const [su, sv] = lay.grid.map((x) => x - 3);
  const plain = lay.loops.length === 1 && lay.loops[0].every((x, k) => x === 0 || x === [su, sv][k % 2] || lay.loops[0][k ^ 1] === 0 || lay.loops[0][k ^ 1] === [su, sv][(k ^ 1) % 2]);
  if (plain) return { map: null, inside: () => true };
  const W = 1024, H = Math.max(64, Math.round(1024 * lay.size[1] / lay.size[0]));
  const k = Math.min(1, 2048 / H), w = Math.round(W * k), h = Math.round(H * k);
  const cv = el('canvas', { width: w, height: h }), g = cv.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#000'; g.fillRect(0, 0, w, h);
  g.beginPath();
  for (const lp of lay.loops) {
    for (let i = 0; i < lp.length; i += 2) g[i ? 'lineTo' : 'moveTo'](lp[i] / su * w, (1 - lp[i + 1] / sv) * h);
    g.closePath();
  }
  g.fillStyle = '#fff'; g.fill('evenodd');
  const px = g.getImageData(0, 0, w, h).data;
  return { map: new THREE.CanvasTexture(cv), inside: (uv) => px[(Math.min(h - 1, Math.floor((1 - uv.y) * h)) * w + Math.min(w - 1, Math.floor(uv.x * w))) * 4] > 127 };
}

// the view draws the part again after every rebuild: hide its flat face each time, the sculpted one stands in for it
function watch() {
  if (!S) return;
  S.raf = requestAnimationFrame(watch);
  if (S.hidden && S.hidden.parent?.parent === vp.parts) return;
  S.hidden = null;
  const grp = vp.parts.children.find((g) => g.userData.part === S.lay.part), c = S.lay.c;
  const face = grp?.children.find((m) => m.userData.kind === 'face' && m.userData.planar && m.userData.c && Math.hypot(...m.userData.c.map((x, i) => x - c[i])) < 0.01);
  if (!face) return;
  face.visible = false;
  S.hidden = face;
  S.mesh.material.color.setHex(face.userData.baseColor);
  vp.requestRender();
}

// ------------------------------------------------------------------ brushes
function hitAt(x, y) {
  vp.raycaster.setFromCamera(vp.ndc(x, y), vp.camera);
  S.group.updateMatrixWorld(true);
  S.mesh.geometry.boundingSphere = null; S.mesh.geometry.boundingBox = null;
  const h = vp.raycaster.intersectObject(S.mesh, false).find((q) => S.mask.inside(q.uv));
  if (!h) return null;
  const p = S.group.worldToLocal(h.point.clone());
  return { p: p.toArray(), n: h.face.normal.toArray(), a: h.face.a };
}

function ringAt(h) {
  S.ring.visible = !!h;
  if (h) {
    const k = h.a * 3, n = new THREE.Vector3(S.clay.nrm[k], S.clay.nrm[k + 1], S.clay.nrm[k + 2]);
    S.ring.position.set(...h.p);
    S.ring.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), n);
    S.ring.scale.setScalar(radius());
  }
  vp.canvas.style.cursor = h ? 'crosshair' : 'default';
  vp.requestRender();
}

// a point or a move, and its mirror images about the middle of the face
function mirrored(p, move = false) {
  const { L, W } = S.clay, out = [p];
  if (brush.symU) out.push(...out.map((q) => [move ? -q[0] : L - q[0], q[1], q[2]]));
  if (brush.symV) out.push(...out.map((q) => [q[0], move ? -q[1] : W - q[1], q[2]]));
  return out;
}

function down(e) {
  if (S.from) return;          // a new grid is on its way
  const h = hitAt(e.clientX, e.clientY);
  if (!h) return;
  const id = e.shiftKey ? 'smooth' : brush.id;
  S.drag = { id, before: S.clay.snapshot(), sign: e.ctrlKey || e.metaKey ? -1 : 1, x: e.clientX, y: e.clientY, last: h.p };
  if (id === 'grab') {
    S.drag.holds = mirrored(h.p).map((p) => S.clay.hold(p, radius()));
    S.drag.start = vp.unproject(e.clientX, e.clientY);
  } else touch(h.p, e);
  ringAt(h);
}

function touch(p, e) {
  const press = e.pointerType === 'pen' && e.pressure > 0 ? e.pressure * 1.5 : 1;     // a pen presses harder or softer
  for (const q of mirrored(p)) S.clay.dab(S.drag.id, q, radius(), Math.min(1, brush.strength * press), S.drag.sign);
  S.drag.changed = true;
  redraw();
}

function move(e) {
  const g = S.drag;
  if (!g) { ringAt(hitAt(e.clientX, e.clientY)); return; }
  if (g.id === 'grab') {
    const w = vp.unproject(e.clientX, e.clientY).sub(g.start);
    const dl = S.axes.map((a) => w.dot(a));
    const moves = mirrored(dl, true);
    S.clay.pull(g.holds.map((h, k) => [h, moves[k]]));
    g.changed = true;
    S.ring.position.set(...g.last.map((x, k) => x + dl[k]));
    redraw();
    return;
  }
  // touches a quarter of the brush apart along the way since the last one
  const step = Math.max(2, radius() / vp.worldPerPixel() * 0.25), dx = e.clientX - g.x, dy = e.clientY - g.y, far = Math.hypot(dx, dy);
  let h = null;
  for (let k = 1; k <= Math.min(40, Math.floor(far / step)); k++) {
    const x = g.x + dx * k * step / far, y = g.y + dy * k * step / far;
    h = hitAt(x, y);
    if (h) touch(h.p, e);
    if (k === Math.min(40, Math.floor(far / step))) { g.x = x; g.y = y; }
  }
  if (h) ringAt(h);
}

function up(e) {
  const g = S?.drag;
  if (!g) return;
  if (g.id !== 'grab' || e.clientX !== g.x || e.clientY !== g.y) move(e);      // the last bit of the stroke, before the next frame
  S.drag = null;
  if (g.id === 'grab' && g.changed) { for (const h of g.holds) S.clay.settle(h); redraw(); }
  if (g.changed) changed(g.before);
  ringAt(hitAt(e.clientX, e.clientY));
}

function redraw() {
  S.mesh.geometry.attributes.position.needsUpdate = true;
  S.mesh.geometry.attributes.normal.needsUpdate = true;
  vp.requestRender();
}

// ------------------------------------------------------------------ into the feature
function save() {
  Object.assign(S.d.f, S.clay.encode(), { grid: S.lay.grid, dir: S.lay.u, size: S.lay.size });
}
function changed(before) {
  if (before) { S.undo.push(before); if (S.undo.length > UNDO_MAX) S.undo.shift(); S.redo = []; }
  save();
  S.d.touched.add('disp');
  clearTimeout(S.timer);
  S.timer = setTimeout(() => S?.d.preview(), 350);       // the engine checks it when you pause
  paintButtons();
}
function step(from, to) {
  if (!S || S.drag || !S[from].length) return;
  S[to].push(S.clay.snapshot());
  S.clay.restore(S[from].pop());
  redraw(); changed(null);
}
const undo = () => step('undo', 'redo');
const redo = () => step('redo', 'undo');
function flat() {
  if (!S || S.drag) return;
  const before = S.clay.snapshot();
  S.clay.reset(); S.clay.update(); redraw(); changed(before);
}

function onKey(e) {
  if (!S || /^(TEXTAREA|SELECT)$/.test(e.target?.tagName) || (e.target?.tagName === 'INPUT' && e.target.type === 'text')) return;
  const k = e.key.toLowerCase(), mod = e.ctrlKey || e.metaKey;
  if (mod && k === 'z') (e.shiftKey ? redo : undo)();
  else if (mod && k === 'y') redo();
  else if (!mod && (k === '[' || k === ']')) {
    brush.size = Math.min(0.6, Math.max(0.02, brush.size * (k === '[' ? 1 / 1.15 : 1.15)));
    S.sizeInput && (S.sizeInput.value = brush.size);
    S.ring.scale.setScalar(radius()); vp.requestRender();
  } else return;
  e.preventDefault(); e.stopPropagation();
}

// ------------------------------------------------------------------ dialog
let buttons = {};
function paintButtons() {
  if (buttons.undo) buttons.undo.disabled = !S?.undo.length;
  if (buttons.redo) buttons.redo.disabled = !S?.redo.length;
  if (buttons.flat) buttons.flat.disabled = !S?.d.f.disp;
}
function slider(label, key, min, max) {
  const inp = el('input', { type: 'range', min, max, step: 0.01, value: brush[key], oninput: (e) => { brush[key] = +e.target.value; } });
  return [el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp)), inp];
}

const organic = {
  label: 'Organic',
  defaults: () => ({ face: null, cells: 64, flatRim: false, disp: '', scale: 0 }),
  onOpen(d) { d.f.live = true; },
  build(d) {
    d.selField('Flat face', 'face', ['face'], { single: true, filter: (r) => r.planar !== false, placeholder: 'Select a flat face to sculpt…' });
    if (d.f.face) {
      const box = el('div', { class: 'org-brushes' });
      for (const [id, label, tip] of BRUSHES) {
        box.append(el('button', { class: brush.id === id ? 'on' : '', title: tip, 'data-brush': id, onclick: () => {
          brush.id = id;
          for (const b of box.children) b.classList.toggle('on', b.dataset.brush === id);
        } }, label));
      }
      d.body.append(box);
      const [size, inp] = slider('Brush size', 'size', 0.02, 0.6);
      d.body.append(size, slider('Strength', 'strength', 0.05, 1)[0]);
      if (S) S.sizeInput = inp; else organic.sizeInput = inp;
      const sym = (label, key) => el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: brush[key], onchange: (e) => { brush[key] = e.target.checked; } }), label);
      d.body.append(el('div', { class: 'org-row' }, sym('Mirror along', 'symU'), sym('Mirror across', 'symV')));
      const btn = (id, label, tip, fn) => (buttons[id] = el('button', { class: 'btn', title: tip, onclick: fn }, label));
      d.body.append(el('div', { class: 'org-row' }, btn('undo', 'Undo', 'Undo the last stroke (Ctrl+Z)', undo),
        btn('redo', 'Redo', 'Redo (Ctrl+Y)', redo), btn('flat', 'Reset', 'Back to the flat face', flat)));
      d.select('Detail', 'cells', [[32, 'Low'], [64, 'Medium'], [128, 'High (slower)'], [160, 'Highest (slowest)']]);
      d.checkbox('Leave the edges level', 'flatRim');
      paintButtons();
    }
    d.note(d.f.face ? 'Experimental. Drag on the face to sculpt it: Shift smooths, Ctrl pushes in, [ and ] change the brush size. The outline stays in place, so everything around it stays exact.'
      : 'Experimental. Sculpt a flat face like clay. The rest of the part stays exact, and you can still add holes and fillets after it.');
  },
  onChange(d, key) {
    if (key === 'face') {
      stop();
      Object.assign(d.f, { disp: '', scale: 0, grid: null, dir: null, size: null });
      setTimeout(() => d.rebuild(), 0);
    }
    if (key === 'cells') {
      d.f.cells = +d.f.cells;
      if (S) { S.from = { disp: d.f.disp, scale: d.f.scale, grid: d.f.grid, size: d.f.size }; }
      Object.assign(d.f, { disp: '', scale: 0, grid: null });      // the engine lays a new grid, then the sculpt is put on it
    }
  },
  beforeOk(d) { delete d.f.live; },
  onClose() { stop(); buttons = {}; },
};

export function activate(groma) {
  groma.addStyles('ui/organic.css');
  groma.addIcon('organic', '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M3 17l4-4h14l-4 4z"/><path d="M7 13c2 0 2.5-7 6-7s3 7 6 7" stroke="#1f6fd6"/><path d="M3 17v3h14v-3M17 20l4-4v-3"/></svg>');
  organic.icon = groma.ui.icons.organic;
  groma.registerFeatureDialog('organic', organic);
  groma.addTool('partStudio', ['tool.organic', 'organic', 'Edit organically: sculpt a flat face like clay (experimental)'], { before: 'tool.deleteFace' });
  groma.addGuide({ id: 'organic', title: 'Edit a face organically', summary: 'Sculpt a flat face with brushes, and keep the rest of the part exact.', group: 'Plugins', file: 'guides/organic.md' });
  // the engine answered: the grid is here for the first time, or lies differently now (another face, detail or outline)
  groma.on('preview', (d) => {
    if (d?.f?.type !== 'organic') return;
    const lay = d.lastResult?.patterns?.[d.f.id];
    if (!d.f.face || !lay) { if (S?.mesh) stop(); return; }
    if (S?.mesh && S.d === d && (S.drag || S.key === keyOf(lay))) return;
    start(d, lay);
    S.sizeInput = organic.sizeInput;
  });
}
