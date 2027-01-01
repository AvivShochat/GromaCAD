// Left panel: Feature list (with rollback bar) + Parts list, or Instances for assemblies.
import { CURVE_FEATURES, activeTab, app, commit, displayResult, partName, planeShown, showSketch, sketchShown, usedSketches, regenStudio, rollbackIndex, tabById } from './state.js';
import { activeDialog, editFeature, startFeature } from './dialogs.js';
import { featureIcon, icons } from './icons.js';
import { contextMenu, el, ico, prompt, toast } from './util.js';
import { exportPart, slicerMenuForAssembly, slicerMenuForPart, startInsert, startTransform } from './actions.js';
import { renderSimPanel } from './simulation.js';
import { isQ, isSuppressed, variablesBefore } from './mathx.js';
import { configNames, configPanel, editInputs, instanceConfig, instanceConfigLabel, isConfigurable, mateValueExpr, suppressWhen } from './configurations.js';
import { applyPattern, deletePattern, duplicateInstance, removeInstances, startPattern } from './asmpattern.js';
import { applyRelations, bakePlacements, canMoveMate, JOINT_TYPES, jointLimits, jointValue, liveJoints, MATE_TYPES, nodeOf, RELATION_TYPES, solveAssembly, startMate, startRelation } from './assembly.js';
import { canEditInPlace, fitBanner, startInPlace } from './fits.js';
import { motionSection, startAnimate } from './motion.js';
import { doneEditing, editItem, isLibraryInstance } from './libitems.js';
import { commentOn } from './comments.js';
import { buildAgain, canBuildAgain } from './rebuildline.js';
import { CORE_TAB_TYPES, MENU_ITEMS, TAB_KINDS, missingPluginName } from './plugins.js';

const panel = () => document.getElementById('leftPanel');
const ui = { defaultOpen: false, filter: '' };

export function renderPanel() {
  const t = activeTab();
  const p = panel();
  p.innerHTML = '';
  if (t.lib) {      // editing a Library model: same tools as a Part Design, with a way back to the library
    p.append(el('div', { class: 'lib-banner' }, el('span', {}, ico('library'), ' Editing ', el('b', {}, t.name)),
      el('button', { class: 'btn primary', onclick: () => { activeDialog()?.cancel(); doneEditing(); } }, 'Done')));
  }
  const gen = t.genOf && tabById(t.genOf);
  if (gen) {        // the parts of a Generative Part: a Part Design of its own, with a way back
    p.append(el('div', { class: 'lib-banner' }, el('span', {}, ico('generative'), ' Parts of ', el('b', {}, gen.name)),
      el('button', { class: 'btn primary', onclick: () => app.switchTab(gen.id) }, 'Done')));
  }
  const kind = TAB_KINDS[t.type];
  if (kind) { kind.panel?.(t, p); return; }
  if (!CORE_TAB_TYPES.includes(t.type)) {     // the plugin that draws this tab is missing: say so, keep its data
    const name = missingPluginName('tab', t.type);
    p.append(el('div', { class: 'plugin-missing' }, el('b', {}, t.name),
      el('p', {}, name ? `This tab needs the ${name} plugin, which is not loaded.` : `This tab (“${t.type}”) needs a plugin that is not installed.`),
      el('p', { class: 'muted' }, 'Its contents are kept in the document. Engine menu › Plugins… lists what is installed.')));
    return;
  }
  if (t.type === 'partStudio') renderStudio(t, p); else if (t.type === 'simulation') renderSimPanel(t, p);
  else renderAssembly(t, p);
}

