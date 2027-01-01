// Check surfaces: wall thickness, draft and smoothness of a Part Design's parts, shown in colour on the parts.
//   Thickness   engine/surfacecheck.py measures it part by part; each part gets its colours as soon as it is measured
//   Draft       how far faces lean from the pull direction: a shader on the drawn surface, so it follows at once
//   Smoothness  zebra stripes (a shader), or how tightly the surface bends; edges that are almost smooth are drawn red
// The colours are meshes inside the part groups of the viewport, over faces that are made invisible but can still be
// picked. viewport.js calls vp.paintParts after every redraw. Nothing in the document changes.
// Agents get the same numbers from the check_surfaces tool, and the picture from screenshot with surface_check.
import * as THREE from 'three';
import { activeTab, app, displayResult, engineFeatures, partName, rollbackIndex, tabById } from './state.js';
import { api, el, parseAngle, parseLength, toast } from './util.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { fitBox } from './checks.js';

const DIRS = { X: [1, 0, 0], Y: [0, 1, 0], Z: [0, 0, 1] };
const MODES = [['thickness', 'Thickness'], ['draft', 'Draft'], ['smooth', 'Smoothness']];
const RED = 0xd6322b, GREEN = 0x58b368, BLUE = 0x4a86d8;
const SPREAD = 5;             // the thickness colours end at this many times the minimum
const SETTINGS = 'groma.surfacecheck';
const saved = () => { try { return JSON.parse(localStorage.getItem(SETTINGS)) || {}; } catch { return {}; } };

let cur = null;   // { tab, mode, view, min, draft, dir, dirLabel, stripes, sig, data: {mode: Map(part -> answer)}, state, run, focus, root }

const needsEngine = (mode) => mode !== 'draft';
const num = (v) => String(+(+v).toPrecision(3));
const mm = (v) => `${+(+v).toFixed(v < 10 ? 2 : 1)} mm`;
const signature = (t) => JSON.stringify([t.features, rollbackIndex(t)]);
const shownParts = (t) => (displayResult(t.id)?.parts || []).filter((p) => !t.hidden?.[p.id]);
const keep = () => { try { localStorage.setItem(SETTINGS, JSON.stringify({ mode: cur.mode, view: cur.view, min: cur.min, draft: cur.draft, stripes: cur.stripes })); } catch { /* private window */ } };

function fresh(t, opts = {}) {
  return { tab: t.id, mode: 'thickness', view: 'stripes', min: 0.8, draft: 1, stripes: 14, dir: DIRS.Z, dirLabel: 'Z', ...opts,
    sig: signature(t), data: { thickness: new Map(), smooth: new Map() }, state: {}, run: 0, focus: null, root: null };
}

export function openSurface(t) {
  closeSurface();
  cur = fresh(t, saved());
  app.emit('sidepanel', 'surface');
  panel();
  show();
}

export function closeSurface() {
  if (!cur) return;
  cur.root?.remove();
  cur = null;
  probe(null);
  unpaint();
  mark(null);
}

// ------------------------------------------------------------ measuring, one part after the other
function show() {
  paint();
  render();
  if (needsEngine(cur.mode) && !cur.state[cur.mode]) return measure();
  return null;
}

async function measure() {
  const mine = cur, mode = cur.mode, t = tabById(cur.tab), run = ++cur.run;
  const sig = signature(t);
  if (sig !== mine.sig) { mine.sig = sig; mine.data = { thickness: new Map(), smooth: new Map() }; mine.state = {}; }
  const data = mine.data[mode], parts = shownParts(t);
  mine.state[mode] = { on: 'running', done: 0, of: parts.length };
  const st = mine.state[mode], min = mine.min;
  const over = () => cur !== mine || mine.run !== run || mine.state[mode] !== st;
  render();
  for (const p of parts) {
    let r;
    try {
      r = await api('/api/check/surface', { features: engineFeatures(t.features), rollback: rollbackIndex(t), part: p.id,
        what: mode === 'smooth' ? 'smoothness' : 'thickness', min, picture: true });
    } catch (e) {
      if (over()) return;
      if (e.stopped) { st.on = 'stopped'; render(); return; }
      r = { error: e.message };
    }
    if (over()) return;
    data.set(p.id, r);
    st.done++;
    paint();
    render();
  }
  st.on = 'done';
  render();
}

