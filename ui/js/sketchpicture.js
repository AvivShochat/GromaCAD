// Pictures behind a sketch, to trace: sketch.pictures = [{ id, file, label, aspect, px (its size in pixels), x, y (its middle), w (mm), angle (deg),
// opacity (0..1), hidden }]. They are only shown while their sketch is open, and only react to the mouse while the Picture
// tool is on, so they never get in the way of drawing. The file lies with the document (documents/_files) and in its .groma.
import * as THREE from 'three';
import { el, fmt, parseLength, toast, uid } from './util.js';
import { fieldText, parseField } from './mathx.js';
import { upload } from './activity.js';
import { vp } from './viewport.js';

const MAX_SIDE = 3000;
export const PICTURES = '.png,.jpg,.jpeg,.webp,.gif,.bmp,.svg,.avif';
export const isPicture = (f) => /^image\//.test(f?.type || '') || PICTURES.split(',').some((x) => (f?.name || '').toLowerCase().endsWith(x));
const BLUE = 0x2f6fd6, ORANGE = 0xe07a1f;

const rad = (d) => d * Math.PI / 180;
const size = (p) => [p.w, p.w / p.aspect];
const turn = ([x, y], deg) => { const c = Math.cos(rad(deg)), s = Math.sin(rad(deg)); return [x * c - y * s, x * s + y * c]; };
/** a place on the picture (-0.5..0.5 of its width and height) -> sketch */
const place = (p, u, v) => { const [w, h] = size(p), q = turn([u * w, v * h], p.angle); return [p.x + q[0], p.y + q[1]]; };
const inside = (p, q) => { const [w, h] = size(p), [x, y] = turn([q[0] - p.x, q[1] - p.y], -p.angle); return Math.abs(x) <= w / 2 && Math.abs(y) <= h / 2; };
const tidy = (v, step) => +(Math.round(v / step) * step).toFixed(6);

/** Any picture the browser can read, drawn again at a sensible size -> { file, label, aspect }. That also drops what
 *  a phone hides in its photos, such as where they were taken. */
export async function takePicture(file) {
  if (/\.(heic|heif)$/i.test(file.name)) throw new Error('HEIC photos can’t be read here. Save it as JPG or PNG and try again.');
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    await new Promise((ok, no) => { img.onload = ok; img.onerror = () => no(new Error('This picture can’t be read. Save it as PNG or JPG and try again.')); img.src = url; });
    const svg = /svg/i.test(file.type) || /\.svg$/i.test(file.name);
    let w = img.naturalWidth || 1000, h = img.naturalHeight || 1000;
    const k = svg ? 2000 / Math.max(w, h) : Math.min(1, MAX_SIDE / Math.max(w, h));
    w = Math.max(2, Math.round(w * k)); h = Math.max(2, Math.round(h * k));
    const cv = el('canvas', { width: w, height: h }), cx = cv.getContext('2d');
    cx.drawImage(img, 0, 0, w, h);
    const clear = !/jpe?g$/i.test(file.type) && seeThrough(cv, w, h);
    const ext = clear ? 'png' : 'jpg';
    const blob = await new Promise((ok) => cv.toBlob(ok, clear ? 'image/png' : 'image/jpeg', 0.92));
    if (!blob) throw new Error('This picture is too large to be read');
    const name = `${(file.name || 'picture').replace(/\.[^.]+$/, '')}.${ext}`;
    const up = await upload(`/api/import/upload?name=${encodeURIComponent(name)}`, blob, `Copying ${file.name || 'the picture'}`);
    return { file: up.file, label: file.name || 'Pasted picture', aspect: w / h, px: [w, h] };
  } finally { URL.revokeObjectURL(url); }
}
function seeThrough(cv, w, h) {
  const t = el('canvas', { width: 64, height: 64 }), c = t.getContext('2d');
  c.drawImage(cv, 0, 0, w, h, 0, 0, 64, 64);
  const d = c.getImageData(0, 0, 64, 64).data;
  for (let i = 3; i < d.length; i += 4) if (d[i] < 250) return true;
  return false;
}

// ------------------------------------------------------------------ on the screen
const textures = new Map();
function texture(file) {
  if (textures.has(file)) return textures.get(file);
  const t = new THREE.TextureLoader().load(`/api/picture?file=${encodeURIComponent(file)}`, () => vp.requestRender(), undefined, () => toast('A picture of this sketch is missing', 4000));
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  textures.set(file, t);
  if (textures.size > 8) { const [k, old] = textures.entries().next().value; textures.delete(k); old.dispose(); }
  return t;
}

