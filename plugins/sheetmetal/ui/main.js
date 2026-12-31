// Sheet metal plugin, window side: the Base flange, Edge flange, Fold and Flat pattern dialogs and toolbar group,
// and the part menu's flat pattern entries (preview, print 1:1, export DXF / SVG).
import { displayResult, engineFeatures, partName } from '/js/state.js';
import { el, modal, toast } from '/js/util.js';
import { icons as ICONS } from '/js/icons.js';
import { exportPart } from '/js/actions.js';

const planarFace = (r) => r.kind !== 'face' || r.planar !== false;

const SHEET_PRESETS = {
  metal: [['0.5', '0.5 mm sheet'], ['0.8', '0.8 mm sheet'], ['1', '1 mm sheet'], ['1.5', '1.5 mm sheet'], ['2', '2 mm sheet'], ['3', '3 mm plate']],
  foam: [['5', 'Foam board 5 mm (paper faced)'], ['3', 'Foam board 3 mm (paper faced)'], ['6', 'Bare foam sheet 6 mm'], ['10', 'Foam board 10 mm']],
};
const FOLD_STYLES = [['bfold', 'B-fold: strip one thickness wide, square corner'], ['afold', 'A-fold: one cut through the foam'],
  ['vgroove', 'V-groove: two bevel cuts, mitred corner'], ['cfold', 'C-fold: strip two thicknesses wide, folds flat (180°)'],
  ['round', 'Round fold: score lines on the inside, set the radius']];
const isFoam = (f) => f.material === 'foam' || f.foam === true;
// the sheet a flange or fold acts on (its foam setting decides which fold choices make sense)
const sheetOfRef = (d, ref) => (ref?.part ? displayResult(d.studio.id)?.parts?.find((p) => p.id === ref.part)?.sheet : null);

function foldFields(d, foam, { radius = true } = {}) {
  if (foam) {
    d.select('Fold', 'foldStyle', [['', 'Same as the sheet'], ...FOLD_STYLES]);
    if (d.f.foldStyle === 'round') d.number('Inside radius', 'radius');
  } else if (radius) {
    d.number('Bend radius (inside)', 'radius');
    d.number('K-factor', 'kFactor', { unit: '' });
  }
}

const sheetBase = {
  label: 'Base flange', icon: ICONS.sheetBase,
  defaults: () => ({ material: 'metal', regions: [], thickness: 1, radius: 1, kFactor: 0.44, foldStyle: 'bend', depth: 30, flip: false }),
  build(d) {
    d.seg('material', [['metal', 'Sheet metal'], ['foam', 'Foam board']], { cls: 'tabs' });
    d.selField('Sketch region (flat sheet) or sketch lines (bent profile)', 'regions', ['region', 'face', 'skline'],
      { filter: planarFace, placeholder: 'Select a closed region, or a chain of lines…' });
    const foam = isFoam(d.f);
    const presets = SHEET_PRESETS[foam ? 'foam' : 'metal'];
    const cur = presets.find(([v]) => +v === +d.f.thickness);
    d.body.append(el('div', { class: 'field' }, el('label', {}, 'Material'), el('div', { class: 'grow' },
      el('select', { onchange: (e) => { if (e.target.value) d.set('thickness', +e.target.value, { rebuild: true }); } },
        [el('option', { value: '', selected: !cur }, 'Custom thickness'), ...presets.map(([v, l]) => el('option', { value: v, selected: cur?.[0] === v }, l))]))));
    d.number('Thickness', 'thickness', { flipKey: 'flip' });
    if ((d.f.regions || []).some((r) => r.kind === 'skline')) d.number('Depth', 'depth');
    if (foam) {
      d.select('Folds', 'foldStyle', FOLD_STYLES);
      if (d.f.foldStyle === 'round') d.number('Inside radius', 'radius');
      d.note('Foam board folds hinge on the outside paper. Flat pattern marks show where to cut through the foam, take out a strip, bevel or score.');
    } else {
      d.number('Bend radius (inside)', 'radius');
      d.number('K-factor', 'kFactor', { unit: '' });
      d.note('K-factor: where the neutral line sits in the thickness (0 = inside face, 0.5 = middle). About 0.33 to 0.5 for steel and aluminium.');
    }
  },
  onChange(d, key) {
    if (key === 'regions') {
      const lines = (d.f.regions || []).some((r) => r.kind === 'skline');
      if (lines !== !!d.hadLines) { d.hadLines = lines; setTimeout(() => d.rebuild(), 0); }
    }
    if (key !== 'material') return;
    const foam = d.f.material === 'foam';
    d.f.thickness = foam ? 5 : 1;
    d.f.radius = foam ? 0 : 1;
    d.f.kFactor = foam ? 1 : 0.44;
    d.f.foldStyle = foam ? 'bfold' : 'bend';
  },
  beforeOk(d) { d.f.foam = isFoam(d.f); },
};

