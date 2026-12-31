// Dialogs for the everyday part tools: Hole, Draft and Rib (engine side: engine/parttools.py).
// The extrude end options and the variable fillet live with their dialogs in dialogs.js.
import { FEATURES, linearManip, mergeScope, planarFace } from './dialogs.js';
import { icons } from './icons.js';
import { el } from './util.js';

// one table of standard hole sizes for the window and the engine
let SIZES = { order: ['M5'], sizes: {} };
fetch('./data/hole_sizes.json').then((r) => r.json()).then((j) => { SIZES = j; }).catch(() => {});

const flipRow = (d, label) => d.body.append(el('div', { class: 'field' }, el('label', {}, label),
  el('button', { class: 'flip' + (d.f.flip ? ' on' : ''), title: 'Opposite direction', html: icons.flip, onclick: () => d.set('flip', !d.f.flip, { rebuild: true }) })));

// ids of the points drawn on their own in a sketch feature
const sketchPoints = (sk) => Object.entries(sk?.sketch?.points || {}).filter(([, p]) => p.standalone);

// the other points of the sketches already picked from, to add with one click
function morePoints(d) {
  const have = new Set((d.f.locations || []).map((r) => r.key));
  const ids = new Set((d.f.locations || []).filter((r) => r.kind === 'skpoint').map((r) => r.sketch));
  return d.studio.features.filter((f) => ids.has(f.id)).flatMap((sk) => sketchPoints(sk)
    .map(([id, p]) => ({ kind: 'skpoint', sketch: sk.id, entity: id, p: [p.x, p.y], key: `l|${sk.id}|${id}`, label: `Point of ${sk.name}` })))
    .filter((r) => !have.has(r.key));
}

FEATURES.hole = {
  label: 'Hole', icon: icons.hole,
  defaults: () => ({ style: 'simple', sizing: 'clearance', size: 'M5', fit: 'normal', diameter: 5, customHead: false, cbDiameter: 10, cbDepth: 5,
    csDiameter: 10, csAngle: 90, locations: [], endType: 'throughAll', depth: 10, flatBottom: false, tipAngle: 118, flip: false,
    startAtSketch: false, mergeAll: true, targets: [] }),
  build(d) {
    const f = d.f, custom = f.sizing === 'custom', row = SIZES.sizes[f.size];
    d.seg('style', [['simple', 'Simple'], ['counterbore', 'Counterbore'], ['countersink', 'Countersink']], { cls: 'tabs' });
    d.selField('Positions', 'locations', ['skpoint', 'skcurve', 'edge'], { placeholder: 'Select sketch points, circles or round edges…',
      filter: (r) => r.kind !== 'skcurve' || /^(Circle|Arc|Ellipse)/.test(r.label || 'Circle') });
    const more = morePoints(d);
    if (more.length) {
      d.body.append(el('button', { class: 'btn', onclick: () => d.set('locations', [...f.locations, ...more], { rebuild: true }) },
        `Add the other ${more.length === 1 ? 'point' : more.length + ' points'} of the sketch`));
    }
    d.select('Hole for', 'sizing', [['clearance', 'Screw to pass through'], ['tapped', 'Tapped thread'], ['custom', 'Custom size']]);
    if (custom) d.number('Diameter', 'diameter', { min: 0.01 });
    else {
      d.select('Size', 'size', SIZES.order.map((s) => [s, f.sizing === 'tapped' ? `${s} × ${SIZES.sizes[s]?.pitch ?? ''}` : s]));
      if (f.sizing === 'clearance') d.select('Fit', 'fit', [['close', 'Close'], ['normal', 'Normal'], ['loose', 'Loose']]);
    }
    const head = f.style !== 'simple';
    if (head && !custom) d.checkbox(f.style === 'counterbore' ? 'Set the counterbore size' : 'Set the countersink size', 'customHead');
    if (head && (custom || f.customHead)) {
      if (f.style === 'counterbore') { d.number('Counterbore diameter', 'cbDiameter', { min: 0.01 }); d.number('Counterbore depth', 'cbDepth', { min: 0.01 }); }
      else { d.number('Countersink diameter', 'csDiameter', { min: 0.01 }); d.number('Countersink angle', 'csAngle', { unit: 'deg', min: 10 }); }
    }
    if (row && !custom) {
      let t = f.sizing === 'tapped' ? `Drilled ⌀${row.tap} mm for tapping ${f.size} × ${row.pitch}. The thread itself is not modelled.` : `Hole ⌀${row[f.fit] ?? row.normal} mm`;
      if (head && !f.customHead) t += `${f.sizing === 'tapped' ? ' ' : ', '}${f.style === 'counterbore' ? `counterbore ⌀${row.cb} × ${row.cbDepth} mm` : `countersink ⌀${row.cs} mm, 90°`}`;
      d.note(t);
    }
    d.select('End type', 'endType', [['throughAll', 'Through all'], ['blind', 'Blind'], ['upToNext', 'Up to next']]);
    if (f.endType === 'blind') {
      d.number('Depth', 'depth', { flipKey: 'flip', min: 0.01 });
      d.checkbox('Flat bottom', 'flatBottom');
      if (!f.flatBottom) d.number('Drill tip angle', 'tipAngle', { unit: 'deg', min: 60 });
    } else flipRow(d, 'Direction');
    d.checkbox('Start at the sketch plane, not at the part', 'startAtSketch');
    mergeScope(d, 'Through every part it meets');
    if (!(f.locations || []).length) d.note('Draw points where the holes go in a sketch on the face (Sketch, then Point), then pick them here.');
  },
  onOpen(d) {      // points, or a sketch chosen in the feature list, picked before the tool was started
    if (d.isNew && d.f.locations.length && morePoints(d).length) d.rebuild();
  },
  onChange(d, key) { if (key === 'locations') setTimeout(() => d.root?.isConnected && d.rebuild(), 0); },
  beforeOk(d) { d.f.targets = (d.f.targets || []).map((r) => r.part || r); },
};

