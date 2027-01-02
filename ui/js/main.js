// Groma — app bootstrap and wiring.
import { showPermissions } from './permissions.js';
import { CURVE_FEATURES, planeShown, sketchShown, usedSketches, activeTab, app, commit, displayResult, loadDoc, newDoc, pullExternal, partName, redo, buildOpenTab, neededIds, regenAll, remember, regenStudio, warmActive,
  scheduleSave, setDoc, setLink, setMigrator, studios, tabById, undo } from './state.js';
import './partTools.js';
import { activeDialog, editFeature, FeatureDialog, refFromHit, startFeature, uploadModel } from './dialogs.js';
import './advanced.js';      // registers the advanced feature dialogs
import { deleteFeatures, instanceMenu, partMenu, renderPanel } from './featurePanel.js';
import { acceptPlacing, dimensionRole, enterSketch, exitSketch, fileToSketch, finishPlacing, frameFromRef, migrateSketch, setDatumLookup, sketch, sketchState, sketchTool, toEngineEntities } from './sketch.js';
import { renderToolbar, setSearchExtras, showSKey } from './toolbar.js';
import { openExportMenu } from './exportmenu.js';
import { bindShortcuts } from './shortcuts.js';
import { openHelp, closeHelp, helpOpen, loadIndex } from './help.js';
import { initViewCube } from './viewcube.js';
import { vp } from './viewport.js';
import { scheduleMeasure, vertexNear } from './measure.js';
import { icons } from './icons.js';
import { api, clone, contextMenu, el, ico, modal, prompt, soon, toast, uid } from './util.js';
import { loadSlicers, startInsert, startTransform } from './actions.js';
import { clearFlow } from './flowviz.js';
import { runCheck } from './checks.js';
import { openSurface, surfaceShot } from './surfacecheck.js';
import { startUpdateChecks, verName } from './updates.js';
import { hideWelcome, showWelcome } from './welcome.js';
import { initEngineControls } from './enginectl.js';
import { engineCrashed, engineErrors } from './report.js';
import { exitSection, sectionDialog, sectionFromSpec, sectionOf, startSection, syncSection } from './section.js';
import { adoptSimJobs, setSimView, loadSimCatalog, newSimTab, refreshSimViewport, simAction, simHover } from './simulation.js';
import { followConnectors } from './connectors.js';
import { aroundView, followFits, initFits, startInPlace, stopInPlace } from './fits.js';
import { isAround, renamed } from './fitmath.js';
import { watchMesh } from './meshlive.js';
import { findLooks, forgetLooks, ghostsOf, lookOf, standinsFor, watchBuild } from './standins.js';
import { initRebuildLine } from './rebuildline.js';
import { keepExploded, removeInstances, startExplode, startPattern } from './asmpattern.js';
import { activeMateDialog, assemblyHandlers, bakePlacements, drawConnectors, pickConnector, flatInstances, nodeOf, solveAssembly, startMate, startRelation, studioPoseMats } from './assembly.js';
import { activeJointDialog, animating, startAnimate, startJoint } from './motion.js';
import { answerAsk, initAgentView } from './agentview.js';
import { commentOn, initComments, toggleComments } from './comments.js';
import { sleep } from './ticker.js';
import { agentsAt, agentsInTab, closeProject, goTo, initProjects, nextProject, openProjects, projectRenamed, workingText } from './projects.js';
import { CORE_TAB_TYPES, FILE_DROPS, MENU_ITEMS, PLUGIN_ACTIONS, TAB_KINDS, loadPlugins, setCoreHooks } from './plugins.js';

// ------------------------------------------------------------ mode helpers
const mode = () => (TAB_KINDS[activeTab().type] ? TAB_KINDS[activeTab().type].toolset || activeTab().type
  : !CORE_TAB_TYPES.includes(activeTab().type) ? 'missing'      // a tab whose plugin is not loaded: no tools
  : activeTab().type === 'assembly' ? 'assembly' : activeTab().type === 'simulation' ? (activeTab().kind === 'fluid' ? 'simulationFluid' : 'simulation') : sketch.active ? 'sketch' : 'partStudio');

function refreshToolbar() {
  const active = new Set();
  for (const k of Object.values(TAB_KINDS)) for (const id of k.activeTools?.() || []) active.add(id);   // e.g. the drawing tool in use
  const ss = sketchState();
  if (ss?.tool) active.add('sk.' + (ss.tool === 'dxfPlace' ? 'dxf' : ss.tool));
  if (ss?.construction) active.add('sk.construction');
  if (ss && !ss.constraintsHidden) active.add('sk.toggleConstraints');
  if (ss && !ss.dimensionsHidden) active.add('sk.toggleDimensions');
  const d = activeDialog();
  if (d && !sketch.active) active.add('tool.' + d.f.type);
  renderToolbar(mode(), { active, run: (id) => run(id),
    canUndo: ss ? ss.canUndo : !d && app.undoStack.length > 0, canRedo: ss ? ss.canRedo : !d && app.redoStack.length > 0,
    undoId: ss ? 'sk.undo' : 'undo', redoId: ss ? 'sk.redo' : 'redo' });
}

// ------------------------------------------------------------ viewport sync
// the view fits what is shown after a tab was opened, and again as more of it arrives, until the user takes the camera
let firstFit = true;
let keepCamera = false;      // while a tab is opened that shows the same parts from the same side (Edit in place)
function refreshViewport() {
  const t = activeTab();
  const around = aroundView(t);      // the rest of the assembly, when this part is edited in place
  vp.setAround(around.list);
  const kind = TAB_KINDS[t.type];
  if (kind?.ownsView) { kind.refresh(t); return; }     // a plugin tab with a view of its own (a drawing sheet)
  for (const k of Object.values(TAB_KINDS)) if (k !== kind) k.hide?.();
  syncSection(t, { rebuild: true });
  if (t.type !== 'simulation' && !kind?.simView) { document.getElementById('simLegend')?.remove(); clearFlow(); }
  if (t.type === 'assembly') { vp.setSimResult(null); vp.setSimGlyphs([]); refreshAssembly(t); return; }
  if (vp.handlers === asmHandlers) vp.handlers = null;
  vp.setStandins([]);
  if (t.type === 'simulation') { refreshSimViewport(t); return; }
  if (kind?.simView) { clearFlow(); kind.refresh(t); return; }      // a plugin tab drawn like a simulation (a Generative Part)
  vp.setSimResult(null); vp.setSimGlyphs([]);
  if (TAB_KINDS[t.type]) { TAB_KINDS[t.type].refresh?.(t); return; }     // a plugin's tab kind draws itself
  if (!CORE_TAB_TYPES.includes(t.type)) {                                 // its plugin is missing: an empty view
    vp.setStudio(null, { colors: {}, hidden: {}, sketches: [], datumNames: {} });
    return;
  }
  const res = displayResult(t.id);
  const d = activeDialog();
  const used = usedSketches(t, res?.errors);
  const ents = (f) => (f.sketch ? toEngineEntities(f.sketch) : f.entities || []);
  const sketches = t.features.filter((f) => f.type === 'sketch' || CURVE_FEATURES.has(f.type)).map((f) => ({ id: f.id, name: f.name, entities: CURVE_FEATURES.has(f.type) ? [] : ents(f), visible: sketchShown(f, used), aside: true }));
  if (d && CURVE_FEATURES.has(d.f.type) && !sketches.some((x) => x.id === d.f.id)) sketches.push({ id: d.f.id, name: d.f.name, entities: [], visible: true });
  if (d && d.f.type === 'sketch') {
    const s = sketches.find((x) => x.id === d.f.id);
    const entry = { id: d.f.id, name: d.f.name, entities: sketch.active ? [] : ents(d.f), visible: true };
    if (s) Object.assign(s, entry); else sketches.push(entry);
  }
  const datumNames = {};
  for (const f of t.features) if (f.type === 'plane') datumNames[f.id] = { name: f.name, hidden: f.visible === false };
  const jd = activeJointDialog();
  vp.setStudio(res, { colors: t.partColors, hidden: { ...t.hidden, ...around.elsewhere }, sketches, datumNames,
    matrices: studioPoseMats(jd && jd.st.id === t.id ? jd.previewStudio() : t, res?.parts, jd && jd.st.id === t.id ? jd.previewValues() : null) });
  shownNow = { t, res, used };
  syncShown();
  const look = lookOf(t.id);
  showStandins(t, around.standins);
  if (firstFit && (res || look)) { if (res) firstFit = false; if ((res || look).parts?.length || !t.features.length) vp.fit(false); }
}

// Used sketches and the planes are out of the way (state.js usedSketches, planeShown) until something needs them: the open
// dialog is built from the sketch or asks for a plane, or the row in the feature list is pointed at or selected.
let shownNow = null, pointedRow = null;
function syncShown() {
  const t = activeTab();
  if (!shownNow || shownNow.t.id !== t.id || t.type !== 'partStudio') return;
  const { res, used } = shownNow, d = activeDialog();
  const wanted = new Set([pointedRow, ...app.selection.flatMap((s) => [s.key, s.sketch && 'F|' + s.sketch])]);
  const js = d && d.studio?.id === t.id && used.size ? JSON.stringify(d.f) : '';
  const byId = new Map(t.features.map((f) => [f.id, f]));
  vp.setSketchesVisible((id) => { const f = byId.get(id); return !f || sketchShown(f, used) || d?.f.id === id || wanted.has('F|' + id) || js.includes(`"${id}"`); });
  const ask = !sketch.active && vp.hoverFilter?.includes('plane');
  vp.setPlanesVisible(Object.fromEntries(['Top', 'Front', 'Right'].map((n) => [n,
    planeShown(t, n, res) || (t.hiddenPlanes?.[n] == null && ask) || wanted.has('p|' + n)])));
}

/** what is being built, beside or instead of the model of this Part Design */
function showStandins(t, others = aroundView(t).standins) {
  const show = sketch.active ? [] : [...(lookOf(t.id)?.parts || []), ...ghostsOf(t.id)];
  vp.setStandins([...show.filter((p) => !t.hidden?.[p.instead || p.id]).map((data) => ({ id: data.id, data })), ...others]);
}

let asmHandlers = null;
let inserted = null;         // the assembly that just got new parts: they have to be in view
function refreshAssembly(as) {
  const missing = [...new Set(as.instances.map((i) => i.studio))].filter((sid) => !app.results[sid] && tabById(sid));
  missing.forEach((sid) => regenStudio(tabById(sid), { unchanged: true }));
  const src = app.asmPreview?.id === as.id ? app.asmPreview : as;
  const { mats } = solveAssembly(src);
  app.asmMats = mats;
  vp.setAssembly(flatInstances(src), (inst) => {
    const st = tabById(inst.studio);
    const p = app.results[inst.studio]?.parts?.find((x) => x.id === inst.part);
    return p ? { data: p, color: st?.partColors?.[inst.part] } : null;
  }, mats);
  keepExploded(as);
  vp.setStandins(!missing.length ? [] : src.instances.filter((i) => !i.hidden && !i.suppressed && !app.results[i.studio]).flatMap((i) => standinsFor(i).map((s) => ({ ...s, id: `${i.id}/${s.data?.id}`, m: mats.get(i.id) }))));
  // fit when something shows first and again when everything is there; in between it would only jump about
  if (firstFit && !(missing.length && firstFit === as.id)) { vp.fit(false); firstFit = missing.length && (vp.asm.children.length || vp.standins.children.length) ? as.id : !!missing.length; }
  if (inserted === as.id && !missing.length) { inserted = null; vp.fitIfOutside(); }
  if (!sketch.active) vp.handlers = asmHandlers ||= assemblyHandlers(onPick);
  const md = activeMateDialog();
  if (md) drawConnectors([md.m.a, md.m.b, app.asmHoverConnector], mats);
}

function refreshAll() {
  renderTabs();
  renderPanel();
  refreshToolbar();
  refreshViewport();
  document.getElementById('docName').textContent = app.docName;
  updateSelCount();
}

function updateSelCount() {
  const n = app.selection.length;
  const sc = document.getElementById('selCount');
  sc.hidden = !n;
  sc.textContent = n === 1 ? app.selection[0].label : `${n} items selected`;
  scheduleMeasure();
}

