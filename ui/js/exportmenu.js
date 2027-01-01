// Export / 3D print: the button at the top right. One menu with everything that takes the open model out of GromaCAD.
import { activeTab, app, displayResult, partName, tabById } from './state.js';
import { exportPart, slicerMenuForAssembly, slicerMenuForPart } from './actions.js';
import { solveAssembly } from './assembly.js';
import { openGuide } from './help.js';
import { contextMenu } from './util.js';

const guide = () => ({ label: 'How to 3D print a part…', icon: 'help', action: () => openGuide('print') });

function partItems(st, pid) {
  const slicers = slicerMenuForPart(st, pid);
  return [{ header: `3D print ${partName(st, pid)}` },
    ...(slicers.length ? slicers : [{ label: 'No slicer program found on this computer', icon: 'print', disabled: true }]),
    { label: 'Save as 3MF (for a slicer)…', icon: 'export', action: () => exportPart(st, pid, '3mf') },
    { label: 'Save as STL (for a slicer)…', icon: 'export', action: () => exportPart(st, pid, 'stl') },
    '-', { header: 'For another CAD program' },
    { label: 'Save as STEP…', icon: 'export', action: () => exportPart(st, pid, 'step') },
    '-', guide()];
}

/** r: the rectangle the menu hangs under */
export function openExportMenu(r) {
  const at = (items) => { const m = contextMenu(r.left, r.bottom + 2, items); return m; };
  const t = activeTab();
  // the parts to choose from: [Part Design, part id]
  let parts = [], whole = [];
  const of = (st) => (displayResult(st.id)?.parts || []).filter((p) => !p.surface).map((p) => [st, p.id]);
  if (t.features) parts = of(t);
  else if (t.type === 'simulation') { const st = tabById(t.studio); if (st?.features) parts = of(st); }
  else if (t.type === 'assembly') {
    const seen = new Set();
    for (const i of t.instances) {
      const st = tabById(i.studio);
      for (const [s, pid] of st ? of(st) : []) if ((i.whole || i.part === pid) && !seen.has(`${s.id}|${pid}`)) { seen.add(`${s.id}|${pid}`); parts.push([s, pid]); }
    }
    if (t.instances.length) whole = slicerMenuForAssembly(t, solveAssembly(t).mats);
  }
  const ids = new Set(app.selection.map((s) => s.part).filter(Boolean));
  const picked = parts.filter(([, pid]) => ids.has(pid));
  const use = picked.length ? picked : parts;
  if (!use.length) return at([{ header: 'Nothing to export here yet' }, { label: 'Open a Part Design with a part in it', icon: 'part', disabled: true }, '-', guide()]);
  if (use.length === 1 && !whole.length) return at(partItems(...use[0]));
  return at([...(whole.length ? [{ header: 'The whole assembly' }, ...whole, '-'] : []), { header: 'Which part?' },
    ...use.map(([st, pid]) => ({ label: partName(st, pid), icon: 'part', action: () => setTimeout(() => at(partItems(st, pid))) })), '-', guide()]);
}
