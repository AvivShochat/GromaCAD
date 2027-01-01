// Organic shapes plugin, window side: the "Edit organically" dialog. Brush anywhere on a part to sculpt it.
//
// A face joins the feature when a stroke first runs over it. While the dialog is open the feature carries live: the engine
// sends back the grid that follows each of those faces and which points must stay (result.patterns[feature id], from
// engine/builder.py), checks the sculpt, and leaves the part as it was. Those faces are hidden and drawn here from the
// sculpting engine (clay.js). A stroke that needs a new grid waits for it in a queue. OK saves the grids in the feature and
// the engine builds the real thing.
import * as THREE from '../../../vendor/three/three.module.js';
import { el, vp } from '/js/plugin-sdk.js';
import { Body, Clay } from './clay.js';
import { MeshClay } from './meshclay.js';
import { GpuBrushes } from './claygpu.js';

const BRUSHES = [
  ['grab', 'Grab', 'Take hold of the surface and drag it'],
  ['clay', 'Clay', 'Build up material (Ctrl: push in)'],
  ['inflate', 'Inflate', 'Swell outwards (Ctrl: shrink)'],
  ['smooth', 'Smooth', 'Even out bumps (also Shift with any brush)'],
  ['flatten', 'Flatten', 'Press towards a flat area'],
  ['crease', 'Crease', 'Pull a sharp ridge (Ctrl: cut a groove)'],
  ['erase', 'Erase', 'Bring back the original surface'],
];
// remembered while the app is open, not saved in documents. size: brush radius as a part of the part's longest side
const brush = { id: 'clay', size: 0.12, strength: 0.5, symU: false, symV: false };
const UNDO_MAX = 60, UNDO_BYTES = 2e8;
let gpu = null;       // the brushes on the graphics card: a promise once first wanted, then GpuBrushes or null (claygpu.js)
let S = null;      // the sculpting session of the open dialog

const V3 = (a) => new THREE.Vector3(...a);
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const radius = () => brush.size * S.scale;
const faceKey = (r) => [r.part, ...r.c.map((x) => x.toFixed(2))].join('|');

// ------------------------------------------------------------------ session
function start(d) {
  stop();
  S = { d, body: new Body([]), lays: [], meshes: [], lines: [], hidden: [], undo: [], redo: [], queue: [], wait: false, busy: false, ready: false, drag: null, scale: 50 };
  S.group = new THREE.Group();
  S.ring = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(Array.from({ length: 64 }, (_, k) =>
    new THREE.Vector3(Math.cos(k * Math.PI / 32), Math.sin(k * Math.PI / 32), 0))),
  new THREE.LineBasicMaterial({ color: 0x1f5bbf, depthTest: false, transparent: true }));
  S.ring.renderOrder = 10; S.ring.visible = false;
  S.group.add(S.ring);
  vp.scene.add(S.group);
  gpu ||= GpuBrushes.start(!!window.gromaTestGpu).then((g) => { gpu = g; });
  S.oldHandlers = vp.handlers;
  vp.setHover(null);
  vp.handlers = { down, move, up, leave: () => { if (!S?.drag) ringAt(null); } };
  document.addEventListener('keydown', onKey, true);
  tell();
  watch();
}

function stop() {
  if (!S) return;
  clearTimeout(S.timer);
  cancelAnimationFrame(S.raf);
  document.removeEventListener('keydown', onKey, true);
  vp.scene.remove(S.group);
  S.meshes.forEach((_, k) => drop(k));
  S.lines.forEach((l) => { l.geometry.dispose(); l.material.dispose(); });
  S.ring.geometry.dispose(); S.ring.material.dispose();
  if (!S.busy) gpu?.only?.([]);
  for (const o of S.hidden) o.visible = true;
  vp.handlers = S.oldHandlers || null;
  vp.canvas.style.cursor = 'default';
  S = null;
  vp.requestRender();
}

function drop(k) {
  const m = S.meshes[k];
  if (!m) return;
  S.group.remove(m);
  m.geometry.dispose(); m.material.dispose(); m.userData.mask.map?.dispose();
  S.meshes[k] = null;
}