// ------------------------------------------------------------ tabs
const tabIcon = (t) => (TAB_KINDS[t.type] ? icons[TAB_KINDS[t.type].icon] || icons.part : t.type === 'drawing' ? icons.drawing : t.type === 'generative' ? icons.generative : t.type === 'assembly' ? icons.assembly : t.type === 'simulation' ? icons.simulation : icons.partStudio);
const tabIconName = (t) => (TAB_KINDS[t.type] ? TAB_KINDS[t.type].icon || 'part' : t.type === 'drawing' ? 'drawing' : t.type === 'generative' ? 'generative' : t.type === 'assembly' ? 'assembly' : t.type === 'simulation' ? 'simulation' : 'partStudio');
const folders = () => app.doc.folders || [];
const folderOf = (t) => folders().find((f) => f.id === t.folder) || null;
// a Generative Part keeps its parts in a Part Design of its own, which has no chip in the tab bar
const ownedTab = (t) => !!(t.genOf && app.doc.tabs.some((x) => x.id === t.genOf));
const shownTabs = () => app.doc.tabs.filter((t) => !ownedTab(t));
const isActiveChip = (t) => t.id === app.activeTabId || app.doc.tabs.find((x) => x.id === app.activeTabId)?.genOf === t.id;

// tabs can be dragged onto a folder (moves it in), onto a tab (moves it there, into that tab's folder)
// or onto empty bar space (moves it to the end, out of any folder)
let dragTab = null;
function dropTarget(node, onDrop) {
  node.addEventListener('dragover', (e) => { if (!dragTab) return; e.preventDefault(); e.stopPropagation(); node.classList.add('drop'); });
  node.addEventListener('dragleave', () => node.classList.remove('drop'));
  node.addEventListener('drop', (e) => {
    node.classList.remove('drop');
    if (!dragTab) return;
    e.preventDefault(); e.stopPropagation();
    const id = dragTab; dragTab = null;
    onDrop(id);
  });
}

function moveTab(id, { before = null, folder }) {
  if (id === before) return;
  commit((d) => {
    const t = d.tabs.find((x) => x.id === id);
    d.tabs.splice(d.tabs.indexOf(t), 1);
    const i = before ? d.tabs.findIndex((x) => x.id === before) : -1;
    if (i >= 0) d.tabs.splice(i, 0, t); else d.tabs.push(t);
    if (folder) t.folder = folder; else delete t.folder;
    const f = (d.folders || []).find((x) => x.id === folder);
    if (f) f.open = true;
  }, { regen: false });
}

