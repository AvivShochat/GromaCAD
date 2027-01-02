// 3D viewport: three.js scene, mouse navigation, picking, highlighting.
import * as THREE from 'three';
import { movedRecord } from './fitmath.js';
import { app } from './state.js';
import { pictureMesh } from './pictures.js';

export const THEME = {
  part: 0xd3d9df,
  surface: 0xe8c98a,     // surface bodies (no volume): a warm tint so they read apart from solids
  edge: 0x2e3338,
  hover: 0x9cc2ff,
  select: 0x3d7fff,
  work: 0xf0a030,        // what a running rebuild is working on (rebuildline.js)
  plane: 0xe9c58a,
  planeEdge: 0xb9822a,
  region: 0x8d96a0,
  sketch: 0x1f5fcc,
  sketchDone: 0x2d3238,
  construction: 0x7a8794,
};

// Mouse mapping. Change here if you prefer another scheme.
export const MOUSE = {
  rotate: { button: 2 },               // right drag
  pan: { button: 1 },                  // middle drag (also Ctrl + right drag)
  zoomInOnWheelUp: true,
};

const PLANE_SIZE = 60;

const AROUND_OPACITY = 0.32;    // the rest of the assembly around a part that is edited in place

const BIG_PART_FACES = 400;   // above this a part is drawn merged (buildBigPart)
const MANY_PARTS = 60;         // an assembly with more instances than this draws every part that way: far less to draw, picking is the same

// Shading normals for a part mesh: the engine sends the exact surface normal at every point (p.norms), which
// keeps curved faces smooth even where the mesh has long thin triangles. Without them (mock engine, imported
// meshes) fall back to averaging the triangles around each point.
function setPartNormals(geo, p) {
  if (p.norms && p.norms.length === p.verts.length) geo.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(p.norms), 3));
  else geo.computeVertexNormals();
}

// The buffers of a part, made once per engine result and shared by every instance of it in an assembly.
// (Disposing them only frees the graphics memory; three.js uploads them again if another instance still draws them.)
const partGeos = new WeakMap(), standinGeos = new WeakMap();
function partGeometry(p) {
  let G = partGeos.get(p);
  if (G) return G;
  // one position and one normal buffer for the whole part, shared by every face. (Computing normals per face
  // made a full-size normal array for each face: a circuit board with 5000 faces needed gigabytes.)
  const posAttr = new THREE.BufferAttribute(new Float32Array(p.verts), 3);
  const all = new THREE.BufferGeometry();
  all.setAttribute('position', posAttr);
  all.setIndex(p.idx);
  setPartNormals(all, p);
  const nrmAttr = all.getAttribute('normal');
  const idxArr = p.idx.length > 65535 * 3 || p.verts.length / 3 > 65535 ? Uint32Array : Uint16Array;
  const faces = p.groups.map(([start, count]) => {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', posAttr);
    geo.setAttribute('normal', nrmAttr);
    geo.setIndex(new THREE.BufferAttribute(idxArr.from(p.idx.slice(start * 3, (start + count) * 3)), 1));
    return geo;
  });
  const edges = p.edges.map((e) => {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(e.p), 3));
    return geo;
  });
  G = { all, faces, edges };
  partGeos.set(p, G);
  return G;
}

// The buffers of a part drawn as one mesh with per-face colours and one set of edge lines (buildBigPart), made once
// per engine result and colour and shared by every instance, like partGeometry.
const bigGeos = new WeakMap();
function bigGeometry(p, color) {
  let byColor = bigGeos.get(p);
  if (!byColor) bigGeos.set(p, byColor = new Map());
  const had = byColor.get(color ?? null);
  if (had) return had;
  const posAttr = new THREE.BufferAttribute(new Float32Array(p.verts), 3);
  const Idx = p.verts.length / 3 > 65535 ? Uint32Array : Uint16Array;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', posAttr);
  geo.setIndex(new THREE.BufferAttribute(Idx.from(p.idx), 1));
  setPartNormals(geo, p);
  const nrmAttr = geo.getAttribute('normal');
  const base = new THREE.Color(color ?? (p.surface ? THEME.surface : THEME.part));
  const col = new Float32Array(p.verts.length);
  const faceCol = new Map(), byFace = new Map(), c = new THREE.Color();
  const starts = new Int32Array(p.groups.length);
  p.groups.forEach(([start, count, fi], gi) => {
    starts[gi] = start;
    byFace.set(fi, gi);
    const hex = color == null && p.faceColors?.[fi] != null ? p.faceColors[fi] : base.getHex();
    faceCol.set(fi, hex);
    c.setHex(hex);
    for (let t = start * 3; t < (start + count) * 3; t++) {
      const v = p.idx[t] * 3;
      col[v] = c.r; col[v + 1] = c.g; col[v + 2] = c.b;
    }
  });
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  // all edges as one LineSegments; segEdge maps a segment back to its edge
  let nseg = 0;
  for (const e of p.edges) nseg += Math.max(0, e.p.length / 3 - 1);
  const lp = new Float32Array(nseg * 6);
  const segEdge = new Int32Array(nseg);
  let k = 0;
  p.edges.forEach((e, ei) => {
    for (let i = 0; i + 5 < e.p.length; i += 3) {
      lp.set(e.p.slice(i, i + 6), k * 6);
      segEdge[k++] = ei;
    }
  });
  const lgeo = new THREE.BufferGeometry();
  lgeo.setAttribute('position', new THREE.BufferAttribute(lp, 3));
  const G = { geo, lgeo, starts, segEdge, posAttr, nrmAttr, Idx, faceCol, byFace };
  byColor.set(color ?? null, G);
  return G;
}

const THICK = new Set(['edge', 'skline', 'skcurve']);
const THICK_VS = `
attribute vec3 other; attribute float side; uniform vec2 size; uniform float lift;
#include <common>
#include <clipping_planes_pars_vertex>
void main() {
  #include <begin_vertex>
  #include <project_vertex>
  #include <clipping_planes_vertex>
  vec4 b = projectionMatrix * modelViewMatrix * vec4(other, 1.0);
  vec2 d = (b.xy / b.w - gl_Position.xy / gl_Position.w) * size;
  float n = length(d);
  d = n > 1e-4 ? d / n : vec2(1.0, 0.0);
  gl_Position.xy += (vec2(-d.y, d.x) * side - d * 0.5) * 3.0 / size * gl_Position.w;
  gl_Position.z -= lift * gl_Position.w;
}`;
const THICK_FS = `
uniform vec3 color;
#include <common>
#include <clipping_planes_pars_fragment>
void main() {
  #include <clipping_planes_fragment>
  gl_FragColor = vec4(color, 1.0);
  #include <colorspace_fragment>
}`;
// a line (or line segments) as a 3 px wide ribbon; each segment is four corners that the shader moves apart on the screen
function thickLine(line, clippingPlanes) {
  const p = line.geometry.attributes.position, step = line.isLineSegments ? 2 : 1;
  const pos = [], other = [], side = [], idx = [];
  for (let i = 0; i + 1 < p.count; i += step) {
    const a = [p.getX(i), p.getY(i), p.getZ(i)], b = [p.getX(i + 1), p.getY(i + 1), p.getZ(i + 1)], k = pos.length / 3;
    pos.push(...a, ...a, ...b, ...b);
    other.push(...b, ...b, ...a, ...a);
    side.push(1, -1, -1, 1);       // seen from the far end, left and right swap
    idx.push(k, k + 1, k + 2, k + 2, k + 1, k + 3);
  }
  if (!idx.length) return null;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('other', new THREE.Float32BufferAttribute(other, 3));
  geo.setAttribute('side', new THREE.Float32BufferAttribute(side, 1));
  geo.setIndex(idx);
  const src = line.material;
  const m = new THREE.Mesh(geo, new THREE.ShaderMaterial({ vertexShader: THICK_VS, fragmentShader: THICK_FS, side: THREE.DoubleSide,
    uniforms: { color: { value: new THREE.Color() }, size: { value: new THREE.Vector2(1, 1) }, lift: { value: 0 } },
    depthTest: src.depthTest, transparent: src.transparent, clipping: true, clippingPlanes: line.userData.kind === 'edge' ? clippingPlanes : null }));
  m.material.color = m.material.uniforms.color.value;      // what paints every mesh of a part finds a colour here too
  m.renderOrder = line.renderOrder + 1;
  m.frustumCulled = false;
  m.raycast = () => {};
  return m;
}

class Viewport {
  constructor() { this.onViewChange = []; }

  init() {
    this.canvas = document.getElementById('gl');
    this.host = document.getElementById('viewport');
    this.labels = document.getElementById('labels');
    this.renderer = new THREE.WebGLRenderer({ canvas: this.canvas, antialias: true, alpha: true, stencil: true });
    this.renderer.setPixelRatio(window.devicePixelRatio || 1);
    this.renderer.localClippingEnabled = true;     // section view clips part materials only (not planes, sketches, arrows)
    this.section = null;
    this.clipPlane = new THREE.Plane();
    this.scene = new THREE.Scene();
    this.camera = new THREE.OrthographicCamera(-1, 1, 1, -1, -100000, 100000);
    this.camera.up.set(0, 0, 1);
    this.target = new THREE.Vector3(0, 0, 0);
    this.viewHeight = 160; // mm visible vertically at zoom 1
    this.scene.add(new THREE.HemisphereLight(0xffffff, 0xaab1b9, 2.4));
    this.keyLight = new THREE.DirectionalLight(0xffffff, 1.0);
    this.camera.add(this.keyLight);
    this.keyLight.position.set(-0.4, 0.8, 1);
    this.scene.add(this.camera);

    this.planes = new THREE.Group();
    this.parts = new THREE.Group();
    this.sketches = new THREE.Group();
    this.overlay = new THREE.Group();
    this.backdrop = new THREE.Group();      // pictures behind a sketch (sketchpicture.js)
    this.measureGroup = new THREE.Group();   // Measure: the min distance line and picked vertices
    this.asm = new THREE.Group();
    this.origin = new THREE.Group();
    this.datums = new THREE.Group();
    this.manipGroup = new THREE.Group();
    this.manips = [];
    this.sim = new THREE.Group();
    this.simGlyphs = new THREE.Group();
    this.sectionCaps = new THREE.Group();
    this.standins = new THREE.Group();
    this.around = new THREE.Group();      // Edit in place: the parts around the one that is edited (fits.js)
    this.scene.add(this.around, this.datums, this.planes, this.parts, this.sketches, this.asm, this.backdrop, this.overlay, this.measureGroup, this.origin, this.manipGroup, this.sim, this.simGlyphs, this.sectionCaps, this.standins);
    this.buildPlanes();
    this.buildOrigin();

    this.raycaster = new THREE.Raycaster();
    this.pickables = [];
    this.hoverObj = null;
    this.handlers = null; // mode handlers: {down, move, up, hover?, cursor}
    this.planeLabels = {};
    this.onPick = null;
    this.onContext = null;

    this.bindMouse();
    new ResizeObserver(() => this.resize()).observe(this.host);
    this.resize();
    this.setView('iso', false);
    this.loop();
  }

