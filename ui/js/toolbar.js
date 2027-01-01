// Top feature toolbar — switches between Part Design, Sketch and Assembly tool sets.
import { icons } from './icons.js';
import { contextMenu, el } from './util.js';
import { searchBox, searchItems } from './toolsearch.js';

const lastInGroup = new Map();
const flat = (list) => list.flatMap((t) => (t.group ? t.group : [t]));

// [id, iconName, tooltip, shortcut, enabled]
export const TOOLSETS = {
  partStudio: [
    ['tool.sketch', 'sketch', 'Sketch', 'Shift+S'],
    '|',
    ['tool.extrude', 'extrude', 'Extrude', 'Shift+E'],
    ['tool.revolve', 'revolve', 'Revolve', 'Shift+W'],
    ['tool.sweep', 'sweep', 'Sweep'],
    ['tool.loft', 'loft', 'Loft'],
    { group: [
      ['tool.helix', 'helix', 'Helix: a coil curve to sweep springs and threads along'],
      ['tool.curvePoints', 'curvePoints', 'Curve through points: a 3D curve to sweep along or guide a loft'],
      ['tool.projectCurve', 'projectCurve', 'Project curve: put sketch curves on a face, or combine two sketches'],
      ['tool.intersectCurve', 'intersectCurve', 'Intersection curve: where two faces, parts or planes cross'],
    ] },
    ['tool.thicken', 'thicken', 'Thicken: turn a surface or faces into a solid'],
    { group: [
      ['tool.offsetSurface', 'offsetSurface', 'Offset surface: a copy of faces at a distance'],
      ['tool.fillSurface', 'fillSurface', 'Fill: a surface across a closed loop of edges or sketch curves'],
      ['tool.knit', 'knit', 'Knit: join surfaces along their edges; a closed set becomes a solid'],
      ['tool.trimSurface', 'trimSurface', 'Trim surface: cut a surface with a plane, face or part and keep one side'],
    ] },
    '|',
    ['tool.hole', 'hole', 'Hole: simple, counterbore, countersink or tapped, in standard sizes', 'Shift+H'],
    ['tool.fillet', 'fillet', 'Fillet', 'Shift+F'],
    ['tool.reverseFillet', 'reverseFillet', 'Reverse fillet: take a fillet off and bring the sharp corner back'],
    ['tool.chamfer', 'chamfer', 'Chamfer', 'Shift+C'],
    ['tool.shell', 'shell', 'Shell'],
    { group: [
      ['tool.draft', 'draft', 'Draft: lean side faces by an angle, so a part comes out of its mould'],
      ['tool.rib', 'rib', 'Rib: a thin wall from an open sketch line, filled up to the part'],
      ['tool.moveFace', 'moveFace', 'Move face: push, pull or move faces, also on imported models'],
    ] },
    { group: [
      ['tool.thread', 'thread', 'Thread: cut a real thread into a rod or hole'],
      ['tool.wrap', 'wrap', 'Wrap: raise or engrave a sketch on a curved face'],
    ] },
    ['tool.deleteFace', 'deleteFace', 'Delete face: remove faces and heal the gap, or leave the part open as a surface'],
    '|',
    ['tool.boolean', 'boolean', 'Boolean'],
    ['tool.split', 'split', 'Split'],
    ['tool.transform', 'transform', 'Transform: move, rotate or copy parts'],
    '|',
    ['tool.linearPattern', 'pattern', 'Linear pattern'],
    { group: [
      ['tool.circularPattern', 'circularPattern', 'Circular pattern'],
      ['tool.curvePattern', 'curvePattern', 'Curve pattern: copies along a curve'],
      ['tool.sketchPattern', 'sketchPattern', 'Sketch pattern: a copy on every point of a sketch'],
      ['tool.fillPattern', 'fillPattern', 'Fill pattern: fill a region or face with copies'],
    ] },
    ['tool.mirror', 'mirror', 'Mirror'],
    '|',
    ['tool.plane', 'plane', 'Plane'],
    ['tool.variable', 'variable', 'Variable (#name = value, use as =name in any number field)'],
    ['tool.derived', 'derived', 'Derived (parts from another document)'],
    ['tool.import', 'importModel', 'Import 3D model (STEP, IGES, STL, OBJ, 3MF…). You can also drop a file on the window'],
    ['tool.joint', 'joint', 'Joint: let parts of this Part Design turn or slide (kept when inserted into an assembly)'],
    ['check.design', 'inspect', 'Check design: overlapping parts, failed features, bad geometry'],
    ['check.surface', 'surfaceCheck', 'Check surfaces: wall thickness, draft and smoothness in colour'],
  ],
  sketch: [
    ['sk.point', 'skPoint', 'Point', 'P'],
    ['sk.line', 'line', 'Line', 'L'],
    { group: [['sk.rect', 'rect', 'Corner rectangle', 'R'], ['sk.centerRect', 'centerRect', 'Center point rectangle', 'Shift+R'],
      ['sk.alignedRect', 'alignedRect', 'Aligned rectangle: two corners along one side, then the other side']] },
    { group: [['sk.circle', 'circle', 'Center point circle', 'C'], ['sk.circle3', 'circle3', 'Circle through 3 points'], ['sk.ellipse', 'ellipse', 'Ellipse']] },
    { group: [['sk.arc', 'arc', '3 point arc', 'A'], ['sk.tangentArc', 'tangentArc', 'Tangent arc', 'T'], ['sk.centerArc', 'centerArc', 'Center point arc']] },
    ['sk.slot', 'slot', 'Slot'],
    ['sk.polygon', 'polygon', 'Polygon (number keys set sides)'],
    ['sk.spline', 'spline', 'Spline (double-click to finish)'],
    ['sk.text', 'skText', 'Text: letters to extrude, engrave or cut', 'Shift+T'],
    ['sk.dxf', 'skDxf', 'Import DXF: a 2D drawing as lines, arcs and curves you can edit. You can also drop the file on the window'],
    ['sk.picture', 'skPicture', 'Picture: put a photo or scan behind the sketch and trace it'],
    '|',
    ['sk.fillet', 'skFillet', 'Sketch fillet: click a corner to round it', 'Shift+F'],
    ['sk.chamfer', 'skChamfer', 'Sketch chamfer: click a corner to cut it off', 'Shift+C'],
    ['sk.construction', 'construction', 'Construction', 'Q'],
    ['sk.use', 'use', 'Use (project edges)', 'U'],
    ['sk.offset', 'offset', 'Offset (select curves first)', 'O'],
    ['sk.mirror', 'skMirror', 'Mirror (pick a line, then curves)'],
    { group: [['sk.linearPattern', 'skLinearPattern', 'Linear pattern (select curves first)'], ['sk.circularPattern', 'skCircularPattern', 'Circular pattern (select curves first)']] },
    { group: [['sk.trim', 'trim', 'Trim: click the piece of a curve to remove'], ['sk.extend', 'skExtend', 'Extend: click near the end of a line or arc'], ['sk.split', 'skSplit', 'Split: click a curve where it should be cut']] },
    '|',
    ['sk.dimension', 'dimension', 'Dimension', 'D'],
    '|',
    ['sk.coincident', 'cCoincident', 'Coincident (two lines: in line with each other)', 'I'],
    ['sk.concentric', 'cConcentric', 'Concentric'],
    ['sk.parallel', 'cParallel', 'Parallel'],
    ['sk.tangent', 'cTangent', 'Tangent (a line and an arc or circle, or two arcs or circles)'],
    ['sk.horizontal', 'cHorizontal', 'Horizontal', 'H'],
    ['sk.vertical', 'cVertical', 'Vertical', 'V'],
    ['sk.perpendicular', 'cPerpendicular', 'Perpendicular'],
    ['sk.equal', 'cEqual', 'Equal', 'E'],
    ['sk.midpoint', 'cMidpoint', 'Midpoint'],
    ['sk.normal', 'cNormal', 'Normal (line through a circle centre)'],
    ['sk.symmetric', 'cSymmetric', 'Symmetric (two points or lines, then the line)'],
    ['sk.pierce', 'cPierce', 'Pierce (a point, then a part edge)'],
    ['sk.fix', 'cFix', 'Fix'],
    '|',
    ['sk.toggleConstraints', 'showConstraints', 'Show / hide constraints', 'Shift+K'],
    ['sk.toggleDimensions', 'showDimensions', 'Show / hide dimensions', 'Shift+D'],
  ],
  assembly: [
    ['asm.insert', 'insert', 'Insert', 'I'],
    '|',
    ['asm.fastened', 'mate', 'Fastened mate', 'J'],
    ['asm.revolute', 'revoluteMate', 'Revolute mate'],
    ['asm.slider', 'sliderMate', 'Slider mate'],
    { group: [
      ['asm.cylindrical', 'cylMate', 'Cylindrical mate: turns and slides on one axis'],
      ['asm.pinSlot', 'pinSlotMate', 'Pin slot mate: turns and slides along a slot'],
      ['asm.planar', 'planarMate', 'Planar mate: slides on a plane and turns'],
      ['asm.ball', 'ballMate', 'Ball mate: turns any way about a point'],
      ['asm.parallel', 'parallelMate', 'Parallel mate: axes stay parallel'],
      ['asm.screw', 'screwMate', 'Screw mate: turning moves it along the axis'],
      ['asm.tangent', 'tangentMate', 'Tangent mate: two faces stay in touch (rollers, cams, balls)'],
    ] },
    { group: [
      ['asm.gear', 'gearRelation', 'Gear relation: one mate turns another at a ratio'],
      ['asm.rack', 'rackRelation', 'Rack and pinion relation: a turn drives a slide'],
    ] },
    '|',
    ['asm.transform', 'transform', 'Transform', 'T'],
    ['asm.editInPlace', 'inPlace', 'Edit in place: change the selected part with the rest of the assembly around it'],
    { group: [
      ['asm.pattern', 'pattern', 'Linear pattern: repeat the selected part in a row'],
      ['asm.patternCircular', 'circularPattern', 'Circular pattern: repeat the selected part round an axis'],
    ] },
    ['asm.animate', 'animate', 'Animate: play the joints and mates through their ranges'],
    ['asm.explode', 'explode', 'Exploded view: pull the parts apart to see inside'],
    ['check.design', 'inspect', 'Check design: interfering parts and mate problems'],
  ],
  // library: added by the Libraries plugin (plugins/libraries)
  simulation: [
    ['sim.fixed', 'simFixed', 'Fixed support'],
    ['sim.force', 'simForce', 'Force'],
    ['sim.pressure', 'simPressure', 'Pressure'],
    ['sim.gravity', 'simGravity', 'Gravity'],
    '|',
    ['sim.run', 'simRun', 'Run simulation', 'Ctrl+Enter'],
  ],
  simulationFluid: [
    ['sim.run', 'simRun', 'Run simulation', 'Ctrl+Enter'],
  ],
  // drawing: added by the Drawings plugin (plugins/drawings)
  // generative: added by the Generative plugin (plugins/generative)
};