function tabChip(t, inFolder) {
  const tab = el('div', { class: 'tab' + (isActiveChip(t) ? ' active' : '') + (inFolder ? ' infolder' : ''), draggable: 'true' },
    el('span', { html: tabIcon(t), style: { display: 'inline-flex' } }), t.name);
  const as = agentsInTab(t.id);
  if (as.length) tab.append(el('i', { class: 'agentdot', title: workingText(as) }));
  tab.addEventListener('click', () => switchTab(t.id));
  tab.addEventListener('dblclick', () => renameTab(t));
  tab.addEventListener('dragstart', (e) => { dragTab = t.id; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', t.name); });
  tab.addEventListener('dragend', () => { dragTab = null; });
  dropTarget(tab, (id) => moveTab(id, { before: t.id, folder: t.folder }));
  tab.addEventListener('contextmenu', (e) => { e.preventDefault(); e.stopPropagation(); tabMenu(e, t); });
  return tab;
}

function tabMenu(e, t) {
  const cur = folderOf(t);
  contextMenu(e.clientX, e.clientY, [
    { label: 'Rename', icon: 'rename', action: () => renameTab(t) },
    { label: 'Duplicate', icon: 'insert', disabled: t.type !== 'partStudio', action: () => commit((d) => {
      const c = renamed(t); c.id = uid('T'); c.name = t.name + ' (copy)'; d.tabs.splice(d.tabs.indexOf(tabById(t.id)) + 1, 0, c);
    }) },
    '-',
    { header: 'Move to folder' },
    { label: 'New folder…', icon: 'folder', action: async () => {
      const n = await prompt('New folder', nextFolderName());
      if (n) commit((d) => { const f = { id: uid('G'), name: n, open: true }; (d.folders ||= []).push(f); tabById(t.id).folder = f.id; }, { regen: false });
    } },
    ...folders().filter((f) => f.id !== t.folder).map((f) => ({ label: f.name, icon: 'folder', action: () => moveTab(t.id, { before: lastInFolder(f.id, t.id), folder: f.id }) })),
    cur ? { label: `Take out of "${cur.name}"`, icon: 'folder', action: () => commit(() => { delete tabById(t.id).folder; }, { regen: false }) } : null,
    '-',
    { label: 'Delete', icon: 'trash', disabled: shownTabs().length < 2, action: () => commit((d) => {
      d.tabs = d.tabs.filter((x) => x.id !== t.id && x.genOf !== t.id);
      if (app.activeTabId === t.id) app.activeTabId = d.tabs[0].id;
    }) },
  ]);
}

// a tab moved into a folder goes after the folder's last tab, so the folder stays together
function lastInFolder(fid, except) {
  const tabs = app.doc.tabs;
  const idx = tabs.map((x, i) => (x.folder === fid && x.id !== except ? i : -1)).filter((i) => i >= 0);
  return idx.length ? tabs[idx[idx.length - 1] + 1]?.id ?? null : null;
}

function nextFolderName() {
  let n = folders().length + 1;
  while (folders().some((f) => f.name === `Folder ${n}`)) n++;
  return `Folder ${n}`;
}

function folderChip(f, tabs) {
  const hasActive = tabs.some(isActiveChip);
  const active = tabs.find(isActiveChip);
  const chip = el('div', { class: 'tab folder' + (f.open ? ' open' : '') + (hasActive && !f.open ? ' active' : ''), title: `${f.name} (${tabs.length} tab${tabs.length === 1 ? '' : 's'})` },
    el('span', { class: 'caret', html: icons.chevron || '›' }),
    el('span', { html: icons.folder, style: { display: 'inline-flex' } }),
    f.name,
    !f.open && active ? el('span', { class: 'sub' }, '› ' + active.name) : null,
    el('span', { class: 'count' }, String(tabs.length)));
  chip.addEventListener('click', () => {
    if (!tabs.length) { folderMenu(chip.getBoundingClientRect(), f, tabs); return; }
    commit((d) => { const x = d.folders.find((y) => y.id === f.id); x.open = !x.open; }, { regen: false });
  });
  chip.addEventListener('dblclick', (e) => { e.stopPropagation(); renameFolder(f); });
  chip.addEventListener('contextmenu', (e) => { e.preventDefault(); e.stopPropagation(); folderMenu({ left: e.clientX, top: e.clientY }, f, tabs); });
  dropTarget(chip, (id) => moveTab(id, { before: lastInFolder(f.id, id), folder: f.id }));
  return chip;
}

function folderMenu(r, f, tabs) {
  contextMenu(r.left, r.top - 30 * (tabs.length + 5), [
    ...tabs.map((t) => ({ label: t.name, icon: tabIconName(t), action: () => switchTab(t.id) })),
    tabs.length ? '-' : { header: 'Empty folder: drag tabs onto it' },
    { label: f.open ? 'Collapse' : 'Expand', icon: 'folder', disabled: !tabs.length,
      action: () => commit((d) => { const x = d.folders.find((y) => y.id === f.id); x.open = !x.open; }, { regen: false }) },
    { label: 'Rename folder', icon: 'rename', action: () => renameFolder(f) },
    { label: 'Delete folder (keep its tabs)', icon: 'trash', action: () => commit((d) => {
      d.folders = d.folders.filter((x) => x.id !== f.id);
      d.tabs.forEach((t) => { if (t.folder === f.id) delete t.folder; });
    }, { regen: false }) },
  ]);
}

async function renameFolder(f) {
  const n = await prompt('Rename folder', f.name);
  if (n) commit((d) => { d.folders.find((x) => x.id === f.id).name = n; }, { regen: false });
}

function renderTabs() {
  const host = document.getElementById('tabs');
  host.innerHTML = '';
  const fs = folders();
  const done = new Set();
  for (const t of shownTabs()) {
    const f = folderOf(t);
    if (!f) { host.append(tabChip(t, false)); continue; }
    if (done.has(f.id)) continue;
    done.add(f.id);
    const inside = shownTabs().filter((x) => x.folder === f.id);
    const group = el('div', { class: 'tabgroup' + (f.open ? ' open' : '') }, folderChip(f, inside));
    if (f.open) inside.forEach((x) => group.append(tabChip(x, true)));
    host.append(group);
  }
  for (const f of fs) if (!done.has(f.id)) host.append(el('div', { class: 'tabgroup' }, folderChip(f, [])));
  const tail = el('div', { class: 'tabtail' });
  dropTarget(tail, (id) => moveTab(id, { before: null, folder: null }));
  tail.addEventListener('contextmenu', (e) => {
    e.preventDefault();
    contextMenu(e.clientX, e.clientY - 40, [{ label: 'New folder…', icon: 'folder', action: async () => {
      const n = await prompt('New folder', nextFolderName());
      if (n) commit((d) => { (d.folders ||= []).push({ id: uid('G'), name: n, open: true }); }, { regen: false });
    } }]);
  });
  host.append(tail);
  // keep the open tab in view, and show the scroll arrows only when the tabs don't fit
  requestAnimationFrame(() => {
    host.querySelector('.tab.active')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    updateTabArrows();
  });
}

function updateTabArrows() {
  const host = document.getElementById('tabs');
  const L = document.getElementById('tabLeft'), R = document.getElementById('tabRight');
  if (!L || !R) return;
  const over = host.scrollWidth > host.clientWidth + 2;
  L.hidden = !over || host.scrollLeft <= 0;
  R.hidden = !over || host.scrollLeft + host.clientWidth >= host.scrollWidth - 2;
}

function setupTabScroll() {
  const host = document.getElementById('tabs');
  const bar = document.getElementById('tabbar');
  const arrow = (id, txt, dir) => el('button', { id, class: 'tabscroll', title: dir < 0 ? 'Scroll tabs left' : 'Scroll tabs right', hidden: true,
    onclick: () => host.scrollBy({ left: dir * host.clientWidth * 0.7 }) }, txt);
  bar.insertBefore(arrow('tabLeft', '‹', -1), host);
  bar.append(arrow('tabRight', '›', 1));
  // the mouse wheel scrolls the tab bar sideways
  host.addEventListener('wheel', (e) => {
    if (e.ctrlKey) return;
    const d = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY;
    if (!d) return;
    e.preventDefault();
    host.scrollBy({ left: d, behavior: 'auto' });
  }, { passive: false });
  host.addEventListener('scroll', updateTabArrows);
  window.addEventListener('resize', updateTabArrows);
}

async function renameTab(t) {
  const n = await prompt('Rename tab', t.name);
  if (n) commit(() => { tabById(t.id).name = n; }, { regen: false });
}

function switchTab(id, { keepView = false, before = null } = {}) {
  if (id === app.activeTabId && !before) return;
  const cur = tabById(app.activeTabId);
  if (cur?.genOf && id === cur.genOf && activeDialog()) activeDialog().ok();   // back from editing a Generative Part's parts: keep the edit
  activeDialog()?.cancel();
  app.miniDialog?.cancel?.();
  sectionDialog()?.ok();
  before?.();
  app.activeTabId = id;
  app.doc.activeTab = id;
  app.libEdit = null;
  app.selection = [];
  scheduleSave();
  keepCamera = keepView;
  app.emit('tab');
  keepCamera = false;
}

function addTabMenu(e) {
  const r = e.currentTarget.getBoundingClientRect();
  // plugin tab kinds: after the core entry they name (createAfter), else at the end
  const pluginTabs = (after) => Object.entries(TAB_KINDS).filter(([, k]) => k.create && (k.createAfter || null) === after).map(([type, k]) => ({
    label: `Create ${k.label || type}`, icon: k.icon, action: () => {
      commit((d) => {
        const made = k.create(d);                       // a tab, or [tab, ...tabs it owns] (a Generative Part and its parts)
        const [t, ...more] = Array.isArray(made) ? made : [made];
        d.tabs.push(t, ...more); app.activeTabId = t.id;
      }, { regen: !!k.createRegen });
      if (k.afterCreate) { app.emit('tab'); k.afterCreate(activeTab()); }   // e.g. a new drawing asks for its first view
    } }));
  const fromPlugins = [...pluginTabs(null), ...MENU_ITEMS.newTab.map((m) => ({ label: m.label, icon: m.icon, action: m.action }))];
  const extra = Object.values(TAB_KINDS).filter((k) => k.create).length + MENU_ITEMS.newTab.length;
  contextMenu(r.left, r.top - 163 - 27 * extra, [
    { label: 'Create Part Design', icon: 'partStudio', action: () => commit((d) => {
      const n = d.tabs.filter((t) => t.type === 'partStudio').length + 1;
      const t = { id: uid('T'), type: 'partStudio', name: `Part Design ${n}`, features: [], rollback: null, partNames: {}, partColors: {}, hidden: {} };
      d.tabs.push(t); app.activeTabId = t.id;
    }) },
    { label: 'Create Assembly', icon: 'assembly', action: () => commit((d) => {
      const n = d.tabs.filter((t) => t.type === 'assembly').length + 1;
      const t = { id: uid('T'), type: 'assembly', name: `Assembly ${n}`, instances: [], mates: [] };
      d.tabs.push(t); app.activeTabId = t.id;
    }, { regen: false }) },
    ...pluginTabs('assembly'),
    { label: 'Create Simulation', icon: 'simulation', action: () => commit((d) => {
      const t = newSimTab(d);
      d.tabs.push(t); app.activeTabId = t.id;
    }, { regen: false }) },
    ...pluginTabs('simulation'),
    ...fromPlugins,
  ]);
}

// ------------------------------------------------------------ picking & context menus
function onPick(e, hit) {
  if (sectionDialog()) { sectionDialog().acceptPick(hit); return; }
  if (app.simDialog) { app.simDialog.acceptPick(hit); return; }
  const md = activeMateDialog();
  if (md) { if (hit) md.acceptPick(hit); return; }
  const jd = activeJointDialog();
  if (jd) { if (hit && isAround(hit.data.part)) toast('A joint needs parts of this Part Design'); else if (hit) jd.acceptPick(hit); return; }
  const d = activeDialog();
  if (d) { if (hit) d.acceptPick(hit, e); return; }
  if (app.miniDialog) return;
  const t = activeTab();
  const item = hit ? itemOf(hit, t, e) : null;
  // in a Part Design or an assembly every click adds to the selection (a second click on it takes it out,
  // a click on empty space clears it); elsewhere Shift or Ctrl does
  const multi = e.shiftKey || e.ctrlKey || ((t.type === 'partStudio' || t.type === 'assembly') && !!item);
  if (!item) { if (!multi) app.selection = []; }
  else if (multi) {
    const i = app.selection.findIndex((s) => s.key === item.key);
    if (i >= 0) app.selection.splice(i, 1); else app.selection.push(item);
  } else app.selection = [item];
  app.emit('selection');
}

// what a click on something selects (e: the click; an AI agent's selection has none)
function itemOf(hit, t, e = null) {
  let item = null;
  {
    // an edge clicked near one of its ends picks that end (a vertex, for measuring)
    const vx = (t.type === 'partStudio' || t.type === 'assembly') && e && vertexNear(hit, e.clientX, e.clientY);
    const owner = hit.data.inst || hit.data.part;
    const vkey = vx && `v|${owner}|${vx.local.map((v) => v.toFixed(4)).join(',')}`;
    if (t.type === 'simulation') item = tabById(t.studio) ? refFromHit(hit, tabById(t.studio)) : null;
    else if (TAB_KINDS[t.type]?.pickRef) item = TAB_KINDS[t.type].pickRef(hit, t);
    else if (t.type === 'assembly') {
      // a click picks the face, edge or vertex of an instance; things that act on instances still see kind 'instance'
      const id = nodeOf(hit.data.inst), name = t.instances.find((i) => i.id === id)?.name;
      const sk = vx ? 'vertex' : hit.data.kind === 'edge' ? 'edge' : hit.data.kind === 'face' ? 'face' : null;
      item = { kind: 'instance', inst: id, key: sk ? (vx ? vkey : hit.data.key) : 'I|' + id, label: sk ? `${sk[0].toUpperCase() + sk.slice(1)} of ${name}` : name,
        ...(sk ? { sub: { kind: sk } } : {}), ...(vx ? { edgeKey: hit.data.key, local: vx.local } : {}) };
    } else if (vx) item = { kind: 'vertex', part: hit.data.part, key: vkey, edgeKey: hit.data.key, local: vx.local, label: `Vertex of ${partName(t, hit.data.part)}` };
    else item = refFromHit(hit, t);
  }
  return item;
}

function onContext(e, hit) {
  const t = activeTab();
  if (sketch.active) {
    contextMenu(e.clientX, e.clientY, [
      { label: 'Line', icon: 'line', kbd: 'L', action: () => sketchTool('line') },
      { label: 'Corner rectangle', icon: 'rect', kbd: 'R', action: () => sketchTool('rect') },
      { label: 'Circle', icon: 'circle', kbd: 'C', action: () => sketchTool('circle') },
      { label: 'Dimension', icon: 'dimension', kbd: 'D', action: () => sketchTool('dimension') },
      '-',
      { label: 'Fillet', icon: 'skFillet', kbd: 'Shift+F', action: () => sketchTool('fillet') },
      { label: 'Chamfer', icon: 'skChamfer', kbd: 'Shift+C', action: () => sketchTool('chamfer') },
      { label: 'Trim', icon: 'trim', action: () => sketchTool('trim') },
      { label: 'Extend', icon: 'skExtend', action: () => sketchTool('extend') },
      { label: 'Split', icon: 'skSplit', action: () => sketchTool('split') },
      '-',
      dimensionRole() ? { label: dimensionRole() === 'driven' ? 'Make it a driving dimension' : 'Make it a reference dimension', icon: 'dimension', action: () => sketchTool('toggleDriven') } : null,
      { label: 'Toggle construction', icon: 'construction', kbd: 'Q', action: () => sketchTool('construction') },
      { label: 'Delete', icon: 'trash', kbd: 'Del', disabled: !sketch.active.selected.size, action: () => sketchTool('delete') },
      '-',
      { label: 'Comment…', icon: 'comment', kbd: 'M', action: () => commentOn() },
      { label: 'View normal to sketch plane', icon: 'normal', kbd: 'N', action: () => vp.normalTo(sketch.active.frame) },
    ]);
    return;
  }
  if (TAB_KINDS[t.type]?.contextMenu) { TAB_KINDS[t.type].contextMenu(e, hit, t); return; }
  if (t.type === 'simulation') {
    const ref = hit && tabById(t.studio) ? refFromHit(hit, tabById(t.studio)) : null;
    const faces = ref?.kind === 'face' ? (app.selection.some((s) => s.key === ref.key) ? app.selection : [ref]) : app.selection;
    const pick = (type) => () => { app.selection = faces.filter((s) => s.kind === 'face'); simAction('sim.' + type, t); };
    contextMenu(e.clientX, e.clientY, [
      { label: 'Fixed support', icon: 'simFixed', action: pick('fixed') },
      { label: 'Force', icon: 'simForce', action: pick('force') },
      { label: 'Pressure', icon: 'simPressure', action: pick('pressure') },
      '-',
      { label: 'Run simulation', icon: 'simRun', action: () => simAction('sim.run', t) },
      { label: 'Zoom to fit', icon: 'fit', kbd: 'F', action: () => vp.fit() },
    ]);
    return;
  }
  if (t.type === 'assembly') {
    const inst = hit && t.instances.find((i) => i.id === nodeOf(hit.data.inst));
    if (inst) { instanceMenu(e, t, inst); return; }
    contextMenu(e.clientX, e.clientY, [
      { label: 'Insert…', icon: 'insert', kbd: 'I', action: () => startInsert(t) },
      { label: 'Zoom to fit', icon: 'fit', kbd: 'F', action: () => vp.fit() },
      sectionOf(t.id) ? { label: 'Exit section view', icon: 'xs', action: () => exitSection(t) } : { label: 'Section view', icon: 'section', action: () => startSection(t) },
    ]);
    return;
  }
  const items = [];
  const ref = hit ? refFromHit(hit, t) : null;
  const own = ref && !isAround(ref.part);      // not a neighbour around the part that is edited in place: those only lend their shape
  if (ref && (ref.kind === 'plane' || (ref.kind === 'face' && ref.planar))) {
    items.push({ label: 'New sketch', icon: 'sketch', action: () => { app.selection = [ref]; startFeature('sketch', t); } });
  }
  if (ref && (ref.kind === 'region' || (ref.kind === 'face' && ref.planar))) {
    items.push({ label: 'Extrude', icon: 'extrude', action: () => { app.selection = [ref]; startFeature('extrude', t); } });
  }
  if (own && (ref.kind === 'edge' || ref.kind === 'face')) {
    items.push({ label: 'Fillet', icon: 'fillet', action: () => { if (!app.selection.some((s) => s.key === ref.key)) app.selection = [ref]; startFeature('fillet', t); } });
  }
  if (own && ref.kind === 'face' && ref.planar === false) {
    items.push({ label: 'Reverse fillet', icon: 'reverseFillet', action: () => { if (!app.selection.some((s) => s.key === ref.key)) app.selection = [ref]; startFeature('reverseFillet', t); } });
  }
  if (ref?.kind === 'region') {
    const i = t.features.findIndex((f) => f.id === ref.sketch);
    if (i >= 0) items.push({ label: 'Edit sketch', icon: 'edit', action: () => editFeature(t, i) });
  }
  if (own && (ref.kind === 'face' || ref.kind === 'edge')) {
    items.push('-', { header: partName(t, ref.part) });
    items.push({ label: 'Part options…', icon: 'part', action: () => partMenu(e, t, ref.part) });
    items.push({ label: 'Hide part', icon: 'eyeOff', action: () => commit(() => { tabById(t.id).hidden[ref.part] = true; }, { regen: false }) });
  }
  if (ref && (ref.kind === 'plane' || (ref.kind === 'face' && ref.planar))) {
    items.push({ label: 'View normal to', icon: 'normal', kbd: 'N', action: () => vp.normalTo(frameFromRef(ref.kind === 'plane' ? ref.name : ref)) });
    items.push({ label: 'Section view', icon: 'section', action: () => startSection(t, ref) });
  }
  if (ref) items.push({ label: 'Comment…', icon: 'comment', kbd: 'M', action: () => commentOn(ref) });
  if (sectionOf(t.id)) items.push({ label: 'Exit section view', icon: 'xs', action: () => exitSection(t) });
  if (items.length) items.push('-');
  items.push({ label: 'Zoom to fit', icon: 'fit', kbd: 'F', action: () => vp.fit() });
  items.push({ label: 'Show all parts', icon: 'eye', action: () => commit(() => { tabById(t.id).hidden = {}; }, { regen: false }) });
  if (app.selection.length) items.push({ label: 'Clear selection', icon: 'xs', action: () => { app.selection = []; app.emit('selection'); } });
  contextMenu(e.clientX, e.clientY, items);
}

// ------------------------------------------------------------ actions / shortcuts
function run(action, e) {
  if (action.startsWith('tool.')) hideWelcome();
  const t = activeTab();
  const d = activeDialog();
  {   // a plugin tab may take any action first (the drawing sheet takes escape / delete / fit and refuses 3D views)
    const r = TAB_KINDS[t.type]?.handle?.(action, t, e);
    if (r !== undefined) return r;
  }
  if (Object.hasOwn(PLUGIN_ACTIONS, action)) return PLUGIN_ACTIONS[action](t, e);      // groma.addAction
  if (action.startsWith('sk.')) {
    if (!sketch.active) return false;
    sketchTool(action.slice(3));
    return true;
  }
  if (action.startsWith('sim.')) {
    if (t.type !== 'simulation') return false;
    return simAction(action, t);
  }
  {   // a plugin tab's own actions (the Library's lib.*): the tab itself, also while one of its items is being edited
    const pt = app.doc.tabs.find((x) => x.id === app.activeTabId);
    const k = pt && TAB_KINDS[pt.type];
    if (k?.actionPrefix && action.startsWith(k.actionPrefix)) return k.action ? k.action(action, pt, e) : false;
  }
  if (action === 'check.design') {
    if (t.type !== 'partStudio' && t.type !== 'assembly') return false;
    if (d) d.cancel();
    runCheck(t);
    return true;
  }
  if (action === 'check.surface') {
    if (t.type !== 'partStudio') return false;
    if (d) d.cancel();
    openSurface(t);
    return true;
  }
  if (action === 'tool.joint') {
    if (t.type !== 'partStudio') return false;
    if (d) d.cancel();
    startJoint(t);
    return true;
  }
  if (action.startsWith('tool.')) {
    if (t.type !== 'partStudio') return false;
    if (d && d.f.type === 'sketch' && sketch.active) d.ok();
    else if (d) d.cancel();
    startFeature(action.slice(5), t);
    return true;
  }
  if (action === 'view.section') { if (sectionOf(t.id) && !sectionDialog()) exitSection(t); else startSection(t); return true; }
  if (action.startsWith('view.')) { vp.setView(action.slice(5)); return true; }
  if (action.startsWith('rotate.')) {
    const k = 0.2618 / 0.006;
    const [dx, dy] = { left: [-k, 0], right: [k, 0], up: [0, -k], down: [0, k] }[action.slice(7)];
    vp.rotateBy(dx, dy, vp.target.clone());
    return true;
  }
  switch (action) {
    case 'undo': if (d) return false; undo(); return true;
    case 'redo': if (d) return false; redo(); return true;
    case 'fit': vp.fit(); return true;
    case 'normalTo': {
      if (sketch.active) { vp.normalTo(sketch.active.frame); return true; }
      const s = app.selection.find((x) => x.kind === 'plane' || (x.kind === 'face' && x.planar));
      if (s) vp.normalTo(frameFromRef(s.kind === 'plane' ? s.name : s));
      return true;
    }
    case 'escape':
      if (helpOpen()) { closeHelp(); return true; }
      if (sketch.active?.tool) { sketchTool(sketch.active.tool); return true; }
      if (sketch.active?.selected.size) { sketch.active.selected.clear(); sketchTool('__redraw'); return true; }
      if (sketch.active) return true; // Esc never throws away a sketch; use the red X
      if (sectionDialog()) { sectionDialog().cancel(); return true; }
      if (d) { d.cancel(); return true; }
      if (app.miniDialog) { app.miniDialog.cancel(); return true; }
      if (app.simDialog) { app.simDialog.cancel(); return true; }
      app.selection = []; app.emit('selection'); return true;
    case 'accept':
      if (acceptPlacing()) return true;
      if (sketch.active?.placedRef) { sketch.active.placedRef = null; return true; } // Enter right after a reference dimension
      if (sketch.active?.tool === 'spline' && sketch.active.pts.length >= 2) { sketchTool('spline'); return true; } // Enter finishes a spline, like Esc
      if (sectionDialog()) { sectionDialog().ok(); return true; }
      if (d) { d.ok(); return true; }
      if (app.miniDialog) { app.miniDialog.ok(); return true; }
      if (app.simDialog) { app.simDialog.ok(); return true; }
      return false;
    case 'skey': {
      const m = vp.lastMouse || { x: innerWidth / 2, y: innerHeight / 2 };
      showSKey(m.x, m.y, mode(), (id) => run(id));
      return true;
    }
    case 'help': if (helpOpen()) closeHelp(); else openHelp(); return true;
    case 'comments': toggleComments(); return true;
    case 'save': scheduleSave.flush(); toast(app.link ? `Saved to ${fileName(app.link.path)}` : 'Saved'); return true;
    case 'project.saveAs': saveProject(true); return true;
    case 'project.open': openProject(true); return true;
    case 'project.next': return nextProject(1);
    case 'project.previous': return nextProject(-1);
    case 'project.close': if (openProjects().length < 2) return false; closeProject(); return true;
    case 'toggle.planes': {
      const res = displayResult(t.id), names = ['Top', 'Front', 'Right'];
      const show = !names.some((n) => planeShown(t, n, res));
      commit(() => { tabById(t.id).hiddenPlanes = show && !res?.parts?.length ? {} : Object.fromEntries(names.map((n) => [n, !show])); }, { regen: false });
      return true;
    }
    case 'delete': {
      if (d) return false;
      if (t.type === 'assembly') {
        const ids = app.selection.filter((s) => s.kind === 'instance').map((s) => s.inst);
        const mids = app.selection.filter((s) => s.kind === 'mate').map((s) => s.id);
        if (ids.length || mids.length) commit(() => {
          const a = tabById(t.id);
          bakePlacements(a);
          removeInstances(a, ids);
          a.mates = (a.mates || []).filter((mt) => !mids.includes(mt.id));
        }, { regen: false });
      } else {
        const ids = app.selection.filter((s) => s.kind === 'feature').map((s) => s.id);
        if (ids.length) deleteFeatures(t, ids);
      }
      app.selection = []; app.emit('selection');
      return true;
    }
    case 'asm.insert': if (t.type !== 'assembly') return false; startInsert(t); return true;
    case 'asm.pattern': case 'asm.patternCircular':
      if (t.type !== 'assembly') return false;
      startPattern(t, app.selection.find((x) => x.kind === 'instance')?.inst, null, action === 'asm.pattern' ? 'linear' : 'circular'); return true;
    case 'asm.explode': if (t.type !== 'assembly') return false; startExplode(t); return true;
    case 'asm.animate': if (t.type !== 'assembly') return false; startAnimate(t); return true;
    case 'asm.fastened': case 'asm.revolute': case 'asm.slider': case 'asm.cylindrical': case 'asm.pinSlot':
    case 'asm.planar': case 'asm.ball': case 'asm.parallel': case 'asm.screw': case 'asm.tangent':
      if (t.type !== 'assembly') return false;
      startMate(t, action.slice(4)); return true;
    case 'asm.gear': case 'asm.rack':
      if (t.type !== 'assembly') return false;
      startRelation(t, action.slice(4)); return true;
    case 'asm.editInPlace': {
      if (t.type !== 'assembly') return false;
      const s = app.selection.find((x) => x.kind === 'instance');
      if (s) startInPlace(t, s.inst); else toast('Select the part to edit first');
      return true;
    }
    case 'inPlace.done': if (!app.inPlace) return false; stopInPlace(); return true;
    case 'asm.transform': {
      if (t.type !== 'assembly') return false;
      const s = app.selection.find((x) => x.kind === 'instance');
      if (s) startTransform(t, s.inst); else toast('Select an instance first');
      return true;
    }
  }
  return false;
}

function contexts() {
  const m = mode();
  if (m === 'drawing') return ['drawing', 'global'];
  return m === 'sketch' ? ['sketch', 'global'] : m === 'assembly' ? ['assembly', 'global'] : m.startsWith('simulation') ? ['simulation', 'global']
    : Object.values(TAB_KINDS).some((k) => k.toolset === m) ? [m, 'global'] : ['partStudio', 'global'];
}

// ------------------------------------------------------------ top bar
let known = { docs: [], recent: [], asked: false };      // the last list: a busy engine doesn't hold up the menu
async function docMenu(e) {
  const r = e.currentTarget.getBoundingClientRect();
  const fresh = Promise.all([api('/api/docs'), api('/api/project/recent')])
    .then(([docs, recent]) => { known = { docs, recent, asked: true }; return true; }, () => { known.asked = true; return true; });
  const ready = await soon(fresh, false), m = openDocMenu(r, ready);
  if (!ready) fresh.then(() => { if (m.isConnected) openDocMenu(r, true); });
}
function openDocMenu(r, ready) {
  const { docs, recent } = known;
  docs.sort((a, b) => b.modified - a.modified);
  return contextMenu(r.left, r.bottom + 2, [
    { label: 'New document', icon: 'plus', action: () => newDocument(docs) },
    { label: 'Rename document', icon: 'rename', action: () => renameDoc() },
    { label: 'Export / 3D print…', icon: 'print', action: () => setTimeout(showExport) },
    { label: 'Create version…', icon: 'versions', action: () => createVersion() },
    { label: 'Connect an AI agent…', icon: 'sparkle', action: () => showAgentSetup() },
    ...(ON_THIS_COMPUTER ? [{ label: 'AI agent permissions…', icon: 'sparkle', action: () => showPermissions() }] : []),
    { label: 'About GromaCAD…', icon: 'help', action: () => showAbout() },
    '-',
    { header: app.link ? `Project file: ${fileName(app.link.path)}` : 'Project files (.groma)' },
    { label: app.link ? 'Save as another project file…' : 'Save as project file…', icon: 'export', kbd: 'Ctrl+Shift+S', action: () => saveProject(true) },
    { label: 'Open project file…', icon: 'folder', kbd: 'Ctrl+O', action: () => openProject(true) },
    { label: 'Send a copy (export .groma)…', icon: 'export', action: () => saveProject(false) },
    { label: 'Import a copy of a project file…', icon: 'importModel', action: () => openProject(false) },
    { label: 'Export simulation results…', icon: 'export', action: () => exportResults() },
    { label: 'Import simulation results…', icon: 'importModel', action: () => importResults() },
    ...(app.link ? [
      { label: 'Where is it saved?', icon: 'help', action: () => showLink() },
      { label: 'Stop saving to the project file', icon: 'xs', action: () => unlinkProject() }] : []),
    ...recentProjects(recent, docs),
    '-',
    { header: ready || known.asked ? 'Recent documents' : 'Recent documents: loading…' },
    ...docs.slice(0, 12).map((d) => ({ label: d.path ? `${d.name}  ·  ${fileName(d.path)}` : d.name,
      icon: d.path ? 'folder' : 'partStudio', disabled: d.name === app.docName,
      action: () => goTo(d.name) })),
  ]);
}

// Before another project opens: a sketch is kept as it is, any other dialog closes without its changes, as with tabs.
function leaveProject() {
  const d = activeDialog();
  if (d && sketch.active) d.ok(); else d?.cancel();
  app.miniDialog?.cancel?.();
  app.simDialog?.cancel?.();
  sectionDialog()?.ok();
}

// The + after the project tabs: what was open lately, a new one, or a file
async function projectMenu(r) {
  let docs = known.docs;
  const get = api('/api/docs').then((d) => { known.docs = docs = d; return true; }, () => true);
  const show = (ready) => contextMenu(r.left, r.bottom + 2, [
    { label: 'New document', icon: 'plus', action: () => newDocument(docs) },
    { label: 'Open project file…', icon: 'folder', kbd: 'Ctrl+O', action: () => openProject(true) },
    '-',
    { header: ready ? 'Recent documents' : 'Recent documents: loading…' },
    ...docs.sort((a, b) => b.modified - a.modified).filter((d) => !openProjects().includes(d.name)).slice(0, 15).map((d) => ({ label: d.name, icon: 'partStudio', action: () => goTo(d.name) })),
  ]);
  const ready = await soon(get, false), m = show(ready);
  if (!ready) get.then(() => { if (m.isConnected) show(true); });
}
async function newDocument(docs) {
  const n = await askDocName('New document name', 'Untitled document');
  if (!n) return;
  if (docs.some((d) => d.name === n)) { toast(`A document called “${n}” already exists`, 4000); return; }
  leaveProject();
  await scheduleSave.flush();
  setDoc(newDoc(n), n); scheduleSave.flush();
  vp.setView('iso', false); vp.fit(false);      // not where the last project was looked at
}

// ------------------------------------------------------------ project files (.groma)
// A document can be saved as a .groma file anywhere on disk (linked: every later save goes to that file too),
// or exported as a copy to send to another computer. The engine shows the system's own file dialog.
const fileName = (p) => (p || '').split(/[\\/]/).pop();

function recentProjects(recent, docs) {
  const linked = new Set(docs.filter((d) => d.path).map((d) => d.path));
  const rows = recent.filter((r) => r.exists && !linked.has(r.path)).slice(0, 6);
  if (!rows.length) return [];
  return [{ header: 'Recent project files' }, ...rows.map((r) => ({ label: fileName(r.path), icon: 'folder',
    action: () => openProject(true, r.path) }))];
}

function thumbnail() {
  try {
    vp.renderer.render(vp.scene, vp.camera);
    const w = 320, h = Math.max(1, Math.round(w * vp.canvas.height / vp.canvas.width));
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    const g = c.getContext('2d');
    g.fillStyle = '#ffffff'; g.fillRect(0, 0, w, h);
    g.drawImage(vp.canvas, 0, 0, w, h);
    return c.toDataURL('image/png');
  } catch { return null; }
}

// The engine couldn't show a dialog (no display tool on this computer): ask for the path as text.
async function projectCall(path, body, what) {
  for (;;) {
    let r;
    try { r = await api(path, body); } catch (e) {
      if (!/no_dialog/.test(e.message)) { toast(e.message, 5000); return null; }
      const p = await prompt(`${what}: full path of the .groma file`, body.initial || '');
      if (!p) return null;
      body = { ...body, path: p };
      continue;
    }
    return r.cancelled ? null : r;
  }
}

// Simulation results stay out of project files unless the user ticks the box (they can be large, and can be sent
// on their own with Export simulation results). Only asked when the document has stored results.
async function askIncludeResults(link) {
  let have = [];
  try { have = await api(`/api/project/results?name=${encodeURIComponent(app.docName)}`); } catch { /* none */ }
  if (!have.length) return false;
  const cb = el('input', { type: 'checkbox' });
  const mb = (have.reduce((a, r) => a + r.size, 0) / 1048576).toFixed(1);
  const r = await modal(link ? 'Save as project file' : 'Send a copy', el('div', {},
    el('label', { style: { display: 'flex', gap: '8px', alignItems: 'center' } }, cb, 'Include simulation results'),
    el('p', { class: 'muted' }, `${have.map((t) => t.name).join(', ')} (${mb} MB). Left out, the recipient can run the `
      + 'simulations again, or you can send the results separately with Export simulation results.')),
  [{ label: 'Cancel', value: null }, { label: 'Choose file…', primary: true, value: 'ok' }]);
  return r === 'ok' ? cb.checked : null;
}

async function saveProject(link) {
  await scheduleSave.flush();
  const results = await askIncludeResults(link);
  if (results === null) return;
  const r = await projectCall('/api/project/save', { name: app.docName, link, results, thumbnail: thumbnail() },
    link ? 'Save as project file' : 'Send a copy');
  if (!r) return;
  if (link) app.link = { path: r.path, exists: true, pending: false, error: null };
  app.emit('link', app.link);
  const miss = r.missing?.length ? ` (${r.missing.length} referenced file${r.missing.length > 1 ? 's were' : ' was'} missing and left out)` : '';
  toast(link ? `Saved to ${r.path}. Changes now save there too${miss}` : `Copy saved to ${r.path}${miss}`, 5000);
}

async function openProject(link, path) {
  await scheduleSave.flush();
  const r = await projectCall('/api/project/open', path ? { path, link } : { link }, link ? 'Open project file' : 'Import a copy');
  if (!r) return;
  if (r.name === app.docName) await loadDoc(r.name);
  else await goTo(r.name);
  if (r.warnings?.length) {
    modal(`Opened “${r.name}”`, el('div', {}, el('p', {}, link ? `Changes save back to ${r.path}.` : 'This is a copy in your documents; the file is not changed.'),
      el('ul', {}, r.warnings.map((w) => el('li', {}, w)))));
  } else toast(link ? `Opened ${fileName(r.path)}. Changes save back to it` : `Imported a copy of ${fileName(r.path)}`, 4000);
}

async function exportResults() {
  await scheduleSave.flush();
  let have = [];
  try { have = await api(`/api/project/results?name=${encodeURIComponent(app.docName)}`); } catch { /* none */ }
  if (!have.length) { toast('This document has no simulation results yet. Run a simulation first', 4000); return; }
  const r = await projectCall('/api/project/results/export', { name: app.docName }, 'Export simulation results');
  if (r) toast(`Saved the results of ${r.tabs.map((t) => t.name).join(', ')} to ${r.path}`, 5000);
}

async function importResults(force = false, path = null) {
  await scheduleSave.flush();
  const body = { name: app.docName, force };
  if (path) body.path = path;
  const r = await projectCall('/api/project/results/import', body, 'Import simulation results');
  if (!r) return;
  if (r.mismatch) {
    const go = await modal('Import simulation results', el('p', {}, `${r.message} Import them into the simulation tabs of `
      + `“${app.docName}” that have the same ids anyway?`), [{ label: 'Cancel', value: null }, { label: 'Import', primary: true, value: 'ok' }]);
    if (go === 'ok') await importResults(true, r.path || path);
    return;
  }
  await loadDoc(app.docName);
  refreshAll();
  const msg = `Imported results for ${r.tabs.join(', ')}`;
  if (r.warnings?.length) modal('Simulation results imported', el('div', {}, el('p', {}, msg), el('ul', {}, r.warnings.map((w) => el('li', {}, w)))));
  else toast(msg, 4000);
}

function showLink() {
  const l = app.link;
  if (!l) return;
  modal('Project file', el('div', {},
    el('p', {}, 'This document is saved to:'), el('pre', { style: { whiteSpace: 'pre-wrap', userSelect: 'text' } }, l.path),
    el('p', { class: 'muted' }, 'Every change is written to this file a moment after it is made. Send the file to another computer and open it there with Open project file.'),
    l.exists ? '' : el('p', { class: 'sim-warn' }, 'The file is not there any more; the next change writes it again.'),
    l.notice ? el('p', { class: 'sim-warn' }, l.notice.message) : '',
    l.error ? el('p', { class: 'sim-warn' }, l.error) : ''));
}

async function unlinkProject() {
  await scheduleSave.flush();
  try { await api(`/api/project/unlink?name=${encodeURIComponent(app.docName)}`, {}); } catch (e) { toast(e.message); return; }
  const p = app.link?.path;
  app.link = null;
  app.emit('link', null);
  toast(`No longer saving to ${fileName(p)}. The file keeps its last version`, 4000);
}

function paintSaveState(s) {
  const st = document.getElementById('saveState');
  if (s) st.dataset.s = s;
  s = st.dataset.s;
  const l = app.link?.path ? app.link : null;
  // after a conflict the changes went to a copy beside the original: say so, and name that file
  st.title = l ? (l.notice ? `${l.notice.message}\n\n${l.path}` : l.path) : 'Saved in GromaCAD’s documents folder';
  st.textContent = s === 'saving' ? 'Saving…' : s === 'error' ? 'Save failed' : l?.error ? 'Project file not saved'
    : l?.notice ? `Saved to conflict copy ${fileName(l.path)}` : l ? `Saved to ${fileName(l.path)}` : 'All changes saved';
}
let lastLinkError = null;

// About + licenses: the app's own license, the open-source programs it uses, and trademark notices
function showAbout() {
  const td = (c, cls) => el('td', { class: cls || '', style: { padding: '3px 10px 3px 0', verticalAlign: 'top' } }, c);
  const row = (name, ver, lic, use) => el('tr', {}, td(el('b', {}, name)), td(ver), td(lic), td(use, 'muted'));
  // the version that is running, from this computer's engine: needs no internet
  const version = el('p', { class: 'about-version' }, 'Version …');
  api('/api/status').then((st) => { version.textContent = st.app ? `Version ${verName(st.app).replace(/^v/, '')}` : 'Development copy (no version number)'; })
    .catch(() => { version.textContent = "Version unknown: GromaCAD's engine isn't answering"; });
  const body = el('div', { style: { maxWidth: '620px' } },
    version,
    el('p', {}, el('b', {}, 'GromaCAD'), ' (Groma), made by Aviv Shochat, is free, open-source parametric CAD software, licensed under the GNU General Public License v3.0 or later, with one added term: programs built from its code must credit GromaCAD (LICENSE-TERMS.md). The designs you make with it are yours. Copyright © 2026 Aviv Shochat and contributors. It comes with no warranty.'),
    el('p', {}, el('b', {}, 'Early software:'), ' expect bugs and changes between versions. Keep backups of your designs, and do not rely on simulation results for safety-critical work.'),
    el('div', { class: 'sim-sec' }, 'Open-source software it uses'),
    el('table', { style: { borderCollapse: 'collapse', fontSize: '12px' } },
      row('FreeCAD', '1.1.4', 'LGPL-2.1-or-later', 'Geometry engine (with Open CASCADE Technology and the libraries FreeCAD bundles)'),
      row('Gmsh', '4.15.0', 'GPL-2.0-or-later', 'Meshing for structural simulation, run as a separate program'),
      row('CalculiX', '2.22', 'GPL-2.0', 'Structural solver, run as a separate program'),
      row('OpenFOAM', 'v2606', 'GPL-3.0-or-later', 'Fluid solver, run as a separate program'),
      row('three.js', 'r187', 'MIT', '3D viewport')),
    el('p', { class: 'muted' }, 'Full license texts are in the licenses folder of your GromaCAD install, with THIRD_PARTY_NOTICES.md and SOURCES.md (where to get the source code of each program).'),
    el('div', { class: 'sim-sec' }, 'Trademarks'),
    el('p', { class: 'muted' }, 'GromaCAD is an independent project. It is not affiliated with, endorsed by, or sponsored by PTC Inc., Onshape, Dassault Systèmes, Autodesk or any other CAD vendor. All trademarks belong to their owners.'),
    el('p', { class: 'muted' }, 'This offering is not approved or endorsed by OpenCFD Limited, producer and distributor of the OpenFOAM software via www.openfoam.com, and owner of the OPENFOAM® and OpenCFD® trade marks.'));
  modal('About GromaCAD', body);
}

// A window on another computer (server mode): AI apps there connect over the network with the access code. The
// "Add" buttons of the local dialog would change the AI apps of the server computer, so this window shows its own steps.
const ON_THIS_COMPUTER = ['127.0.0.1', 'localhost', '[::1]', '::1'].includes(location.hostname);

async function showRemoteAgentSetup() {
  let r;
  try { r = await api('/api/remote'); } catch (e) { toast(e.message); return; }
  const url = `${location.origin}/mcp`;
  const code = r.code || '<access code>';
  const block = (name, where, text) => {
    const btn = el('button', { class: 'btn', onclick: () => {
      if (navigator.clipboard) navigator.clipboard.writeText(text);
      else { const ta = el('textarea', {}, text); document.body.append(ta); ta.select(); document.execCommand('copy'); ta.remove(); }
      btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = 'Copy'; }, 1200);
    } }, 'Copy');
    return el('div', { class: 'agent-client' }, el('div', { class: 'ac-head' }, el('b', {}, name), el('span', {}, where), btn), el('pre', {}, text));
  };
  const tls = location.protocol === 'https:' && r.ca;
  const env = { GROMA_URL: location.origin, GROMA_ACCESS_CODE: code };
  if (tls) env.GROMA_CA = '<full path of the downloaded GromaCAD .crt file>';
  const desktop = JSON.stringify({ mcpServers: { groma: { command: 'python3', args: ['<full path of the downloaded groma_mcp.py>'], env } } }, null, 2);
  const cc = `claude mcp add groma ${Object.entries(env).map(([k, v]) => `-e ${k}="${v}"`).join(' ')} -- python3 "<full path of groma_mcp.py>"`;
  const codex = `codex mcp add groma ${Object.entries(env).map(([k, v]) => `--env ${k}="${v}"`).join(' ')} -- python3 "<full path of groma_mcp.py>"`;
  const body = el('div', { class: 'agent-setup' },
    el('p', {}, 'This window runs GromaCAD from another computer. An AI app on this computer can use it too: it connects over the network with the access code, and everything it makes shows up live here.'),
    el('div', { class: 'sim-sec' }, '1. Download'),
    el('p', {}, el('a', { href: '/api/agent/bridge', download: 'groma_mcp.py' }, 'groma_mcp.py'), ' (the connector; it needs Python 3 on this computer, and on Windows write ', el('code', {}, 'python'), ' instead of ', el('code', {}, 'python3'), ')',
      tls ? [' and ', el('a', { href: r.ca }, 'the server’s certificate'), ' (a .crt file)'] : '', '. Put them in a folder that stays, not Downloads.'),
    el('div', { class: 'sim-sec' }, '2. Add it to your AI app, with the real file paths'),
    block('Claude Code', 'Run in a terminal on this computer', cc),
    block('ChatGPT desktop app and Codex', 'Run in a terminal on this computer (they share this setting), then restart the app', codex),
    block('Claude Desktop', 'Settings › Developer › Edit Config (claude_desktop_config.json), then quit and reopen Claude', desktop),
    el('details', { class: 'sim-adv' }, el('summary', {}, 'Apps that take an MCP address directly'),
      el('p', { class: 'muted' }, tls ? 'They must trust the server’s certificate (installed in this computer’s system or in the app).' : ''),
      block('By address', 'MCP server URL and header', `URL:    ${url}\nHeader: Authorization: Bearer ${code}`)),
    el('p', { class: 'muted' }, 'Anyone with the access code can change your documents: keep it to yourself. Docs for the AI: ',
      el('a', { href: '/llms-full.txt', target: '_blank' }, 'llms-full.txt'), ' (agents calling the HTTP API send the same Authorization header).'));
  modal('Connect an AI agent', body);
}

