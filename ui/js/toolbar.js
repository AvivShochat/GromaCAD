// Top feature toolbar — switches between Part Design, Sketch and Assembly tool sets.
import { icons } from './icons.js';
import { contextMenu, el } from './util.js';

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
    ['tool.helix', 'helix', 'Helix: a coil curve to sweep springs and threads along'],
    ['tool.thicken', 'thicken', 'Thicken: turn a surface or faces into a solid'],
    { group: [
      ['tool.offsetSurface', 'offsetSurface', 'Offset surface: a copy of faces at a distance'],
      ['tool.fillSurface', 'fillSurface', 'Fill: a surface across a closed loop of edges or sketch curves'],
      ['tool.knit', 'knit', 'Knit: join surfaces along their edges; a closed set becomes a solid'],
      ['tool.trimSurface', 'trimSurface', 'Trim surface: cut a surface with a plane, face or part and keep one side'],
    ] },
    '|',
    ['tool.fillet', 'fillet', 'Fillet', 'Shift+F'],
    ['tool.chamfer', 'chamfer', 'Chamfer', 'Shift+C'],
    ['tool.shell', 'shell', 'Shell'],
    ['tool.deleteFace', 'deleteFace', 'Delete face: remove faces and heal the gap, or leave the part open as a surface'],
    ['soon', 'hole', 'Hole'],
    '|',
    { group: [
      ['tool.sheetBase', 'sheetBase', 'Base flange: start a sheet metal or foam board part from a sketch region or a chain of lines'],
      ['tool.sheetFlange', 'sheetFlange', 'Edge flange: bend a new flange up from an edge of the sheet'],
      ['tool.sheetBend', 'sheetBend', 'Fold: bend the sheet along a sketch line'],
      ['tool.flatPattern', 'flatPattern', 'Flat pattern: show sheet parts unfolded (export the template from the part menu)'],
    ] },
    '|',
    ['tool.boolean', 'boolean', 'Boolean'],
    ['tool.split', 'split', 'Split'],
    ['tool.transform', 'transform', 'Transform: move, rotate or copy parts'],
    '|',
    ['tool.linearPattern', 'pattern', 'Linear pattern'],
    ['tool.circularPattern', 'circularPattern', 'Circular pattern'],
    ['tool.mirror', 'mirror', 'Mirror'],
    '|',
    ['tool.plane', 'plane', 'Plane'],
    ['tool.variable', 'variable', 'Variable (#name = value, use as =name in any number field)'],
    ['tool.derived', 'derived', 'Derived (parts from another document)'],
    ['tool.import', 'importModel', 'Import 3D model (STEP, IGES, STL, OBJ, 3MF…). You can also drop a file on the window'],
    ['tool.joint', 'joint', 'Joint: let parts of this Part Design turn or slide (kept when inserted into an assembly)'],
    ['check.design', 'inspect', 'Check design: overlapping parts, failed features, bad geometry'],
    ['soon', 'measure', 'Measure'],
  ],
  sketch: [
    ['sk.point', 'skPoint', 'Point', 'P'],
    ['sk.line', 'line', 'Line', 'L'],
    { group: [['sk.rect', 'rect', 'Corner rectangle', 'R'], ['sk.centerRect', 'centerRect', 'Center point rectangle', 'Shift+R']] },
    { group: [['sk.circle', 'circle', 'Center point circle', 'C'], ['sk.ellipse', 'ellipse', 'Ellipse']] },
    { group: [['sk.arc', 'arc', '3 point arc', 'A'], ['sk.tangentArc', 'tangentArc', 'Tangent arc', 'T'], ['sk.centerArc', 'centerArc', 'Center point arc']] },
    ['sk.slot', 'slot', 'Slot'],
    ['sk.polygon', 'polygon', 'Polygon (number keys set sides)'],
    ['sk.spline', 'spline', 'Spline (double-click to finish)'],
    '|',
    ['sk.construction', 'construction', 'Construction', 'Q'],
    ['sk.use', 'use', 'Use (project edges)', 'U'],
    ['sk.offset', 'offset', 'Offset (select curves first)', 'O'],
    ['sk.mirror', 'skMirror', 'Mirror (pick a line, then curves)'],
    { group: [['sk.linearPattern', 'skLinearPattern', 'Linear pattern (select curves first)'], ['sk.circularPattern', 'skCircularPattern', 'Circular pattern (select curves first)']] },
    { group: [['sk.trim', 'trim', 'Trim: click the piece of a curve to remove'], ['sk.extend', 'skExtend', 'Extend: click near the end of a line or arc'], ['sk.split', 'skSplit', 'Split: click a curve where it should be cut']] },
    '|',
    ['sk.dimension', 'dimension', 'Dimension', 'D'],
    '|',
    ['sk.coincident', 'cCoincident', 'Coincident', 'I'],
    ['sk.concentric', 'cConcentric', 'Concentric'],
    ['sk.parallel', 'cParallel', 'Parallel'],
    ['sk.tangent', 'cTangent', 'Tangent'],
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
    ] },
    { group: [
      ['asm.gear', 'gearRelation', 'Gear relation: one mate turns another at a ratio'],
      ['asm.rack', 'rackRelation', 'Rack and pinion relation: a turn drives a slide'],
    ] },
    '|',
    ['asm.transform', 'transform', 'Transform', 'T'],
    ['asm.animate', 'animate', 'Animate: play the joints and mates through their ranges'],
    ['check.design', 'inspect', 'Check design: interfering parts and mate problems'],
  ],
  library: [
    ['lib.standard', 'library', 'Add a standard part (screws, nuts, washers, bearings, electronics…)'],
    ['lib.import', 'importModel', 'Import a model into the library (STEP, IGES, STL, OBJ, 3MF…)'],
    ['lib.new', 'partStudio', 'Model your own part for the library'],
  ],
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
  drawing: [
    ['dw.base', 'dwBase', 'Base view: a view of a Part Design or an assembly (with the views next to it)'],
    ['dw.projected', 'dwProjected', 'Projected view: click a view, then where the new view goes'],
    ['dw.section', 'dwSection', 'Section view: draw a cut line across a view'],
    ['dw.detail', 'dwDetail', 'Detail view: an enlarged circle of a view'],
    '|',
    ['dw.dim', 'dimension', 'Dimension: points, edges, circles or two edges (angle)', 'D'],
    ['dw.note', 'dwNote', 'Note'],
    ['dw.balloon', 'dwBalloon', 'Balloon: an item number pointing at a part'],
    ['dw.partsList', 'dwPartsList', 'Parts list (show / hide)'],
    '|',
    ['dw.sheet', 'drawing', 'Sheet size, scale, projection and title block'],
    ['dw.pdf', 'dwPdf', 'Export PDF'],
    { group: [['dw.dxf', 'export', 'Export DXF'], ['dw.svg', 'export', 'Export SVG']] },
  ],
  generative: [
    ['gen.parts', 'partStudio', 'Edit parts: sketch, extrude or import the design space and the parts to keep'],
    ['gen.derive', 'derived', 'Bring in parts from another tab'],
    '|',
    ['gen.fixed', 'simFixed', 'Fixed support'],
    ['gen.force', 'simForce', 'Force'],
    ['gen.pressure', 'simPressure', 'Pressure'],
    ['gen.gravity', 'simGravity', 'Gravity'],
    ['gen.clear', 'genClear', 'Clear face: keep material off a flat or round face of a Keep part'],
    '|',
    ['gen.run', 'simRun', 'Generate', 'Ctrl+Enter'],
  ],
};