const meshes = new Map();       // picture id -> mesh
/** put the pictures of a sketch on its plane; null takes them all away */
export function showPictures(frame, list) {
  const want = new Map((frame && list || []).filter((p) => !p.hidden).map((p) => [p.id, p]));
  for (const [id, m] of meshes) if (!want.has(id) || m.userData.file !== want.get(id).file) { vp.backdrop.remove(m); m.geometry.dispose(); m.material.dispose(); meshes.delete(id); }
  let n = 0;
  for (const p of want.values()) {
    let m = meshes.get(p.id);
    if (!m) {
      m = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({ map: texture(p.file), transparent: true, depthTest: false, depthWrite: false, side: THREE.DoubleSide, toneMapped: false }));
      m.userData.file = p.file;
      m.raycast = () => {};
      meshes.set(p.id, m);
      vp.backdrop.add(m);
    }
    const b = vp.frameBasis(frame), [w, h] = size(p), X = turn([1, 0], p.angle);
    const x = b.x.clone().multiplyScalar(X[0]).addScaledVector(b.y, X[1]), y = b.x.clone().multiplyScalar(-X[1]).addScaledVector(b.y, X[0]);
    m.matrixAutoUpdate = false;
    m.matrix.makeBasis(x.multiplyScalar(w), y.multiplyScalar(h), b.n.clone()).setPosition(vp.sk2w(frame, [p.x, p.y]));
    m.matrixWorldNeedsUpdate = true;
    m.material.opacity = p.opacity;
    m.renderOrder = 6 + n++ / 100;      // above the parts, below everything drawn
  }
  vp.requestRender();
}

// ------------------------------------------------------------------ the Picture tool
/** ctx: { list() the sketch's pictures, keep(list) store them, frame(), env(), step() one undo step starts, unstep() it changed nothing,
 *  draw(), done() leave the tool } */
export class PictureTool {
  constructor(ctx) { Object.assign(this, { ctx, id: ctx.list()[0]?.id || null, drag: null, mode: null, at: [], rev: 0, inputs: {} }); }

  get pic() { const l = this.ctx.list(); return l.find((p) => p.id === this.id) || l[0] || null; }
  get key() { return `picture:${this.rev}:${this.pic?.id}:${this.ctx.list().length}:${this.mode || ''}`; }

  async add(file) {
    const got = await takePicture(file);
    if (this.gone) return;
    // as large as two thirds of what is in view, in the middle of it
    const r = vp.canvas.getBoundingClientRect(), k = vp.worldPerPixel();
    const c = vp.screenToPlane(r.left + r.width / 2, r.top + r.height / 2, this.ctx.frame()) || [0, 0];
    const w = Math.min(r.width * k, r.height * k * got.aspect) * 0.66, step = 10 ** Math.floor(Math.log10(w));
    const p = { id: uid('i'), ...got, x: tidy(c[0], step / 10), y: tidy(c[1], step / 10), w: tidy(w, step / 10) || w, angle: 0, opacity: 0.6 };
    this.ctx.step();
    this.ctx.keep([...this.ctx.list(), p]);
    this.id = p.id;
    this.ctx.draw();
  }

  change(f) { const p = this.pic; if (!p) return; this.ctx.step(); f(p); this.fill(); this.ctx.draw(); }

  // ---- two points on the picture: how long that is, or which way is level
  measure(mode) { this.mode = this.mode === mode ? null : mode; this.at = []; this.closeBox(); this.ctx.draw(); }
  closeBox() { this.box?.remove(); this.box = null; }