// Server mode only: each agent can get its own key, shown once, and removable on its own without signing the
// others (or the browser) out. The add/remove endpoints are local-only, so this lives in the on-this-computer
// dialog. Returns a container that fills itself in; empty when server mode is off.
function agentKeysSection() {
  const wrap = el('div', { class: 'agent-keys' });
  (async () => {
    let r;
    try { r = await api('/api/remote'); } catch { return; }
    if (!r.enabled) return;
    const list = el('div', { class: 'ai-apps' });
    const paint = (agents) => {
      list.innerHTML = '';
      if (!agents.length) list.append(el('p', { class: 'muted' }, 'No agent keys yet.'));
      for (const ag of agents) {
        const rm = el('button', { class: 'btn', onclick: async () => {
          rm.disabled = true;
          try { const x = await api('/api/remote/agent/remove', { id: ag.id }); paint(x.agents); toast(`Removed ${ag.name}`); }
          catch (e) { toast(e.message); rm.disabled = false; }
        } }, 'Remove');
        list.append(el('div', { class: 'ai-app' }, el('b', {}, ag.name), el('span', { class: 'muted' }, ag.added || ''), rm));
      }
    };
    const add = el('button', { class: 'btn primary', onclick: async () => {
      const name = await prompt('Name this agent, so you can tell its key apart', 'AI agent');
      if (name === null) return;
      try {
        const k = await api('/api/remote/agent/add', { name });
        await modal(`Key for ${k.name}`, el('div', {},
          el('p', {}, 'This key is shown once. Give it to this agent as its access code (the Authorization Bearer value / GROMA_ACCESS_CODE).'),
          el('pre', {}, k.key),
          el('p', { class: 'muted' }, 'Remove it here any time to cut off just this agent.')), [{ label: 'Done', primary: true }]);
        const r2 = await api('/api/remote'); paint(r2.agents || []);
      } catch (e) { toast(e.message); }
    } }, 'Add an agent key');
    wrap.append(el('div', { class: 'sim-sec' }, 'Give an agent its own key'), list, add,
      el('p', { class: 'muted' }, 'The main access code still works. A per-agent key can be removed on its own, without signing the others out.'));
    paint(r.agents || []);
  })();
  return wrap;
}