// The engine answered: take over grids that are new or lie differently now (another detail, outline or lock).
function answer(res) {
  const lay = res?.patterns?.[S.d.f.id];
  S.ready = true;
  if (!lay || lay.cells !== +S.d.f.cells) return;
  const { faces } = S.d.f, { clays } = S.body;
  const late = S.drag && !S.wait;         // in the middle of a stroke: the next answer will do
  let news = false;
  if (!late) lay.patches.forEach((p, k) => {
    if (p.error) { if (!clays[k]) { S.lays[k] = p; news = true; } return; }
    if (p.same != null) { S.lays[k] ||= p; return; }           // another triangle of a region that is there already
    if (S.lays[k]?.key === p.key || !p.points) return;
    adopt(k, p);
    news = true;
  });
  if (news) {
    if (S.from && faces.every((_, k) => S.lays[k])) S.from = null;
    S.body.link(lay.links);
    softEdges(lay.links);
    S.hidden = S.hidden.filter((o) => { o.visible = true; return false; });
    save();
    paintButtons();
    vp.requestRender();
    const bad = lay.patches.filter((p) => p.error);
    if (bad.length && S.wait) { S.d.errBox.textContent = bad[0].error; S.d.errBox.hidden = S.d.errBox.parentElement.hidden = false; }
  }
  if (S.wait && faces.every((_, k) => S.lays[k])) { S.wait = false; run(); }
}

function adopt(k, p) {
  const old = S.body.clays[k], c = p.mesh ? new MeshClay(p) : new Clay(p);
  c.dir = p.dir;
  c.drawnBase = c.pos.slice();
  const same = old && old.p.length === c.p.length && old.nu === c.nu && old.base.every((x, i) => Math.abs(x - c.base[i]) < 1e-4);
  if (p.eased) c.load({ ...p.eased, wrap: p.wrap });
  else if (S.from) c.load(S.from[k]);
  else if (same) { c.p.set(old.p.map((x, i) => (c.lock[(i / 3) | 0] ? c.base[i] : x))); c.update(); }
  else c.load(old ? old.encode() : S.d.f.patches[k]);
  drop(k);
  S.body.clays[k] = c;
  S.lays[k] = { ...p, points: true, tris: null, own: p.own && new Set(new Uint32Array(Uint8Array.from(atob(p.own), (x) => x.charCodeAt(0)).buffer)) };
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(c.pos, 3).setUsage(THREE.DynamicDrawUsage));
  geo.setAttribute('normal', new THREE.BufferAttribute(c.nrm, 3).setUsage(THREE.DynamicDrawUsage));
  const uv = new Float32Array(c.mu * c.mv * 2);
  for (let i = 0, q = 0; i < c.mu; i++) for (let j = 0; j < c.mv; j++) { uv[q++] = i / (c.mu - 1); uv[q++] = j / (c.mv - 1); }
  if (!p.mesh) geo.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  geo.setIndex(new THREE.BufferAttribute(c.triangles(), 1));
  const mask = p.mesh ? { map: null, inside: () => true } : outlineMask(p, [c.mu - 1, c.mv - 1]);
  const mesh = new THREE.Mesh(geo, new THREE.MeshPhongMaterial({ color: 0xb8c4d0, shininess: 25, specular: 0x1a1a1a, side: THREE.DoubleSide,
    polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1, ...(mask.map && { alphaMap: mask.map, alphaTest: 0.5 }) }));
  mesh.frustumCulled = false;
  mesh.userData = { mask, clay: k };
  S.meshes[k] = mesh;
  S.group.add(mesh);
}

// the drawn point numbers along a side
function sideRow(c, side) {
  const n = side < 2 ? c.mv : c.mu;
  return Array.from({ length: n }, (_, m) => (side === 0 ? m : side === 1 ? (c.mu - 1) * c.mv + m : side === 2 ? m * c.mv : m * c.mv + c.mv - 1));
}

// Edges that may move are drawn here; the part's own line for them is hidden.
function softEdges(links) {
  for (const l of S.lines) { S.group.remove(l); l.geometry.dispose(); l.material.dispose(); }
  S.lines = links.filter(([a]) => S.body.clays[a]).map(([a, side]) => {
    const c = S.body.clays[a], row = sideRow(c, side), geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(row.length * 3), 3));
    const l = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: 0x1f5bbf }));
    l.frustumCulled = false; l.renderOrder = 2;
    l.userData = { c, row, at: row.map((q) => V3(c.drawnBase.subarray(q * 3, q * 3 + 3))) };
    S.group.add(l);
    return l;
  });
  drawLines();
}
function drawLines() {
  for (const { geometry, userData: { c, row } } of S.lines) {
    const pos = geometry.attributes.position;
    row.forEach((q, m) => pos.setXYZ(m, c.pos[q * 3], c.pos[q * 3 + 1], c.pos[q * 3 + 2]));
    pos.needsUpdate = true;
  }
}