  // ------------------------------------------------------------ scene helpers
  planeMesh(name, frame, size, extra = {}) {
    const g = new THREE.Group();
    const s = size / 2;
    const O = new THREE.Vector3(...frame.o), X = new THREE.Vector3(...frame.x), Y = new THREE.Vector3(...frame.y);
    const corners = [[-s, -s], [s, -s], [s, s], [-s, s]].map(([a, b]) => O.clone().addScaledVector(X, a).addScaledVector(Y, b));
    const geo = new THREE.BufferGeometry().setFromPoints([corners[0], corners[1], corners[2], corners[0], corners[2], corners[3]]);
    const mat = new THREE.MeshBasicMaterial({ color: THEME.plane, transparent: true, opacity: 0.16, side: THREE.DoubleSide, depthWrite: false });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.userData = { kind: 'plane', name, key: 'p|' + (extra.datum || name), frame, label: extra.label || name + ' plane', ...extra };
    mesh.renderOrder = 1;
    const line = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(corners),
      new THREE.LineBasicMaterial({ color: THEME.planeEdge, transparent: true, opacity: 0.8 }));
    mesh.userData.outline = line;
    g.add(mesh, line);
    g.userData = { name: extra.label || name, labelAt: corners[3] };
    return g;
  }

  buildPlanes() {
    const defs = {
      Top: { n: [0, 0, 1], x: [1, 0, 0], y: [0, 1, 0] },
      Front: { n: [0, -1, 0], x: [1, 0, 0], y: [0, 0, 1] },
      Right: { n: [1, 0, 0], x: [0, 1, 0], y: [0, 0, 1] },
    };
    for (const [name, d] of Object.entries(defs)) {
      const g = new THREE.Group();
      const s = PLANE_SIZE / 2;
      const X = new THREE.Vector3(...d.x), Y = new THREE.Vector3(...d.y);
      const corners = [[-s, -s], [s, -s], [s, s], [-s, s]].map(([a, b]) => X.clone().multiplyScalar(a).add(Y.clone().multiplyScalar(b)));
      const geo = new THREE.BufferGeometry().setFromPoints([corners[0], corners[1], corners[2], corners[0], corners[2], corners[3]]);
      const mat = new THREE.MeshBasicMaterial({ color: THEME.plane, transparent: true, opacity: 0.16, side: THREE.DoubleSide, depthWrite: false });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.userData = { kind: 'plane', name, key: 'p|' + name, frame: { o: [0, 0, 0], x: d.x, y: d.y, n: d.n }, label: name + ' plane' };
      mesh.renderOrder = 1;
      const line = new THREE.LineLoop(new THREE.BufferGeometry().setFromPoints(corners),
        new THREE.LineBasicMaterial({ color: THEME.planeEdge, transparent: true, opacity: 0.8 }));
      mesh.userData.outline = line;
      g.add(mesh, line);
      g.userData = { name, labelAt: corners[3] };
      this.planes.add(g);
    }
  }

  buildOrigin() {
    const geo = new THREE.SphereGeometry(1, 16, 12);
    const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: 0x2f6fd6 }));
    m.userData = { kind: 'origin', key: 'o', label: 'Origin', point: [0, 0, 0], screenScale: 4 };
    this.originMesh = m;
    this.origin.add(m);
  }

  setPlanesVisible(map) {
    let changed = false;
    for (const g of this.planes.children) { const on = map[g.userData.name] !== false; if (g.visible !== on) { g.visible = on; changed = true; } }
    if (changed) this.rebuildPickables();
    this.requestRender();
  }

  // Sketches a feature already uses are drawn but out of the way until something points at them (main.js syncShown)
  setSketchesVisible(shown) {
    let changed = false;
    for (const g of this.sketches.children) { const on = shown(g.userData.sketch); if (g.visible !== on) { g.visible = on; changed = true; } }
    if (changed) { this.rebuildPickables(); this.requestRender(); }
  }

  clearGroup(g) {
    for (const c of [...g.children]) {
      g.remove(c);
      c.traverse((o) => { o.geometry?.dispose(); if (o.material && !o.material.shared) o.material.dispose?.(); });
    }
  }

  // Build part meshes from an engine result.
  // opts: { colors: {pid: hex}, hidden: {pid:true}, sketches: [{id, frame, entities, visible}] }
  // Shapes for parts that are still being built (standins.js), in no list the mouse looks at. Cheap enough to call on
  // every redraw: the boxes are one set of lines, and an older model that is already drawn stays.
  // list: [{ id, data: { verts, idx, norms } } or { box: [min, max] }, with m: Matrix4 or nothing]
  setStandins(list) {
    const M = (this.standinMats ||= {
      part: Object.assign(new THREE.MeshLambertMaterial({ color: 0x9fb0c3, transparent: true, opacity: 0.45, side: THREE.DoubleSide }), { shared: true }),
      // a face that is finished, over the rough part
      done: Object.assign(new THREE.MeshLambertMaterial({ color: 0xb9c2cc, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -2 }), { shared: true }),
      // a part half way through a feature, in place of the one before: drawn like a real one
      now: Object.assign(new THREE.MeshLambertMaterial({ color: THEME.part, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 }), { shared: true }),
      nowEdge: Object.assign(new THREE.LineBasicMaterial({ color: THEME.edge }), { shared: true }),
      edge: Object.assign(new THREE.LineBasicMaterial({ color: 0x4f6b8c, transparent: true, opacity: 0.75 }), { shared: true }),       // of a file that is being read
      line: Object.assign(new THREE.LineBasicMaterial({ color: 0x8296ad, transparent: true, opacity: 0.6 }), { shared: true }) });
    const had = new Map(this.standins.children.filter((g) => g.userData.id != null).map((g) => [g.userData.id, g]));
    const keep = new Set(), pts = [], v = new THREE.Vector3();
    for (const s of list) {
      if (s.box) {
        const c = [0, 1, 2, 3, 4, 5, 6, 7].map((k) => { v.set(s.box[k & 1][0], s.box[(k >> 1) & 1][1], s.box[k >> 2][2]); if (s.m) v.applyMatrix4(s.m); return [v.x, v.y, v.z]; });
        for (const [i, j] of [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]]) pts.push(...c[i], ...c[j]);
        continue;
      }
      let g = had.get(s.id);
      if (!g || g.userData.data !== s.data) {
        let geo = standinGeos.get(s.data);
        if (!geo) {
          geo = new THREE.BufferGeometry();
          geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(s.data.lines || s.data.verts), 3));
          if (!s.data.lines) { geo.setIndex(s.data.idx); setPartNormals(geo, s.data); }
          standinGeos.set(s.data, geo);
        }
        g = s.data.lines ? new THREE.LineSegments(geo, s.data.instead ? M.nowEdge : M.edge) : new THREE.Mesh(geo, s.data.instead ? M.now : s.data.solid ? M.done : M.part);
        g.userData = { id: s.id, data: s.data };
        this.standins.add(g);
      }
      if (s.m) { g.matrixAutoUpdate = false; g.matrix.copy(s.m); g.matrixWorldNeedsUpdate = true; }
      keep.add(g);
    }
    for (const g of [...this.standins.children]) if (!keep.has(g)) { this.standins.remove(g); g.geometry.dispose(); }
    // a part drawn as it is half way through a feature, in place of the one before. That one can still be picked.
    const gone = new Set(list.map((s) => s.data?.instead).filter(Boolean));
    for (const g of this.parts.children) g.visible = !gone.has(g.userData.part);
    if (pts.length) {
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(pts), 3));
      this.standins.add(new THREE.LineSegments(geo, M.line));
    }
    this.requestRender();
  }

  /** The rest of an assembly, faded, around the Part Design that is edited in place.
   *  list: [{ id (what a reference calls it), data, m: Matrix4, color, studio, part }] */
  setAround(list) {
    const had = this.around.children;
    if (had.length === list.length && list.every((s, i) => { const u = had[i].userData; return u.part === s.id && u.data === s.data && u.color === s.color && u.at.equals(s.m); })) return;
    this.clearGroup(this.around);
    for (const s of list) {
      const g = this.buildPart(s.data, s.color, { part: s.id }, s.m, list.length > MANY_PARTS);
      Object.assign(g.userData, { around: { id: s.id, studio: s.studio, part: s.part }, data: s.data, color: s.color, at: s.m });
      g.traverse((o) => {
        if (!o.material) return;
        o.material.transparent = true;
        o.material.opacity = AROUND_OPACITY;
        if (o.isLine) o.material.depthWrite = false;
      });
      this.around.add(g);
    }
    this.applySection();
    this.rebuildPickables();
    this.applyHighlight();
  }

  setStudio(result, opts = {}) {
    this.clearGroup(this.parts);
    this.clearGroup(this.sketches);
    this.clearGroup(this.asm);
    this.clearGroup(this.datums);
    for (const pl of result?.planes || []) {
      const f = opts.datumNames?.[pl.id];
      if (f?.hidden) continue;
      this.datums.add(this.planeMesh(f?.name || 'Plane', pl.frame, 60, { datum: pl.id, label: f?.name || 'Plane' }));
    }
    this.planes.visible = true;
    this.origin.visible = true;
    if (!result) { this.applySection(); this.rebuildPickables(); this.requestRender(); return; }
    for (const p of result.parts || []) {
      if (opts.hidden?.[p.id]) continue;
      this.parts.add(this.buildPart(p, opts.colors?.[p.id], { part: p.id }, opts.matrices?.get(p.id)));
    }
    this.paintParts?.();            // Check surfaces colours them (surfacecheck.js)
    const skFeat = new Map((opts.sketches || []).map((s) => [s.id, s]));
    for (const sk of result.sketches || []) {
      const f = skFeat.get(sk.id);
      if (!f || !(f.visible || f.aside)) continue;      // aside: drawn, but hidden for now (setSketchesVisible)
      const g = this.buildSketch(sk, f);
      g.visible = !!f.visible;
      this.sketches.add(g);
    }
    this.applySection();
    this.rebuildPickables();
    this.applyHighlight();
    this.requestRender();
  }

  // ------------------------------------------------------------ simulation results
  // res: {verts, tris, disp, fields}; opts: {field, scale, min, max, colormap: 'rainbow'|'fos', ghost}
  setSimResult(res, opts = {}) {
    this.clearGroup(this.sim);
    this.unghostParts();
    if (!res) { this.parts.visible = true; this.requestRender(); return; }
    const n = res.verts.length / 3;
    const pos = new Float32Array(res.verts.length);
    const sc = opts.scale || 0;
    for (let i = 0; i < res.verts.length; i++) pos[i] = res.verts[i] + sc * (res.disp?.[i] || 0);
    const vals = res.fields[opts.field] || res.fields.stress || res.fields.pressure;
    const lo = opts.min ?? Math.min(...vals), hi = opts.max ?? Math.max(...vals);
    // colour through a 1D texture so values interpolate along the colour scale (true contour bands)
    const uv = new Float32Array(n * 2);
    for (let i = 0; i < n; i++) {
      let u = hi > lo ? (vals[i] - lo) / (hi - lo) : 0;
      u = Math.min(1, Math.max(0, u));
      uv[2 * i] = opts.colormap === 'fos' ? 1 - u : u;
      uv[2 * i + 1] = 0.5;
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    geo.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
    geo.setIndex(res.tris);
    geo.computeVertexNormals();
    const mesh = new THREE.Mesh(geo, opts.plain
      ? new THREE.MeshPhongMaterial({ color: 0xd5d9de, shininess: 12, specular: 0x111111, side: THREE.DoubleSide })
      : new THREE.MeshPhongMaterial({ map: simTexture(), shininess: 12, specular: 0x111111, side: THREE.DoubleSide }));
    if (opts.opacity != null && opts.opacity < 1) {    // flow inside: see the slice and streamlines through the coloured walls
      mesh.material.transparent = true; mesh.material.opacity = opts.opacity; mesh.material.depthWrite = false;
    }
    mesh.userData = { kind: 'simResult' };
    this.sim.add(mesh);
    if (opts.ghost && sc) {   // undeformed outline
      const g2 = new THREE.BufferGeometry();
      g2.setAttribute('position', new THREE.BufferAttribute(new Float32Array(res.verts), 3));
      g2.setIndex(res.tris);
      const e = new THREE.LineSegments(new THREE.EdgesGeometry(g2, 30), new THREE.LineBasicMaterial({ color: 0x8a9099, transparent: true, opacity: 0.6 }));
      this.sim.add(e);
    }
    if (opts.slice) {   // flow slice: coloured by its own field, or plain grey when the part is the one coloured
      const sl = opts.slice;
      const sg = new THREE.BufferGeometry();
      sg.setAttribute('position', new THREE.BufferAttribute(new Float32Array(sl.verts), 3));
      sg.setIndex(sl.tris);
      sg.computeVertexNormals();
      let mat;
      if (sl.field) {
        const sv = sl.fields[sl.field], slo = sl.min ?? Math.min(...sv), shi = sl.max ?? Math.max(...sv);
        const suv = new Float32Array(sv.length * 2);
        sv.forEach((v, i) => { suv[2 * i] = Math.min(1, Math.max(0, shi > slo ? (v - slo) / (shi - slo) : 0)); suv[2 * i + 1] = 0.5; });
        sg.setAttribute('uv', new THREE.BufferAttribute(suv, 2));
        mat = new THREE.MeshBasicMaterial({ map: simTexture(), side: THREE.DoubleSide, transparent: true, opacity: 0.92 });
      } else mat = new THREE.MeshBasicMaterial({ color: 0xc9ced4, side: THREE.DoubleSide, transparent: true, opacity: 0.25, depthWrite: false });
      const sm = new THREE.Mesh(sg, mat);
      sm.userData = { kind: 'simSlice' };
      this.sim.add(sm);
      if (sl.field) this.simSlice = { mesh: sm, vals: sl.fields[sl.field] };
    } else this.simSlice = null;
    this.parts.visible = !!opts.partsGhost;
    if (opts.partsGhost) this.ghostParts();     // flow inside: the part stays as a see-through shell around the coloured fluid
    this.simMesh = { mesh, vals, n, res, scale: sc };
    this.requestRender();
  }

  ghostParts() {
    this._ghosted = [];
    this.parts.traverse((o) => {
      if (!o.material || o.userData?.ghostSaved) return;
      const m = o.material;
      o.userData.ghostSaved = { transparent: m.transparent, opacity: m.opacity, depthWrite: m.depthWrite };
      m.transparent = true; m.opacity = o.isMesh ? 0.12 : 0.25; m.depthWrite = false;
      this._ghosted.push(o);
    });
  }

  unghostParts() {
    for (const o of this._ghosted || []) {
      const g = o.userData.ghostSaved;
      if (g && o.material) Object.assign(o.material, g);
      delete o.userData.ghostSaved;
    }
    this._ghosted = [];
  }

  // value of the shown field under the cursor (for the probe readout)
  simProbe(x, y) {
    if (!this.simMesh) return null;
    this.raycaster.setFromCamera(this.ndc(x, y), this.camera);
    const target = this.simSlice || this.simMesh;
    const h = this.raycaster.intersectObject(target.mesh, false)[0];
    if (!h) return null;
    const f = h.face;
    const ids = [f.a, f.b, f.c];
    const p = h.point;
    const P = (i) => new THREE.Vector3().fromBufferAttribute(target.mesh.geometry.attributes.position, i);
    const w = ids.map((i) => 1 / Math.max(P(i).distanceTo(p), 1e-6));
    const ws = w[0] + w[1] + w[2];
    return { point: [p.x, p.y, p.z], index: ids[w.indexOf(Math.max(...w))], value: ids.reduce((s, i, k) => s + target.vals[i] * w[k], 0) / ws };
  }

  // Loads and supports drawn on the model: tinted faces and arrows. glyphs: [{type, keys, color, arrows: [{o, d}]}]
  setSimGlyphs(glyphs) {
    this.clearGroup(this.simGlyphs);
    const len = Math.max(8, this.sceneSize() * 0.12);
    for (const g of glyphs || []) {
      for (const key of g.keys || []) {
        const o = this.objByKey(key);
        if (o?.material) { o.material.color.setHex(g.color); o.userData.baseColor = g.color; o.userData.keep = true; }
      }
      for (const a of g.arrows || []) {
        const d = new THREE.Vector3(...a.d).normalize();
        const tip = new THREE.Vector3(...a.o);
        const start = g.type === 'pressure' || g.type === 'force' ? tip.clone().addScaledVector(d, -len) : tip;
        const arrow = new THREE.ArrowHelper(d, start, len, g.color, len * 0.28, len * 0.16);
        arrow.traverse((o) => { if (o.material) { o.material.depthTest = false; o.renderOrder = 5; } });
        this.simGlyphs.add(arrow);
      }
    }
    this.requestRender();
  }

  sceneSize() {
    const box = new THREE.Box3().setFromObject(this.parts);
    return box.isEmpty() ? 50 : box.getSize(new THREE.Vector3()).length();
  }

  buildPart(p, color, ident, matrix, light = false) {
    if (light || p.groups.length > BIG_PART_FACES) return this.buildBigPart(p, color, ident, matrix);
    const g = new THREE.Group();
    const { all, faces: faceGeos, edges: edgeGeos } = partGeometry(p);
    const baseColor = color != null ? new THREE.Color(color) : new THREE.Color(p.surface ? THEME.surface : THEME.part);
    p.groups.forEach(([, , fi], gi) => {
      const geo = faceGeos[gi];
      // colours from the imported file, unless the part was given a colour in Groma
      const fc = color == null && p.faceColors?.[fi] != null ? new THREE.Color(p.faceColors[fi]) : baseColor;
      const mat = new THREE.MeshPhongMaterial({ color: fc, shininess: 25, specular: 0x1a1a1a,
        side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
      const m = new THREE.Mesh(geo, mat);
      const f = p.faces[fi] || {};
      m.userData = { kind: 'face', ...ident, faceIndex: fi, c: f.c, n: f.n, planar: f.planar, axis: f.axis, axisPt: f.axisPt, area: f.area, surf: f.surf, r: f.r, center: f.center, cone: f.angle, inner: f.inner,
        key: `f|${ident.inst || ident.part}|${fi}`, baseColor: fc.getHex() };
      g.add(m);
    });
    p.edges.forEach((e, i) => {
      const geo = edgeGeos[i];
      const l = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: THEME.edge }));
      l.userData = { kind: 'edge', ...ident, edgeIndex: i, c: e.c, key: `e|${ident.inst || ident.part}|${i}`, baseColor: THEME.edge,
        curve: e.kind, center: e.center, axis: e.axis, r: e.r, a: e.a, b: e.b, m: e.m, arc: e.arc, len: e.len };
      l.renderOrder = 2;
      g.add(l);
    });
    this.addPictures(g, p, all);
    if (matrix) { g.matrixAutoUpdate = false; g.matrix.copy(matrix); }
    g.userData = { kind: 'partGroup', ...ident, fullGeo: all, capColor: color ?? (p.faceColors?.find((x) => x != null) ?? THEME.part) };
    return g;
  }

  // pictures put on the part (Photos plugin), and a side light on photo reliefs, which are too shallow to see head-on
  addPictures(g, p, geo) {
    for (const pic of p.pictures || []) if (pic.shown || pic.shade) g.add(pictureMesh(geo, pic, () => this.requestRender()));
  }

  // A part with thousands of faces (an imported circuit board) drawn as one mesh with per-face colours and
  // one set of edge lines: a few draw calls instead of one per face and edge. The face or edge under the
  // mouse gets its own small object only when it is hovered or selected (faceProxy / edgeProxy).
  buildBigPart(p, color, ident, matrix) {
    const g = new THREE.Group();
    const { geo, lgeo, starts, segEdge, posAttr, nrmAttr, Idx, faceCol, byFace } = bigGeometry(p, color);
    const mat = new THREE.MeshPhongMaterial({ color: 0xffffff, vertexColors: true, shininess: 25, specular: 0x1a1a1a,
      side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.userData = { kind: 'bigFaces', ...ident, starts };
    g.add(mesh);
    const lines = new THREE.LineSegments(lgeo, new THREE.LineBasicMaterial({ color: THEME.edge }));
    lines.userData = { kind: 'bigEdges', ...ident, segEdge };
    lines.renderOrder = 2;
    g.add(lines);
    this.addPictures(g, p, geo);
    if (matrix) { g.matrixAutoUpdate = false; g.matrix.copy(matrix); }
    g.userData = { kind: 'partGroup', ...ident, fullGeo: geo, capColor: color ?? (p.faceColors?.find((x) => x != null) ?? THEME.part),
      big: { p, posAttr, nrmAttr, Idx, faceCol: new Map(faceCol), byFace, proxies: new Map(), mesh } };
    return g;
  }

  faceProxy(g, fi) {
    const B = g.userData.big, id = g.userData.inst || g.userData.part;
    const key = `f|${id}|${fi}`;
    if (B.proxies.has(key)) return B.proxies.get(key);
    const gi = B.byFace.get(fi);
    if (gi == null) return null;
    const [start, count] = B.p.groups[gi];
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', B.posAttr);
    geo.setAttribute('normal', B.nrmAttr);
    geo.setIndex(new THREE.BufferAttribute(B.Idx.from(B.p.idx.slice(start * 3, (start + count) * 3)), 1));
    const hex = B.faceCol.get(fi);
    const m = new THREE.Mesh(geo, new THREE.MeshPhongMaterial({ color: hex, shininess: 25, specular: 0x1a1a1a, side: THREE.DoubleSide,
      clippingPlanes: this.clipList() }));
    const f = B.p.faces[fi] || {};
    const ident = { part: g.userData.part, ...(g.userData.inst ? { inst: g.userData.inst, studio: g.userData.studio } : {}) };
    m.userData = { kind: 'face', ...ident, faceIndex: fi, c: f.c, n: f.n, planar: f.planar, axis: f.axis, axisPt: f.axisPt, area: f.area, surf: f.surf, r: f.r, center: f.center, cone: f.angle, inner: f.inner,
      key, baseColor: hex, proxy: true };
    m.visible = false;
    g.add(m);
    B.proxies.set(key, m);
    return m;
  }

  edgeProxy(g, ei) {
    const B = g.userData.big, id = g.userData.inst || g.userData.part;
    const key = `e|${id}|${ei}`;
    if (B.proxies.has(key)) return B.proxies.get(key);
    const e = B.p.edges[ei];
    if (!e) return null;
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(e.p), 3));
    const l = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: THEME.edge, clippingPlanes: this.clipList() }));
    const ident = { part: g.userData.part, ...(g.userData.inst ? { inst: g.userData.inst, studio: g.userData.studio } : {}) };
    l.userData = { kind: 'edge', ...ident, edgeIndex: ei, c: e.c, key, baseColor: THEME.edge, proxy: true,
      curve: e.kind, center: e.center, axis: e.axis, r: e.r, a: e.a, b: e.b, m: e.m, arc: e.arc, len: e.len };
    l.renderOrder = 3;
    l.visible = false;
    g.add(l);
    B.proxies.set(key, l);
    return l;
  }

  // a hit on a big part's merged mesh or lines becomes a hit on that one face or edge
  resolveBigHit(h) {
    const d = h.object.userData;
    if (d.kind === 'bigFaces') {
      const st = d.starts;
      let lo = 0, hi = st.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (st[mid] <= h.faceIndex) lo = mid; else hi = mid - 1; }
      const g = h.object.parent;
      const o = this.faceProxy(g, g.userData.big.p.groups[lo][2]);
      return o ? { ...h, object: o } : null;
    }
    if (d.kind === 'bigEdges') {
      const o = this.edgeProxy(h.object.parent, d.segEdge[(h.index / 2) | 0]);
      return o ? { ...h, object: o } : null;
    }
    return h;
  }

  frameBasis(fr) {
    return { o: new THREE.Vector3(...fr.o), x: new THREE.Vector3(...fr.x), y: new THREE.Vector3(...fr.y), n: new THREE.Vector3(...fr.n) };
  }

  sk2w(fr, p) {
    const b = fr.o ? (fr._b ||= this.frameBasis(fr)) : fr;
    return b.o.clone().addScaledVector(b.x, p[0]).addScaledVector(b.y, p[1]);
  }

  buildSketch(sk, feat) {
    const g = new THREE.Group();
    g.userData = { kind: 'sketchGroup', sketch: sk.id };
    sk.regions.forEach((r, i) => {
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(r.verts), 3));
      geo.setIndex(r.idx);
      const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ color: THEME.region, transparent: true, opacity: 0.22,
        side: THREE.DoubleSide, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -1 }));
      m.userData = { kind: 'region', sketch: sk.id, regionIndex: i, c: r.c, a: r.a, b: r.b, n: sk.frame.n, key: `r|${sk.id}|${i}`,
        baseColor: THEME.region, baseOpacity: 0.22, label: `${feat.name} region` };
      m.renderOrder = 3;
      g.add(m);
    });
    g.add(this.entityLines(sk.frame, feat.entities, feat.editing ? THEME.sketch : THEME.sketchDone, sk.id, feat.name));
    for (const c of sk.curves || []) {      // 3D curves (a helix), already in world space
      const geo = new THREE.BufferGeometry();
      geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(c.p), 3));
      const l = new THREE.Line(geo, new THREE.LineBasicMaterial({ color: THEME.sketchDone, depthTest: false, transparent: true }));
      l.renderOrder = 5;
      l.userData = { kind: 'skcurve', sketch: sk.id, entity: c.entity, key: `l|${sk.id}|${c.entity}`, baseColor: THEME.sketchDone, label: feat.name };
      g.add(l);
    }
    return g;
  }

  // Entities -> line segments in world space
  entityLines(frame, entities, color, sketchId, sketchName) {
    const g = new THREE.Group();
    const add = (pts2d, construction, pairs) => {
      const pts = pts2d.map((p) => this.sk2w(frame, p));
      const geo = new THREE.BufferGeometry().setFromPoints(pts);
      const mat = construction
        ? new THREE.LineDashedMaterial({ color: THEME.construction, dashSize: 2, gapSize: 1.5, depthTest: false, transparent: true })
        : new THREE.LineBasicMaterial({ color, depthTest: false, transparent: true });
      const l = pairs ? new THREE.LineSegments(geo, mat) : new THREE.Line(geo, mat);
      if (construction) l.computeLineDistances();
      l.renderOrder = 5;
      g.add(l);
      return l;
    };
    for (const e of entities || []) {
      if (e.type === 'point') {
        const m = new THREE.Points(new THREE.BufferGeometry().setFromPoints([this.sk2w(frame, e.p)]),
          new THREE.PointsMaterial({ color, size: 7, sizeAttenuation: false, depthTest: false, transparent: true }));
        m.renderOrder = 6;
        m.userData = sketchId ? { kind: 'skpoint', sketch: sketchId, entity: e.id, p: e.p, key: `l|${sketchId}|${e.id}`, baseColor: color,
          label: `Point of ${sketchName || 'sketch'}` } : { entity: e.id };
        g.add(m);
        continue;
      }
      const pts = entityPolyline(e);
      if (!pts) continue;
      const l = add(e.type === 'text' ? textLoops(e).flatMap((p) => p.slice(1).flatMap((q, i) => [p[i], q])) : pts, e.construction, e.type === 'text');
      l.userData = { entity: e.id };
      if (sketchId && e.type === 'line') {
        l.userData = { kind: 'skline', sketch: sketchId, entity: e.id, a: e.a, b: e.b, key: `l|${sketchId}|${e.id}`,
          baseColor: e.construction ? THEME.construction : color, label: `Line of ${sketchName || 'sketch'}` };
      } else if (sketchId) {
        l.userData = { kind: 'skcurve', sketch: sketchId, entity: e.id, key: `l|${sketchId}|${e.id}`,
          baseColor: e.construction ? THEME.construction : color, label: `${e.type[0].toUpperCase() + e.type.slice(1)} of ${sketchName || 'sketch'}` };
      }
    }
    return g;
  }

  // ------------------------------------------------------------ assembly
  setAssembly(instances, partLookup, matrices) {
    this.clearGroup(this.parts);
    this.clearGroup(this.sketches);
    // keep what is already drawn of an instance whose part and colour didn't change (not one faded by a design check:
    // that starts from a fresh one)
    const drawn = new Map();
    for (const g of [...this.asm.children]) {
      if (g.userData.src && !drawn.has(g.userData.inst) && !g.children.some((o) => o.userData.checkFade)) { drawn.set(g.userData.inst, g); this.asm.remove(g); }
    }
    this.clearGroup(this.asm);
    this.clearGroup(this.datums);
    this.planes.visible = false;
    const light = instances.length > MANY_PARTS;
    for (const inst of instances) {
      const p = partLookup(inst);
      if (!p || inst.hidden) continue;
      const m = matrices?.get(inst.id) || placementMatrix(inst.placement);
      const old = drawn.get(inst.id), u = old?.userData;
      if (old && u.src === p.data && u.srcColor === p.color && u.part === inst.part && u.studio === inst.studio && u.owner === inst.owner && (!light || u.big)) {
        drawn.delete(inst.id);
        old.matrixAutoUpdate = false; old.matrix.copy(m); old.matrixWorldNeedsUpdate = true;
        this.asm.add(old);
        continue;
      }
      const g = this.buildPart(p.data, p.color, { inst: inst.id, part: inst.part, studio: inst.studio, ...(inst.owner ? { owner: inst.owner } : {}) }, m, light);
      g.userData.src = p.data; g.userData.srcColor = p.color;
      this.asm.add(g);
    }
    const gone = new THREE.Group();
    for (const g of drawn.values()) gone.add(g);
    this.clearGroup(gone);
    this.applySection();
    this.rebuildPickables();
    this.applyHighlight();
    this.requestRender();
  }

  // Part motion: move what is already drawn, without rebuilding meshes (animation, joint previews).
  // mats: Map(instance or "<inst>/<part>" id -> Matrix4) for assemblies, Map(part id -> Matrix4) for a Part Design.
  moveAssembly(mats) {
    for (const g of this.asm.children) {
      const M = mats.get(g.userData.inst);
      if (!M) continue;
      g.matrixAutoUpdate = false;
      g.matrix.copy(M);
      g.matrixWorldNeedsUpdate = true;
    }
    this.requestRender();
  }

  moveParts(mats) {
    for (const g of this.parts.children) {
      if (g.userData.kind !== 'partGroup') continue;
      g.matrixAutoUpdate = false;
      g.matrix.copy(mats.get(g.userData.part) || new THREE.Matrix4());
      g.matrixWorldNeedsUpdate = true;
    }
    this.requestRender();
  }

  // ------------------------------------------------------------ section view
  // View-only cut (Section view): part materials get a clipping plane and every cut part is capped
  // with a flat face in its own colour (stencil capping: an odd number of surfaces behind the plane along a
  // view ray means the cut goes through solid). Nothing is stored in the document and the engine is not involved.
  // sec: { o: [x,y,z] point on the plane, n: [x,y,z] normal (world), offset: mm along n, flip } or null.
  // The side the normal points to is cut away; flip cuts the other side instead.
  setSection(sec, { apply = true } = {}) {
    this.section = sec || null;
    if (sec) {
      const n = new THREE.Vector3(...sec.n).normalize();
      const p = new THREE.Vector3(...sec.o).addScaledVector(n, +sec.offset || 0);
      if (!sec.flip) n.negate();            // three.js keeps the side the plane normal points to
      this.clipPlane.setFromNormalAndCoplanarPoint(n, p);
    }
    if (apply) { this.applySection(); this.requestRender(); }
  }

  clipList() { return this.section ? [this.clipPlane] : []; }

  // Hits the section cut away can't be picked, nor anything behind a cap (where the plane passes through a solid:
  // an odd number of that part's faces lies behind the plane along the ray).
  sectionHits(hits) {
    const PART = ['face', 'edge', 'bigFaces', 'bigEdges'];
    const isPart = (h) => PART.includes(h.object.userData.kind);
    const kept = hits.filter((h) => !isPart(h) || this.clipPlane.distanceToPoint(h.point) >= -1e-6);
    const tp = this.raycaster.ray.distanceToPlane(this.clipPlane);
    if (tp == null) return kept;
    const count = new Map();
    for (const h of kept) {
      const u = h.object.userData;
      if ((u.kind === 'face' || u.kind === 'bigFaces') && h.distance > tp) count.set(u.inst || u.part, (count.get(u.inst || u.part) || 0) + 1);
    }
    if (![...count.values()].some((c) => c % 2)) return kept;
    return kept.filter((h) => !isPart(h) || h.distance <= tp + 1e-6);
  }

  applySection() {
    this.clearGroup(this.sectionCaps);
    const clip = this.clipList();
    const groups = [...this.parts.children, ...this.asm.children];
    for (const g of [...groups, ...this.around.children]) {
      for (const c of g.children.filter((o) => o.userData.sectionStencil)) { g.remove(c); c.material.dispose(); }
      g.traverse((o) => {
        if (!o.material || !(o.isMesh || o.isLine)) return;
        if ((o.material.clippingPlanes?.length || 0) !== clip.length) o.material.needsUpdate = true;
        o.material.clippingPlanes = clip;
      });
    }
    if (!this.section) return;
    this.scene.updateMatrixWorld();
    // one cap plane through everything shown; each part draws it only where its own stencil marks solid
    const box = new THREE.Box3();
    for (const g of groups) box.expandByObject(g);
    if (box.isEmpty()) return;
    const size = Math.max(box.getSize(new THREE.Vector3()).length() * 2, 10);
    this._secCentre = box.getCenter(new THREE.Vector3());
    const centre = this.clipPlane.projectPoint(this._secCentre, new THREE.Vector3());
    const capGeo = new THREE.PlaneGeometry(size, size);
    const capQ = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), this.clipPlane.normal);
    groups.forEach((g, i) => {
      const geo = g.userData.fullGeo;
      if (!geo) return;
      const order = 100 + i * 2;   // this part's stencil passes, then its cap (which clears the stencil), then the next part
      // parity: every surface layer along the ray flips the stencil, so it ends non-zero only where the plane cuts
      // through solid. (Counting front minus back faces would need consistent triangle winding, which imports lack.)
      const op = THREE.InvertStencilOp;
      const m = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, colorWrite: false, depthWrite: false, depthTest: false,
        clippingPlanes: clip, stencilWrite: true, stencilFunc: THREE.AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op }));
      m.userData = { sectionStencil: true };
      m.renderOrder = order;
      m.raycast = () => {};
      g.add(m);
      const col = new THREE.Color(g.userData.capColor ?? THEME.part).multiplyScalar(0.82);
      const cap = new THREE.Mesh(capGeo, new THREE.MeshPhongMaterial({ color: col, shininess: 0, specular: 0x000000, side: THREE.DoubleSide,
        stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc,
        stencilFail: THREE.ReplaceStencilOp, stencilZFail: THREE.ReplaceStencilOp, stencilZPass: THREE.ReplaceStencilOp }));
      cap.position.copy(centre);
      cap.quaternion.copy(capQ);
      cap.renderOrder = order + 1;
      cap.raycast = () => {};
      this.sectionCaps.add(cap);
    });
    this._secSize = size;
    this.sectionOutline();
  }

  // the plane moved along its normal (offset drag): move the caps with it, no rebuild
  updateSectionCaps() {
    if (!this.section || !this._secCentre) return;
    const centre = this.clipPlane.projectPoint(this._secCentre, new THREE.Vector3());
    for (const c of this.sectionCaps.children) if (!c.isLineSegments) c.position.copy(centre);
    if (this._outlineQueued) return;
    this._outlineQueued = true;
    requestAnimationFrame(() => { this._outlineQueued = false; this.sectionOutline(); this.requestRender(); });
  }

  // Edge lines where the plane cuts each part (triangle / plane crossings), so touching parts stay apart.
  sectionOutline() {
    for (const c of this.sectionCaps.children.filter((o) => o.isLineSegments)) {
      this.sectionCaps.remove(c); c.geometry.dispose(); c.material.dispose();
    }
    if (!this.section) return;
    const pl = this.clipPlane, out = [];
    const v = new THREE.Vector3();
    for (const g of [...this.parts.children, ...this.asm.children]) {
      const geo = g.userData.fullGeo;
      if (!geo?.index) continue;
      const P = geo.getAttribute('position'), I = geo.index.array, M = g.matrixWorld, n = P.count;
      const W = new Float32Array(n * 3), D = new Float32Array(n);
      for (let i = 0; i < n; i++) {
        v.fromBufferAttribute(P, i).applyMatrix4(M);
        W[i * 3] = v.x; W[i * 3 + 1] = v.y; W[i * 3 + 2] = v.z;
        D[i] = pl.distanceToPoint(v);
      }
      const cross = (p, q) => {
        const t = D[p] / (D[p] - D[q]);
        for (let k = 0; k < 3; k++) out.push(W[p * 3 + k] + (W[q * 3 + k] - W[p * 3 + k]) * t);
      };
      for (let t = 0; t + 2 < I.length; t += 3) {
        const a = I[t], b = I[t + 1], c = I[t + 2];
        const sa = D[a] > 0, sb = D[b] > 0, sc = D[c] > 0;
        if (sa === sb && sb === sc) continue;
        if (sa !== sb) cross(a, b);
        if (sb !== sc) cross(b, c);
        if (sc !== sa) cross(c, a);
      }
    }
    if (!out.length) return;
    // nudge toward the cut-away side so the lines win the depth test against the cap they lie on
    const e = pl.normal.clone().multiplyScalar(-Math.max((this._secSize || 100) * 5e-4, 0.05));
    for (let i = 0; i < out.length; i += 3) { out[i] += e.x; out[i + 1] += e.y; out[i + 2] += e.z; }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(out), 3));
    const lines = new THREE.LineSegments(geo, new THREE.LineBasicMaterial({ color: THEME.edge }));
    lines.renderOrder = 99999;
    lines.raycast = () => {};
    this.sectionCaps.add(lines);
  }

  // ------------------------------------------------------------ picking
  rebuildPickables() {
    this.pickables = [];
    const visit = (o) => { if (o.userData?.kind && o.visible !== false && (o.isMesh || o.isLine || o.isPoints)) this.pickables.push(o); };
    for (const g of [this.parts, this.sketches, this.asm, this.around, this.origin]) g.traverseVisible(visit);
    for (const g of this.planes.children) if (g.visible) visit(g.children[0]);
    for (const g of this.datums.children) visit(g.children[0]);
  }

  ndc(x, y) {
    const r = this.canvas.getBoundingClientRect();
    return new THREE.Vector2(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1);
  }

  worldPerPixel() {
    return (this.camera.top - this.camera.bottom) / this.camera.zoom / this.canvas.clientHeight;
  }

  // Priority: points > edges > faces/regions > planes
  pick(x, y, accept = null) {
    this.raycaster.setFromCamera(this.ndc(x, y), this.camera);
    const wpp = this.worldPerPixel();
    this.raycaster.params.Line.threshold = wpp * 5;
    this.raycaster.params.Points.threshold = wpp * 7;
    let hits = this.raycaster.intersectObjects(this.pickables, false);
    if (this.section) hits = this.sectionHits(hits);
    hits = hits.map((h) => this.resolveBigHit(h)).filter(Boolean);
    if (this.around.children.length) {
      const near = (h) => !!h.object.parent?.userData.around;
      if (this.aroundFirst?.()) return this.frontHit(hits, accept, wpp);
      // the part that is edited comes before what is around it, even where that is in front
      return this.frontHit(hits.filter((h) => !near(h) && h.object.userData.kind !== 'plane'), accept, wpp) || this.frontHit(hits.filter((h) => near(h)), accept, wpp)
        || this.frontHit(hits.filter((h) => !near(h)), accept, wpp);
    }
    return this.frontHit(hits, accept, wpp);
  }

  /** what a click on this object means. A part of the assembly around the one that is edited: its data in the coordinates of
   *  the open Part Design */
  hitOf(obj, point) {
    const at = obj.parent?.userData.around && obj.parent.userData.at.elements;
    return { obj, data: at ? movedRecord(obj.userData, [0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14].map((i) => at[i])) : obj.userData, point };
  }

  frontHit(hits, accept, wpp) {
    const ok = (h) => !accept || accept.includes(h.object.userData.kind);
    const front = hits.find((h) => h.object.isMesh && h.object.userData.kind !== 'plane' && h.object.userData.kind !== 'region');
    const frontDist = front ? front.distance : Infinity;
    const tol = wpp * 2;
    const tiers = [['origin', 'skpoint'], ['edge', 'skline', 'skcurve'], ['face', 'region'], ['plane']];
    const onTop = ['face', 'plane', 'region', 'skline', 'skcurve', 'skpoint'];   // sketches draw over parts, so they stay pickable
    for (const tier of tiers) {
      const h = hits.find((h) => tier.includes(h.object.userData.kind) && ok(h) &&
        (onTop.includes(h.object.userData.kind) || h.distance <= frontDist + tol + 1e-6));
      if (h) return this.hitOf(h.object, h.point);
    }
    return null;
  }

  // Point on an arbitrary plane frame -> [u, v] sketch coords
  screenToPlane(x, y, frame) {
    const b = this.frameBasis(frame);
    this.raycaster.setFromCamera(this.ndc(x, y), this.camera);
    const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(b.n, b.o);
    const p = new THREE.Vector3();
    if (!this.raycaster.ray.intersectPlane(plane, p)) {
      // ray parallel: fall back to projecting the ray origin
      plane.projectPoint(this.raycaster.ray.origin, p);
    }
    const d = p.sub(b.o);
    return [d.dot(b.x), d.dot(b.y)];
  }

  project(v) {
    const p = (v.isVector3 ? v : new THREE.Vector3(...v)).clone().project(this.camera);
    return { x: (p.x + 1) / 2 * this.canvas.clientWidth, y: (1 - p.y) / 2 * this.canvas.clientHeight };
  }

  objByKey(key) {
    let found = null;
    for (const g of [this.parts, this.asm, this.sketches, this.around]) {
      g.traverse((o) => { if (!found && o.userData?.key === key) found = o; });
      if (found) break;
    }
    const m = !found && /^([fe])\|(.+)\|(\d+)$/.exec(key || '');
    if (m) {
      for (const grp of [...this.parts.children, ...this.asm.children, ...this.around.children]) {
        const u = grp.userData;
        if (u?.big && (u.inst || u.part) === m[2]) { found = m[1] === 'f' ? this.faceProxy(grp, +m[3]) : this.edgeProxy(grp, +m[3]); break; }
      }
    }
    return found;
  }

  // ------------------------------------------------------------ highlight
  // Edges under the mouse or picked are drawn 3 px wide (WebGL itself draws every line 1 px wide). list: [[line, colour]]
  setThick(list) {
    const want = new Map(list);
    for (const [line, m] of this.thickOf ||= new Map()) {
      if (want.has(line)) continue;
      line.remove(m); m.geometry.dispose(); m.material.dispose();
      this.thickOf.delete(line);
    }
    for (const [line, color] of want) {
      let m = this.thickOf.get(line);
      if (!m) {
        m = thickLine(line, this.clipList());
        if (!m) continue;
        m.onBeforeRender = () => {
          const u = m.material.uniforms, px = this.worldPerPixel();
          u.size.value.set(this.canvas.clientWidth, this.canvas.clientHeight);
          u.lift.value = (px * 6) / (this.camera.far - this.camera.near);      // in front of the faces beside the edge
        };
        line.add(m);
        this.thickOf.set(line, m);
      }
      m.material.uniforms.color.value.setHex(color);
    }
  }

  setHover(obj) {
    if (this.hoverObj === obj) return;
    this.hoverObj = obj;
    this.applyHighlight();
  }

  applyHighlight() {
    const sel = new Set(app.selection.map((s) => s.key));
    const hk = this.hoverObj?.userData?.key;
    const extra = this.extraHighlight || new Set();
    const thick = [];
    const paint = (o) => {
      const d = o.userData;
      if (!d.key || !o.material) return;
      let c = d.baseColor, op = d.baseOpacity;
      if (sel.has(d.key) || extra.has(d.key)) { c = THEME.select; op = d.kind === 'region' || d.kind === 'plane' ? 0.45 : op; }
      else if (hk === d.key) { c = THEME.hover; op = d.kind === 'region' || d.kind === 'plane' ? 0.4 : op; }
      if (this.workKeys?.has(d.key)) { c = THEME.work; op = d.kind === 'region' || d.kind === 'plane' ? 0.45 : op; }
      if (d.kind === 'plane') {
        o.material.color.setHex(c ?? THEME.plane);
        o.material.opacity = op ?? 0.16;
        d.outline.material.color.setHex(sel.has(d.key) ? THEME.select : hk === d.key ? THEME.hover : THEME.planeEdge);
        return;
      }
      if (c != null) o.material.color.setHex(c);
      if (op != null) o.material.opacity = op;
      else if (o.parent?.userData.around) o.material.opacity = c === d.baseColor ? AROUND_OPACITY : 0.85;
      if (THICK.has(d.kind) && c != null && c !== d.baseColor) thick.push([o, c]);
      if (d.proxy) o.visible = !!d.keep || sel.has(d.key) || extra.has(d.key) || hk === d.key || !!this.workKeys?.has(d.key);
    };
    for (const g of [this.parts, this.sketches, this.asm, this.around]) g.traverse(paint);
    for (const g of [...this.planes.children, ...this.datums.children]) paint(g.children[0]);
    this.setThick(thick);
    // whole-part selection (from parts list) tints every face
    // (an instance picked by one of its faces, edges or vertices shows only that piece: it carries .sub)
    const partSel = new Set(app.selection.filter((s) => (s.kind === 'part' || s.kind === 'instance') && !s.sub).map((s) => s.inst || s.part));
    for (const g of [...this.parts.children, ...this.asm.children]) {
      const B = g.userData?.big;
      if (!B) continue;
      const on = partSel.has(g.userData.inst || g.userData.part) || partSel.has(g.userData.owner);
      const m = B.mesh.material;
      if (m.vertexColors === on) { m.vertexColors = !on; m.needsUpdate = true; }
      m.color.setHex(on ? THEME.select : 0xffffff);
    }
    if (partSel.size) {
      for (const g of [this.parts, this.asm]) g.traverse((o) => {
        if (o.isMesh && o.userData.kind === 'face' && (partSel.has(o.userData.inst || o.userData.part) || partSel.has(o.userData.owner))) o.material.color.setHex(THEME.select);
      });
    }
    this.requestRender();
  }

  // ------------------------------------------------------------ camera
  resize() {
    const w = this.host.clientWidth, h = this.host.clientHeight;
    this.renderer.setSize(w, h, false);
    const a = w / Math.max(h, 1);
    const H = this.viewHeight / 2;
    Object.assign(this.camera, { left: -H * a, right: H * a, top: H, bottom: -H });
    this.camera.updateProjectionMatrix();
    this.requestRender();
  }

  viewDir() { return new THREE.Vector3(0, 0, -1).applyQuaternion(this.camera.quaternion); }

  placeCamera(q) {
    this.camera.quaternion.copy(q);
    const back = new THREE.Vector3(0, 0, 1).applyQuaternion(q);
    this.camera.position.copy(this.target).addScaledVector(back, 5000);
    this.camera.updateMatrixWorld();
    this.onViewChange.forEach((f) => f());
    this.requestRender();
  }

  // dir = direction the camera LOOKS along; up = screen-up in world
  setView(name, animate = true) {
    const V = (x, y, z) => new THREE.Vector3(x, y, z);
    const views = {
      front: [V(0, 1, 0), V(0, 0, 1)], back: [V(0, -1, 0), V(0, 0, 1)],
      left: [V(1, 0, 0), V(0, 0, 1)], right: [V(-1, 0, 0), V(0, 0, 1)],
      top: [V(0, 0, -1), V(0, 1, 0)], bottom: [V(0, 0, 1), V(0, -1, 0)],
      iso: [V(-1, 1, -1).normalize(), V(0, 0, 1)],
    };
    const v = typeof name === 'string' ? views[name] : [name.dir, name.up];
    if (!v) return;
    let [dir, up] = v;
    dir = dir.clone().normalize();
    up = up.clone().sub(dir.clone().multiplyScalar(up.dot(dir)));
    if (up.lengthSq() < 1e-8) up = Math.abs(dir.z) > 0.9 ? V(0, 1, 0) : V(0, 0, 1);
    up.normalize();
    const m = new THREE.Matrix4().lookAt(new THREE.Vector3(0, 0, 0), dir, up);
    const q = new THREE.Quaternion().setFromRotationMatrix(m);
    this.animateTo(q, animate);
  }

  normalTo(frame) {
    const b = this.frameBasis(frame);
    this.setView({ dir: b.n.clone().negate(), up: b.y });
  }

  animateTo(q, animate) {
    if (!animate) { this.placeCamera(q); return; }
    const q0 = this.camera.quaternion.clone();
    const t0 = performance.now();
    const step = () => {
      const t = Math.min(1, (performance.now() - t0) / 280);
      const e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
      this.placeCamera(q0.clone().slerp(q, e));
      if (t < 1) requestAnimationFrame(step);
    };
    step();
  }

  // Zoom to fit only when part of what is shown lies outside the view
  fitIfOutside(groups = [this.parts, this.asm, this.standins]) {
    const box = new THREE.Box3();
    for (const g of groups) if (g.children.length) box.expandByObject(g);
    if (box.isEmpty()) return;
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) {
      const p = this.project([x, y, z]);
      if (p.x < 0 || p.y < 0 || p.x > w || p.y > h) { this.fit(); return; }
    }
  }

  // only: fit just these objects
  fit(animate = true, only = null) {
    if (!this.canvas.clientWidth || !this.canvas.clientHeight) return;   // hidden window: a fit now would set zoom to 0
    const box = new THREE.Box3();
    for (const g of only || [this.parts, ...this.sketches.children.filter((s) => s.visible), this.asm, this.overlay, this.backdrop, this.standins, this.meshLive]) if (only || g?.children.length) box.expandByObject(g);
    if (box.isEmpty() && this.sketches.children.length) box.expandByObject(this.sketches);
    if (box.isEmpty() && this.around.children.length) box.expandByObject(this.around);
    if (box.isEmpty()) box.setFromCenterAndSize(new THREE.Vector3(), new THREE.Vector3(PLANE_SIZE, PLANE_SIZE, PLANE_SIZE));
    const center = box.getCenter(new THREE.Vector3());
    // projected extents in camera space
    const inv = this.camera.quaternion.clone().invert();
    const pts = [];
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z])
      pts.push(new THREE.Vector3(x, y, z).sub(center).applyQuaternion(inv));
    const w = Math.max(...pts.map((p) => Math.abs(p.x))) * 2;
    const h = Math.max(...pts.map((p) => Math.abs(p.y))) * 2;
    const aspect = this.canvas.clientWidth / Math.max(this.canvas.clientHeight, 1);
    const zoom = 0.8 * Math.min(this.viewHeight * aspect / Math.max(w, 1e-3), this.viewHeight / Math.max(h, 1e-3));
    const z0 = this.camera.zoom, c0 = this.target.clone();
    const t0 = performance.now();
    const step = () => {
      const t = animate ? Math.min(1, (performance.now() - t0) / 250) : 1;
      this.camera.zoom = z0 + (zoom - z0) * t;
      this.target.lerpVectors(c0, center, t);
      this.camera.updateProjectionMatrix();
      this.placeCamera(this.camera.quaternion);
      if (t < 1) requestAnimationFrame(step);
    };
    step();
  }

  rotateBy(dx, dy, pivot) {
    const q = this.camera.quaternion;
    const up = new THREE.Vector3(0, 1, 0).applyQuaternion(q);
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(q);
    const k = 0.006;
    const r = new THREE.Quaternion().setFromAxisAngle(up, -dx * k)
      .multiply(new THREE.Quaternion().setFromAxisAngle(right, -dy * k));
    // rotate target about pivot so the pivot stays put on screen
    this.target.sub(pivot).applyQuaternion(r).add(pivot);
    this.placeCamera(r.multiply(q).normalize());
  }

  panBy(dx, dy) {
    const wpp = this.worldPerPixel();
    const q = this.camera.quaternion;
    const right = new THREE.Vector3(1, 0, 0).applyQuaternion(q);
    const up = new THREE.Vector3(0, 1, 0).applyQuaternion(q);
    this.target.addScaledVector(right, -dx * wpp).addScaledVector(up, dy * wpp);
    this.placeCamera(q);
  }

  zoomAt(x, y, factor) {
    const before = this.unproject(x, y);
    this.camera.zoom = Math.min(Math.max(this.camera.zoom * factor, 0.002), 5000);
    this.camera.updateProjectionMatrix();
    const after = this.unproject(x, y);
    this.target.add(before.sub(after));
    this.placeCamera(this.camera.quaternion);
  }

  unproject(x, y) {
    const n = this.ndc(x, y);
    return new THREE.Vector3(n.x, n.y, 0).unproject(this.camera);
  }

  // ------------------------------------------------------------ mouse
  bindMouse() {
    const c = this.canvas;
    let drag = null;
    c.addEventListener('contextmenu', (e) => e.preventDefault());
    c.addEventListener('pointerdown', (e) => {
      c.setPointerCapture(e.pointerId);
      const isRotate = e.button === MOUSE.rotate.button && !e.ctrlKey;
      const isPan = e.button === MOUSE.pan.button || (e.button === 2 && e.ctrlKey);
      if (isRotate || isPan) {
        const hit = isRotate ? this.pick(e.clientX, e.clientY, ['face', 'edge', 'region']) : null;
        drag = { mode: isRotate ? 'rotate' : 'pan', x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, moved: false,
          pivot: hit ? hit.point.clone() : this.target.clone(), button: e.button };
        return;
      }
      if (e.button === 0) {
        const m = this.manipAt(e.clientX, e.clientY);
        if (m) { drag = { mode: 'manip', m, moved: false, x0: e.clientX, y0: e.clientY, v0: m.value }; return; }
        drag = { mode: 'left', x0: e.clientX, y0: e.clientY, moved: false };
        this.handlers?.down?.(e);
      }
    });
    c.addEventListener('pointermove', (e) => {
      if (drag && (drag.mode === 'rotate' || drag.mode === 'pan')) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(e.clientX - drag.x0) + Math.abs(e.clientY - drag.y0) > 3) drag.moved = true;
        if (drag.moved) {
          if (drag.mode === 'rotate') this.rotateBy(dx, dy, drag.pivot);
          else this.panBy(dx, dy);
          this.onViewChange.forEach((f) => f('user'));
        }
        drag.x = e.clientX; drag.y = e.clientY;
        return;
      }
      if (drag?.mode === 'manip') {
        drag.moved = true;
        const val = this.manipValue(drag.m, e.clientX, e.clientY, drag);
        if (Number.isFinite(val)) drag.m.onChange(val);
        return;
      }
      if (drag?.mode === 'left' && Math.abs(e.clientX - drag.x0) + Math.abs(e.clientY - drag.y0) > 3) drag.moved = true;
      this.lastMouse = { x: e.clientX, y: e.clientY };
      this.queueHover(e);
    });
    c.addEventListener('pointerup', (e) => {
      const d = drag; drag = null;
      if (!d) return;
      if (d.mode === 'manip') {
        if (d.m.onClick && Math.abs(e.clientX - d.x0) + Math.abs(e.clientY - d.y0) < 5) d.m.onClick();
        d.m.onEnd?.();
        return;
      }
      if (d.mode === 'rotate' && !d.moved && d.button === 2) {
        const hit = this.pick(e.clientX, e.clientY);
        this.onContext?.(e, hit);
        return;
      }
      if (d.mode === 'left') {
        if (this.handlers?.up) this.handlers.up(e, d.moved);
        else if (!d.moved) this.onPick?.(e, this.pick(e.clientX, e.clientY, this.hoverFilter || null));
      }
    });
    c.addEventListener('dblclick', (e) => this.handlers?.dbl?.(e));
    c.addEventListener('wheel', (e) => {
      e.preventDefault();
      const up = e.deltaY < 0;
      const zin = MOUSE.zoomInOnWheelUp ? up : !up;
      const f = Math.pow(1.0018, Math.min(Math.abs(e.deltaY), 200));
      this.zoomAt(e.clientX, e.clientY, zin ? f : 1 / f);
      this.onViewChange.forEach((fn) => fn('user'));
    }, { passive: false });
    c.addEventListener('pointerleave', () => { this.setHover(null); this.handlers?.leave?.(); });
  }

  // ------------------------------------------------------------ manipulators (drag arrows)
  // m = { o:[x,y,z], d:[x,y,z] unit, value, onChange(v), onEnd() }
  setManips(list) {
    this.manips = list || [];
    this.clearGroup(this.manipGroup);
    for (const m of this.manips) {
      const g = new THREE.Group();
      const mat = new THREE.MeshBasicMaterial({ color: 0x2f6fd6, depthTest: false, transparent: true });
      const shaft = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0x2f6fd6, depthTest: false, transparent: true }));
      const cone = new THREE.Mesh(new THREE.ConeGeometry(1, 3.2, 20), mat);
      const ball = new THREE.Mesh(new THREE.SphereGeometry(0.9, 12, 8), mat);
      // stop mark: where the value can go no further (e.g. the largest fillet that builds)
      const stop = new THREE.Mesh(new THREE.RingGeometry(0.55, 1, 24),
        new THREE.MeshBasicMaterial({ color: 0x2b8a3e, depthTest: false, transparent: true, side: THREE.DoubleSide }));
      stop.visible = false;
      shaft.renderOrder = cone.renderOrder = ball.renderOrder = stop.renderOrder = 20;
      g.add(shaft, cone, ball, stop);
      m.obj = { g, shaft, cone, ball, mat, stop };
      this.manipGroup.add(g);
    }
    this.layoutManips();
    this.requestRender();
  }

  layoutManips() {
    const s = this.worldPerPixel();
    for (const m of this.manips) {
      if (!m.obj) continue;
      if (m.kind === 'angle') { this.layoutAngleManip(m, s); continue; }
      if (m.kind === 'dot') {      // a spot to click: m = { kind:'dot', o, on, onClick() }
        m.obj.shaft.visible = m.obj.cone.visible = false;
        m._end = new THREE.Vector3(...m.o);
        m.obj.ball.position.copy(m._end);
        m.obj.ball.scale.setScalar(s * (m.hot ? 7 : 5.5));
        m.obj.mat.color.setHex(m.hot ? 0xf08c00 : m.on ? 0x2f6fd6 : 0xb4b9c0);
        continue;
      }
      const o = new THREE.Vector3(...m.o), d = new THREE.Vector3(...m.d).normalize();
      const tip = o.clone().addScaledVector(d, m.value);
      const len = 55 * s; // visual arrow length beyond the tip (constant on screen)
      const end = tip.clone().addScaledVector(d, len);
      m.obj.shaft.geometry.setFromPoints([tip, end]);
      m.obj.cone.position.copy(end);
      m.obj.cone.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d);
      m.obj.cone.scale.setScalar(s * 4);
      m.obj.ball.position.copy(tip);
      m.obj.ball.scale.setScalar(s * 3);
      const mx = m.max;
      const atMax = mx != null && Math.abs(m.value - mx) < 1e-6, overMax = mx != null && m.value > mx + 1e-6;
      m.obj.stop.visible = mx != null;
      if (mx != null) {
        m.obj.stop.position.copy(o.clone().addScaledVector(d, mx));
        m.obj.stop.quaternion.setFromUnitVectors(new THREE.Vector3(0, 0, 1), d);
        m.obj.stop.scale.setScalar(s * 6);
      }
      // green: sitting on the stop; red: past it (typed in); orange: under the mouse
      m.obj.mat.color.setHex(atMax ? 0x2b8a3e : overMax ? 0xc92a2a : m.hot ? 0xf08c00 : 0x2f6fd6);
      m._end = end;
    }
  }

  manipAt(x, y) {
    const r = this.canvas.getBoundingClientRect();
    for (const m of this.manips) {
      if (!m._end) continue;
      const p = this.project(m._end);
      if (Math.hypot(p.x + r.left - x, p.y + r.top - y) < 14) return m;
    }
    return null;
  }

  // Rotating handle: m = { kind:'angle', o (axis point), axis (unit), r0 (vector from axis to the 0° position), value (deg) }
  layoutAngleManip(m, s) {
    const o = new THREE.Vector3(...m.o), ax = new THREE.Vector3(...m.axis).normalize();
    const r0 = new THREE.Vector3(...m.r0);
    const R = Math.max(r0.length(), 40 * s);
    r0.setLength(R);
    const at = (deg) => r0.clone().applyAxisAngle(ax, deg * Math.PI / 180).add(o);
    const pts = [];
    const n = 48;
    for (let i = 0; i <= n; i++) pts.push(at(m.value * i / n));
    m.obj.shaft.geometry.setFromPoints(pts);
    const end = at(m.value);
    const tan = ax.clone().cross(end.clone().sub(o)).normalize().multiplyScalar(Math.sign(m.value) || 1);
    m.obj.cone.position.copy(end);
    m.obj.cone.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), tan);
    m.obj.cone.scale.setScalar(s * 4);
    m.obj.ball.position.copy(at(0));
    m.obj.ball.scale.setScalar(s * 3);
    m.obj.mat.color.setHex(m.hot ? 0xf08c00 : 0x2f6fd6);
    m._end = end;
  }

  angleValue(m, x, y) {
    this.raycaster.setFromCamera(this.ndc(x, y), this.camera);
    const o = new THREE.Vector3(...m.o), ax = new THREE.Vector3(...m.axis).normalize();
    const pl = new THREE.Plane().setFromNormalAndCoplanarPoint(ax, o);
    const hit = this.raycaster.ray.intersectPlane(pl, new THREE.Vector3());
    if (!hit) return NaN;
    const v = hit.sub(o), r0 = new THREE.Vector3(...m.r0);
    let a = Math.atan2(ax.dot(r0.clone().cross(v)), r0.dot(v)) * 180 / Math.PI;
    // keep turning past 180° smoothly: pick the branch closest to the current value
    while (a - m.value > 180) a -= 360;
    while (m.value - a > 180) a += 360;
    return a;
  }

  manipValue(m, x, y) {
    if (m.kind === 'dot') return NaN;
    if (m.kind === 'angle') return this.angleValue(m, x, y);
    this.raycaster.setFromCamera(this.ndc(x, y), this.camera);
    const ro = this.raycaster.ray.origin, rd = this.raycaster.ray.direction;
    const o = new THREE.Vector3(...m.o), d = new THREE.Vector3(...m.d).normalize();
    const w = ro.clone().sub(o);
    const b = rd.dot(d), den = 1 - b * b;
    if (den < 1e-4) return NaN;
    const t = (w.dot(d) - b * w.dot(rd)) / den;
    // the grab point is the arrow end, which sits a fixed screen distance past the value
    return t - 55 * this.worldPerPixel();
  }

  queueHover(e) {
    this._hoverEvt = e;
    if (this._hoverQueued) return;
    this._hoverQueued = true;
    requestAnimationFrame(() => {
      this._hoverQueued = false;
      const ev = this._hoverEvt;
      const hotM = this.manipAt(ev.clientX, ev.clientY);
      let changed = false;
      for (const m of this.manips) { const h = m === hotM; if (!!m.hot !== h) { m.hot = h; changed = true; } }
      if (changed) { this.layoutManips(); this.requestRender(); }
      if (hotM) { this.canvas.style.cursor = 'grab'; return; }
      if (this.handlers?.move) { this.handlers.move(ev); return; }
      const hit = this.pick(ev.clientX, ev.clientY, this.hoverFilter || null);
      this.setHover(hit ? hit.obj : null);
      this.canvas.style.cursor = hit ? 'pointer' : 'default';
    });
  }

  // ------------------------------------------------------------ render loop
  requestRender() { this._dirty = true; }

  loop() {
    requestAnimationFrame(() => this.loop());
    if (!this._dirty) return;
    this._dirty = false;
    // keep origin dot a constant screen size
    const s = this.worldPerPixel() * 3.5;
    this.originMesh.scale.setScalar(s);
    if (this.manips.length) this.layoutManips();
    this.beforeRender?.();
    const t0 = performance.now();
    this.renderer.render(this.scene, this.camera);
    this.frameMs = performance.now() - t0;
    this.updateLabels();
    this.afterRender?.();
  }

  updateLabels() {
    const live = new Set();
    for (const g of [...this.planes.children, ...this.datums.children]) {
      live.add(g.userData.name);
      let lab = this.planeLabels[g.userData.name];
      if (!lab) {
        lab = this.planeLabels[g.userData.name] = document.createElement('div');
        lab.className = 'plane-label';
        lab.textContent = g.userData.name;
        this.labels.append(lab);
      }
      lab.hidden = (this.planes.children.includes(g) && !this.planes.visible) || !g.visible;
      if (!lab.hidden) {
        const p = this.project(g.userData.labelAt);
        lab.style.left = p.x + 'px'; lab.style.top = p.y + 'px';
      }
    }
    for (const [k, lab] of Object.entries(this.planeLabels)) if (!live.has(k)) lab.hidden = true;
  }
}