async function showAgentSetup() {
  if (!ON_THIS_COMPUTER) return showRemoteAgentSetup();
  let s, cl;
  try { [s, cl] = await Promise.all([api('/api/agent/setup'), api('/api/agent/clients')]); } catch (e) { toast(e.message); return; }
  const body = el('div', { class: 'agent-setup' },
    el('p', {}, 'Claude, ChatGPT, Codex, Cursor, Gemini, Grok and other AI tools can build and edit models here. Everything they make is a normal, editable feature that shows up live in this window (Ctrl+Z undoes each step).'));
  // one click: Groma writes itself into the AI app's MCP settings
  const list = el('div', { class: 'ai-apps' });
  const paint = (clients) => {
    list.innerHTML = '';
    for (const c of clients) {
      const status = c.added ? el('span', { class: 'ok' }, '✓ Added') : c.installed ? el('span', { class: 'muted' }, 'Not added yet') : el('span', { class: 'muted' }, 'Not found on this PC');
      const btn = !c.installed ? el('span') : el('button', { class: 'btn' + (c.added ? '' : ' primary'), onclick: async () => {
        btn.disabled = true;
        try {
          const r = await api(`/api/agent/install?client=${c.id}`, {});
          paint(r.clients);
          const me = r.clients.find((x) => x.id === c.id);
          if (me?.error) toast(me.error);
          else toast(c.id === 'claude' ? 'Added. Quit Claude completely (tray icon › Quit) and open it again.'
            : c.id === 'codex' ? 'Added. Restart the ChatGPT app, or start a new Codex session, then ask it to build something in Groma.' : `Added to ${c.name}. Restart it to load Groma.`);
        } catch (e) { toast(e.message); btn.disabled = false; }
      } }, c.added ? 'Add again' : 'Add');
      list.append(el('div', { class: 'ai-app' }, el('b', {}, c.name), status, btn,
        c.error ? el('div', { class: 'sim-warn' }, c.error) : ''));
    }
  };
  paint(cl.clients);
  body.append(el('div', { class: 'sim-sec' }, 'Add Groma to an AI app'), list,
    el('p', { class: 'muted' }, 'Groma adds itself to the app’s MCP server list (your other settings are kept, and a backup is made). Then restart that app: for Claude, quit it from the tray icon and open it again.'));
  // Claude extension: the other way into Claude Desktop
  body.append(el('div', { class: 'agent-client' }, el('div', { class: 'ac-head' }, el('b', {}, 'Claude Desktop extension'),
    el('span', {}, 'If Groma doesn’t show up in Claude after adding it: download this, then in Claude open Settings › Extensions (or Settings › Desktop app › Manage extensions) › Advanced settings › Install Extension… and pick the file.'),
    el('a', { class: 'btn', href: '/api/agent/claude-extension', download: 'GromaCAD.mcpb' }, 'Download'))));
  // anything else: copy a config, or connect by address
  const more = el('details', { class: 'sim-adv' }, el('summary', {}, 'Other AI tools (copy a config)'));
  more.append(el('div', { class: 'agent-client' }, el('div', { class: 'ac-head' }, el('b', {}, 'By address'), el('span', {}, 'Any app that takes an MCP server URL, while Groma is running')), el('pre', {}, cl.url)));
  for (const c of s.clients) {
    const pre = el('pre', {}, c.text);
    const btn = el('button', { class: 'btn', onclick: () => { navigator.clipboard?.writeText(c.text); btn.textContent = 'Copied'; setTimeout(() => { btn.textContent = 'Copy'; }, 1200); } }, 'Copy');
    more.append(el('div', { class: 'agent-client' }, el('div', { class: 'ac-head' }, el('b', {}, c.name), el('span', {}, c.where), btn), pre));
  }
  body.append(more, el('p', { class: 'muted' }, 'Docs for the AI: ', el('a', { href: '/llms-full.txt', target: '_blank' }, 'llms-full.txt'),
    ' · Tools: ', el('a', { href: '/api/agent/tools', target: '_blank' }, '/api/agent/tools')));
  body.append(el('div', { class: 'sim-sec' }, 'What AI agents may do'),
    el('p', {}, 'GromaCAD asks you when a new app connects, and you choose which changes it asks about. ', el('button', { class: 'btn', onclick: () => showPermissions() }, 'AI agent permissions…')));
  body.append(agentKeysSection());
  modal('Connect an AI agent', body);
}