function renderStudio(st, p) {
  p.append(...fitBanner(st));
  const res = displayResult(st.id) || {};
  const errors = res.errors || {};
  const notes = res.notes || {};
  const rb = rollbackIndex(st);
  const dlg = activeDialog();
  const editingIndex = dlg && dlg.studio === st && !dlg.isNew ? dlg.index : -1;

  const filterBtn = el('button', { class: 'icon-btn', title: 'Filter features', html: icons.filter,
    onclick: () => { ui.showFilter = !ui.showFilter; renderPanel(); } });
  const cfgSec = configPanel(st);
  if (cfgSec) p.append(cfgSec);
  const nFeat = st.features.filter((f) => f.type !== 'configuration').length;
  p.append(el('div', { class: 'panel-head' }, el('span', {}, 'Features', el('span', { class: 'count' }, `(${nFeat})`)),
    el('span', { class: 'head-btns' }, cfgSec ? null : el('button', { class: 'icon-btn', title: 'Configuration: inputs (list, number, checkbox) that drive this Part Design', html: icons.configuration, onclick: () => editInputs(st) }), filterBtn)));
  if (ui.showFilter) {
    const inp = el('input', { type: 'text', placeholder: 'Filter by name or type', value: ui.filter,
      style: { margin: '6px 8px', height: '24px', border: '1px solid var(--border)', padding: '0 6px', userSelect: 'text' },
      oninput: (e) => { ui.filter = e.target.value.toLowerCase(); renderList(); } });
    p.append(inp);
  }
  const list = el('div', { class: 'feature-list' });
  p.append(list);

  const renderList = () => {
    list.innerHTML = '';
    // Default geometry folder
    const used = usedSketches(st, errors);
    list.append(el('div', { class: 'row folder', onclick: () => { ui.defaultOpen = !ui.defaultOpen; renderList(); } },
      el('span', { class: 'twisty', html: icons.caret, style: { transform: ui.defaultOpen ? '' : 'rotate(-90deg)', display: 'inline-flex' } }),
      ico('folder'), el('span', { class: 'name' }, 'Default geometry')));
    if (ui.defaultOpen) {
      list.append(el('div', { class: 'row indent' }, ico('origin'), el('span', { class: 'name' }, 'Origin')));
      for (const name of ['Top', 'Front', 'Right']) {
        const key = 'p|' + name;
        const row = el('div', { class: 'row indent' + (app.selection.some((s) => s.key === key) ? ' selected' : '') },
          ico('plane'), el('span', { class: 'name' }, name),
          eye(!planeShown(st, name, res), () => commit((d) => { const s = tabById(st.id); s.hiddenPlanes = { ...(s.hiddenPlanes || {}), [name]: planeShown(s, name, displayResult(st.id)) }; }, { regen: false })));
        pointing(row, key);
        row.addEventListener('click', (e) => selectRow(e, { kind: 'plane', name, key, label: name + ' plane' }));
        list.append(row);
      }
    }
    st.features.forEach((f, i) => {
      if (i === rb) list.append(rollbackBar(st, list));
      if (f.type === 'configuration') return;   // shown as the Configuration panel above
      if (ui.filter && !(f.name.toLowerCase().includes(ui.filter) || f.type.includes(ui.filter))) return;
      const cls = ['row'];
      if (i >= rb) cls.push('rolled');
      const supp = f.suppressedWhen ? isSuppressed(f, variablesBefore(st.features, i)) : f.suppressed;
      if (supp) cls.push('suppressed');
      if (errors[f.id] && i < rb) cls.push('error');
      if (i === editingIndex) cls.push('editing');
      if (app.selection.some((s) => s.kind === 'feature' && s.id === f.id)) cls.push('selected');
      const row = el('div', { class: cls.join(' '), title: errors[f.id] || notes[f.id] || (f.suppressedWhen ? `Suppressed when ${f.suppressedWhen}` : '') || (f.type === 'import' ? f.label || '' : '') },
        el('span', { class: 'ico', html: errors[f.id] && i < rb ? icons.error : featureIcon(f.type) }),
        el('span', { class: 'name' }, f.name, f.type === 'variable' ? el('span', { class: 'varval' }, ` = ${f.expr}${(() => { const v = variablesBefore(st.features, i + 1)[f.varName]; return v === undefined || String(+v) === String(f.expr).trim() ? '' : ` (${+(+v).toFixed(4)}${isQ(v) ? ' ' + v.units() : ''})`; })()}`) : null),
        f.suppressedWhen ? el('span', { class: 'cfg-when', title: `Suppressed when ${f.suppressedWhen}` }, 'ƒ') : null,
        (app.featureTimes?.[f.id] ?? 0) >= 0.3 && i < rb ? el('span', { class: 'ftime' + (app.featureTimes[f.id] >= 2 ? ' slow' : ''), title: 'Time this feature takes to rebuild' }, `${app.featureTimes[f.id] < 10 ? app.featureTimes[f.id].toFixed(1) : Math.round(app.featureTimes[f.id])} s`) : null,
        f.type === 'sketch' || f.type === 'plane' || CURVE_FEATURES.has(f.type) ? eye(!seen(f, used), () => commit(() => setSeen(st, i, !seen(f, used)), { regen: false })) : null);
      if (f.type === 'sketch' || CURVE_FEATURES.has(f.type)) pointing(row, 'F|' + f.id);
      row.dataset.index = i;
      row.addEventListener('click', (e) => selectRow(e, { kind: 'feature', id: f.id, key: 'F|' + f.id, label: f.name }));
      row.addEventListener('dblclick', () => editFeature(st, i));
      row.addEventListener('contextmenu', (e) => { e.preventDefault(); featureMenu(e, st, i); });
      if (!dlg) row.addEventListener('pointerdown', (e) => dragFeature(e, st, i, row, list));
      list.append(row);
    });
    if (rb >= st.features.length) list.append(rollbackBar(st, list));
    if (!st.features.length && !dlg) list.append(hintButton('sketch', 'Start a sketch', 'Shift+S', () => startFeature('sketch', st)));
  };
  renderList();

  // Parts
  const parts = res.parts || [];
  const sec = el('div', { class: 'parts-section' },
    el('div', { class: 'panel-head' }, el('span', {}, 'Parts', el('span', { class: 'count' }, `(${parts.length})`))));
  const pl = el('div', { class: 'parts-list' });
  for (const part of parts) {
    const hidden = !!st.hidden[part.id];
    const key = 'P|' + part.id;
    const row = el('div', { class: 'row' + (app.selection.some((s) => s.key === key) ? ' selected' : '') },
      ico(part.surface ? 'fillSurface' : part.sheet ? (part.sheet.flat ? 'flatPattern' : 'sheetBase') : 'part'), el('span', { class: 'name' }, partName(st, part.id, res)),
      eye(hidden, () => commit(() => { tabById(st.id).hidden[part.id] = !hidden; }, { regen: false })));
    row.addEventListener('click', (e) => selectRow(e, { kind: 'part', part: part.id, key, label: partName(st, part.id, res) }));
    row.addEventListener('contextmenu', (e) => { e.preventDefault(); partMenu(e, st, part.id); });
    pl.append(row);
  }
  if (!parts.length) pl.append(el('div', { class: 'empty-hint' }, 'No parts yet'));
  sec.append(pl);
  p.append(sec);
  if (parts.length > 1 || (st.joints || []).length) p.append(motionSection(st));
}