// What moves into the More button first when the window is too narrow for every tool (a group goes by its first tool).
// Tools that are not named here go after these, the last one in the toolbar first; KEEP never goes.
const RARE = ['tool.reverseFillet', 'tool.deleteFace', 'tool.offsetSurface', 'tool.derived', 'tool.thread', 'check.surface', 'tool.split', 'tool.thicken', 'tool.joint',
  'tool.variable', 'tool.transform', 'tool.boolean', 'tool.draft', 'tool.circularPattern', 'tool.loft',
  'sk.pierce', 'sk.normal', 'sk.fix', 'sk.symmetric', 'sk.midpoint', 'sk.concentric', 'sk.linearPattern', 'sk.picture', 'sk.dxf', 'sk.perpendicular',
  'sk.parallel', 'sk.polygon', 'sk.text', 'sk.slot', 'sk.mirror', 'sk.spline', 'sk.toggleConstraints', 'sk.toggleDimensions', 'asm.gear', 'asm.cylindrical', 'asm.pattern'];
const KEEP = ['tool.sketch', 'tool.extrude', 'tool.fillet', 'sk.line', 'sk.rect', 'sk.circle', 'sk.dimension', 'sk.trim', 'asm.insert', 'asm.fastened', 'sim.run'];
const firstId = (t) => (t.group ? t.group[0][0] : t[0]);