// Document names: letters, digits, spaces, - and _ ; not starting with _ (the app keeps those for its own files
// in the documents folder). Asks again with the reason until the name works or the user cancels.
function docNameProblem(n) {
  if (n.startsWith('_')) return `A document name can't start with “_” (GromaCAD keeps those names for its own files).`;
  if (!/^[\w\- ]{1,80}$/.test(n)) return 'A document name can only have letters, digits, spaces, - and _ (up to 80 characters).';
  return null;
}

async function askDocName(title, value) {
  for (;;) {
    const n = await prompt(title, value);
    if (!n) return null;
    const why = docNameProblem(n);
    if (!why) return n;
    await modal('Choose another name', el('p', {}, why));
    value = n.replace(/^[_\s]+/, '') || 'Untitled document';
  }
}

async function renameDoc() {
  const n = await askDocName('Rename document', app.docName);
  if (!n || n === app.docName) return;
  try { await renameTo(n); } catch (err) { toast(err.message); }
}

async function renameTo(n) {
  await scheduleSave.flush?.();
  await api(`/api/rename?from=${encodeURIComponent(app.docName)}&to=${encodeURIComponent(n)}`, {});
  projectRenamed(app.docName, n);
  app.docName = n; app.doc.name = n;
  remember(n);
  scheduleSave();
  refreshAll();
}

async function createVersion() {
  const n = await prompt('Version name', `V${(app.doc.versions?.length || 0) + 1}`);
  if (!n) return;
  const snap = clone(app.doc);
  delete snap.versions; delete snap.comments;       // comments stay as they are when a version is restored
  commit((d) => { (d.versions ||= []).push({ id: uid('V'), name: n, time: Date.now(), snapshot: snap }); }, { regen: false });
  toast(`Version "${n}" created`);
  if (versionsOpen()) renderVersions();
}

const versionsOpen = () => { const rp = document.getElementById('rightPanel'); return !rp.hidden && rp.dataset.panel === 'versions'; };
function toggleVersions() {
  const rp = document.getElementById('rightPanel');
  rp.hidden = versionsOpen();
  rp.dataset.panel = 'versions';
  if (!rp.hidden) renderVersions();
  vp.resize();
}

function renderVersions() {
  const rp = document.getElementById('rightPanel');
  rp.innerHTML = '';
  rp.append(el('div', { class: 'panel-head' }, el('span', {}, 'Versions and history'),
    el('button', { class: 'icon-btn', title: 'Close', html: icons.xs, onclick: toggleVersions })));
  rp.append(el('div', { style: { padding: '8px 12px' } }, el('button', { class: 'btn primary', onclick: createVersion }, 'Create version')));
  rp.append(el('div', { class: 'ver-item' }, el('div', {}, el('b', {}, 'Main'), ' — current workspace'), el('div', { class: 't' }, 'Autosaved')));
  for (const v of [...(app.doc.versions || [])].reverse()) {
    rp.append(el('div', { class: 'ver-item' },
      el('div', {}, ico('versions'), ' ', el('b', {}, v.name)),
      el('div', { class: 't' }, new Date(v.time).toLocaleString()),
      el('div', { class: 'acts' },
        el('a', { onclick: async () => {
          const r = await modal('Restore version', el('div', {}, `Replace the current workspace with "${v.name}"? You can undo this.`),
            [{ label: 'Cancel', value: null }, { label: 'Restore', primary: true, value: 'ok' }]);
          if (r !== 'ok') return;
          commit((d) => { const { versions, comments } = d; Object.assign(d, clone(v.snapshot), { versions }); if (comments) d.comments = comments; else delete d.comments; app.activeTabId = d.tabs[0].id; });
        } }, 'Restore'),
        el('a', { onclick: () => commit((d) => { d.versions = d.versions.filter((x) => x.id !== v.id); }, { regen: false }) }, 'Delete'))));
  }
}

// Full screen toggle in the top bar: the whole page fills the screen (handy in a browser on another computer
// or a tablet; the app window on this computer has it too). Hidden where the browser can't do it.
function setupFullscreen() {
  const b = document.getElementById('fullscreenBtn');
  const root = document.documentElement;
  const current = () => document.fullscreenElement || document.webkitFullscreenElement;
  const enter = root.requestFullscreen || root.webkitRequestFullscreen;
  const exit = document.exitFullscreen || document.webkitExitFullscreen;
  if (!enter || !exit) return;
  const kb = navigator.keyboard;   // Keyboard Lock: only in secure contexts (this computer, or HTTPS) on Chrome / Edge
  let locked = false;
  let byButton = false;
  const show = () => {
    const on = !!current();
    b.innerHTML = on ? icons.exitFullscreen : icons.fullscreen;
    b.title = on ? (locked ? 'Exit full screen (or hold Esc)' : 'Exit full screen (Esc)') : 'Full screen';
    if (!on) {
      if (locked) kb.unlock();
      // Without Keyboard Lock the browser takes Esc to leave full screen and the app never sees the key. The person
      // meant Esc for the app too, so stop the sketch tool in use (a spline finishes) as Esc would have.
      else if (!byButton && sketch.active?.tool) sketchTool(sketch.active.tool);
      locked = false;
      byButton = false;
    }
  };
  b.hidden = false;
  b.addEventListener('click', async () => {
    try {
      if (current()) { byButton = true; await exit.call(document); return; }
      await enter.call(root);
      if (kb?.lock) {
        try { await kb.lock(['Escape']); locked = true; } catch { locked = false; }
      }
      show();
      toast(locked ? 'Full screen: Esc works in the app. Hold Esc to leave full screen.'
        : 'Full screen: Esc leaves full screen here (it also stops the sketch tool). F11 keeps Esc for the app.', 4500);
    } catch { /* the browser refused full screen */ }
  });
  document.addEventListener('fullscreenchange', show);
  document.addEventListener('webkitfullscreenchange', show);
  show();
}