const seen = (f, used) => (f.type === 'plane' ? f.visible !== false : sketchShown(f, used));
const setSeen = (st, i, on) => { const f = tabById(st.id).features[i]; if (f.type === 'plane') f.visible = on; else showSketch(f, on); };
// pointing at the row shows what steps aside by itself: a sketch that is used, a plane
let pointedAt = null;
function pointing(row, key) {
  row.addEventListener('mouseenter', () => { pointedAt = row; app.emit('pointed', key); });
  row.addEventListener('mouseleave', () => { pointedAt = null; app.emit('pointed', null); });
}
// a row that was redrawn under the mouse never hears it leave
document.addEventListener('mouseover', () => { if (pointedAt && !pointedAt.isConnected) { pointedAt = null; app.emit('pointed', null); } }, true);

// the first thing to do in an empty list, as a button
const hintButton = (icon, text, kbd, action) => el('button', { class: 'hint-btn', onclick: action }, ico(icon), text, el('span', { class: 'kbd' }, kbd));

function eye(off, toggle) {
  return el('span', { class: 'eye' + (off ? ' off' : ''), title: off ? 'Show' : 'Hide', html: off ? icons.eyeOff : icons.eye,
    onclick: (e) => { e.stopPropagation(); toggle(); } });
}

function selectRow(e, item) {
  if (activeDialog()) {
    // route plane picks etc. to the open dialog
    const d = activeDialog();
    if (['plane', 'part'].includes(item.kind) && d.acceptRef(item)) return;
    if (item.kind === 'feature') {
      const f = d.studio.features.find((x) => x.id === item.id);
      if (f && d.studio.features.indexOf(f) < d.index && d.acceptRef(item)) return;
      if (f?.type === 'plane' && d.acceptRef({ kind: 'plane', datum: f.id, key: 'p|' + f.id, label: f.name })) return;
    }
  }
  if (e.shiftKey || e.ctrlKey) {
    const i = app.selection.findIndex((s) => s.key === item.key);
    if (i >= 0) app.selection.splice(i, 1); else app.selection.push(item);
  } else app.selection = [item];
  app.emit('selection');
}

function rollbackBar(st, list) {
  const bar = el('div', { class: 'rollback', title: 'Rollback bar — drag to roll back the Part Design' });
  bar.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    bar.classList.add('drag');
    const rows = [...list.querySelectorAll('.row[data-index]')];
    let target = rollbackIndex(st);
    const mv = (ev) => {
      target = st.features.length;
      for (const r of rows) {
        const b = r.getBoundingClientRect();
        if (ev.clientY < b.top + b.height / 2) { target = +r.dataset.index; break; }
      }
      const ref = rows.find((r) => +r.dataset.index === target);
      if (ref) list.insertBefore(bar, ref); else list.append(bar);
    };
    const up = () => {
      removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
      bar.classList.remove('drag');
      if (target !== rollbackIndex(st)) commit(() => { tabById(st.id).rollback = target >= st.features.length ? null : target; });
      else renderPanel();
    };
    addEventListener('pointermove', mv); addEventListener('pointerup', up);
  });
  return bar;
}

