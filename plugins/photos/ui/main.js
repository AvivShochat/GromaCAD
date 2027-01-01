// Photos plugin, window side: the Photo dialog. A picture is turned into a PNG of sensible size in the window, kept with the
// document like an imported model, and placed on a face. While the dialog is open a frame round the picture can be dragged,
// with handles to resize and turn it; the picture follows the mouse at once and the relief is rebuilt behind it.
import * as THREE from 'three';
import { el, fromPicturePlane, linearManip, pictureMesh, pictureUrl, startFeature, toPicturePlane, toast, uploadModel, vp } from '/js/plugin-sdk.js';

const ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="#3a4149" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
  <path d="M4 6c5-3 11-3 16 0v12c-5-3-11-3-16 0z" fill="#dfe7f1"/><circle cx="9" cy="8.8" r="1.6" stroke="#2f6fd6"/><path d="M4 15.5l5-3.5 4 2.5 3-3 4 3" stroke="#2f6fd6"/></svg>`;
const EXTS = ['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'svg', 'avif', 'heic', 'heif'];
const MAX_SIDE = 1400;
let S = null;       // the open dialog: { d, map, group, mesh, drag }

// ------------------------------------------------------------------ reading a picture
/** Any picture the browser can show -> { file, label, aspect, logo, seeThrough } with the file kept by the engine as PNG */
async function takePicture(file) {
  const url = URL.createObjectURL(file);
  try {
    const img = new Image();
    await new Promise((ok, no) => { img.onload = ok; img.onerror = () => no(new Error('This picture can’t be read. Save it as PNG or JPG and try again.')); img.src = url; });
    let w = img.naturalWidth, h = img.naturalHeight;
    if (!w || !h) { w = h = MAX_SIDE; }
    const svg = /svg/i.test(file.type) || /\.svg$/i.test(file.name);
    const k = svg ? MAX_SIDE / Math.max(w, h) : Math.min(1, MAX_SIDE / Math.max(w, h));
    w = Math.max(2, Math.round(w * k)); h = Math.max(2, Math.round(h * k));
    const cv = el('canvas', { width: w, height: h }), cx = cv.getContext('2d', { willReadFrequently: true });
    cx.drawImage(img, 0, 0, w, h);
    const tone = tones(cx.getImageData(0, 0, w, h).data);
    const blob = await new Promise((ok) => cv.toBlob(ok, 'image/png'));
    const up = await uploadModel(new File([blob], file.name.replace(/\.[^.]+$/, '') + '.png', { type: 'image/png' }));
    return { file: up.file, label: file.name, aspect: w / h, ...tone };
  } finally { URL.revokeObjectURL(url); }
}

/** Is it a logo (two tones, hardly anything in between) and does it have see-through parts? */
function tones(px) {
  const bins = new Array(16).fill(0);
  let n = 0, clear = 0;
  const step = 4 * Math.max(1, Math.round(px.length / 4 / 40000));
  for (let i = 0; i < px.length; i += step) {
    n++;
    if (px[i + 3] < 128) { clear++; continue; }
    bins[Math.min(15, (0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2]) >> 4)]++;
  }
  const seen = n - clear, two = [...bins].sort((a, b) => b - a).slice(0, 2).reduce((a, b) => a + b, 0);
  return { seeThrough: clear > n * 0.02, logo: seen > 0 && two > seen * 0.9 };
}

// ------------------------------------------------------------------ the frame on the model
const turn = ([x, y], deg) => { const a = deg * Math.PI / 180; return [x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)]; };
/** the picture as the dialog has it now, on the face as the engine last described it */
function now() {
  const f = S.d.f, n = (k) => S.d.num(k) || 0, w = n('width') || 1;
  return { ...S.map, file: f.file, dx: n('x'), dy: n('y'), angle: n('angle'), w, h: w / (f.aspect || 1), mirror: f.mirror, oval: f.outline === 'oval' };
}
const place = (p, a, b) => { const q = turn([a, b], p.angle); return [q[0] + p.dx, q[1] + p.dy]; };
const space = (p, a, b) => fromPicturePlane(p, place(p, a, b), Math.max(0, p.hi));
const handlesOf = (p) => {
  const gap = 26 * vp.worldPerPixel();
  return { size: [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([x, y]) => space(p, x * p.w / 2, y * p.h / 2)), turn: space(p, 0, p.h / 2 + gap), top: space(p, 0, p.h / 2) };
};

function clear() {
  if (!S) return;
  for (const o of [...S.group.children]) { S.group.remove(o); if (!o.userData.picture) o.geometry.dispose(); o.material.dispose(); }
  S.mesh = null;
}

/** draw the frame, and the picture itself while it is being moved */
function draw() {
  if (!S) return;
  clear();
  if (S.map && S.d.f.file && S.d.f.faces?.length) {
    if (vp.extraHighlight?.size) { vp.extraHighlight = new Set(); vp.applyHighlight(); }     // the blue of the picked face would hide the picture
    const p = now(), pts = [], N = 24;
    for (const [a, b, c, e] of [[-1, -1, 1, -1], [1, -1, 1, 1], [1, 1, -1, 1], [-1, 1, -1, -1]]) {
      for (let i = 0; i < N; i++) pts.push(space(p, (a + (c - a) * i / N) * p.w / 2, (b + (e - b) * i / N) * p.h / 2));
    }
    const mat = new THREE.LineBasicMaterial({ color: 0x2f6fd6, depthTest: false, transparent: true });
    const h = handlesOf(p);
    S.group.add(new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(pts), mat), new THREE.Line(new THREE.BufferGeometry().setFromPoints([h.top, h.turn]), mat.clone()),
      new THREE.Points(new THREE.BufferGeometry().setFromPoints(h.size), new THREE.PointsMaterial({ color: 0x2f6fd6, size: 9, sizeAttenuation: false, depthTest: false, transparent: true })),
      new THREE.Points(new THREE.BufferGeometry().setFromPoints([h.turn]), new THREE.PointsMaterial({ color: 0xe07a1f, size: 11, sizeAttenuation: false, depthTest: false, transparent: true })));
    S.group.children.forEach((o) => { o.renderOrder = 20; });
    const part = vp.parts.children.find((g) => g.userData.part === p.part);
    const own = [];
    vp.parts.traverse((o) => { if (o.userData.picture === S.d.f.id) own.push(o); });
    for (const o of own) o.visible = !S.drag;
    if (S.drag && part) {
      const reach = p.w * 0.1;       // the relief under it is still the one from before
      S.mesh = pictureMesh(part.userData.fullGeo, { ...p, id: 'ghost', shade: false, opacity: 0.85, lo: p.lo - reach, hi: p.hi + reach }, () => vp.requestRender());
      S.group.add(S.mesh);
    }
  }
  vp.requestRender();
}

function grip(x, y) {
  if (!S?.map || !S.d.f.file || !S.d.f.faces?.length) return null;
  const p = now(), h = handlesOf(p), r = vp.canvas.getBoundingClientRect();
  const near = (v) => { const s = vp.project(v); return Math.hypot(s.x + r.left - x, s.y + r.top - y) < 12; };
  if (near(h.turn)) return { mode: 'turn' };
  if (h.size.some(near)) return { mode: 'size' };
  const q = spot(x, y);
  if (!q) return null;
  const [a, b] = turn([q[0] - p.dx, q[1] - p.dy], -p.angle);
  return Math.abs(a) < p.w / 2 && Math.abs(b) < p.h / 2 ? { mode: 'move', from: q, x: p.dx, y: p.dy } : null;
}

/** where the mouse is in the picture's plane: on the part, or for a flat picture on its plane */
function spot(x, y) {
  const hit = vp.pick(x, y, ['face']);
  if (hit && hit.data.part === S.map.part) return toPicturePlane(S.map, hit.point.toArray());
  return S.map.map === 'plane' && S.drag ? vp.screenToPlane(x, y, { o: S.map.o, x: S.map.x, y: S.map.y, n: S.map.n }) : null;
}

const tidy = (v, step) => Math.round(v / step) * step;
const handlers = {
  down(e) { S.drag = grip(e.clientX, e.clientY); if (S.drag) { S.moved = false; draw(); } },
  move(e) {
    const g = S.drag;
    if (!g) {
      const over = grip(e.clientX, e.clientY);
      const hit = vp.pick(e.clientX, e.clientY, vp.hoverFilter || null);
      vp.setHover(hit ? hit.obj : null);
      vp.canvas.style.cursor = over ? { move: 'move', size: 'nwse-resize', turn: 'grab' }[over.mode] : hit ? 'pointer' : 'default';
      return;
    }
    const q = spot(e.clientX, e.clientY), d = S.d;
    if (!q) return;
    S.moved = true;
    const p = now(), v = [q[0] - p.dx, q[1] - p.dy];
    if (g.mode === 'move') { d.setLive('x', tidy(g.x + q[0] - g.from[0], 0.1)); d.setLive('y', tidy(g.y + q[1] - g.from[1], 0.1)); }
    if (g.mode === 'size') { S.sized = true; d.setLive('width', Math.max(1, tidy(p.w * Math.hypot(...v) / (Math.hypot(p.w, p.h) / 2), 0.1))); }
    if (g.mode === 'turn') {
      let a = Math.atan2(v[1], v[0]) * 180 / Math.PI - 90;
      a = ((a + 540) % 360) - 180;
      const s = Math.round(a / 45) * 45;
      d.setLive('angle', Math.abs(a - s) < 3 ? (s === -180 ? 180 : s) : tidy(a, 1));
    }
    draw();
  },
  up(e, moved) {
    const g = S.drag;
    S.drag = null;
    if (g && S.moved) { sizeNote(); draw(); return; }
    draw();
    if (!moved) vp.onPick?.(e, vp.pick(e.clientX, e.clientY, vp.hoverFilter || null));
  },
  leave() {},
};

function sizeNote() {
  if (!S?.note) return;
  const w = S.d.num('width') || 0;
  S.note.textContent = `${+w.toFixed(2)} × ${+(w / (S.d.f.aspect || 1)).toFixed(2)} mm`;
}

/** as large as fits on the face (share of it), in the middle of it */
function fit(share) {
  const d = S.d, [x0, x1, y0, y1] = S.map.room;
  const around = S.map.map !== 'plane' ? 0.98 : 1;
  const w = Math.min((x1 - x0) * around, (y1 - y0) * (d.f.aspect || 1)) * share;
  d.setLive('width', +(w > 10 ? Math.floor(w * 2) / 2 : w).toFixed(2));
  d.setLive('angle', 0);
  if (share === 1) { d.setLive('x', tidy((x0 + x1) / 2, 0.01)); d.setLive('y', tidy((y0 + y1) / 2, 0.01)); }
  sizeNote(); draw();
}

// ------------------------------------------------------------------ the dialog
const photo = {
  label: 'Photo', icon: ICON,
  defaults: () => ({ file: null, label: '', aspect: 1, faces: [], style: 'wrap', look: 'relief', op: 'add', width: 40, x: 0, y: 0, angle: 0, mirror: false,
    depth: 1, base: 0.2, invert: false, contrast: true, smooth: 0, detail: 0, outline: 'full', threshold: 50, colours: false }),
  build(d) {
    const f = d.f;
    const pick = el('input', { type: 'file', accept: 'image/*', style: { display: 'none' } });
    const say = el('div', { class: 'fd-note' }, f.file ? f.label : 'PNG, JPG, WebP or SVG. You can also drop a picture on the window.');
    const btn = el('button', { class: 'btn', onclick: () => pick.click() }, f.file ? 'Replace picture…' : 'Choose picture…');
    pick.addEventListener('change', async () => {
      const file = pick.files[0];
      if (!file) return;
      say.textContent = `Reading ${file.name}…`; btn.disabled = true;
      try { use(d, await takePicture(file)); } catch (e) { btn.disabled = false; say.textContent = e.message; }
    });
    d.body.append(el('div', { class: 'photo-file' }, f.file ? el('img', { src: pictureUrl(f.file), class: 'photo-thumb', alt: '' }) : '', el('div', { class: 'grow' }, btn, say)), pick);
    d.seg('look', [['relief', 'Relief'], ['cut', 'Cut-out'], ['picture', 'Picture']], { cls: 'tabs' });
    d.note({ relief: 'Shades become heights, for 3D printing.', cut: 'One sharp shape with straight walls, for logos and line art.',
      picture: 'Shown on the surface. The shape stays as it is.' }[f.look]);
    d.selField('Face to put it on', 'faces', ['face'], { placeholder: 'Select a face…' });
    if (f.faces?.length && f.faces[0].planar === false) d.select('How', 'style', [['wrap', 'Roll around round faces'], ['project', 'Straight onto the face']]);

    const w = d.number('Width', 'width', { min: 0.1 });
    w.addEventListener('change', () => { if (S) S.sized = true; setTimeout(() => { sizeNote(); draw(); }, 0); });
    const note = el('span', { class: 'photo-size' });
    d.body.append(el('div', { class: 'photo-row' }, note, el('button', { class: 'btn', title: 'As large as fits, in the middle', onclick: () => { if (S?.map) { S.sized = true; fit(1); } } }, 'Fill the face')));
    for (const [label, key, unit] of [['Right', 'x', 'mm'], ['Up', 'y', 'mm'], ['Turn', 'angle', 'deg']]) {
      d.number(label, key, { unit, min: -1e9 }).addEventListener('change', () => setTimeout(draw, 0));
    }
    d.checkbox('Mirror', 'mirror');

    if (f.look !== 'picture') {
      const deep = f.op === 'remove';
      d.seg('op', [['add', 'Raise'], ['remove', 'Engrave']]);
      d.number(deep ? 'Depth' : 'Height', 'depth', { min: 0.01 });
      if (f.look === 'relief') {
        d.number(deep ? 'Shallowest' : 'Lowest', 'base', { min: 0.01 });
        d.checkbox(deep ? 'Dark is deep' : 'Dark is high (for a lithophane)', 'invert');
        d.select('Detail', 'detail', [[0, 'Automatic'], [100, 'Rough'], [200, 'Fine'], [320, 'Finest (slower)']]);
      } else if (!f.seeThrough) {
        const val = el('span', { class: 'photo-size' }, `${Math.round(d.num('threshold'))} %`);
        const sl = el('input', { type: 'range', min: 5, max: 95, value: d.num('threshold'), oninput: () => { val.textContent = `${sl.value} %`; }, onchange: () => d.set('threshold', +sl.value) });
        d.body.append(el('div', { class: 'field' }, el('label', {}, 'How dark'), el('div', { class: 'grow' }, sl), val));
        d.checkbox('Use the light part instead', 'invert');
      }
      d.number('Smooth', 'smooth');
    }
    d.select('Shape', 'outline', [['full', 'Whole picture'], ['oval', 'Oval']]);
    if (f.look !== 'picture') d.checkbox('Show the picture’s colors on it', 'colours');
    if (f.file && f.faces?.length) d.note('Drag the picture on the model to move it. The corners resize it, the orange dot turns it.');
    if (S?.d === d) { S.note = note; sizeNote(); }
  },
  onOpen(d) {
    stop();
    S = { d, map: null, group: new THREE.Group(), drag: null, sized: !d.isNew, old: vp.handlers };
    vp.scene.add(S.group);
    vp.handlers = handlers;
    vp.onViewChange.push(S.view = () => { if (S && !S.drag) draw(); });
    d.rebuild();
  },
  onClose() { stop(); },
  onChange(d, key, ref) {
    if (key === 'detail') d.f.detail = +d.f.detail || 0;
    if (key === 'faces') {
      const first = d.f.faces?.[0];
      if (!first) { if (S) { S.map = null; draw(); } delete d.f.at; } else if (ref && d.f.faces.length === 1) {      // a new place: where the face was clicked
        delete d.f.at;
        if (first.planar === false && vp.lastMouse) {
          const hit = vp.pick(vp.lastMouse.x, vp.lastMouse.y, ['face']);
          if (hit?.data.part === first.part) d.f.at = hit.point.toArray().map((v) => +v.toFixed(4));
        }
        d.f.x = d.f.y = 0;
        if (S) { S.map = null; if (d.isNew && !S.touched) S.sized = false; }
      }
      setTimeout(() => { if (S?.d === d) d.rebuild(); }, 0);
    }
    if (['mirror', 'outline', 'look', 'style'].includes(key)) setTimeout(draw, 0);
  },
  onResult(d, res) {
    if (S?.d !== d) return;
    let pic = null;
    for (const p of res.parts || []) pic ||= (p.pictures || []).find((q) => q.id === d.f.id);
    if (pic) S.map = pic;
    if (S.map && d.f.file && !S.sized) { S.sized = true; fit(0.7); return; }
    requestAnimationFrame(draw);
  },
  manipulators(d, res) {
    if (S?.d !== d || !S.map || d.f.look === 'picture' || !d.f.file) return [];
    const p = now(), at = place(p, 0, -p.h / 2);       // at the lower edge, out of the way of dragging the picture
    const a = fromPicturePlane(p, at, 0), b = fromPicturePlane(p, at, d.f.op === 'remove' ? -1 : 1);
    return [linearManip(d, 'depth', a.toArray(), b.sub(a).toArray())];
  },
};

function use(d, pic) {
  const first = !d.f.file;
  Object.assign(d.f, { label: pic.label, aspect: pic.aspect, seeThrough: pic.seeThrough });
  if (first && d.isNew && !d.touched.has('look') && pic.logo) d.f.look = 'cut';
  if (d.isNew && /^Photo \d+$/.test(d.f.name || '')) { d.f.name = pic.label.replace(/\.[^.]+$/, '').slice(0, 40) || d.f.name; d.title.textContent = d.f.name; }
  d.set('file', pic.file, { rebuild: true });
}

function stop() {
  if (!S) return;
  clear();
  vp.scene.remove(S.group);
  vp.handlers = S.old || null;
  const i = vp.onViewChange.indexOf(S.view);
  if (i >= 0) vp.onViewChange.splice(i, 1);
  vp.canvas.style.cursor = 'default';
  S = null;
  vp.requestRender();
}

export function activate(groma) {
  groma.addIcon('photo', ICON);
  groma.addStyles('ui/photos.css');
  groma.registerFeatureDialog('photo', photo);
  groma.addTool('partStudio', ['tool.photo', 'photo', 'Photo: put a picture on a face, as a relief, a cut-out or just its colors'], { after: 'tool.wrap' });
  groma.addGuide({ id: 'photos', title: 'Photos and logos on parts', summary: 'Wrap or project a picture onto a model', file: 'guides/photos.md' });
  // a picture dropped on the window
  groma.addFileDrop(EXTS, (tab, file) => {
    if (tab?.type !== 'partStudio') { toast('Open a Part Design to put a picture on a part'); return; }
    if (S) { takePicture(file).then((p) => { if (S) use(S.d, p); }, (e) => toast(e.message, 5000)); return; }
    toast(`Reading ${file.name}…`, 6000);
    takePicture(file).then((p) => {
      startFeature('photo', tab, { file: p.file, label: p.label, aspect: p.aspect, seeThrough: p.seeThrough, look: p.logo ? 'cut' : 'relief', name: p.label.replace(/\.[^.]+$/, '').slice(0, 40) });
      toast('Select the face to put it on');
    }, (e) => toast(e.message, 5000));
  });
}
