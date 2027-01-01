// Dialogs of the advanced Part Design features: 3D curves, patterns and mirror (of parts or features), move face,
// threads and wrap. The engine side is engine/advanced.py. Loft guides and sweep twist are in dialogs.js.
import { app } from './state.js';
import { el } from './util.js';
import { icons } from './icons.js';
import { isExpr } from './mathx.js';
import { CURVES, FEATURES, angleManip, lineOf, linearManip, partCenter, partField, perpTo, pickedGeom, planarFace, refFrame } from './dialogs.js';

const POINTS = ['vertex', 'skpoint', 'edge', 'face', 'skline', 'skcurve'];
const DIRECTION = ['edge', 'skline', 'face', 'plane'];
const DIR_HINT = 'Select an edge, sketch line, flat face or plane…';

// ---------------------------------------------------------------- 3D curves
// "10, 0, 5" lines (or anything with three numbers a line) -> point refs
export function parsePoints(text) {
  const out = [];
  for (const line of String(text).split(/\n/)) {
    if (!line.trim()) continue;
    const n = line.trim().replace(/^[([]|[)\]]$/g, '').split(/[\s,;]+/).filter(Boolean).map(Number);
    if (n.length !== 3 || !n.every(Number.isFinite)) return { error: `“${line.trim()}” is not three numbers` };
    out.push({ kind: 'xyz', p: n, key: `xyz|${n.join(',')}|${out.length}|${Date.now()}`, label: `(${n.join(', ')})` });
  }
  return { points: out };
}

FEATURES.curvePoints = {
  label: 'Curve', icon: icons.curvePoints,
  defaults: () => ({ points: [], curveKind: 'smooth', closed: false, startDir: null, endDir: null, startDirFlip: false, endDirFlip: false }),
  build(d) {
    d.seg('curveKind', [['smooth', 'Smooth'], ['straight', 'Straight segments']]);
    d.selField('Points (in order)', 'points', POINTS, { placeholder: 'Click corners, sketch points, circles…' });
    const box = el('textarea', { rows: 2, placeholder: 'or type x, y, z (one point a line)', class: 'fd-xyz' });
    const note = el('div', { class: 'fd-note', hidden: true });
    const add = el('button', { class: 'btn', onclick: () => {
      const r = parsePoints(box.value);
      note.hidden = !r.error;
      if (r.error) { note.textContent = r.error; return; }
      if (r.points.length) d.set('points', [...(d.f.points || []), ...r.points], { rebuild: true });
    } }, 'Add points');
    box.addEventListener('keydown', (e) => e.stopPropagation());
    d.body.append(el('div', { class: 'field fd-xyzrow' }, el('label', {}, 'Coordinates'), el('div', { class: 'grow' }, box, add)), note);
    d.checkbox('Close the curve', 'closed');
    if (d.f.curveKind !== 'straight' && !d.f.closed) {
      for (const [key, label] of [['startDir', 'Leave along (optional)'], ['endDir', 'Arrive along (optional)']]) {
        d.selField(label, key, DIRECTION, { single: true, filter: planarFace, placeholder: 'Free' });
        if (d.f[key]) d.checkbox('Reverse it', key + 'Flip');
      }
    }
  },
  onChange(d, key) { if (key === 'startDir' || key === 'endDir') setTimeout(() => d.root.isConnected && d.rebuild(), 0); },
};

FEATURES.projectCurve = {
  label: 'Project curve', icon: icons.projectCurve,
  defaults: () => ({ mode: 'face', curves: [], curves2: [], faces: [], direction: null, flip: false, bothSides: false }),
  build(d) {
    d.seg('mode', [['face', 'Onto faces'], ['sketches', 'From two sketches']], { cls: 'tabs' });
    if (d.f.mode === 'sketches') {
      d.selField('Curves of the first sketch', 'curves', ['skline', 'skcurve'], { placeholder: 'e.g. the side view…' });
      d.selField('Curves of the second sketch', 'curves2', ['skline', 'skcurve'], { placeholder: 'e.g. the top view…' });
      d.note('Makes the 3D curve that looks like the first sketch from its side and like the second from the other.');
      return;
    }
    d.selField('Curves to project', 'curves', CURVES, { placeholder: 'Select sketch curves or edges…' });
    d.selField('Faces to project onto', 'faces', ['face']);
    d.selField('Direction (optional)', 'direction', DIRECTION, { single: true, filter: planarFace, placeholder: 'Square to the sketch' });
    d.checkbox('Reverse the direction', 'flip');
    d.checkbox('Both sides of the faces', 'bothSides');
  },
};