// ---- reordering features (drag a row, or Move up / Move down)
// A feature can't go above something it uses (a sketch, a plane, a part an earlier feature made), and a feature
// can't go below something that uses it.
function usesFeature(f, other) {
  const js = JSON.stringify(f);
  if (js.includes(`"${other.id}"`) || js.includes(`"${other.id}.`) || js.includes(`|${other.id}|`) || js.includes(`|${other.id}.`)) return true;
  const names = other.type === 'variable' && other.varName ? [other.varName] : other.type === 'configuration' ? configNames(other) : [];
  if (names.length) {   // expressions like "=L/2" use the variable (or configuration input) by name
    const re = new RegExp(`(^|[^A-Za-z0-9_])(${names.map((n) => n.replace(/[^\w]/g, '')).join('|')})([^A-Za-z0-9_]|$)`);
    const exprs = [];
    JSON.stringify(f, (k, v) => { if (typeof v === 'string' && v.trim().startsWith('=')) exprs.push(v); return v; });
    if (f.suppressedWhen) exprs.push(String(f.suppressedWhen));
    if (f.type === 'variable' && f.expr != null) exprs.push(String(f.expr));
    return exprs.some((x) => re.test(x));
  }
  return false;
}

export function moveBlocker(st, from, to) {
  const f = st.features[from];
  if (to < from) {
    for (let k = to; k < from; k++) if (usesFeature(f, st.features[k])) return `${f.name} uses ${st.features[k].name}, so it has to stay below it`;
  } else {
    for (let k = from + 1; k <= to; k++) if (usesFeature(st.features[k], f)) return `${st.features[k].name} uses ${f.name}, so ${f.name} has to stay above it`;
  }
  return null;
}

export function moveFeature(st, from, to) {
  if (to === from || to < 0 || to >= st.features.length) return;
  const why = moveBlocker(st, from, to);
  if (why) { toast(why, 3500); return; }
  commit(() => {
    const s = tabById(st.id);
    const rb = rollbackIndex(s);
    const [f] = s.features.splice(from, 1);
    s.features.splice(to, 0, f);
    // keep the rollback bar under the same features
    if (s.rollback != null) {
      let r = rb;
      if (from < rb && to >= rb) r -= 1;
      else if (from >= rb && to < rb) r += 1;
      s.rollback = r >= s.features.length ? null : r;
    }
  });
}

function dragFeature(e, st, i, row, list) {
  if (e.button !== 0 || e.shiftKey || e.ctrlKey) return;
  const y0 = e.clientY;
  let dragging = false, target = i;
  const line = el('div', { class: 'drop-line' });
  const rows = () => [...list.querySelectorAll('.row[data-index]')];
  const mv = (ev) => {
    if (!dragging) {
      if (Math.abs(ev.clientY - y0) < 6) return;
      dragging = true;
      row.classList.add('dragging');
      document.body.style.cursor = 'grabbing';
    }
    target = st.features.length;
    let before = null;
    for (const r of rows()) {
      const b = r.getBoundingClientRect();
      if (ev.clientY < b.top + b.height / 2) { target = +r.dataset.index; before = r; break; }
    }
    if (before) list.insertBefore(line, before); else list.append(line);
    const to = target > i ? target - 1 : target;
    line.classList.toggle('bad', to !== i && !!moveBlocker(st, i, to));
  };
  const up = () => {
    removeEventListener('pointermove', mv); removeEventListener('pointerup', up);
    document.body.style.cursor = '';
    line.remove();
    row.classList.remove('dragging');
    if (!dragging) return;
    const to = target > i ? target - 1 : target;
    if (to !== i) moveFeature(st, i, to); else renderPanel();
  };
  addEventListener('pointermove', mv); addEventListener('pointerup', up);
}

function featureMenu(e, st, i) {
  const used = usedSketches(st, displayResult(st.id)?.errors);
  const f = st.features[i];
  contextMenu(e.clientX, e.clientY, [
    canBuildAgain(app.results[st.id]?.errors?.[f.id]) ? { label: 'Build again', icon: 'redo', action: () => buildAgain(st) } : null,
    { label: 'Edit…', icon: 'edit', action: () => editFeature(st, i) },
    { label: 'Comment…', icon: 'comment', kbd: 'M', action: () => commentOn({ kind: 'feature', id: f.id, key: 'F|' + f.id, label: f.name }) },
    { label: 'Rename', icon: 'rename', action: async () => {
      const n = await prompt('Rename feature', f.name);
      if (n) commit(() => { tabById(st.id).features[i].name = n; }, { regen: false });
    } },
    f.suppressedWhen ? null : { label: f.suppressed ? 'Unsuppress' : 'Suppress', icon: 'suppress', action: () => commit(() => { tabById(st.id).features[i].suppressed = !f.suppressed; }) },
    { label: f.suppressedWhen ? 'Suppress when… (set)' : 'Suppress when…', icon: 'configuration', action: () => suppressWhen(st, 'feature', f.id) },
    { label: 'Move up', icon: 'caret', disabled: i === 0, action: () => moveFeature(st, i, i - 1) },
    { label: 'Move down', icon: 'caret', disabled: i >= st.features.length - 1, action: () => moveFeature(st, i, i + 1) },
    { label: 'Roll to here', icon: 'rollhere', action: () => commit(() => { tabById(st.id).rollback = i + 1 >= st.features.length ? null : i + 1; }) },
    f.type === 'sketch' ? { label: seen(f, used) ? 'Hide sketch' : 'Show sketch', icon: 'eye', action: () => commit(() => setSeen(st, i, !seen(f, used)), { regen: false }) } : null,
    '-',
    { label: 'Delete', icon: 'trash', kbd: 'Del', action: () => deleteFeatures(st, [f.id]) },
  ]);
}