export function renderToolbar(mode, { active = new Set(), run, canUndo, canRedo, undoId = 'undo', redoId = 'redo' }) {
  const bar = document.getElementById('toolbar');
  bar.innerHTML = '';
  const btn = (id, icon, tip, kbd) => {
    const soon = id === 'soon';
    const b = el('button', { class: 'tool' + (active.has(id) ? ' active' : ''), disabled: soon, 'data-tool': soon ? null : id,
      title: soon ? `${tip} — coming soon` : kbd ? `${tip} (${kbd})` : tip, html: icons[icon] });
    if (!soon) b.addEventListener('click', () => run(id));
    return b;
  };
  bar.append(btn(undoId, 'undo', 'Undo', 'Ctrl+Z'), btn(redoId, 'redo', 'Redo', 'Ctrl+Y'));
  bar.lastChild.disabled = !canRedo;
  bar.children[0].disabled = !canUndo;
  bar.append(el('div', { class: 'tb-sep' }));
  for (const t of TOOLSETS[mode]) {
    if (t === '|') { bar.append(el('div', { class: 'tb-sep' })); continue; }
    if (t.group) {
      const members = t.group;
      const shown = members.find((m) => active.has(m[0])) || members.find((m) => m[0] === lastInGroup.get(members[0][0])) || members[0];
      const b = btn(...shown);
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
      bar.append(b);
      continue;
    }
    bar.append(btn(...t));
  }
  bar.append(el('div', { class: 'tb-spacer' }));
  const inp = el('input', { type: 'text', placeholder: 'Search tools…' });
  inp.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    const q = inp.value.toLowerCase();
    const hit = flat(TOOLSETS[mode]).find((t) => t !== '|' && t[0] !== 'soon' && t[2].toLowerCase().includes(q));
    if (hit) { run(hit[0]); inp.value = ''; inp.blur(); }
    e.stopPropagation();
  });
  bar.append(el('label', { class: 'tool-search', html: icons.search }, inp));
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