FEATURES.intersectCurve = {
  label: 'Intersection curve', icon: icons.intersectCurve,
  defaults: () => ({ a: null, b: null }),
  build(d) {
    d.selField('First', 'a', ['face', 'part', 'plane'], { single: true, placeholder: 'Select a face, plane or part…' });
    d.selField('Second', 'b', ['face', 'part', 'plane'], { single: true, placeholder: 'What it crosses…' });
    d.note('Click a part in the Parts list to use all of its faces.');
  },
};

// ---------------------------------------------------------------- patterns and mirror
const featureField = (d, label) => d.selField(label, 'features', ['feature'], { placeholder: 'Click features in the list on the left…',
  filter: (r) => r.id !== d.f.id });

// what a pattern repeats: whole parts, or what features add and remove
const startWhat = () => (app.selection.some((s) => s.kind === 'feature') ? 'feature' : 'part');
function seedFields(d, verb) {
  d.f.what ||= 'part';
  d.seg('what', [['part', 'Parts'], ['feature', 'Features']], { cls: 'tabs' });
  if (d.f.what === 'feature') featureField(d, `Features to ${verb}`);
  else partField(d, `Parts to ${verb}`);
}
const opField = (d) => { if (d.f.what !== 'feature') d.seg('op', [['new', 'New'], ['add', 'Add']]); };

export function parseSkip(text) {
  const out = new Set();
  for (const m of String(text ?? '').matchAll(/(\d+)(?:-(\d+))?/g)) {
    const a = +m[1], b = +(m[2] || m[1]);
    for (let i = Math.min(a, b); i <= Math.max(a, b) && out.size < 5000; i++) out.add(i);
  }
  return out;
}
export function skipText(set) {
  const n = [...set].sort((a, b) => a - b), out = [];
  for (let i = 0; i < n.length; i++) {
    let j = i;
    while (n[j + 1] === n[j] + 1) j++;
    out.push(j > i + 1 ? `${n[i]}-${n[j]}` : n.slice(i, j + 1).join(', '));
    i = j;
  }
  return out.join(', ');
}
function skipField(d) {
  d._skip = d.text('Skip', 'skip', { placeholder: 'click a dot, or 3, 5-7' });
}
// a dot on every instance: click one to leave it out, click again to bring it back
function skipDots(d, res) {
  const pts = res?.patterns?.[d.f.id];
  if (!pts || pts.length > 400) return [];
  const skip = parseSkip(d.f.skip);
  return pts.filter(([i]) => i !== 1).map(([i, o]) => ({ kind: 'dot', o, on: !skip.has(i), onClick() {
    const s = parseSkip(d.f.skip);
    if (!s.delete(i)) s.add(i);
    d.set('skip', skipText(s));
    if (d._skip) d._skip.value = d.f.skip;
  } }));
}

const firstPart = (d, res) => {
  const p = (d.f.parts || [])[0];
  return partCenter((d.baseResult || res)?.parts?.find((q) => q.id === (p?.part || p)));
};
const seedCenter = (d, res) => res?.patterns?.[d.f.id]?.[0]?.[1] || (d.f.what === 'feature' ? null : firstPart(d, res));

function directionOf(ref, res) {
  if (!ref) return null;
  if (ref.kind === 'axis') return ref.d;
  if (ref.kind === 'skline') return lineOf(ref, res)?.dir;
  if (ref.kind === 'edge') { const e = pickedGeom(ref, res); return e?.kind === 'line' ? lineOf(ref, res)?.dir : e?.axis; }
  return refFrame(ref, res)?.n || ref.n;
}
const wholeCounts = (...keys) => (d) => { for (const k of keys) if (d.f[k] != null && !isExpr(d.f[k])) d.f[k] = Math.round(d.f[k]); };