export function deleteFeatures(st, ids) {
  const used = st.features.filter((f) => !ids.includes(f.id) && JSON.stringify(f).match(new RegExp(ids.join('|'))));
  commit(() => {
    const s = tabById(st.id);
    const rb = rollbackIndex(s);
    const removedBefore = s.features.filter((f, i) => ids.includes(f.id) && i < rb).length;
    s.features = s.features.filter((f) => !ids.includes(f.id));
    if (s.rollback != null) s.rollback = Math.max(0, s.rollback - removedBefore);
  });
  if (used.length) toast(`Features that referenced it now show errors: ${used.map((f) => f.name).join(', ')}`, 3500);
}

// part menu entries from plugins (groma.addMenuItem('part', {label, icon, when(st, pid, part), action(st, pid)}))
function pluginPartItems(st, pid) {
  const part = displayResult(st.id)?.parts?.find((p) => p.id === pid);
  return MENU_ITEMS.part.filter((m) => !m.when || m.when(st, pid, part))
    .map((m) => ({ label: m.label, icon: m.icon, action: () => m.action(st, pid) }));
}

export function partMenu(e, st, pid) {
  const hidden = !!st.hidden[pid];
  const colors = [['Default', null], ['Blue', '#6f9ad8'], ['Red', '#d9706a'], ['Green', '#79b27a'], ['Orange', '#e3a35a'], ['Dark', '#5a6068']];
  contextMenu(e.clientX, e.clientY, [
    { header: partName(st, pid) },
    { label: 'Rename', icon: 'rename', action: async () => {
      const n = await prompt('Rename part', partName(st, pid));
      if (n) commit(() => { tabById(st.id).partNames[pid] = n; }, { regen: false });
    } },
    { label: hidden ? 'Show' : 'Hide', icon: hidden ? 'eye' : 'eyeOff', action: () => commit(() => { tabById(st.id).hidden[pid] = !hidden; }, { regen: false }) },
    { label: 'Hide other parts', icon: 'isolate', action: () => commit(() => {
      const s = tabById(st.id); for (const p of displayResult(st.id)?.parts || []) s.hidden[p.id] = p.id !== pid;
    }, { regen: false }) },
    { label: 'Show all parts', icon: 'eye', action: () => commit(() => { tabById(st.id).hidden = {}; }, { regen: false }) },
    '-',
    ...colors.map(([n, c]) => ({ label: 'Appearance: ' + n, icon: 'color', action: () => commit(() => { tabById(st.id).partColors[pid] = c; }, { regen: false }) })),
    '-',
    { label: 'Comment…', icon: 'comment', kbd: 'M', action: () => commentOn({ kind: 'part', part: pid, key: 'P|' + pid, label: partName(st, pid) }) },
    { label: 'Export STEP…', icon: 'export', action: () => exportPart(st, pid, 'step') },
    { label: 'Export 3MF…', icon: 'export', action: () => exportPart(st, pid, '3mf') },
    { label: 'Export STL…', icon: 'export', action: () => exportPart(st, pid, 'stl') },
    ...pluginPartItems(st, pid),
    ...slicerMenuForPart(st, pid),
  ]);
}