function again() {
  cur.state[cur.mode] = null;
  cur.data[cur.mode]?.clear();
  cur.focus = null; mark(null);
  show();
}

// ------------------------------------------------------------ the colours
const lerp = (a, b, u) => new THREE.Color(a).lerp(new THREE.Color(b), u);
function ramp(at) {            // 256 colours: at(u) -> THREE.Color
  const d = new Uint8Array(1024);
  for (let i = 0; i < 256; i++) {
    const c = at((i + 0.5) / 256).clone().convertLinearToSRGB();
    d.set([c.r * 255, c.g * 255, c.b * 255, 255].map(Math.round), 4 * i);
  }
  const t = new THREE.DataTexture(d, 256, 1);
  t.colorSpace = THREE.SRGBColorSpace;
  t.magFilter = t.minFilter = THREE.LinearFilter;
  t.needsUpdate = true;
  return t;
}
const steps = (list) => (u) => {
  for (let i = 1; i < list.length; i++) if (u <= list[i][0]) return lerp(list[i - 1][1], list[i][1], (u - list[i - 1][0]) / (list[i][0] - list[i - 1][0] || 1));
  return new THREE.Color(list[list.length - 1][1]);
};
const RAMPS = {
  thickness: steps([[0, 0xa81d1d], [1 / SPREAD, 0xe0483a], [1 / SPREAD + 1e-6, 0xf4c84a], [0.45, 0x8cc56a], [1, 0x3f7fd0]]),
  bend: steps([[0, 0x1f5fc4], [0.5, 0xe4e7ea], [1, 0xd9661f]]),
};
const textures = {};
const texture = (k) => (textures[k] ||= ramp(RAMPS[k]));

const look = (extra) => new THREE.MeshPhongMaterial({ shininess: 12, specular: 0x111111, side: THREE.DoubleSide, polygonOffset: true,
  polygonOffsetFactor: 2, polygonOffsetUnits: 2, clippingPlanes: vp.clipList(), ...extra });

// a colour worked out from the surface normal, right after three.js has it
function byNormal(code, uniforms, key) {
  const m = look({ color: 0xffffff });
  m.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, uniforms);
    s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vOwn;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvOwn = normal;');
    s.fragmentShader = s.fragmentShader.replace('#include <common>',
      `#include <common>\nvarying vec3 vOwn;\n${Object.keys(uniforms).map((k) => `uniform ${uniforms[k].value?.isVector3 || uniforms[k].value?.isColor ? 'vec3' : 'float'} ${k};`).join('\n')}`)
      .replace('#include <normal_fragment_maps>', `#include <normal_fragment_maps>\n${code}`);
  };
  m.customProgramCacheKey = () => key;
  return m;
}

function material() {
  if (cur.mode === 'draft') {
    return byNormal(`float lean = degrees(asin(clamp(dot(normalize(vOwn), uDir), -1.0, 1.0)));
      diffuseColor.rgb = abs(lean) < uMin - 0.05 ? uSteep : lean > 0.0 ? uOut : uBack;`,
    { uDir: { value: new THREE.Vector3(...cur.dir).normalize() }, uMin: { value: cur.draft }, uSteep: { value: new THREE.Color(RED) },
      uOut: { value: new THREE.Color(GREEN) }, uBack: { value: new THREE.Color(BLUE) } }, 'groma-draft');
  }
  if (cur.mode === 'smooth' && cur.view === 'stripes') {       // long straight lamps, mirrored in the surface
    return byNormal(`vec3 seen = reflect(vec3(0.0, 0.0, -1.0), normalize(normal));
      float s = sin(seen.y * uStripes * 3.14159265), w = max(fwidth(s), 1e-4);
      diffuseColor.rgb = mix(vec3(0.015), vec3(0.95), smoothstep(-w, w, s));`, { uStripes: { value: cur.stripes } }, 'groma-zebra');
  }
  return look({ color: 0xffffff, map: texture(cur.mode === 'thickness' ? 'thickness' : 'bend') });
}