// the outline as an image: where the grid is not on the face, nothing is drawn. A plain rectangle needs none.
function outlineMask(lay, [su, sv]) {
  if (lay.plain) return { map: null, inside: () => true };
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

// the view draws the part again after every rebuild: hide its sculpted faces each time, the ones drawn here stand in for them
function watch() {
  if (!S) return;
  S.raf = requestAnimationFrame(watch);
  if (S.hidden.length && S.hidden.every((o) => o.parent?.parent === vp.parts)) return;
  S.hidden = [];
  const far = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
  S.lays.forEach((lay, k) => {
    if (!S.meshes[k]) return;
    const grp = groupOf(lay.part), big = grp?.userData.big;
    if (big) S.meshes[k].material.color.setHex(grp.userData.capColor);
    if (lay.mesh) {
      if (big) S.hidden.push(hideBig(grp, big, lay.own));
      else for (const o of grp?.children || []) if (o.userData.kind === 'face' && !o.userData.proxy && lay.own.has(o.userData.faceIndex)) { o.visible = false; S.hidden.push(o); S.meshes[k].material.color.setHex(o.userData.baseColor); }
      return;
    }
    let face = grp?.children.find((m) => m.userData.kind === 'face' && !m.userData.proxy && m.userData.c && far(m.userData.c, lay.c) < 0.01);
    if (!face && big) S.hidden.push(hideBig(grp, big, [big.p.faces.findIndex((x) => x.c && far(x.c, lay.c) < 0.01)]));
    if (face) { face.visible = false; S.hidden.push(face); S.meshes[k].material.color.setHex(face.userData.baseColor); }
  });
  for (const l of S.lines) {
    const { at, c } = l.userData, seg = new THREE.Line3(), q = new THREE.Vector3(), tol = 0.1 * Math.max(c.L, c.W) / Math.max(c.nu, c.nv);
    const near = (p) => at.some((a, m) => m && seg.set(at[m - 1], a).closestPointToPoint(p, true, q).distanceTo(p) < tol);
    for (const o of groupOf(S.lays[S.body.clays.indexOf(c)]?.part)?.children || []) {
      if (o.userData.kind === 'edge' && o.userData.c && near(V3(o.userData.c)) && (!o.userData.a || near(V3(o.userData.a)))) { o.visible = false; S.hidden.push(o); }
    }
  }
  if (S.hidden.length) vp.requestRender();
}
// A part with very many faces is drawn as one mesh: take these faces' triangles out of it. Undone by .visible = true.
function hideBig(grp, big, fis) {
  const idx = big.mesh.geometry.index, had = [];
  for (const fi of fis) {
    const [start, count] = big.p.groups[big.byFace.get(fi)] || [0, 0];
    had.push([start * 3, idx.array.slice(start * 3, (start + count) * 3)]);
    idx.array.fill(0, start * 3, (start + count) * 3);
  }
  idx.needsUpdate = true;
  return { parent: grp, set visible(v) { if (v) { for (const [at, was] of had) idx.array.set(was, at); idx.needsUpdate = true; } } };
}
// is this face of a part in a region of triangles that is being sculpted?
const covered = (part, fi) => S.lays.some((l, k) => l?.own && S.meshes[k] && l.part === part && l.own.has(fi));
const groupOf = (part) => vp.parts.children.find((g) => g.userData.part === part);

// ------------------------------------------------------------------ what is under the brush
// -> { p: the point, n: the unsculpted normal there, up: the normal as drawn, ref: the part's face if it has no grid yet }
function hitAt(x, y) {
  const ray = vp.raycaster;
  ray.setFromCamera(vp.ndc(x, y), vp.camera);
  const o = ray.ray.origin.toArray(), d = ray.ray.direction.toArray();
  let best = null;
  S.body.clays.forEach((c, k) => {
    if (!c || !S.meshes[k]) return;
    const q = c.hit(o, d, S.meshes[k].userData.mask.inside);
    if (q && (!best || q.t < best.t)) best = { ...q, c, k };
  });
  let hits = ray.intersectObjects(vp.pickables.filter((o) => o.isMesh && o.visible && ['face', 'bigFaces'].includes(o.userData.kind)), false);
  if (vp.section) hits = vp.sectionHits(hits);
  const other = hits.map((h) => vp.resolveBigHit(h)).find((h) => h && !S.d.f.faces.some((r, k) => S.meshes[k] && faceKey(r) === faceKey(h.object.userData)));
  if (other && (!best || other.distance < best.t)) {
    const u = other.object.userData, n = other.face.normal.toArray();
    if (other.normal) n.splice(0, 3, ...other.normal.toArray());
    return { p: other.point.toArray(), n, up: n, part: u.part, ref: { kind: 'face', part: u.part, c: u.c, n: u.n, planar: !!u.planar }, fi: u.faceIndex };
  }
  if (!best) return null;
  const { c, a, t } = best;
  return { p: o.map((x, m) => x + t * d[m]), n: c.baseNormal(a), up: [...c.nrm.subarray(a * 3, a * 3 + 3)], part: S.lays[best.k].part };
}

// The part's faces within r of p that look the same way as n: [ref]. Walls of holes are left out, they stay exact until
// you brush on them.
function facesNear(part, p, n, r) {
  const out = [], P = V3(p), N = V3(n), tri = new THREE.Triangle(), q = new THREE.Vector3(), m = new THREE.Vector3();
  for (const o of groupOf(part)?.children || []) {
    const u = o.userData;
    if (u.kind !== 'face' || u.proxy || u.inner || !u.c || covered(part, u.faceIndex) || S.d.f.faces.some((x) => faceKey(x) === faceKey(u))) continue;
    const geo = o.geometry, pos = geo.attributes.position, idx = geo.index;
    const { start, count } = geo.drawRange, end = Math.min(start + count, idx ? idx.count : pos.count);
    for (let t = start; t < end; t += 3) {
      tri.setFromAttributeAndIndices(pos, ...[0, 1, 2].map((x) => (idx ? idx.getX(t + x) : t + x)));
      tri.closestPointToPoint(P, q);
      if (q.distanceTo(P) < r && tri.getNormal(m).dot(N) > -0.3) { out.push({ kind: 'face', part, c: u.c, n: u.n, planar: !!u.planar }); break; }
    }
  }
  return out;
}

function sizeUp(part) {
  if (S.part === part) return;
  S.part = part;
  const g = groupOf(part)?.userData.fullGeo;
  if (!g) return;
  g.computeBoundingBox();
  const v = g.boundingBox.getSize(new THREE.Vector3());
  S.scale = Math.max(v.x, v.y, v.z);
  S.middle = g.boundingBox.getCenter(new THREE.Vector3()).toArray();
}

function ringAt(h) {
  S.ring.visible = !!h;
  if (h) {
    S.ring.position.set(...h.p);
    S.ring.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), V3(h.up).normalize());
    S.ring.scale.setScalar(radius());
  }
  vp.canvas.style.cursor = h ? 'crosshair' : 'default';
  vp.requestRender();
}