// ------------------------------------------------------------ assembly panel
function renderAssembly(as, p) {
  const cfgSec = configPanel(as);
  if (cfgSec) p.append(cfgSec);
  p.append(el('div', { class: 'panel-head' }, el('span', {}, 'Instances', el('span', { class: 'count' }, `(${as.instances.length})`)),
    cfgSec ? null : el('button', { class: 'icon-btn', title: 'Configuration: inputs of this assembly that pick configurations and suppress instances or mates', html: icons.configuration, onclick: () => editInputs(as) })));
  const list = el('div', { class: 'feature-list' });
  for (const inst of as.instances) {
    const key = 'I|' + inst.id;
    const sub = instanceConfigLabel(inst);
    const driven = [inst.configExpr && `Configuration from the assembly: ${Object.entries(inst.configExpr).map(([k, v]) => `${k} ${v}`).join(', ')}`,
      inst.suppressedWhen && `Suppressed when ${inst.suppressedWhen}`].filter(Boolean).join('\n');
    const row = el('div', { class: 'row' + (inst.suppressed ? ' suppressed' : '') + (app.selection.some((s) => s.key === key) ? ' selected' : ''), title: driven || null },
      ico(isLibraryInstance(inst) ? 'library' : 'part'), el('span', { class: 'name' }, inst.name),
      sub ? el('span', { class: 'lib-sub' }, sub) : null, driven ? el('span', { class: 'cfg-when' }, 'ƒ') : null, inst.fixed ? el('span', { class: 'ico', title: 'Fixed', html: icons.fix }) : null,
      eye(inst.hidden, () => commit(() => { tabById(as.id).instances.find((x) => x.id === inst.id).hidden = !inst.hidden; }, { regen: false })));
    row.addEventListener('click', (e) => selectRow(e, { kind: 'instance', inst: inst.id, key, label: inst.name }));
    row.addEventListener('dblclick', () => startTransform(as, inst.id));
    row.addEventListener('contextmenu', (e) => { e.preventDefault(); instanceMenu(e, as, inst); });
    list.append(row);
    if (inst.whole) for (const j of liveJoints(tabById(inst.studio))) list.append(jointRow(as, inst, j));
  }
  if (!as.instances.length) list.append(hintButton('insert', 'Insert parts', 'I', () => startInsert(as)));
  p.append(list);
  const mates = as.mates || [];
  const ml = el('div', { class: 'parts-list' });
  const shown = app.asmPreview?.id === as.id ? app.asmPreview : as;
  const { failed } = solveAssembly(shown);
  for (const mt of mates) {
    if (mt.pattern) continue;           // shown as one row, the pattern
    const key = 'M|' + mt.id;
    const off = failed.get(mt.id);
    const mDriven = [off != null && `Cannot hold together with the other mates (off by ${off.toPrecision(2)} mm)`, mt.valueExpr && `Value ${mt.valueExpr}`, mt.suppressedWhen && `Suppressed when ${mt.suppressedWhen}`].filter(Boolean).join('\n');
    const row = el('div', { class: 'row' + (mt.suppressed ? ' suppressed' : '') + (off != null ? ' error' : '') + (app.selection.some((s) => s.key === key) ? ' selected' : ''), title: mDriven || null },
      ico(MATE_TYPES[mt.type]?.icon || 'mate'), el('span', { class: 'name' }, mt.name), mt.valueExpr || mt.suppressedWhen ? el('span', { class: 'cfg-when' }, 'ƒ') : null);
    row.addEventListener('click', (e) => selectRow(e, { kind: 'mate', id: mt.id, key, label: mt.name }));
    row.addEventListener('dblclick', () => startMate(as, mt.type, mt));
    row.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      contextMenu(e.clientX, e.clientY, [
        { header: mt.name },
        { label: 'Edit…', icon: 'edit', action: () => startMate(as, mt.type, mt) },
        { label: 'Comment…', icon: 'comment', kbd: 'M', action: () => commentOn({ kind: 'mate', id: mt.id, key, label: mt.name }) },
        mt.suppressedWhen ? null : { label: mt.suppressed ? 'Unsuppress' : 'Suppress', icon: 'suppress', action: () => commit(() => { const a = tabById(as.id); bakePlacements(a); a.mates.find((x) => x.id === mt.id).suppressed = !mt.suppressed; }, { regen: false }) },
        { label: 'Suppress when…', icon: 'configuration', action: () => suppressWhen(as, 'mate', mt.id) },
        canMoveMate(mt) ? { label: 'Value from configuration…', icon: 'variable', action: () => mateValueExpr(as, mt) } : null,
        '-',
        { label: 'Delete', icon: 'trash', action: () => commit(() => {
          const a = tabById(as.id); bakePlacements(a); a.mates = a.mates.filter((x) => x.id !== mt.id);
          if (a.relations) a.relations = a.relations.filter((r) => r.a?.mate !== mt.id && r.b?.mate !== mt.id);
        }, { regen: false }) },
      ]);
    });
    ml.append(row);
  }
  for (const pt of as.patterns || []) {
    const seed = as.instances.find((i) => i.id === pt.seed);
    if (!seed) continue;
    const row = el('div', { class: 'row', title: `${seed.name} × ${pt.count}. Double-click to change` }, ico(pt.type === 'linear' ? 'pattern' : 'circularPattern'), el('span', { class: 'name' }, pt.name));
    row.addEventListener('dblclick', () => startPattern(as, pt.seed, pt));
    row.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      contextMenu(e.clientX, e.clientY, [
        { header: pt.name },
        { label: 'Edit…', icon: 'edit', action: () => startPattern(as, pt.seed, pt) },
        pt.skip?.length ? { label: 'Bring back deleted copies', icon: 'eye', action: () => commit(() => { const a = tabById(as.id); applyPattern(a, { ...pt, skip: [] }); }, { regen: false }) } : null,
        '-',
        { label: 'Delete with its copies', icon: 'trash', action: () => deletePattern(as, pt.id) },
      ]);
    });
    ml.append(row);
  }
  // relations (gear, rack and pinion) between mates, listed after them
  for (const r of as.relations || []) {
    const mn = (w) => mates.find((x) => x.id === r[w]?.mate)?.name;
    const broken = !mn('a') || !mn('b');
    const row = el('div', { class: 'row' + (r.suppressed ? ' suppressed' : ''), title: broken ? 'One of its mates was deleted' : `${mn('a')} drives ${mn('b')}` },
      ico(RELATION_TYPES[r.type]?.icon || 'mate'), el('span', { class: 'name' }, r.name), broken ? el('span', { class: 'cfg-when' }, '!') : null);
    // the follower keeps the value the relation gave it, so nothing jumps when the relation stops
    const keep = (a) => { if (!r.suppressed) a.mates = JSON.parse(JSON.stringify(applyRelations(a, a.mates || []))); };
    const edit = (fn) => commit(() => { const a = tabById(as.id); keep(a); fn(a.relations.find((x) => x.id === r.id)); }, { regen: false });
    row.addEventListener('dblclick', () => startRelation(as, r.type, r));
    row.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      contextMenu(e.clientX, e.clientY, [
        { header: r.name },
        { label: 'Edit…', icon: 'edit', action: () => startRelation(as, r.type, r) },
        { label: r.suppressed ? 'Unsuppress' : 'Suppress', icon: 'suppress', action: () => edit((x) => { x.suppressed = !r.suppressed; }) },
        '-',
        { label: 'Delete', icon: 'trash', action: () => commit(() => { const a = tabById(as.id); keep(a); a.relations = a.relations.filter((x) => x.id !== r.id); }, { regen: false }) },
      ]);
    });
    ml.append(row);
  }
  if (!mates.length) ml.append(el('div', { class: 'empty-hint' }, 'Mate parts together: Fastened (J), Revolute, Slider, and more next to them in the toolbar'));
  p.append(el('div', { class: 'parts-section' },
    el('div', { class: 'panel-head' }, el('span', {}, 'Mates', el('span', { class: 'count' }, `(${mates.filter((m) => !m.pattern).length})`))), ml));
}