const sheetFlange = {
  label: 'Edge flange', icon: ICONS.sheetFlange,
  defaults: () => ({ edges: [], length: 20, angle: 90, lengthType: 'outside', position: 'edge', flip: false,
    startOffset: 0, endOffset: 0, relief: 'rect' }),
  build(d) {
    d.selField('Edges of the sheet', 'edges', ['edge', 'face'], { placeholder: 'Select straight edges of the sheet…' });
    const sh = sheetOfRef(d, (d.f.edges || [])[0]);
    d.number('Length', 'length', { flipKey: 'flip' });
    d.number('Angle', 'angle', { unit: 'deg' });
    d.select('Length measured', 'lengthType', [['outside', 'To the outside corner'], ['tangent', 'From the end of the bend']]);
    d.select('Position', 'position', [['edge', 'Bend starts at the edge (adds to the sheet)'], ['flush', 'Outside flush with the edge']]);
    foldFields(d, sh?.foam);
    d.number('Start offset', 'startOffset');
    d.number('End offset', 'endOffset');
    if (+d.f.startOffset > 0 || +d.f.endOffset > 0) {
      d.select('Bend relief', 'relief', [['rect', 'Rectangular'], ['round', 'Rounded'], ['none', 'None']]);
      if (d.f.relief !== 'none') { d.number('Relief width', 'reliefWidth'); d.number('Relief depth', 'reliefDepth'); }
    }
    d.note('An edge picked on the top face bends up, on the bottom face down. The arrow button flips it.');
  },
  onChange(d, key) { if (key === 'edges') d.rebuild(); },
};

const sheetBend = {
  label: 'Fold', icon: ICONS.sheetBend,
  defaults: () => ({ line: null, angle: 90, flip: false, otherSide: false }),
  build(d) {
    d.selField('Fold line (a sketch line on the sheet)', 'line', ['skline'], { single: true, placeholder: 'Select a sketch line…' });
    d.number('Angle', 'angle', { unit: 'deg', flipKey: 'flip' });
    const foam = (displayResult(d.studio.id)?.parts || []).some((p) => p.sheet?.foam);
    foldFields(d, foam);
    d.checkbox('Move the other side', 'otherSide');
    d.note('The line is the middle of the fold. The side joined to the rest of the sheet stays put.');
  },
};

const flatPattern = {
  label: 'Flat pattern', icon: ICONS.flatPattern,
  defaults: () => ({ parts: [] }),
  build(d) {
    d.selField('Sheet parts (empty: all)', 'parts', ['part', 'face', 'edge'], { asPart: true, placeholder: 'All sheet metal parts' });
    d.note('Shows the parts unfolded. Suppress it or move the rollback bar above it to see them folded. Export the cutting template from the part\'s right-click menu.');
  },
};

// ---- flat pattern of a sheet metal / foam board part: a 1:1 drawing with the fold marks, to print or cut
export async function showFlatPattern(st, pid) {
  let svg;
  try {
    const r = await fetch('/api/export', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ features: engineFeatures(st.features), part: pid, format: 'svg', name: partName(st, pid) }) });
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.error || 'No flat pattern'); return; }
    svg = await r.text();
  } catch (e) { toast('Flat pattern failed: ' + e.message); return; }
  const box = el('div', { class: 'flat-preview', html: svg });
  const s = box.querySelector('svg');
  if (s) { s.removeAttribute('width'); s.removeAttribute('height'); }
  const pick = await modal(`Flat pattern: ${partName(st, pid)}`, box, [
    { label: 'Print…', value: 'print' }, { label: 'Export SVG', value: 'svg' }, { label: 'Export DXF', value: 'dxf' }, { label: 'Close', primary: true, value: null }]);
  if (pick === 'svg' || pick === 'dxf') exportPart(st, pid, pick);
  if (pick === 'print') {
    // print at 1:1: the SVG carries its size in mm
    const w = window.open('', '_blank');
    if (!w) { toast('Allow pop-ups to print'); return; }
    w.document.write(`<!DOCTYPE html><title>${partName(st, pid)} flat pattern</title><style>@page{margin:5mm}body{margin:0}</style>${svg}`);
    w.document.close();
    setTimeout(() => { try { w.print(); } catch { /* closed */ } }, 400);
  }
}

export function activate(groma) {
  for (const [type, def] of Object.entries({ sheetBase, sheetFlange, sheetBend, flatPattern })) groma.registerFeatureDialog(type, def);
  groma.addTool('partStudio', { group: [
    ['tool.sheetBase', 'sheetBase', 'Base flange: start a sheet metal or foam board part from a sketch region or a chain of lines'],
    ['tool.sheetFlange', 'sheetFlange', 'Edge flange: bend a new flange up from an edge of the sheet'],
    ['tool.sheetBend', 'sheetBend', 'Fold: bend the sheet along a sketch line'],
    ['tool.flatPattern', 'flatPattern', 'Flat pattern: show sheet parts unfolded (export the template from the part menu)'],
  ] }, { after: 'tool.deleteFace' });
  groma.addTool('partStudio', '|', { after: 'tool.deleteFace' });
  const isSheet = (st, pid, part) => !!part?.sheet;
  groma.addMenuItem('part', { label: 'Flat pattern…', icon: 'flatPattern', when: isSheet, action: (st, pid) => showFlatPattern(st, pid) });
  groma.addMenuItem('part', { label: 'Export flat pattern DXF…', icon: 'export', when: isSheet, action: (st, pid) => exportPart(st, pid, 'dxf') });
  groma.addMenuItem('part', { label: 'Export flat pattern SVG…', icon: 'export', when: isSheet, action: (st, pid) => exportPart(st, pid, 'svg') });
}