// The mirror planes: through the middle of a flat first face, or of the part when that face is round.
function mirrors() {
  const k = S.body.clays.findIndex(Boolean), c = S.body.clays[k];
  if (!c) return [];
  const m = (((c.nu >> 1) * c.nv) + (c.nv >> 1)), q = (c.mu * c.mv - 1) * 3, b = c.drawnBase;
  const o = c.dir ? [0, 1, 2].map((a) => (b[a] + b[q + a]) / 2) : S.middle;
  return [brush.symU && [...c.tu.subarray(m * 3, m * 3 + 3)], brush.symV && c.tv(m)].filter(Boolean).map((n) => ({ o, n }));
}
const flip = (v, n, d = dot(v, n)) => v.map((x, a) => x - 2 * d * n[a]);
// a point { p, n } and its mirror images; or a move
function mirrored(h) {
  const out = [h];
  for (const { o, n } of mirrors()) out.push(...out.map((x) => ({ p: flip(x.p, n, dot(x.p, n) - dot(o, n)), n: flip(x.n, n) })));
  return out;
}
function mirroredMove(v) {
  const out = [v];
  for (const { n } of mirrors()) out.push(...out.map((x) => flip(x, n)));
  return out;
}

// ------------------------------------------------------------------ strokes
function down(e) {
  if (S.wait || S.drag || S.from || !S.ready) return;          // grids are on their way
  const h = hitAt(e.clientX, e.clientY);
  if (!h) return;
  sizeUp(h.part);
  const id = e.shiftKey ? 'smooth' : brush.id;
  S.drag = { id, before: S.body.snapshot(), sign: e.ctrlKey || e.metaKey ? -1 : 1, x: e.clientX, y: e.clientY, at: h.p };
  if (id === 'grab') S.drag.start = vp.unproject(e.clientX, e.clientY);
  touch(h, e);
  ringAt(h);
}