// a joint of a whole instance: its value here (drag the part in the viewport, or set it), and a lock
function jointRow(as, inst, j) {
  const st = tabById(inst.studio);
  const unit = JOINT_TYPES[j.type]?.unit;
  const v = jointValue(j, st, inst.joints);
  const locked = !!inst.locked?.[j.id];
  const edit = (fn) => commit(() => fn(tabById(as.id).instances.find((x) => x.id === inst.id)), { regen: false });
  const setValue = async () => {
    const { min, max } = jointLimits(j, st);
    const n = await prompt(`${j.name} (${min ?? '−∞'} … ${max ?? '∞'} ${unit === 'deg' ? '°' : 'mm'})`, String(v));
    const x = parseFloat(n);
    if (Number.isFinite(x)) edit((i) => { i.joints = { ...(i.joints || {}), [j.id]: Math.min(max ?? Infinity, Math.max(min ?? -Infinity, x)) }; });
  };
  const row = el('div', { class: 'row joint-row', title: 'Drag the moving part in the view to turn it, or double-click to type a value' },
    ico(JOINT_TYPES[j.type]?.icon || 'joint'), el('span', { class: 'name' }, j.name),
    el('span', { class: 'lib-sub' }, `${+v.toFixed(unit === 'deg' ? 1 : 2)}${unit === 'deg' ? '°' : ' mm'}`),
    locked ? el('span', { class: 'ico', title: 'Locked', html: icons.fix }) : null,
    el('button', { class: 'icon-btn motion-play', title: 'Animate: move this joint from start to end and back', html: icons.animate,
      onclick: (e) => { e.stopPropagation(); startAnimate(as, `J|${inst.id}|${j.id}`); }, ondblclick: (e) => e.stopPropagation() }));
  row.addEventListener('dblclick', setValue);
  row.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    contextMenu(e.clientX, e.clientY, [
      { header: `${j.name} · ${inst.name}` },
      { label: 'Set value…', icon: 'variable', action: setValue },
      { label: 'Back to home', icon: 'rollhere', action: () => edit((i) => { if (i.joints) delete i.joints[j.id]; }) },
      { label: locked ? 'Unlock' : 'Lock', icon: 'fix', action: () => edit((i) => { i.locked = { ...(i.locked || {}) }; if (locked) delete i.locked[j.id]; else i.locked[j.id] = true; }) },
    ]);
  });
  return row;
}