// what a part is coloured by: geometry with the place in the colours in uv.x. It stays within
// them: smoothed edges of narrow triangles go past the values of their corners, and a steep one would end in red
function geometryOf(r) {
  const values = r.mesh.t || r.mesh.k, scale = cur.mode === 'thickness' ? cur.min * SPREAD : bendMost();
  if (!r.geo) {
    const g = r.geo = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(r.mesh.verts), 3));
    g.setIndex(r.mesh.idx);
    if (r.mesh.norms) g.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(r.mesh.norms), 3)); else g.computeVertexNormals();
  }
  if (r.scale !== scale) {
    r.scale = scale;
    const uv = new Float32Array(values.length * 2).fill(0.5);
    for (let i = 0; i < values.length; i++) uv[2 * i] = cur.mode === 'thickness' ? Math.min(1, values[i] / scale) : 0.5 + 0.5 * Math.sign(values[i]) * Math.sqrt(Math.abs(values[i]) / scale);
    r.geo.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
  }
  return r.geo;
}

// the strongest bend of all parts, 1/mm: the ends of the colours
function bendMost() {
  let k = 0;
  for (const r of cur.data.smooth.values()) for (const q of [r.tightest_bulge_mm, r.tightest_hollow_mm]) if (q) k = Math.max(k, 1 / q);
  return k || 1;
}

let aside = null;             // planes and sketches, hidden meanwhile: they would tint the colours
function unpaint() {
  for (const g of vp.parts.children) {
    for (const o of g.children.filter((c) => c.userData.surfaceCheck)) { g.remove(o); o.material.dispose(); }
    for (const o of g.children) if (o.isMesh && o.userData.surfaceHid) { o.material.visible = true; delete o.userData.surfaceHid; }
  }
  if (aside) { for (const [g, on] of aside) g.visible = on; aside = null; }
  vp.requestRender();
}

// called after every redraw of the parts too (vp.paintParts)
function paint() {
  unpaint();
  const t = activeTab();
  if (!cur || t?.id !== cur.tab || stale()) return;
  aside = [vp.planes, vp.datums, vp.sketches, vp.origin].map((g) => [g, g.visible]);
  for (const [g] of aside) g.visible = false;
  const byNormals = cur.mode === 'draft' || (cur.mode === 'smooth' && cur.view === 'stripes');
  const picked = new Set(app.selection.map((s) => s.key));
  for (const g of vp.parts.children) {
    if (g.userData.kind !== 'partGroup') continue;
    const r = cur.data[cur.mode]?.get(g.userData.part);
    if (!byNormals && !r?.mesh) continue;
    for (const o of g.children) {
      if (!o.isMesh || o.userData.sectionStencil || o.userData.proxy) continue;
      o.userData.surfaceHid = true;
      o.material.visible = picked.has(o.userData.key);       // a selected face stays blue
    }
    const m = new THREE.Mesh(byNormals ? g.userData.fullGeo : geometryOf(r), material());
    m.userData = { surfaceCheck: true };
    g.add(m);
    if (cur.mode === 'smooth') for (const k of r?.kinks || []) {
      const e = shownParts(t).find((p) => p.id === g.userData.part)?.edges[k.edge];
      if (!e) continue;
      const l = new THREE.Line(new THREE.BufferGeometry().setAttribute('position', new THREE.BufferAttribute(new Float32Array(e.p), 3)),
        new THREE.LineBasicMaterial({ color: 0xff2a1f, clippingPlanes: vp.clipList() }));
      l.renderOrder = 4;
      l.userData = { surfaceCheck: true };
      g.add(l);
    }
  }
  vp.requestRender();
}
vp.paintParts = () => { if (cur) paint(); };