FEATURES.mirror = {
  label: 'Mirror', icon: icons.mirror,
  defaults: () => ({ mirrorType: startWhat(), parts: [], features: [], plane: null, op: 'new' }),
  build(d) {
    d.seg('mirrorType', [['part', 'Parts'], ['feature', 'Features']], { cls: 'tabs' });
    if (d.f.mirrorType === 'feature') featureField(d, 'Features to mirror');
    else partField(d, 'Parts to mirror');
    d.selField('Mirror plane', 'plane', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Select a plane or planar face…' });
    if (d.f.mirrorType !== 'feature') d.seg('op', [['new', 'New'], ['add', 'Add']]);
  },
};

FEATURES.linearPattern = {
  label: 'Linear pattern', icon: icons.pattern,
  defaults: () => ({ what: startWhat(), parts: [], features: [], direction: null, distance: 20, count: 3, flip: false,
    second: false, direction2: null, distance2: 20, count2: 2, flip2: false, skip: '', op: 'new' }),
  build(d) {
    seedFields(d, 'pattern');
    d.selField('Direction', 'direction', DIRECTION, { single: true, filter: planarFace, placeholder: DIR_HINT });
    d.number('Distance', 'distance', { flipKey: 'flip' });
    d.number('Instance count', 'count', { unit: '', min: d.f.second ? 1 : 2 });
    d.checkbox('Second direction', 'second');
    if (d.f.second) {
      d.f.distance2 ??= 20; d.f.count2 ??= 2;
      d.selField('Second direction', 'direction2', DIRECTION, { single: true, filter: planarFace, placeholder: DIR_HINT });
      d.number('Distance 2', 'distance2', { flipKey: 'flip2' });
      d.number('Count 2', 'count2', { unit: '', min: 1 });
    }
    skipField(d);
    opField(d);
  },
  beforeOk: wholeCounts('count', 'count2'),
  manipulators(d, res) {
    const base = d.baseResult || res, ctr = seedCenter(d, res), out = skipDots(d, res);
    if (!ctr) return out;
    const a = directionOf(d.f.direction, base), b = d.f.second && directionOf(d.f.direction2, base);
    if (a) out.push(linearManip(d, 'distance', ctr, a, { flipKey: 'flip' }));
    if (b) out.push(linearManip(d, 'distance2', ctr, b, { flipKey: 'flip2' }));
    return out;
  },
};

FEATURES.circularPattern = {
  label: 'Circular pattern', icon: icons.circularPattern,
  defaults: () => ({ what: startWhat(), parts: [], features: [], axis: null, angle: 360, count: 4, flip: false, skip: '', op: 'new' }),
  build(d) {
    seedFields(d, 'pattern');
    d.selField('Axis of pattern', 'axis', ['edge', 'skline', 'skcurve', 'face'], { single: true, filter: (r) => r.kind !== 'face' || r.planar === false,
      placeholder: 'Select a circular edge, line or round face…' });
    d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg' });
    d.number('Instance count', 'count', { unit: '', min: 2 });
    skipField(d);
    opField(d);
  },
  beforeOk: wholeCounts('count'),
  manipulators(d, res) {
    const ref = d.f.axis, base = d.baseResult || res, out = skipDots(d, res);
    const e = pickedGeom(ref, base);
    let o, axis;
    if (e?.kind === 'circle') { o = e.center; axis = e.axis; }
    else if (e?.kind === 'line' || ref?.kind === 'skline') { const L = lineOf(ref, base); o = L?.a; axis = L?.dir; }
    else if (e?.axis) { o = e.axisPt; axis = e.axis; }
    if (!o || !axis) return out;
    const ctr = seedCenter(d, res);
    let r0 = ctr ? ctr.map((v, i) => v - o[i]) : perpTo(axis);
    const k = r0.reduce((s, v, i) => s + v * axis[i], 0);
    r0 = r0.map((v, i) => v - axis[i] * k);
    if (Math.hypot(...r0) < 1e-6) r0 = perpTo(axis);
    return [...out, angleManip(d, 'angle', o, axis, r0, { flipKey: 'flip' })];
  },
};

FEATURES.curvePattern = {
  label: 'Curve pattern', icon: icons.curvePattern,
  defaults: () => ({ what: startWhat(), parts: [], features: [], path: [], count: 5, spacing: 'equal', distance: 10, orient: 'follow', flip: false, skip: '', op: 'new' }),
  build(d) {
    seedFields(d, 'pattern');
    d.selField('Curve to follow', 'path', CURVES, { placeholder: 'Select sketch curves, edges or a 3D curve…' });
    d.number('Instance count', 'count', { unit: '', min: 2 });
    d.select('Spacing', 'spacing', [['equal', 'Spread evenly'], ['distance', 'Set distance']]);
    if (d.f.spacing === 'distance') d.number('Distance along it', 'distance');
    d.select('Instances', 'orient', [['follow', 'Turn with the curve'], ['keep', 'Keep their direction']]);
    d.checkbox('Start from the other end', 'flip');
    skipField(d);
    opField(d);
  },
  beforeOk: wholeCounts('count'),
  manipulators: skipDots,
};

// any curve or point of a sketch stands for the whole sketch
const wholeSketch = (d) => (r) => {
  const id = r.kind === 'feature' ? r.id : r.sketch;
  const f = d.studio.features.find((x) => x.id === id);
  return f?.type === 'sketch' ? { kind: 'sketch', sketch: id, key: `S|${id}`, label: f.name } : null;
};

FEATURES.sketchPattern = {
  label: 'Sketch pattern', icon: icons.sketchPattern,
  defaults: () => ({ what: startWhat(), parts: [], features: [], sketch: null, from: null, skip: '', op: 'new' }),
  build(d) {
    seedFields(d, 'pattern');
    d.selField('Sketch with the points', 'sketch', ['skpoint', 'skcurve', 'skline', 'region', 'feature'], { single: true, map: wholeSketch(d),
      placeholder: 'Click one of its points, or the sketch in the list…' });
    d.selField('Measured from (optional)', 'from', POINTS, { single: true, placeholder: 'The original\'s middle' });
    skipField(d);
    opField(d);
    d.note('Puts a copy on every point of the sketch. A sketch with no points uses the centres of its circles.');
  },
  manipulators: skipDots,
};

FEATURES.fillPattern = {
  label: 'Fill pattern', icon: icons.fillPattern,
  defaults: () => ({ what: startWhat(), parts: [], features: [], area: null, layout: 'hex', distance: 10, margin: 1, angle: 0, skip: '', op: 'new' }),
  build(d) {
    seedFields(d, 'pattern');
    d.selField('Area to fill', 'area', ['region', 'face'], { single: true, filter: planarFace, placeholder: 'Select a sketch region or flat face…' });
    d.seg('layout', [['hex', 'Staggered'], ['square', 'Square grid']]);
    d.number('Spacing', 'distance', { min: 0.01 });
    d.number('Gap to the border', 'margin', { min: -1e9 });
    d.number('Grid angle', 'angle', { unit: 'deg', min: -360 });
    skipField(d);
    opField(d);
  },
  manipulators: skipDots,
};

// ---------------------------------------------------------------- move face
FEATURES.moveFace = {
  label: 'Move face', icon: icons.moveFace,
  defaults: () => ({ moveType: 'offset', faces: [], distance: 5, flip: false, direction: null, axis: null, angle: 15 }),
  build(d) {
    d.select('Move', 'moveType', [['offset', 'Offset (push or pull)'], ['translate', 'Along a direction'], ['rotate', 'Around an axis']]);
    d.selField('Faces', 'faces', ['face'], { placeholder: 'Select faces…' });
    if (d.f.moveType === 'rotate') {
      d.selField('Axis', 'axis', ['edge', 'face'], { single: true, filter: (r) => r.kind !== 'face' || r.planar === false, placeholder: 'Select an edge or round face…' });
      d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg', min: -360 });
    } else {
      if (d.f.moveType === 'translate') d.selField('Direction', 'direction', DIRECTION, { single: true, filter: planarFace, placeholder: DIR_HINT });
      d.number('Distance', 'distance', { flipKey: 'flip', min: -1e9 });
    }
    d.note(d.f.moveType === 'offset' ? 'The faces around it stretch to follow. On a hole, pushing into the hole makes it smaller.'
      : 'Click the wall of a hole to move the hole; for a pocket or boss, pick all its faces.');
  },
  manipulators(d, res) {
    const f = (d.f.faces || [])[0];
    if (!f?.c) return [];
    if (d.f.moveType === 'translate') {
      const dir = directionOf(d.f.direction, d.baseResult || res);
      return dir ? [linearManip(d, 'distance', f.c, dir, { flipKey: 'flip' })] : [];
    }
    return d.f.moveType === 'offset' && f.n && f.planar !== false ? [linearManip(d, 'distance', f.c, f.n, { flipKey: 'flip' })] : [];
  },
};

// ---------------------------------------------------------------- reverse fillet
const MESH_FILE = /\.(stl|obj|3mf|ply)$/i;
const isMesh = (f) => f.type === 'import' && MESH_FILE.test(f.file || '');
// is a picked part (or, before the first pick, any part) made from a triangle mesh?
function onMesh(d) {
  const meshes = new Set(d.studio.features.filter(isMesh).map((f) => f.id)), picked = d.f.faces || [];
  return picked.length ? picked.some((r) => meshes.has(String(r.part).split('.')[0])) : meshes.size > 0;
}

FEATURES.reverseFillet = {
  label: 'Reverse fillet', icon: icons.reverseFillet,
  defaults: () => ({ faces: [], connected: false }),
  build(d) {
    d.selField('Fillets to remove', 'faces', ['face'], { filter: (r) => r.planar !== true, placeholder: 'Click rounded edges…' });
    d.checkbox('Also every fillet they connect to', 'connected');
    d.note('The faces beside the fillet run on until they meet in a sharp corner. One click takes the whole rounded edge; a smaller fillet around it is put back.');
    d.note('Reverse fillet is mainly meant for STEP files. On STL, OBJ and other triangle meshes the result is approximate, and some corners may not work.');
    d.meshNote = d.body.lastElementChild;
    d.meshNote.classList.add('warn');
    d.meshNote.hidden = !onMesh(d);
  },
  onChange(d, key) { if (key === 'faces' && d.meshNote) d.meshNote.hidden = !onMesh(d); },
};

// ---------------------------------------------------------------- threads
// ISO metric coarse sizes, the same list as THREADS in engine/advanced.py
export const THREAD_SIZES = { 'M1.6': 0.35, M2: 0.4, 'M2.5': 0.45, M3: 0.5, M4: 0.7, M5: 0.8, M6: 1, M8: 1.25, M10: 1.5, M12: 1.75, M14: 2, M16: 2,
  M18: 2.5, M20: 2.5, M22: 2.5, M24: 3, M27: 3, M30: 3.5, M36: 4, M42: 4.5, M48: 5, M56: 5.5, M64: 6 };

FEATURES.thread = {
  label: 'Thread', icon: icons.thread,
  defaults: () => ({ face: null, size: 'auto', pitch: 1, extent: 'full', length: 10, clearance: 0, flip: false, leftHanded: false }),
  build(d) {
    d.selField('Rod or hole', 'face', ['face'], { single: true, filter: (r) => r.planar === false, placeholder: 'Select the round face…' });
    d.select('Size', 'size', [['auto', 'Nearest to its diameter'], ...Object.entries(THREAD_SIZES).map(([k, p]) => [k, `${k} × ${p}`]), ['custom', 'Custom pitch']]);
    if (d.f.size === 'custom') d.number('Pitch', 'pitch', { min: 0.05 });
    d.select('Threaded length', 'extent', [['full', 'The whole face'], ['length', 'Set length']]);
    if (d.f.extent === 'length') d.number('Length', 'length', { min: 0.1 });
    d.number('Clearance', 'clearance');
    d.checkbox('Start from the other end', 'flip');
    d.checkbox('Left-handed', 'leftHanded');
    d.note('Real thread geometry, for 3D printing. Printed threads usually need 0.1 to 0.2 mm clearance on both the screw and the nut. Many threads make a model slow, so add them last.');
  },
};

// ---------------------------------------------------------------- wrap
FEATURES.wrap = {
  label: 'Wrap', icon: icons.wrap,
  defaults: () => ({ op: 'add', regions: [], face: null, depth: 1, style: 'wrap' }),
  build(d) {
    d.seg('op', [['add', 'Raise'], ['remove', 'Engrave']], { cls: 'tabs' });
    d.selField('Sketch regions', 'regions', ['region'], { placeholder: 'Select sketch regions…' });
    d.selField('Face to put them on', 'face', ['face'], { single: true });
    d.number(d.f.op === 'remove' ? 'Depth' : 'Height', 'depth', { min: 0.01 });
    d.select('How', 'style', [['wrap', 'Roll around (keeps its size)'], ['project', 'Straight onto the face']]);
    d.note(d.f.style === 'wrap' ? 'Rolls the sketch around a cylinder or cone. Draw it on a plane that runs along the axis. Other faces get it straight.'
      : 'Puts the sketch on any face, seen square to the sketch.');
  },
};