FEATURES.draft = {
  label: 'Draft', icon: icons.draft,
  defaults: () => ({ neutral: null, faces: [], angle: 3, flip: false }),
  build(d) {
    d.selField('Neutral plane (stays the same size)', 'neutral', ['plane', 'face'], { single: true, filter: planarFace, placeholder: 'Select a flat face or plane…' });
    d.selField('Faces to draft', 'faces', ['face'], { placeholder: 'Select side faces…' });
    d.number('Angle', 'angle', { flipKey: 'flip', unit: 'deg', min: 0.01 });
    d.note('The faces lean in along the neutral plane\'s normal. Faces joined by round corners lean together. Add draft before other fillets.');
  },
  onChange(d, key) {       // after the neutral plane, the next picks are the faces
    if (key === 'neutral' && d.f.neutral) setTimeout(() => { const f = d.fields.find((x) => x.key === 'faces'); if (f) { d.activeField = f; d.paintFields(); } }, 0);
  },
};

FEATURES.rib = {
  label: 'Rib', icon: icons.rib,
  defaults: () => ({ profile: [], thickness: 3, direction: 'sketch', flip: false }),
  build(d) {
    d.selField('Rib profile (open sketch lines or curves)', 'profile', ['skline', 'skcurve'], { placeholder: 'Select sketch lines or curves…' });
    d.number('Thickness', 'thickness', { min: 0.01 });
    d.select('Grows', 'direction', [['sketch', 'In the sketch plane'], ['normal', 'Square to the sketch']]);
    flipRow(d, 'Other side');
    d.note('The profile runs on until it meets the part, and the rib fills the space up to the part\'s walls.');
  },
  manipulators(d, res) {
    const r = (d.f.profile || [])[0];
    const sk = r?.kind === 'skline' && r.a && res?.sketches?.find((s) => s.id === r.sketch);
    if (!sk || d.f.direction !== 'sketch') return [];
    const F = sk.frame, m = [0, 1].map((i) => (r.a[i] + r.b[i]) / 2);
    return [linearManip(d, 'thickness', F.o.map((v, i) => v + F.x[i] * m[0] + F.y[i] * m[1]), F.n, { scale: 0.5 })];
  },
};