function touch(h, e) {
  const press = e.pointerType === 'pen' && e.pressure > 0 ? e.pressure * 1.5 : 1;     // a pen presses harder or softer
  S.queue.push({ ...h, r: radius(), s: Math.min(1, brush.strength * press) });
  run();
}

// the faces a touch needs that have no grid yet
function missing(q) {
  if (q.pull) return [];
  const have = new Set(S.d.f.faces.map(faceKey)), out = [];
  const add = (r) => { if (!have.has(faceKey(r))) { have.add(faceKey(r)); out.push(r); } };
  if (q.ref && !covered(q.part, q.fi)) add(q.ref);
  if (S.d.f.softEdges) facesNear(q.part, q.p, q.n, q.r).forEach(add);
  for (const m of mirrored(q).slice(1)) facesNear(q.part, m.p, m.n, S.d.f.softEdges ? q.r : 0.002 * S.scale).forEach(add);
  return out;
}

function run() {
  const g = S.drag;
  if (!g || S.busy) return;
  if (!g.ahead && !g.holds) g.gpu = !!gpu?.fits?.(S.body.clays);         // also once the grids a stroke asked for are there
  const steps = [], put = (x) => (g.gpu ? steps.push(x) : onProcessor(g, x));
  let any = false;
  while (S.queue.length && !S.wait && steps.length < 32) {
    const q = S.queue[0], more = missing(q);
    if (more.length) {
      if (g.gpu && (steps.length || g.ahead)) break;      // first bring back what the card has done: new grids start from that
      for (const r of more) { S.d.f.faces.push(r); S.d.f.patches.push({}); }
      S.wait = true;
      tell();
      S.d.runPreview();
      break;
    }
    S.queue.shift();
    if (q.pull) put({ pull: mirroredMove(q.pull) });
    else if (g.id === 'grab') put({ hold: mirrored(q).map((m) => ({ p: m.p, r: q.r, n: m.n })) });
    else for (const m of mirrored(q)) put({ dab: g.id, p: m.p, r: q.r, s: q.s, sign: g.sign, n: m.n });
    any = true;
  }
  if (any) g.changed = g.id !== 'grab' || g.pulled;
  if (g.gpu && (steps.length || (g.ahead && S.queue.length && !S.wait))) onCard(g, steps);
  else {
    if (any) redraw();
    if (g.done && !S.wait) finish();
  }
}

function onProcessor(g, x) {
  if (x.hold) g.holds = x.hold.map((h) => S.body.hold(h.p, h.r, h.n));
  else if (x.pull) S.body.pull(g.holds.map((h, k) => [h, x.pull[k]]));
  else if (x.dab) S.body.dab(x.dab, x.p, x.r, x.s, x.sign, x.n);
  else for (const h of g.holds) S.body.settle(h);
}

// One frame of a stroke on the graphics card; what the pointer does meanwhile waits in the queue. No steps: fetch the
// control points.
async function onCard(g, steps) {
  const was = S;
  S.busy = true;
  try {
    if (steps.length) { await gpu.run(S.body.clays, steps); g.ahead = true; } else { await gpu.sync(); g.ahead = false; }
  } catch (e) {          // the card is gone: take the stroke back and go on with the processor
    console.warn('sculpting goes on without the graphics card:', e);
    gpu = null;
    was.busy = false;
    if (S !== was) return;
    S.drag = null; S.queue = [];
    S.body.restore(g.before);
    redraw();
    return;
  }
  was.busy = false;
  if (S !== was) { if (!S) gpu.only([]); return; }        // the dialog was closed meanwhile
  redraw();
  run();
}