// ------------------------------------------------------------ the value under the mouse
let tip = null, asked = null;
function probe(e) {
  if (!e) { asked = null; if (tip) tip.hidden = true; return; }
  const first = !asked;
  asked = e;
  if (first) requestAnimationFrame(() => { const ev = asked; asked = null; if (ev) readAt(ev); });
}
function readAt(e) {
  const text = cur && !e.buttons ? valueAt(e.clientX, e.clientY) : null;
  if (!tip && text) { tip = el('div', { class: 'sc-probe' }); document.getElementById('viewport').append(tip); }
  if (!tip) return;
  tip.hidden = !text;
  if (!text) return;
  tip.textContent = text;
  const r = vp.canvas.getBoundingClientRect();
  tip.style.left = `${e.clientX - r.left}px`; tip.style.top = `${e.clientY - r.top}px`;
}
function valueAt(x, y) {
  if (cur.mode === 'smooth' && cur.view === 'stripes') return null;
  const on = vp.parts.children.flatMap((g) => g.children.filter((o) => o.isMesh && o.userData.surfaceCheck));
  vp.raycaster.setFromCamera(vp.ndc(x, y), vp.camera);
  const h = vp.raycaster.intersectObjects(on, false).find((q) => !vp.section || vp.clipPlane.distanceToPoint(q.point) >= -1e-6);
  if (!h) return null;
  if (cur.mode === 'draft') {
    const a = new THREE.Vector3(), b = new THREE.Vector3(), n = h.object.geometry.attributes.normal;      // the nearest corner's normal is the face's own
    let best = Infinity;
    const p = h.object.worldToLocal(h.point.clone());
    for (const i of [h.face.a, h.face.b, h.face.c]) {
      const d = a.fromBufferAttribute(h.object.geometry.attributes.position, i).distanceTo(p);
      if (d < best) { best = d; b.fromBufferAttribute(n, i); }
    }
    return `${(Math.asin(Math.max(-1, Math.min(1, b.normalize().dot(a.set(...cur.dir).normalize())))) * 180 / Math.PI).toFixed(1)}°`;
  }
  const r = cur.data[cur.mode].get(h.object.parent.userData.part), values = r?.mesh?.t || r?.mesh?.k;
  if (!values) return null;
  const w = h.barycoord, v = values[h.face.a] * w.x + values[h.face.b] * w.y + values[h.face.c] * w.z, k = Math.abs(v);
  if (cur.mode === 'thickness') return v > 900 ? null : mm(v);
  return k < 1e-5 ? 'flat' : `${v > 0 ? 'bulge' : 'hollow'}, radius ${mm(1 / k)}`;
}

// ------------------------------------------------------------ findings
function draftFindings(t) {
  const d = new THREE.Vector3(...cur.dir).normalize(), out = [];
  for (const p of shownParts(t)) {
    const geo = vp.parts.children.find((g) => g.userData.part === p.id)?.userData.fullGeo;
    if (!geo) continue;
    const N = geo.attributes.normal, P = geo.attributes.position, a = new THREE.Vector3(), b = new THREE.Vector3(), c = new THREE.Vector3(), n = new THREE.Vector3();
    for (const [start, count, fi] of p.groups) {
      let area = 0, lo = Infinity;
      const box = new THREE.Box3();
      for (let i = start; i < start + count; i++) {
        const v = [p.idx[3 * i], p.idx[3 * i + 1], p.idx[3 * i + 2]];
        n.set(0, 0, 0);
        for (const k of v) n.add(a.fromBufferAttribute(N, k));
        const lean = Math.abs(Math.asin(Math.max(-1, Math.min(1, n.normalize().dot(d))))) * 180 / Math.PI;
        if (lean >= cur.draft - 0.05) continue;
        lo = Math.min(lo, lean);
        a.fromBufferAttribute(P, v[0]); b.fromBufferAttribute(P, v[1]); c.fromBufferAttribute(P, v[2]);
        box.expandByPoint(a).expandByPoint(b).expandByPoint(c);
        area += b.sub(a).cross(c.sub(a)).length() / 2;
      }
      if (area > 1e-4) out.push({ part: p.id, area, title: lo < 0.05 ? 'Upright face' : `Leans ${lo.toFixed(1)}°`, box, at: p.faces[fi]?.c });
    }
  }
  return out.sort((a, b) => b.area - a.area);
}

function findings() {
  const t = tabById(cur.tab);
  if (cur.mode === 'draft') return draftFindings(t).map((f) => ({ ...f, meta: `${num(f.area)} mm² with too little draft` }));
  const out = [];
  for (const [part, r] of cur.data[cur.mode]) {
    for (const w of r.walls || []) {
      out.push({ part, size: w.area_mm2, at: w.at, box: new THREE.Box3(new THREE.Vector3(...w.region_min), new THREE.Vector3(...w.region_max)),
        title: w.tapers ? 'Thins out to a sharp edge' : `${mm(w.min_mm)} at its thinnest`, meta: `${num(w.area_mm2)} mm² of surface below ${mm(cur.min)}` });
    }
    for (const k of r.kinks || []) {
      const p = new THREE.Vector3(...k.at), s = Math.max(k.length_mm, 1) / 2;
      out.push({ part, size: k.length_mm, at: k.at, box: new THREE.Box3(p.clone().subScalar(s), p.clone().addScalar(s)),
        title: `Bends ${k.angle_deg.toFixed(1)}° at an edge`, meta: `${mm(k.length_mm)} long, almost smooth` });
    }
  }
  return out.sort((a, b) => b.size - a.size);
}