const showExport = () => openExportMenu(document.getElementById('exportBtn').getBoundingClientRect());

// what the tool search finds besides the toolbar
function searchExtras() {
  const t = activeTab(), model = !sketch.active && (t.type === 'partStudio' || t.type === 'assembly');
  const say = (text) => toast(text, 5000);
  return [
    ...(model ? [
      { name: 'Export STL or 3MF', help: 'Save a part for a 3D printer, or open it in a slicer', words: '3d print printing slicer save download', icon: 'print', action: showExport },
      { name: 'Export STEP', help: 'Save a part for another CAD program', words: 'save download', icon: 'export', action: showExport },
      { name: 'Section view', help: 'Cut the model open to look inside; nothing is changed', words: 'cut cross inside slice', icon: 'section', action: () => run('view.section') },
      { name: 'Measure', help: 'Select edges, faces or corners: their sizes show at the bottom right', words: 'size length distance angle volume weight mass ruler', icon: 'dimension', action: () => say('Click an edge, face or corner to see its size. Shift+click a second one for the distance between them') },
    ] : []),
    ...(t.type === 'partStudio' && !sketch.active ? [{ name: 'Show or hide planes', help: 'Top, Front and Right', words: 'datum', icon: 'plane', kbd: 'Y', action: () => run('toggle.planes') }] : []),
    { name: 'Zoom to fit', help: 'See everything', words: 'view center centre lost find', icon: 'fit', kbd: 'F', action: () => run('fit') },
    { name: 'Comments', help: 'Say what should change, for your AI to do', words: 'note ai', icon: 'comment', kbd: 'M', action: () => run('comments') },
    { name: 'Help', help: 'Guides, live demos and shortcuts', words: 'guide how manual tutorial', icon: 'help', kbd: '?', action: () => run('help') },
  ];
}

// The example on the start card: a bracket with its assembly, drawing and strength test (ui/examples/bracket.json)
async function openExample() {
  const name = 'Example: bracket';
  if ((await api('/api/docs')).some((d) => d.name === name)) { await goTo(name); return; }
  const r = await fetch('examples/bracket.json');
  if (!r.ok) throw new Error('The example is missing from this copy of GromaCAD');
  const doc = await r.json();
  leaveProject();
  await scheduleSave.flush();
  setDoc({ ...doc, name }, name); scheduleSave.flush();
  remember(name);
  vp.setView('iso', false); vp.fit(false);
}

function setupTopbar() {
  const btn = (id, icon) => { document.getElementById(id).innerHTML = icons[icon]; };
  btn('docMenuBtn', 'menu'); btn('helpBtn', 'help'); btn('addTabBtn', 'plus'); btn('tabListBtn', 'list');
  document.getElementById('viewMenuBtn').innerHTML = icons.caret;
  document.getElementById('exportBtn').innerHTML = icons.print + '<span>Export<span class="more"> / 3D print</span></span>';
  document.getElementById('exportBtn').addEventListener('click', showExport);
  setSearchExtras(searchExtras);
  document.getElementById('versionsBtn').innerHTML = icons.versions + '<span>Versions</span>';
  document.getElementById('docMenuBtn').addEventListener('click', docMenu);
  document.getElementById('helpBtn').addEventListener('click', () => (helpOpen() ? closeHelp() : openHelp()));
  document.getElementById('versionsBtn').addEventListener('click', toggleVersions);
  setupFullscreen();
  document.getElementById('addTabBtn').addEventListener('click', addTabMenu);
  setupTabScroll();
  document.getElementById('tabListBtn').addEventListener('click', (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const loose = shownTabs().filter((t) => !folderOf(t));
    const item = (t, pad) => ({ label: (pad ? '\u2003' : '') + t.name, icon: tabIconName(t), action: () => switchTab(t.id) });
    const items = [...loose.map((t) => item(t, false))];
    for (const f of folders()) {
      items.push('-', { header: f.name }, ...shownTabs().filter((t) => t.folder === f.id).map((t) => item(t, true)));
    }
    items.push('-', { label: 'New folder…', icon: 'folder', action: async () => {
      const n = await prompt('New folder', nextFolderName());
      if (n) commit((d) => { (d.folders ||= []).push({ id: uid('G'), name: n, open: true }); }, { regen: false });
    } });
    contextMenu(r.left, r.top - 28 * items.length - 10, items);
  });
  document.getElementById('viewMenuBtn').addEventListener('click', (e) => {
    const r = e.currentTarget.getBoundingClientRect();
    contextMenu(r.right - 190, r.bottom + 2, [
      ...[['front', 'Front', 'Shift+1'], ['back', 'Back', 'Shift+2'], ['left', 'Left', 'Shift+3'], ['right', 'Right', 'Shift+4'],
        ['top', 'Top', 'Shift+5'], ['bottom', 'Bottom', 'Shift+6'], ['iso', 'Isometric', 'Shift+7']]
        .map(([v, l, k]) => ({ label: l, kbd: k, action: () => vp.setView(v) })),
      '-',
      { label: 'Zoom to fit', icon: 'fit', kbd: 'F', action: () => vp.fit() },
      ...(['partStudio', 'assembly'].includes(activeTab().type) ? ['-',
        { label: sectionOf(activeTab().id) ? 'Edit section view' : 'Section view', icon: 'section', action: () => startSection(activeTab()) },
        ...(sectionOf(activeTab().id) ? [{ label: 'Exit section view', icon: 'xs', action: () => exitSection(activeTab()) }] : [])] : []),
    ]);
  });
}

function setEnginePill(msg) {
  const p = document.getElementById('engineStatus');
  const b = document.getElementById('banner');
  p.className = 'engine-pill';
  b.hidden = true;
  if (app.engine === 'freecad') { p.classList.add('ok'); p.textContent = 'FreeCAD engine' + (app.engineVersion ? ' ' + app.engineVersion : ''); }
  else if (app.engine === 'mock') {
    p.classList.add('mock'); p.textContent = 'Preview engine';
    b.className = ''; b.hidden = false;
    b.textContent = 'Running without FreeCAD: shapes are approximate, and Remove, Fillet and Chamfer are disabled.';
  } else if (app.engine === 'down') {
    p.classList.add('down'); p.textContent = 'Engine offline';
    b.className = 'err'; b.hidden = false;
    // the browser's own words for it (Failed to fetch) say nothing to anyone
    const why = msg && !/fetch|network|load failed|abort/i.test(msg) ? ` (${msg})` : '';
    b.textContent = `GromaCAD's engine isn't answering${why}. Trying again by itself. If this stays, close GromaCAD and start it again.`;
  }
}

// ------------------------------------------------------------ boot
async function boot() {
  setMigrator(migrateSketch);
  setDatumLookup((id) => {
    for (const st of studios()) {
      const p = (displayResult(st.id)?.planes || []).find((x) => x.id === id);
      if (p) return p.frame;
    }
    return null;
  });
  vp.init();
  initViewCube();
  initFits();
  setupTopbar();
  vp.onPick = onPick;
  vp.onContext = onContext;
  bindShortcuts(contexts, run);
  setCoreHooks({ renderPanel, refreshToolbar, refreshViewport, refreshAll });

  app.on('doc', () => { followConnectors(); followFits(); refreshAll(); });
  app.on('tab', () => { firstFit = !keepCamera; buildOpenTab(); warmActive(); refreshAll(); findLooks(); });
  for (const e of ['pointerdown', 'wheel']) document.getElementById('viewport').addEventListener(e, () => { firstFit = false; }, { capture: true, passive: true });
  app.on('newdoc', forgetLooks);
  app.viewNow = () => ({ q: vp.camera.quaternion.toArray(), t: vp.target.toArray(), h: vp.viewHeight / vp.camera.zoom });
  app.on('view:back', (v) => {
    firstFit = false;
    vp.target.fromArray(v.t);
    vp.camera.zoom = vp.viewHeight / v.h;
    vp.camera.updateProjectionMatrix();
    vp.placeCamera(vp.camera.quaternion.clone().fromArray(v.q));
  });
  app.on('agents', renderTabs);
  app.on('ghost', (id) => {
    const t = activeTab();
    if (id !== t.id || t.type !== 'partStudio') return;
    showStandins(t);
    if (!ghosted && ghostsOf(id).length && !displayResult(id)?.parts?.length) vp.fit(false);     // the first thing in an empty Part Design
    ghosted = ghostsOf(id).length > 0;
  });
  app.on('look', (id) => { if (id === activeTab().id) refreshViewport(); else { shownArrived = true; asmSoon(); } });
  app.on('pointed', (key) => { pointedRow = key; syncShown(); });
  app.on('asks', syncShown);
  app.on('selection', () => { renderPanel(); syncShown(); vp.applyHighlight(); updateSelCount(); });
  initRebuildLine();
  app.watchBuild = watchBuild;
  app.watchMesh = watchMesh;
  const backChip = document.getElementById('backChip');
  app.on('background', (n) => { backChip.hidden = !n; backChip.textContent = `Preparing ${n} other tab${n === 1 ? '' : 's'}`; });
  // while a big assembly opens, its Part Designs arrive one after another: redraw a few times a second, not for each
  // (and those built in the background for other tabs change nothing on screen)
  let asmTimer = 0, asmDrawn = 0, shownArrived = false;
  // (less often where a redraw takes long: at most about a sixth of the time goes into it)
  let redrawMs = 0;
  const asmSoon = () => {
    if (asmTimer) return;
    asmTimer = setTimeout(() => {
      asmTimer = 0;
      followConnectors();          // parts were rebuilt: mates stay on their faces and edges
      followFits();                // and so does what is fitted to them
      const t0 = performance.now();
      if (shownArrived) {
        refreshViewport(); renderPanel(); scheduleMeasure();
        redrawMs = performance.now() - t0;
        // with the frame it causes: on a weak graphics card that is most of it
        requestAnimationFrame(() => setTimeout(() => { redrawMs = performance.now() - t0; asmDrawn = performance.now(); }));
      }
      shownArrived = false;
      asmDrawn = performance.now();
    }, performance.now() - asmDrawn > 600 + 6 * redrawMs ? 20 : Math.min(2000, 300 + 5 * (redrawMs + (vp.frameMs || 0))));
  };
  app.on('results', (id) => {
    const t = activeTab();
    if (id !== t.id && tabById(id)?.features && t.studio !== id) {
      if (neededIds().has(id) || TAB_KINDS[t.type]?.refreshOn?.includes('results')) shownArrived = true;
      asmSoon();
      return;
    }
    if (tabById(id)?.type !== 'assembly') { followConnectors(); followFits(); }
    if (id === t.id || t.type === 'assembly' || TAB_KINDS[t.type]?.refreshOn?.includes('results') || (t.type === 'simulation' && t.studio === id)) { refreshViewport(); renderPanel(); scheduleMeasure(); }
  });
  app.on('libchange', () => { renderPanel(); refreshViewport(); refreshToolbar(); });
  app.on('simjob', () => { if (activeTab().type === 'simulation' || TAB_KINDS[activeTab().type]?.refreshOn?.includes('simjob')) { renderPanel(); refreshViewport(); refreshToolbar(); } });
  vp.canvas.addEventListener('mousemove', (e) => { if (activeTab().type === 'simulation') simHover(e.clientX, e.clientY); else TAB_KINDS[activeTab().type]?.hover?.(e.clientX, e.clientY, activeTab()); });
  app.on('dialog', () => { renderPanel(); refreshToolbar(); refreshViewport(); });
  app.on('engine', setEnginePill);
  app.on('save', paintSaveState);
  app.on('link', (l) => {
    if (l?.unlinked) {             // the project file became a newer format: the document stopped saving to it
      app.link = null;
      modal('No longer saving to the project file', el('p', {}, l.unlinked));
    }
    paintSaveState();
    const msg = l?.error || l?.notice?.message || null;
    if (msg && msg !== lastLinkError) toast(msg, 8000);
    lastLinkError = msg;
  });
  app.on('inserted', (id) => { inserted = id; if (activeTab().id === id) refreshViewport(); });
  app.on('sketch:plane', (d) => enterSketch(d));
  app.on('sketch:exit', () => exitSketch());
  app.on('sketch:finish', () => finishPlacing());
  app.on('sketch:enter', refreshToolbar);
  app.on('sketch:exit:done', () => { refreshToolbar(); refreshViewport(); });
  app.on('sketch:tool', refreshToolbar);
  app.on('asm:hover', (hit) => {
    const md = activeMateDialog();
    if (!md) return;
    const c = pickConnector(md.m, hit);
    app.asmHoverConnector = c ? { ...c, hover: true } : null;
    drawConnectors([md.m.a, md.m.b, app.asmHoverConnector], app.asmMats || new Map());
  });

  const opening = (text) => { const e = document.getElementById('splashNow'); if (e) e.textContent = text; };
  opening('Looking for the engine');
  try {
    const st = await api('/api/status');
    app.engine = st.engine; app.engineVersion = st.version;
    if (st.build) app.slots = st.build;
    if (st.crashed && !app.background) engineCrashed(st.boot);
  } catch { app.engine = 'down'; }
  setEnginePill();
  if (!app.background) startUpdateChecks();
  loadIndex();
  opening('Loading plugins');
  await loadPlugins();          // before the document opens: plugin features and tabs show from the first paint

  let docs = [];
  try { docs = await api('/api/docs'); } catch { /* ignore */ }
  const wanted = app.background && new URLSearchParams(location.search).get('doc');
  const last = wanted || (localStorage.getItem('groma.lastDoc') ?? localStorage.getItem('strata.lastDoc'));
  initProjects({ leave: leaveProject, home: () => { vp.setView('iso', false); vp.fit(false); }, rename: renameDoc, recent: projectMenu, switchTab, nameNode: document.getElementById('docName') }, docs.map((d) => d.name));
  const pick = docs.find((d) => d.name === last) || docs.sort((a, b) => b.modified - a.modified)[0];
  if (pick) {
    opening(`Opening ${pick.name}`);
    try { await loadDoc(pick.name); } catch { setDoc(newDoc(), 'Untitled document'); }
  } else {
    setDoc(newDoc(), 'Untitled document');
    scheduleSave();
  }
  if (!app.background) showWelcome(docs.length, { run, openProject, openExample });
  // the opening screen stays long enough to read, counted from when the window opened
  setTimeout(() => document.getElementById('splash')?.classList.add('done'), document.documentElement.classList.contains('reopened') ? 0 : Math.max(0, 1500 - performance.now()));
  loadSlicers();
  loadSimCatalog().then(() => { if (activeTab().type === 'simulation') renderPanel(); });
  app.switchTab = switchTab;
  window.groma = { app, vp, run, sketch, idle: () => performance.now() - askedAt }; // handy for debugging in the console
  blockBrowserChrome();
  initEngineControls();
  // Live sync with AI agents (also the heartbeat: the engine stops itself when nothing talks to it)
  app.isEditing = () => !!activeDialog() || !!sketchState();
  app.on('external', (here) => { if (here) toast('Updated by an AI agent — Ctrl+Z to undo'); });
  initAgentView({ switchTab, run, mode, contexts, onPick, itemOf, rename: renameTo, toggleVersions, freeCamera: () => { firstFit = false; } });
  initComments({ freeCamera: () => { firstFit = false; } });
  for (const e of ['pointerdown', 'keydown', 'wheel']) addEventListener(e, () => { touched = performance.now(); }, { capture: true, passive: true });
  addEventListener('pagehide', () => navigator.sendBeacon?.('/api/ui/answer', new Blob([JSON.stringify({ closed: app.clientId })], { type: 'application/json' })));
  pollLoop();
}