// Polyline approximation of a sketch entity in sketch coords
export function entityPolyline(e) {
  if (e.type === 'line') return [e.a, e.b];
  if (e.type === 'rect') {
    const [[x1, y1], [x2, y2]] = [e.p1, e.p2];
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2], [x1, y1]];
  }
  if (e.type === 'circle') {
    const n = 72;
    return Array.from({ length: n + 1 }, (_, i) => [e.c[0] + e.r * Math.cos(i / n * 2 * Math.PI), e.c[1] + e.r * Math.sin(i / n * 2 * Math.PI)]);
  }
  if (e.type === 'ellipse') {
    const u = [e.a[0] - e.c[0], e.a[1] - e.c[1]], L = Math.hypot(...u) || 1, w = [-u[1] / L * e.r, u[0] / L * e.r];
    const n = 96;
    return Array.from({ length: n + 1 }, (_, i) => { const t = i / n * 2 * Math.PI; return [e.c[0] + u[0] * Math.cos(t) + w[0] * Math.sin(t), e.c[1] + u[1] * Math.cos(t) + w[1] * Math.sin(t)]; });
  }
  if (e.type === 'spline') return splinePolyline(e.pts, e.closed);
  if (e.type === 'text') {     // its box; textLoops gives the letters
    const { o, u, v, outline: { w, h } } = e, X = [u[0] * w, u[1] * w], Y = [v[0] * h, v[1] * h];
    return [o, [o[0] + X[0], o[1] + X[1]], [o[0] + X[0] + Y[0], o[1] + X[1] + Y[1]], [o[0] + Y[0], o[1] + Y[1]], o];
  }
  if (e.type === 'arc') {
    const n = 48;
    return Array.from({ length: n + 1 }, (_, i) => {
      const t = e.a0 + (e.a1 - e.a0) * i / n;
      return [e.c[0] + e.r * Math.cos(t), e.c[1] + e.r * Math.sin(t)];
    });
  }
  return null;
}