let dot = null;
function mark(at, part) {
  if (dot) { dot.parent?.remove(dot); dot.geometry.dispose(); dot.material.dispose(); dot = null; }
  if (at) {
    dot = new THREE.Points(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...at)]),
      new THREE.PointsMaterial({ color: 0x111418, size: 10, sizeAttenuation: false, depthTest: false, transparent: true }));
    const g = vp.parts.children.find((x) => x.userData.part === part);
    if (g) { g.updateMatrixWorld(); dot.applyMatrix4(g.matrixWorld); }
    dot.renderOrder = 45;
    vp.measureGroup.parent.add(dot);
  }
  vp.requestRender();
}

function focus(f, key) {
  if (cur.focus === key) { cur.focus = null; mark(null); renderList(); return; }
  cur.focus = key;
  mark(f.at, f.part);
  const g = vp.parts.children.find((x) => x.userData.part === f.part);
  const box = f.box.clone();
  if (g) {
    box.applyMatrix4(g.matrixWorld);
    // enough of the part around it to see where it is
    const whole = new THREE.Box3().setFromObject(g).getSize(new THREE.Vector3()).length();
    const s = Math.min(whole, Math.max(box.getSize(new THREE.Vector3()).length() * 1.5, whole * 0.3));
    box.union(new THREE.Box3().setFromCenterAndSize(box.getCenter(new THREE.Vector3()), new THREE.Vector3(s, s, s).multiplyScalar(0.6)));
  }
  fitBox(box, cur.root);
  renderList();
}

// ------------------------------------------------------------ panel
function panel() {
  cur.controls = el('div', { class: 'sc-controls', style: { display: 'flex', flexDirection: 'column', gap: '8px' } });
  cur.list = el('div', { class: 'check-list' });
  cur.root = el('div', { class: 'fdialog check-panel surface-panel', id: 'surfacePanel' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons.surfaceCheck }), el('div', { class: 'fd-title' }, 'Check surfaces'),
      el('button', { class: 'fd-btn cancel', title: 'Close (Esc)', html: icons.x, onclick: closeSurface })),
    el('div', { class: 'fd-body' }, cur.controls, cur.list));
  document.getElementById('viewport').append(cur.root);
}

function seg(items, on, pick) {
  return el('div', { class: 'seg' }, ...items.map(([k, label]) => el('button', { class: k === on ? 'on' : '', 'data-k': k, onclick: () => pick(k) }, label)));
}

function numberField(label, value, unit, parse, set, title) {
  const inp = el('input', { type: 'text', value: `${+(+value).toFixed(3)} ${unit}`, title });
  const apply = () => {
    const v = parse(inp.value);
    const ok = Number.isFinite(v) && v > 0 && (unit === 'mm' || v < 90);
    inp.style.borderColor = ok ? '' : 'var(--error)';
    if (ok && v !== value) set(v);
  };
  inp.addEventListener('change', apply);
  inp.addEventListener('focus', () => setTimeout(() => inp.select(), 0));
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.preventDefault(); e.stopPropagation(); } });
  return el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'num' }, inp));
}

function legend(kind, ticks) {
  const c = el('canvas', { width: 256, height: 1 });
  const g = c.getContext('2d');
  for (let i = 0; i < 256; i++) { g.fillStyle = `#${RAMPS[kind]((i + 0.5) / 256).getHexString()}`; g.fillRect(i, 0, 1, 1); }
  return el('div', { class: 'sc-legend' }, c, el('div', { class: 'ticks' }, ...ticks.map(([u, text]) => el('span', { style: { left: `${u * 100}%` } }, text))));
}

const keys = (...rows) => el('div', { class: 'sc-keys' }, ...rows.map(([c, text]) => el('div', {}, el('i', { style: { background: `#${new THREE.Color(c).getHexString()}` } }), text)));

function pickedDirection() {
  for (const s of app.selection) {
    if (s.kind === 'face' && s.planar && s.n) return { dir: s.n, label: 'the selected face' };
    if (s.kind === 'plane') {
      const o = vp.pickables.find((x) => x.userData.key === s.key);
      if (o?.userData.frame) return { dir: o.userData.frame.n, label: s.label || 'the selected plane' };
    }
  }
  return null;
}