function move(e) {
  const g = S.drag;
  if (!g) { const h = hitAt(e.clientX, e.clientY); if (h) sizeUp(h.part); ringAt(h); return; }
  if (g.done) return;
  if (g.id === 'grab') {
    const w = vp.unproject(e.clientX, e.clientY).sub(g.start).toArray();
    if (Math.hypot(...w) < 1e-9) return;
    if (S.queue.at(-1)?.pull) S.queue.pop();
    S.queue.push({ pull: w });
    g.pulled = true;
    S.ring.position.set(...g.at.map((x, k) => x + w[k]));
    run();
    vp.requestRender();
    return;
  }
  // touches a quarter of the brush apart along the way since the last one
  const step = Math.max(2, radius() / vp.worldPerPixel() * 0.25), dx = e.clientX - g.x, dy = e.clientY - g.y, far = Math.hypot(dx, dy);
  const n = Math.min(40, Math.floor(far / step));
  let h = null;
  for (let k = 1; k <= n; k++) {
    h = hitAt(g.x + dx * k * step / far, g.y + dy * k * step / far);
    if (h) touch(h, e);
  }
  if (n) { g.x += dx * n * step / far; g.y += dy * n * step / far; }
  if (h) ringAt(h);
}

function up(e) {
  const g = S?.drag;
  if (!g || g.done) return;
  if (g.id !== 'grab' || e.clientX !== g.x || e.clientY !== g.y) move(e);      // the last bit of the stroke, before the next frame
  g.done = true;
  if (!S.wait && !S.busy) finish();
}

function finish() {
  const g = S.drag;
  if (g.id === 'grab' && g.pulled && !g.settled) {
    g.settled = true;
    if (g.gpu) { onCard(g, [{ settle: true }]); return; }
    onProcessor(g, { settle: true });
    redraw();
  }
  if (g.ahead) { onCard(g, []); return; }
  S.drag = null; S.queue = [];
  if (g.changed) changed(g.before);
}

function redraw() {
  S.body.clays.forEach((c, k) => {
    const m = S.meshes[k];
    if (!m) return;
    const part = c.sent();
    if (!part) return;
    for (const a of [m.geometry.attributes.position, m.geometry.attributes.normal]) { a.addUpdateRange(part[0] * 3, part[1] * 3); a.needsUpdate = true; }
    m.geometry.boundingSphere = null; m.geometry.boundingBox = null;
  });
  drawLines();
  vp.requestRender();
}

// ------------------------------------------------------------------ into the feature
function tell() { S.d.f.live = { have: S.lays.filter((l, k) => l?.key && S.body.clays[k]).map((l) => l.key) }; }
function save() {
  const { f } = S.d;
  S.body.clays.forEach((c, k) => {
    if (!c) return;
    if (c.dirty || !c.saved) { c.saved = { ...c.encode(), dir: c.dir }; c.dirty = false; }
    f.patches[k] = c.saved;
  });
  tell();
}
function changed(before) {
  if (before) {
    S.undo.push(before); S.redo = [];
    const size = before.reduce((n, p) => n + (p?.byteLength || 0), 0);
    while (S.undo.length > UNDO_MAX || (S.undo.length > 3 && S.undo.length * size > UNDO_BYTES)) S.undo.shift();
  }
  save();
  S.d.touched.add('patches');
  clearTimeout(S.timer);
  S.timer = setTimeout(() => S?.d.preview(), 350);       // the engine checks it when you pause
  paintButtons();
}
function step(from, to) {
  if (!S || S.drag || S.from || !S[from].length) return;
  S[to].push(S.body.snapshot());
  S.body.restore(S[from].pop());
  redraw(); changed(null);
}
const undo = () => step('undo', 'redo');
const redo = () => step('redo', 'undo');
function flat() {
  if (!S || S.drag || S.from) return;
  const before = S.body.snapshot();
  S.body.restore([]); redraw(); changed(before);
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
  if (buttons.flat) buttons.flat.disabled = !S?.d.f.patches.some((p) => p?.disp);
}
function slider(label, key, min, max) {
  const inp = el('input', { type: 'range', min, max, step: 0.01, value: brush[key], oninput: (e) => { brush[key] = +e.target.value; } });
  return [el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp)), inp];
}