// The letters of a text entity as closed polylines in sketch coordinates (contour format: engine/textoutline.py)
export function textLoops(e) {
  const { o, u, v } = e;
  const at = (x, y) => [o[0] + x * u[0] + y * v[0], o[1] + x * u[1] + y * v[1]];
  return e.outline.c.map((c) => {
    const out = [at(c[0][0], c[0][1])];
    let [x0, y0] = c[0];
    for (const q of c.slice(1)) {
      if (q.length === 4) {
        for (let i = 1; i < 6; i++) { const t = i / 6, a = (1 - t) * (1 - t), b = 2 * t * (1 - t), d = t * t; out.push(at(a * x0 + b * q[0] + d * q[2], a * y0 + b * q[1] + d * q[3])); }
      }
      [x0, y0] = q.slice(-2);
      out.push(at(x0, y0));
    }
    out.push(out[0]);
    return out;
  });
}

// Interpolating spline through the points: a C2 cubic spline with chord-length parameters and
// natural ends (periodic when closed). engine/regen.py builds exactly the same curve as a B-spline,
// so what you see in the sketch is the geometry you get.
export function splineDerivs(pts, closed) {
  const n = pts.length;
  const m = closed ? n : n - 1;                       // segments
  const h = [];
  for (let i = 0; i < m; i++) { const a = pts[i], b = pts[(i + 1) % n]; h.push(Math.max(Math.hypot(b[0] - a[0], b[1] - a[1]), 1e-9)); }
  if (n === 2 && !closed) { const d = [0, 1].map((j) => (pts[1][j] - pts[0][j]) / h[0]); return { h, d: [d, d] }; }
  const N = n;
  const A = Array.from({ length: N }, () => new Float64Array(N));
  const R = [new Float64Array(N), new Float64Array(N)];
  const row = (i, im, ip, hm, hp) => {
    A[i][im] += 1 / hm; A[i][i] += 2 / hm + 2 / hp; A[i][ip] += 1 / hp;
    for (let j = 0; j < 2; j++) R[j][i] = 3 * ((pts[i][j] - pts[im][j]) / (hm * hm) + (pts[ip][j] - pts[i][j]) / (hp * hp));
  };
  for (let i = 0; i < N; i++) {
    if (closed) row(i, (i - 1 + N) % N, (i + 1) % N, h[(i - 1 + N) % N], h[i % m]);
    else if (i === 0) { A[0][0] = 2; A[0][1] = 1; for (let j = 0; j < 2; j++) R[j][0] = 3 * (pts[1][j] - pts[0][j]) / h[0]; }
    else if (i === N - 1) { A[i][i - 1] = 1; A[i][i] = 2; for (let j = 0; j < 2; j++) R[j][i] = 3 * (pts[i][j] - pts[i - 1][j]) / h[i - 1]; }
    else row(i, i - 1, i + 1, h[i - 1], h[i]);
  }
  // Gaussian elimination (small systems)
  const M = A.map((r) => Array.from(r)), X = R.map((r) => Array.from(r));
  for (let c = 0; c < N; c++) {
    let piv = c;
    for (let r = c + 1; r < N; r++) if (Math.abs(M[r][c]) > Math.abs(M[piv][c])) piv = r;
    [M[c], M[piv]] = [M[piv], M[c]]; for (const x of X) [x[c], x[piv]] = [x[piv], x[c]];
    for (let r = c + 1; r < N; r++) {
      const f = M[r][c] / M[c][c];
      if (!f) continue;
      for (let k = c; k < N; k++) M[r][k] -= f * M[c][k];
      for (const x of X) x[r] -= f * x[c];
    }
  }
  const d = Array.from({ length: N }, () => [0, 0]);
  for (let j = 0; j < 2; j++) {
    for (let r = N - 1; r >= 0; r--) {
      let v = X[j][r];
      for (let k = r + 1; k < N; k++) v -= M[r][k] * d[k][j];
      d[r][j] = v / M[r][r];
    }
  }
  return { h, d };
}

