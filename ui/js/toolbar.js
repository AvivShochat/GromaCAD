// Top feature toolbar — switches between Part Studio, Sketch and Assembly tool sets.
import { icons } from './icons.js';
import { el } from './util.js';

// [id, iconName, tooltip, shortcut, enabled]
export const TOOLSETS = {
  partStudio: [
    ['tool.sketch', 'sketch', 'Sketch', 'Shift+S'],
    '|',
    ['tool.extrude', 'extrude', 'Extrude', 'Shift+E'],
    ['tool.revolve', 'revolve', 'Revolve', 'Shift+W'],
    ['soon', 'sweep', 'Sweep'],
    ['soon', 'loft', 'Loft'],
    ['soon', 'thicken', 'Thicken'],
    '|',
    ['tool.fillet', 'fillet', 'Fillet', 'Shift+F'],
    ['tool.chamfer', 'chamfer', 'Chamfer', 'Shift+C'],
    ['tool.shell', 'shell', 'Shell'],
    ['soon', 'hole', 'Hole'],
    '|',
    ['tool.boolean', 'boolean', 'Boolean'],
    ['soon', 'split', 'Split'],
    ['soon', 'transform', 'Transform'],
    '|',
    ['tool.linearPattern', 'pattern', 'Linear pattern'],
    ['tool.circularPattern', 'circularPattern', 'Circular pattern'],
    ['tool.mirror', 'mirror', 'Mirror'],
    '|',
    ['tool.plane', 'plane', 'Plane'],
    ['soon', 'measure', 'Measure'],
  ],
  sketch: [
    ['sk.line', 'line', 'Line', 'L'],
    ['sk.rect', 'rect', 'Corner rectangle', 'R'],
    ['sk.centerRect', 'centerRect', 'Center point rectangle', 'Shift+R'],
    ['sk.circle', 'circle', 'Center point circle', 'C'],
    ['sk.arc', 'arc', '3 point arc', 'A'],
    '|',
    ['sk.construction', 'construction', 'Construction', 'Q'],
    ['sk.use', 'use', 'Use (project edges)', 'U'],
    ['soon', 'trim', 'Trim'],
    '|',
    ['sk.dimension', 'dimension', 'Dimension', 'D'],
    '|',
    ['sk.coincident', 'cCoincident', 'Coincident', 'I'],
    ['sk.concentric', 'cConcentric', 'Concentric'],
    ['sk.parallel', 'cParallel', 'Parallel'],
    ['sk.tangent', 'cTangent', 'Tangent', 'T'],
    ['sk.horizontal', 'cHorizontal', 'Horizontal', 'H'],
    ['sk.vertical', 'cVertical', 'Vertical', 'V'],
    ['sk.perpendicular', 'cPerpendicular', 'Perpendicular'],
    ['sk.equal', 'cEqual', 'Equal', 'E'],
    ['sk.midpoint', 'cMidpoint', 'Midpoint'],
    ['sk.fix', 'cFix', 'Fix'],
  ],
  assembly: [
    ['asm.insert', 'insert', 'Insert', 'I'],
    '|',
    ['asm.fastened', 'mate', 'Fastened mate', 'J'],
    ['asm.revolute', 'revoluteMate', 'Revolute mate'],
    ['asm.slider', 'sliderMate', 'Slider mate'],
    '|',
    ['asm.transform', 'transform', 'Transform', 'T'],
  ],
};

export function renderToolbar(mode, { active = new Set(), run, canUndo, canRedo, undoId = 'undo', redoId = 'redo' }) {
  const bar = document.getElementById('toolbar');
  bar.innerHTML = '';
  const btn = (id, icon, tip, kbd) => {
    const soon = id === 'soon';
    const b = el('button', { class: 'tool' + (active.has(id) ? ' active' : ''), disabled: soon,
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
    bar.append(btn(...t));
  }
  bar.append(el('div', { class: 'tb-spacer' }));
  const inp = el('input', { type: 'text', placeholder: 'Search tools…' });
  inp.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    const q = inp.value.toLowerCase();
    const hit = TOOLSETS[mode].find((t) => t !== '|' && t[0] !== 'soon' && t[2].toLowerCase().includes(q));
    if (hit) { run(hit[0]); inp.value = ''; inp.blur(); }
    e.stopPropagation();
  });
  bar.append(el('label', { class: 'tool-search', html: icons.search }, inp));
}

// "S" key shortcut toolbar at the cursor (modern CAD-style)
export function showSKey(x, y, mode, run) {
  const items = TOOLSETS[mode].filter((t) => t !== '|' && t[0] !== 'soon');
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