const organic = {
  label: 'Organic',
  defaults: () => ({ faces: [], patches: [], cells: 64, flatRim: false, softEdges: false }),
  onOpen(d) { start(d); S.sizeInput = organic.sizeInput; paintButtons(); },
  build(d) {
    const { f } = d;
    if (!f.faces) {        // made by version 0.1: one flat face, its sculpt on the feature itself
      const { face, disp, scale, grid, dir, size } = f;
      f.faces = face ? [face] : []; f.patches = face ? [{ disp, scale, grid, dir, size, wrap: [false, false] }] : [];
      for (const k of ['face', 'disp', 'scale', 'grid', 'dir', 'size']) delete f[k];
    }
    const box = el('div', { class: 'org-brushes' });
    for (const [id, label, tip] of BRUSHES) {
      box.append(el('button', { class: brush.id === id ? 'on' : '', title: tip, 'data-brush': id, onclick: () => {
        brush.id = id;
        for (const b of box.children) b.classList.toggle('on', b.dataset.brush === id);
      } }, label));
    }
    d.body.append(box);
    const [size, inp] = slider('Brush size', 'size', 0.01, 0.5);
    d.body.append(size, slider('Strength', 'strength', 0.05, 1)[0]);
    organic.sizeInput = inp;
    if (S) S.sizeInput = inp;
    const sym = (label, key) => el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: brush[key], onchange: (e) => { brush[key] = e.target.checked; } }), label);
    d.body.append(el('div', { class: 'org-row' }, sym('Mirror along', 'symU'), sym('Mirror across', 'symV')));
    const btn = (id, label, tip, fn) => (buttons[id] = el('button', { class: 'btn', title: tip, onclick: fn }, label));
    d.body.append(el('div', { class: 'org-row' }, btn('undo', 'Undo', 'Undo the last stroke (Ctrl+Z)', undo),
      btn('redo', 'Redo', 'Redo (Ctrl+Y)', redo), btn('flat', 'Reset', 'Back to the original surfaces', flat)));
    d.select('Detail', 'cells', [[32, 'Low'], [64, 'Medium'], [128, 'High (slower)'], [160, 'Very high (slower)'], [320, 'Ultra (slow to finish)'], [640, 'Finest (slowest, best with a graphics card)']]);
    d.checkbox('Let edges between faces move', 'softEdges');
    d.checkbox('Leave the edges level', 'flatRim');
    paintButtons();
    d.note('Experimental. Brush anywhere on a part: only what you touch changes, the rest stays exact. Shift smooths, Ctrl pushes in, [ and ] change the brush size.');
  },
  onChange(d, key) {
    if (key !== 'cells') return;
    d.f.cells = +d.f.cells;
    // the engine lays new grids, then the sculpt is put on them
    S.from = d.f.faces.length ? d.f.patches : null;          // nothing sculpted yet: nothing to wait for
    S.undo = []; S.redo = [];
    S.lays = S.lays.map((l) => (l?.error ? l : null));
    d.f.patches = d.f.faces.map((_, k) => (S.from[k]?.mesh ? S.from[k] : {}));       // the engine carries sculpted triangles over
    tell();
  },
  beforeOk(d) {
    const { f } = d;
    if (S.from || S.wait || S.drag) throw new Error('One moment, the last change is still being worked out');
    const used = f.faces.map((_, k) => k).filter((k) => f.patches[k]?.disp);
    if (!used.length) throw new Error('Brush on a part to sculpt it');
    f.faces = used.map((k) => f.faces[k]); f.patches = used.map((k) => f.patches[k]);
    delete f.live;
  },
  onClose() { stop(); buttons = {}; },
};

export function activate(groma) {
  groma.addStyles('ui/organic.css');
  groma.addIcon('organic', '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M3 17l4-4h14l-4 4z"/><path d="M7 13c2 0 2.5-7 6-7s3 7 6 7" stroke="#1f6fd6"/><path d="M3 17v3h14v-3M17 20l4-4v-3"/></svg>');
  organic.icon = groma.ui.icons.organic;
  groma.registerFeatureDialog('organic', organic);
  groma.addTool('partStudio', ['tool.organic', 'organic', 'Edit organically: sculpt a part like clay (experimental)'], { before: 'tool.deleteFace' });
  groma.addGuide({ id: 'organic', title: 'Sculpt a part organically', summary: 'Brush on any face of a part to shape it, and keep the rest exact.', group: 'Plugins', file: 'guides/organic.md' });
  groma.on('preview', (d) => { if (S && S.d === d) answer(d.lastResult); });
}