// once a second; for a few seconds after an AI agent asked this window for something much more often, so that its next
// request doesn't wait. The ticks go on in a minimized or covered window (ticker.js).
let touched = 0, askedAt = app.background ? performance.now() : -1e9;
async function pollLoop() {
  for (;;) {
    await pollEngine();
    await sleep(performance.now() - askedAt < 6000 ? 120 : 1000);
  }
}

let ghosted = false;
let polling = false;
async function pollEngine() {
  if (polling || !app.doc) return;
  polling = true;
  const asked = app.docName;
  try {
    const r = await api(`/api/ui/poll?client=${app.clientId}&doc=${encodeURIComponent(app.docName)}&agent=1&tab=${encodeURIComponent(activeTab()?.id || '')}&idle=${((performance.now() - touched) / 1000).toFixed(1)}${document.hidden ? '&hidden=1' : ''}${app.background ? '&background=1' : `&projects=${encodeURIComponent(openProjects().slice(0, 40).join('|'))}${app.following ? `&follows=${app.following.id}` : ''}`}`);
    if (r.ask) askedAt = performance.now();
    if (!app.background) await agentsAt(r.agents || []);
    const same = asked === app.docName;       // not when another project was opened meanwhile: this is about the old one
    if (same && 'link' in r) setLink(r.link);
    if (r.open_project) {          // a .groma file was double-clicked on the desktop
      polling = false;
      await openProject(true, r.open_project);
      return;
    }
    if (same && r.rev > app.rev && r.writer !== app.clientId && !app.isEditing()) await pullExternal();
    if (r.boot) {   // the engine restarted with new code: reload the window too (once nothing is being edited)
      app.engineBoot ||= r.boot;
      if (r.boot !== app.engineBoot && !r.ask && !app.isEditing()) {
        await scheduleSave.flush?.();
        location.reload();
        return;
      }
    }
    if (!app.background) engineErrors(r.errors, r.last_error, r.boot);
    if (same && r.sims) {
      adoptSimJobs(r.sims);
      for (const [tid, jid] of Object.entries(r.sims)) TAB_KINDS[tabById(tid)?.type]?.adoptJob?.(tid, jid);   // a plugin tab's running job
    }
    if (r.ask) answerAsk(r.ask).finally(() => { askedAt = performance.now(); });       // polls go on meanwhile
    if (r.shot) { askedAt = performance.now(); await answerShot(r.shot); }
  } catch { /* engine restarting */ }
  polling = false;
}

// Screenshot for an agent: render the requested view, read the canvas, put the camera back.
async function answerShot(req) {
  const body = { id: req.id };
  try {
    if ((req.doc && req.doc !== app.docName) || (req.tab && req.tab !== activeTab().id && req.tab !== app.activeTabId)) {   // the agent asked to look at another tab
      body.elsewhere = true;          // the user's window stays where it is (agentview.js)
      throw new Error('another tab is open');
    }
    if (req.simView && activeTab().type === 'simulation') { setSimView(req.simView); app.emit('simjob'); await sleep(400); }
    const st = activeTab();
    if (st.type === 'partStudio' && !app.results[st.id]) await regenStudio(st);
    body.shows = `“${st.name}” in “${app.docName}”`;
    const unpaint = req.surface ? await surfaceShot(st, req.surface) : null;       // first, it can take long and the view must not move meanwhile
    const saved = { q: vp.camera.quaternion.clone(), t: vp.target.clone(), h: vp.viewHeight, z: vp.camera.zoom, sec: vp.section };
    if (req.view && req.view !== 'current') { vp.setView(req.view, false); vp.fit(false); }
    if (req.section) vp.setSection(req.section === 'off' ? null : sectionFromSpec(req.section, st));   // only for this picture
    try { vp.renderer.render(vp.scene, vp.camera); } finally { if (req.section) vp.setSection(saved.sec); }
    vp.updateLabels?.();
    const c2 = document.createElement('canvas');
    c2.width = vp.canvas.width; c2.height = vp.canvas.height;
    const g2 = c2.getContext('2d');
    g2.fillStyle = '#ffffff'; g2.fillRect(0, 0, c2.width, c2.height);
    g2.drawImage(vp.canvas, 0, 0);
    body.png = c2.toDataURL('image/png');
    unpaint?.();
    vp.target.copy(saved.t); vp.viewHeight = saved.h; vp.camera.zoom = saved.z;
    vp.camera.updateProjectionMatrix();
    vp.placeCamera(saved.q);
    vp.requestRender();
  } catch (e) { body.error = String(e.message || e); }
  await api('/api/ui/shot', body);
}

boot();

// Groma runs in a Chrome/Edge app window: hide the browser's own right-click menu and page shortcuts so it
// behaves like a desktop app. Text fields keep their menu (cut / copy / paste), and so does selected text.
function blockBrowserChrome() {
  const editable = (t) => t && (t.closest?.('input, textarea, [contenteditable=""], [contenteditable="true"]'));
  document.addEventListener('contextmenu', (e) => {
    if (editable(e.target)) return;
    const sel = window.getSelection?.();
    if (sel && !sel.isCollapsed && sel.toString().trim()) return;
    e.preventDefault();
  });
  window.addEventListener('keydown', (e) => {
    const k = e.key.toLowerCase(), ctrl = e.ctrlKey || e.metaKey;
    const browserKeys = (ctrl && ['p', 'r', 'f', 'g', 'h', 'j', 'u', 's', 'n', 't', 'w', 'o', '=', '+', '-', '0'].includes(k) && !editable(e.target))
      || k === 'f5' || k === 'f3' || k === 'f7' || (e.altKey && (k === 'arrowleft' || k === 'arrowright'));
    if (browserKeys) e.preventDefault();
  }, true);
  // Ctrl + wheel / pinch would zoom the whole page instead of the model
  window.addEventListener('wheel', (e) => { if (e.ctrlKey) e.preventDefault(); }, { passive: false });
  // dropping a file on the window must not navigate away from Groma
  window.addEventListener('dragover', (e) => e.preventDefault());
  window.addEventListener('drop', (e) => {
    if (!e.defaultPrevented) e.preventDefault();
    if ([...(e.dataTransfer?.files || [])].some((f) => fileToSketch(f) || dxfDropped(f))) return;     // a drawing or a picture to trace
    for (const f of e.dataTransfer?.files || []) {
      const ext = (/\.([a-z0-9]+)$/i.exec(f.name) || [])[1]?.toLowerCase();
      if (FILE_DROPS.some((h) => h.exts.includes(ext) && h.drop(activeTab(), f) !== false)) return;
    }
    const file = [...(e.dataTransfer?.files || [])].find((f) => /\.(step|stp|iges|igs|brep|brp|stl|obj|3mf|ply|off|amf)$/i.test(f.name));
    if (file) importDropped(file);
  });
}

// a DXF dropped on a Part Design starts a sketch for it, on the Top plane unless the user picks another one
function dxfDropped(file) {
  if (!/\.(dxf|dwg)$/i.test(file.name)) return false;
  const t = activeTab();
  if (t?.type !== 'partStudio') { toast('Open a Part Design to import a drawing into a sketch'); return true; }
  activeDialog()?.cancel();
  hideWelcome();
  startFeature('sketch', t, { plane: 'Top' });
  fileToSketch(file);
  toast('The drawing goes on the Top plane. Pick another plane in the dialog if you like', 5000);
  return true;
}

// a model file dropped on the window becomes an Import feature in the open Part Design
async function importDropped(file) {
  const t = activeTab();
  if (TAB_KINDS[t?.type]?.dropFile) {     // a plugin tab takes the file (the Library adds it as an item)
    try { toast(await TAB_KINDS[t.type].dropFile(t, file, uploadModel) || `Added ${file.name}`); } catch (err) { toast('Could not import: ' + err.message, 5000); }
    return;
  }
  if (!t || t.type !== 'partStudio') { toast(TAB_KINDS.library ? 'Open a Part Design or a Library to import a 3D model' : 'Open a Part Design to import a 3D model'); return; }
  const d = activeDialog();
  if (d) { if (d.f.type === 'sketch' && sketch.active) d.ok(); else d.cancel(); }
  try {
    const up = await uploadModel(file);
    startFeature('import', t, { file: up.file, label: up.name, name: up.name.replace(/\.[^.]+$/, '') });
    toast(`Imported ${up.name}. Set units and placement, then press the check`);
  } catch (err) { toast('Could not import: ' + err.message, 5000); }
}