export function splinePolyline(pts, closed) {
  if (pts.length < 2) return pts.slice();
  const n = pts.length;
  if (closed && n < 3) return pts.slice();
  const { h, d } = splineDerivs(pts, closed);
  const out = [];
  const m = closed ? n : n - 1;
  for (let i = 0; i < m; i++) {
    const p0 = pts[i], p1 = pts[(i + 1) % n], d0 = d[i], d1 = d[(i + 1) % n], hh = h[i];
    for (let k = 0; k < 24; k++) {
      const t = k / 24, t2 = t * t, t3 = t2 * t;
      const h00 = 2 * t3 - 3 * t2 + 1, h10 = t3 - 2 * t2 + t, h01 = -2 * t3 + 3 * t2, h11 = t3 - t2;
      out.push([0, 1].map((j) => h00 * p0[j] + h10 * hh * d0[j] + h01 * p1[j] + h11 * hh * d1[j]));
    }
  }
  out.push(closed ? pts[0] : pts[n - 1]);
  return out;
}

let _simTex = null;
function simTexture() {
  if (_simTex) return _simTex;
  const N = 256, data = new Uint8Array(N * 4), c = new THREE.Color();
  for (let i = 0; i < N; i++) {
    simColor(i / (N - 1), c);
    const s = c.clone().convertLinearToSRGB();
    data[4 * i] = Math.round(s.r * 255); data[4 * i + 1] = Math.round(s.g * 255); data[4 * i + 2] = Math.round(s.b * 255); data[4 * i + 3] = 255;
  }
  _simTex = new THREE.DataTexture(data, N, 1);
  _simTex.colorSpace = THREE.SRGBColorSpace;
  _simTex.magFilter = THREE.LinearFilter;
  _simTex.minFilter = THREE.LinearFilter;
  _simTex.wrapS = THREE.ClampToEdgeWrapping;
  _simTex.needsUpdate = true;
  return _simTex;
}

// Rainbow: blue -> cyan -> green -> yellow -> red
export function simColor(u, out = new THREE.Color()) {
  const stops = [[0, 0.07, 0.24, 0.85], [0.25, 0.0, 0.75, 0.95], [0.5, 0.15, 0.8, 0.25], [0.75, 0.98, 0.85, 0.1], [1, 0.9, 0.12, 0.1]];
  for (let i = 1; i < stops.length; i++) {
    if (u <= stops[i][0]) {
      const [a, b] = [stops[i - 1], stops[i]];
      const t = (u - a[0]) / (b[0] - a[0]);
      return out.setRGB(a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, a[3] + (b[3] - a[3]) * t, THREE.SRGBColorSpace);
    }
  }
  return out.setRGB(0.9, 0.12, 0.1, THREE.SRGBColorSpace);
}

export function placementMatrix(pl = {}) {
  const t = pl.t || [0, 0, 0], r = pl.r || [0, 0, 0];
  const e = new THREE.Euler(...r.map((d) => d * Math.PI / 180), 'XYZ');
  return new THREE.Matrix4().compose(new THREE.Vector3(...t), new THREE.Quaternion().setFromEuler(e), new THREE.Vector3(1, 1, 1));
}

export const vp = new Viewport();