function render() {
  if (!cur?.root) return;
  const set = (o) => { Object.assign(cur, o); cur.focus = null; mark(null); keep(); show(); };
  const box = cur.controls;
  const typing = box.contains(document.activeElement) && document.activeElement.matches('input');
  if (!typing || cur.drawn !== cur.mode) {
    cur.drawn = cur.mode;
    box.innerHTML = '';
    box.append(seg(MODES, cur.mode, (mode) => set({ mode })));
    if (cur.mode === 'thickness') {
      box.append(numberField('Thinnest allowed', cur.min, 'mm', parseLength, (min) => { Object.assign(cur, { min }); keep(); document.activeElement?.blur?.(); again(); },
        'For 3D printing: about two lines of your nozzle, so 0.8 mm for a 0.4 mm nozzle'),
      legend('thickness', [[0, '0'], [1 / SPREAD, mm(cur.min)], [1, `${mm(cur.min * SPREAD)} or more`]]));
    } else if (cur.mode === 'draft') {
      const own = !DIRS[cur.dirLabel];
      box.append(el('div', { class: 'field' }, el('label', {}, 'Pull direction'),
        seg([...Object.keys(DIRS).map((k) => [k, k]), ['face', 'Face']], own ? 'face' : cur.dirLabel, (k) => {
          if (DIRS[k]) { set({ dir: DIRS[k], dirLabel: k }); return; }
          const p = pickedDirection();
          if (p) set({ dir: p.dir, dirLabel: p.label }); else toast('Select a flat face or a plane first, then press this');
        })),
      numberField('Least draft', cur.draft, 'deg', parseAngle, (draft) => { document.activeElement?.blur?.(); set({ draft }); }, 'How far walls must lean to come out of a mould'),
      keys([GREEN, 'comes out along the pull direction'], [BLUE, 'comes out the other way'], [RED, 'leans too little, would stick']));
    } else {
      box.append(seg([['stripes', 'Stripes'], ['bend', 'How tightly it bends']], cur.view, (view) => set({ view })));
      if (cur.view === 'stripes') {
        const r = el('input', { type: 'range', min: 4, max: 40, value: cur.stripes });
        r.addEventListener('input', () => { cur.stripes = +r.value; keep(); paint(); });
        box.append(el('div', { class: 'field' }, el('label', {}, 'Stripes'), r),
          el('div', { class: 'fd-note' }, 'Turn the view and watch the stripes. Where they flow on, the surface is smooth. Where they jump or have a corner, it is not.'));
      } else {
        const b = bendMost();
        box.append(legend('bend', cur.data.smooth.size ? [[0, `hollow, radius ${mm(1 / b)}`], [0.5, 'flat'], [1, `bulge, ${mm(1 / b)}`]] : [[0, 'hollow'], [0.5, 'flat'], [1, 'bulge']]));
      }
    }
  }
  renderList();
}

function summary(list) {
  const t = tabById(cur.tab), parts = shownParts(t);
  if (!parts.length) return ['', 'There are no parts to check yet.'];
  const st = cur.state[cur.mode];
  if (needsEngine(cur.mode) && st?.on === 'running') return ['run', parts.length > 1 ? `Measuring part ${Math.min(st.done + 1, st.of)} of ${st.of}…` : 'Measuring…'];
  const results = [...(cur.data[cur.mode]?.values() || [])];
  if (needsEngine(cur.mode) && !results.some((r) => !r.error)) return null;
  if (list.length) return null;
  if (cur.mode === 'thickness') {
    const lo = Math.min(...results.map((r) => r.thinnest_mm ?? Infinity));
    return ['ok', `No wall is thinner than ${mm(cur.min)}.${Number.isFinite(lo) ? ` The thinnest is ${mm(lo)}.` : ''}`];
  }
  return ['ok', cur.mode === 'draft' ? `Every face leans at least ${num(cur.draft)}°.` : 'No edge is almost smooth: each is either smooth or clearly an edge.'];
}

const stale = () => needsEngine(cur.mode) && !!cur.state[cur.mode] && signature(tabById(cur.tab)) !== cur.sig;
const MOST_ROWS = 60;