let last = null, tools = null, search = null, extras = () => [];
/** things that are not in the toolbar but can be searched for: fn() gives [{ name, help, words, icon, kbd, action }] */
export function setSearchExtras(fn) { extras = fn; }

export function renderToolbar(mode, state) {
  last = [mode, state];
  const bar = document.getElementById('toolbar');
  if (!tools) {
    tools = el('div', { class: 'tb-tools' });
    search = searchBox(() => searchItems(flat(TOOLSETS[last[0]] || []).filter((t) => t !== '|' && t[0] !== 'soon'), extras(), (id) => last[1].run(id)));
    bar.append(tools, search);
    let w = 0;
    new ResizeObserver(() => { if (bar.clientWidth !== w) { w = bar.clientWidth; renderToolbar(...last); } }).observe(bar);
  }
  draw(mode, state);
}

function draw(mode, { active = new Set(), run, canUndo, canRedo, undoId = 'undo', redoId = 'redo' }) {
  const bar = tools;
  bar.innerHTML = '';
  const btn = (id, icon, tip, kbd) => {
    const soon = id === 'soon';
    const b = el('button', { class: 'tool' + (active.has(id) ? ' active' : ''), disabled: soon, 'data-tool': soon ? null : id,
      title: soon ? `${tip} — coming soon` : kbd ? `${tip} (${kbd})` : tip, html: icons[icon] });
    if (!soon) b.addEventListener('click', () => run(id));
    return b;
  };
  const sep = () => el('div', { class: 'tb-sep' });
  bar.append(btn(undoId, 'undo', 'Undo', 'Ctrl+Z'), btn(redoId, 'redo', 'Redo', 'Ctrl+Y'));
  bar.lastChild.disabled = !canRedo;
  bar.children[0].disabled = !canUndo;
  bar.append(sep());
  const placed = [];
  for (const t of TOOLSETS[mode] || []) {
    if (t === '|') { bar.append(sep()); continue; }
    let b;
    if (t.group) {
      const members = t.group;
      const shown = members.find((m) => active.has(m[0])) || members.find((m) => m[0] === lastInGroup.get(members[0][0])) || members[0];
      b = btn(...shown);
      b.classList.add('has-caret');
      const caret = el('span', { class: 'caret', html: icons.caret, title: 'More' });
      caret.addEventListener('click', (e) => {
        e.stopPropagation();
        const r = b.getBoundingClientRect();
        contextMenu(r.left, r.bottom + 2, members.map(([id, icon, tip, kbd]) => ({ label: tip, icon, kbd,
          action: () => { lastInGroup.set(members[0][0], id); run(id); } })));
      });
      b.append(caret);
      b.addEventListener('click', () => lastInGroup.set(members[0][0], shown[0]));
    } else b = btn(...t);
    bar.append(b);
    placed.push([t, b]);
  }
  if (bar.scrollWidth <= bar.clientWidth) return;
  // too narrow: the rarest tools move into More, at the end
  const more = el('button', { class: 'tool tb-more', title: 'More tools', onclick: () => {
    const r = more.getBoundingClientRect();
    contextMenu(r.left, r.bottom + 2, placed.filter(([, b]) => !b.isConnected).flatMap(([t]) => t.group || [t])
      .map(([id, icon, tip, kbd]) => ({ label: tip, icon, kbd, disabled: id === 'soon', action: () => run(id) })));
  } }, 'More', el('span', { class: 'caret', html: icons.caret }));
  bar.append(more);
  const order = placed.filter(([t]) => !KEEP.includes(firstId(t))).map((p, i) => [RARE.includes(firstId(p[0])) ? RARE.indexOf(firstId(p[0])) : 1000 - i, p]).sort((a, b) => a[0] - b[0]);
  for (const [, [t, b]] of order) {
    if (bar.scrollWidth <= bar.clientWidth) break;
    b.remove();
    if ((t.group || [t]).some((m) => active.has(m[0]) && !m[0].startsWith('sk.toggle'))) more.classList.add('active');
    for (const s of [...bar.querySelectorAll('.tb-sep')]) if (s.nextElementSibling?.classList.contains('tb-sep') || s.nextElementSibling === more) s.remove();
  }
}

// "S" key shortcut toolbar at the cursor
export function showSKey(x, y, mode, run) {
  const items = flat(TOOLSETS[mode]).filter((t) => t !== '|' && t[0] !== 'soon');
  const box = el('div', { class: 'skey' });
  const close = () => { box.remove(); removeEventListener('mousedown', out, true); removeEventListener('keydown', esc, true); };
  for (const [id, icon, tip, kbd] of items) {
    box.append(el('button', { class: 'tool', title: kbd ? `${tip} (${kbd})` : tip, html: icons[icon],
      onmousedown: (e) => { e.preventDefault(); close(); run(id); } }));
  }
  document.body.append(box);
  const r = box.getBoundingClientRect();
  box.style.left = Math.min(x - r.width / 2, innerWidth - r.width - 4) + 'px';
  box.style.top = Math.min(y - r.height / 2, innerHeight - r.height - 4) + 'px';
  const out = (e) => { if (!box.contains(e.target)) close(); };
  const esc = (e) => { if (e.key === 'Escape') { close(); e.stopPropagation(); } };
  addEventListener('mousedown', out, true);
  addEventListener('keydown', esc, true);
}