  point(q) {
    this.at.push(q);
    if (this.at.length < 2) return;
    const [a, b] = this.at, d = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (d < 1e-9) { this.at.pop(); return; }
    if (this.mode === 'level') {
      const t = Math.atan2(b[1] - a[1], b[0] - a[0]) * 180 / Math.PI;
      const by = Math.round(t / 90) * 90 - t;       // to level or upright, whichever is nearer
      this.mode = null; this.at = [];
      this.change((p) => { const q2 = turn([p.x - a[0], p.y - a[1]], by); p.x = a[0] + q2[0]; p.y = a[1] + q2[1]; p.angle = norm(p.angle + by); });
      return;
    }
    const s = vp.project(vp.sk2w(this.ctx.frame(), b));
    const inp = this.box = el('input', { class: 'dim-input', type: 'text', value: fmt(d), title: 'The real length between the two points. Enter sets it', 'data-pic': 'length' });
    inp.style.left = s.x + 'px'; inp.style.top = s.y - 22 + 'px';
    document.getElementById('labels').append(inp);
    setTimeout(() => { inp.focus(); inp.select(); }, 0);
    inp.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Escape') { this.closeBox(); this.at = []; this.ctx.draw(); return; }
      if (e.key !== 'Enter') return;
      const L = parseLength(inp.value, this.ctx.env());
      if (!(L > 0)) { inp.style.borderColor = 'var(--error)'; return; }
      const k = L / d;
      this.closeBox(); this.mode = null; this.at = [];
      this.change((p) => { p.w *= k; p.x = a[0] + (p.x - a[0]) * k; p.y = a[1] + (p.y - a[1]) * k; });
      vp.fit();
    });
  }

  // ---- mouse
  handles(p) { return { size: [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]].map(([u, v]) => place(p, u, v)), turn: place(p, 0, 0.5 + 26 * vp.worldPerPixel() / size(p)[1]), top: place(p, 0, 0.5) }; }
  grip(q) {
    const p = this.pic, near = (a) => Math.hypot(a[0] - q[0], a[1] - q[1]) < 11 * vp.worldPerPixel();
    if (!p) return null;
    if (!p.hidden) {
      const h = this.handles(p);
      if (near(h.turn)) return { mode: 'turn', p };
      if (h.size.some(near)) return { mode: 'size', p };
    }
    const hit = [...this.ctx.list()].reverse().find((o) => !o.hidden && (o === p ? inside(p, q) : inside(o, q)));
    return hit ? { mode: 'move', p: inside(p, q) && !p.hidden ? p : hit } : null;
  }
  down(q) {
    if (this.mode) { if (!this.box) this.point(q); this.ctx.draw(); return; }
    const g = this.grip(q);
    if (!g) return;
    this.id = g.p.id;
    this.drag = { ...g, from: q, x: g.p.x, y: g.p.y, moved: false };
    this.ctx.draw();
  }
  move(q, free) {
    this.mouse = q;
    const g = this.drag;
    if (!g) {
      vp.canvas.style.cursor = this.mode ? 'crosshair' : { move: 'move', size: 'nwse-resize', turn: 'grab' }[this.grip(q)?.mode] || 'default';
      if (this.mode) this.ctx.draw();
      return;
    }
    const px = vp.worldPerPixel();
    if (!g.moved && Math.hypot(q[0] - g.from[0], q[1] - g.from[1]) < 2 * px) return;
    if (!g.moved) { g.moved = true; this.ctx.step(); g.p = this.pic; }
    const p = g.p, step = 10 ** Math.floor(Math.log10(px) + 0.5), v = [q[0] - p.x, q[1] - p.y];
    if (g.mode === 'move') { p.x = tidy(g.x + q[0] - g.from[0], step); p.y = tidy(g.y + q[1] - g.from[1], step); }
    if (g.mode === 'size') p.w = Math.max(step, tidy(Math.hypot(...v) * 2 * p.aspect / Math.hypot(p.aspect, 1), step));
    if (g.mode === 'turn') {
      const a = norm(Math.atan2(v[1], v[0]) * 180 / Math.PI - 90), s = Math.round(a / 45) * 45;
      p.angle = norm(!free && Math.abs(a - s) < 3 ? s : tidy(a, 0.1));
    }
    this.fill();
    this.ctx.draw();
  }
  up() { this.drag = null; }
  key_(e) { if (e === 'escape' && this.mode) { this.measure(this.mode); return true; } return false; }

  /** what to draw on top: { lines: [[a, b…]], dots: [], turn, marks } */
  marks() {
    const p = this.pic;
    if (!p || p.hidden) return null;
    if (this.mode) return { lines: this.at.length ? [[this.at[0], this.at[1] || this.mouse || this.at[0]]] : [], dots: this.at, colour: ORANGE };
    const h = this.handles(p);
    return { lines: [[...h.size, h.size[0]], [h.top, h.turn]], dots: h.size, turn: h.turn, colour: BLUE, turnColour: ORANGE };
  }

  close() { this.gone = true; this.closeBox(); }

  // ---- the panel
  fill() {
    const p = this.pic;
    if (!p) return;
    const v = { w: p.w, h: p.w / p.aspect, x: p.x, y: p.y, angle: p.angle };
    for (const [k, inp] of Object.entries(this.inputs)) if (document.activeElement !== inp) inp.value = fieldText(+v[k].toFixed(3), k === 'angle' ? 'deg' : 'mm');
  }
  number(label, k, set) {
    const angle = k === 'angle', inp = this.inputs[k] = el('input', { type: 'text', 'data-pic': k });
    const apply = () => {
      const r = parseField(inp.value, angle ? 'angle' : 'length', this.ctx.env());
      const bad = r.error || ((k === 'w' || k === 'h') && !(r.value > 0) && 'Must be more than 0');
      inp.style.borderColor = bad ? 'var(--error)' : '';
      inp.title = bad || '';
      if (!bad) this.change((p) => set(p, r.value));
    };
    inp.addEventListener('change', apply);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { inp.blur(); e.preventDefault(); e.stopPropagation(); } });
    return el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp));
  }

  nodes(choose) {
    const p = this.pic, list = this.ctx.list();
    this.inputs = {};
    const more = el('button', { class: 'btn', onclick: choose }, p ? 'Add another…' : 'Choose picture…');
    if (!p) return [el('div', { class: 'fd-note' }, 'A photo, scan or drawing to trace. You can also drop it on the window or paste it.'), more];
    if (this.mode) {
      return [el('div', { class: 'fd-note' }, this.mode === 'length' ? 'Click two points on the picture whose real distance you know, then type that distance.'
        : 'Click two points along something in the picture that should be level or upright.'), el('div', { class: 'sk-buttons' }, el('button', { class: 'btn', onclick: () => this.measure(this.mode) }, 'Cancel'))];
    }
    const op = el('input', { type: 'range', min: 5, max: 100, value: Math.round(p.opacity * 100), 'data-pic': 'opacity', oninput: () => { if (!op.step_) { op.step_ = true; this.ctx.step(); } this.pic.opacity = op.value / 100; this.ctx.draw(); }, onchange: () => { op.step_ = false; } });
    const kids = [
      list.length > 1 ? el('select', { 'data-pic': 'which', onchange: (e) => { this.id = e.target.value; this.ctx.draw(); } }, list.map((q) => el('option', { value: q.id, selected: q === p }, q.label))) : el('div', { class: 'dxf-name', title: p.label }, p.label),
      el('button', { class: 'btn primary', onclick: () => this.measure('length'), 'data-pic': 'set-length', disabled: p.hidden }, 'Set size from a known length'),
      el('button', { class: 'btn', onclick: () => this.measure('level'), 'data-pic': 'straighten', disabled: p.hidden }, 'Straighten'),
      this.number('Width', 'w', (q, v) => { q.w = v; }), this.number('Height', 'h', (q, v) => { q.w = v * q.aspect; }),
      this.number('Right', 'x', (q, v) => { q.x = v; }), this.number('Up', 'y', (q, v) => { q.y = v; }), this.number('Turn', 'angle', (q, v) => { q.angle = norm(v); }),
      el('div', { class: 'field' }, el('label', {}, 'Strength'), el('div', { class: 'grow' }, op)),
      el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !p.hidden, 'data-pic': 'shown', onchange: (e) => { const on = e.target.checked; this.rev++; this.change((q) => { if (on) delete q.hidden; else q.hidden = true; }); } }), 'Show'),
      el('div', { class: 'fd-note' }, 'Drag the picture to move it. The corners resize it, the orange dot turns it. It stays put while you draw.'),
      el('div', { class: 'sk-buttons' }, el('button', { class: 'btn', 'data-pic': 'remove', onclick: () => { this.ctx.step(); this.ctx.keep(this.ctx.list().filter((q) => q.id !== this.pic.id)); this.ctx.draw(); } }, 'Remove'), more,
        el('button', { class: 'btn primary', onclick: () => this.ctx.done() }, 'Done'))];
    this.fill();
    return kids;
  }
}
const norm = (a) => +(((a + 540) % 360 + 360) % 360 - 180).toFixed(6);