export function instanceMenu(e, as, inst) {
  contextMenu(e.clientX, e.clientY, [
    { header: inst.name },
    { label: inst.hidden ? 'Show' : 'Hide', icon: 'eye', action: () => commit(() => { tabById(as.id).instances.find((x) => x.id === inst.id).hidden = !inst.hidden; }, { regen: false }) },
    as.instances.some((x) => x.hidden) ? { label: 'Show all', icon: 'eye', action: () => commit(() => { for (const x of tabById(as.id).instances) x.hidden = false; }, { regen: false }) } : null,
    { label: 'Hide others', icon: 'isolate', action: () => commit(() => { for (const x of tabById(as.id).instances) x.hidden = x.id !== inst.id; }, { regen: false }) },
    '-',
    { label: 'Comment…', icon: 'comment', kbd: 'M', action: () => commentOn({ kind: 'instance', inst: inst.id, key: 'I|' + inst.id, label: inst.name }) },
    { label: 'Transform…', icon: 'transform', kbd: 'T', action: () => startTransform(as, inst.id) },
    { label: 'Duplicate', icon: 'insert', action: () => duplicateInstance(as, inst.id) },
    inst.pattern ? null : { label: 'Linear pattern…', icon: 'pattern', action: () => startPattern(as, inst.id) },
    inst.pattern ? null : { label: 'Circular pattern…', icon: 'circularPattern', action: () => startPattern(as, inst.id, null, 'circular') },
    { label: inst.fixed ? 'Unfix' : 'Fix', icon: 'fix', action: () => commit(() => {
      const a = tabById(as.id);
      const x = a.instances.find((i) => i.id === inst.id);
      x.placement = placementOf(a, inst.id);
      x.fixed = !inst.fixed;
    }, { regen: false }) },
    { label: 'Rename', icon: 'rename', action: async () => {
      const n = await prompt('Rename instance', inst.name);
      if (n) commit(() => { tabById(as.id).instances.find((x) => x.id === inst.id).name = n; }, { regen: false });
    } },
    inst.suppressedWhen ? null : { label: inst.suppressed ? 'Unsuppress' : 'Suppress', icon: 'suppress', action: () => commit(() => { tabById(as.id).instances.find((x) => x.id === inst.id).suppressed = !inst.suppressed; }, { regen: false }) },
    { label: 'Suppress when…', icon: 'configuration', action: () => suppressWhen(as, 'instance', inst.id) },
    ...(isLibraryInstance(inst) ? [
      { label: 'Change parameters…', icon: 'variable', action: () => instanceConfig(as, inst) },
      { label: 'Open in Library', icon: 'library', action: () => {
        const base = inst.studio.split('@')[0];
        const lib = app.doc.tabs.find((x) => x.type === 'library' && (x.items || []).some((i) => i.id === base));
        if (!lib) return;
        app.activeTabId = lib.id; app.doc.activeTab = lib.id;
        editItem(lib, lib.items.find((i) => i.id === base));
      } }]
      : [isConfigurable(inst) ? { label: 'Change configuration…', icon: 'configuration', action: () => instanceConfig(as, inst) } : null,
        canEditInPlace(inst) ? { label: 'Edit in place', icon: 'inPlace', action: () => startInPlace(tabById(as.id), inst.id) } : null,
        { label: 'Open in Part Design', icon: 'partStudio', action: () => { app.activeTabId = inst.studio.split('@')[0]; app.emit('tab'); } }]),
    ...(() => {
      const mats = solveAssembly(tabById(as.id)).mats;
      const all = slicerMenuForAssembly(as, mats), one = slicerMenuForAssembly(as, mats, inst.id).filter((m) => m.label.startsWith('Open this'));
      return all.length ? ['-', ...all, ...one] : [];
    })(),
    '-',
    { label: 'Delete', icon: 'trash', action: () => commit(() => {
      removeInstances(tabById(as.id), [inst.id]);          // its mates go with it
    }, { regen: false }) },
  ]);
}

export { regenStudio };

// current solved placement of an instance (so fixing / deleting a mate keeps it where it is)
import { matrixToPlacement } from './assembly.js';
export function placementOf(as, instId) {
  return matrixToPlacement(solveAssembly(as).mats.get(instId));
}