function renderList() {
  if (!cur?.list) return;
  const box = cur.list, t = tabById(cur.tab), top = box.scrollTop;
  box.innerHTML = '';
  const link = (text) => el('a', { onclick: again }, text);
  if (stale()) { box.append(el('div', { class: 'check-stale' }, 'The model changed since this check. ', link('Check again'))); return; }
  const st = cur.state[cur.mode];
  if (needsEngine(cur.mode) && st?.on === 'stopped') box.append(el('div', { class: 'check-stale' }, 'Stopped. ', link('Check again')));
  const list = findings(), s = summary(list), many = shownParts(t).length > 1;
  if (s) box.append(el('div', { class: 'check-ok' }, s[0] ? el('span', { class: s[0] === 'run' ? 'check-spin' : 'sev' }, s[0] === 'ok' ? '✓' : '') : null, el('span', {}, s[1])));
  for (const [id, r] of cur.data[cur.mode] || []) {
    if (r.error) box.append(el('div', { class: 'check-row warning', style: { cursor: 'default' } }, el('span', { class: 'sev' }, '⚠'), el('span', {}, (many ? `${partName(t, id)}: ` : '') + r.error)));
  }
  if (list.length) {
    const more = [...(cur.data[cur.mode]?.values() || [])].reduce((n, r) => n + (r.more || 0), 0);
    const name = { thickness: 'Thin places', draft: 'Faces with too little draft', smooth: 'Almost smooth edges' }[cur.mode];
    box.append(el('div', { class: 'check-group' }, el('span', {}, `${name} (${list.length + more})`), el('span', { class: 'check-hint' }, 'shown in red')));
    list.slice(0, MOST_ROWS).forEach((f, i) => {
      const key = `${f.part}|${i}`;
      const row = el('div', { class: 'check-row' + (cur.focus === key ? ' on' : ''), title: 'Zoom to it' }, el('span', { class: 'swatch' }),
        el('div', { class: 'what' }, el('div', {}, f.title), el('div', { class: 'meta' }, (many ? `${partName(t, f.part)}: ` : '') + f.meta)));
      row.addEventListener('click', () => focus(f, key));
      box.append(row);
    });
    const left = list.length + more - Math.min(list.length, MOST_ROWS);
    if (left > 0) box.append(el('div', { class: 'check-ok' }, `and ${left} smaller ones, in red on the part`));
  }
  box.scrollTop = top;
}

// ------------------------------------------------------------ a picture for an agent (main.js answerShot)
// -> puts back what was there. spec: {show: thickness|draft|stripes|bend, min_thickness, min_draft, direction}
export async function surfaceShot(t, spec) {
  if (t.type !== 'partStudio') throw new Error('surface_check works in a Part Design, not in this tab');
  const before = cur;
  const mode = { thickness: 'thickness', draft: 'draft' }[spec.show] || 'smooth';
  cur = fresh(t, { mode, view: spec.show === 'bend' ? 'bend' : 'stripes', min: +spec.min_thickness || 0.8, draft: +(spec.min_draft ?? 1), dir: spec.direction || DIRS.Z });
  const mine = cur;
  const back = () => { if (cur === mine) { cur = before; if (cur) paint(); else unpaint(); } };
  try {
    await show();
    const wrong = [...(mine.data[mode]?.values() || [])].find((r) => r.error);
    if (wrong && spec.show !== 'stripes' && ![...mine.data[mode].values()].some((r) => r.mesh)) throw new Error(wrong.error);
    if (mine.state[mode]?.on === 'stopped') throw new Error('The user stopped the check');
  } catch (e) { back(); throw e; }
  return back;
}

// ------------------------------------------------------------ keep it in step with the model
function refresh() {
  if (!cur?.root) return;
  if (activeTab()?.id !== cur.tab) { closeSurface(); return; }
  if (stale()) { cur.focus = null; mark(null); }
  paint();
  render();
}
for (const ev of ['doc', 'results', 'external']) app.on(ev, () => setTimeout(refresh, 0));
app.on('selection', () => { if (cur) setTimeout(() => cur && paint(), 0); });
app.on('tab', () => closeSurface());
app.on('dialog', (d) => { if (d) closeSurface(); });          // a feature dialog shows its own preview
app.on('sidepanel', (who) => { if (who !== 'surface') closeSurface(); });
window.addEventListener('pointermove', (e) => { if (cur?.root) probe(e.target === vp.canvas ? e : null); });
window.addEventListener('keydown', (e) => {
  if (e.key !== 'Escape' || !cur?.root) return;
  if (document.querySelector('#dialogHost .fdialog, .modal-back, .ctxmenu') || e.target.closest?.('input, textarea')) return;
  closeSurface();
});
