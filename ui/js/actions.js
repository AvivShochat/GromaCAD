// Assembly dialogs (Insert, Transform) and part export.
import { activeTab, app, baseId, commit, configuredId, displayResult, engineFeatures, partName, studios, tabById } from './state.js';
import { clone, el, ico, modal, parseAngle, parseLength, toast, uid } from './util.js';
import { icons } from './icons.js';
import { flatInstances, liveJoints, nodeOf } from './assembly.js';

export async function exportPart(st, pid, format) {
  try {
    const r = await fetch('/api/export', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ features: engineFeatures(st.features), part: pid, format, name: partName(st, pid) }) });
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.error || 'Export failed'); return; }
    const blob = await r.blob();
    const ext = { step: 'step', stl: 'stl', dxf: 'dxf', svg: 'svg' }[format] || 'stl';
    const a = el('a', { href: URL.createObjectURL(blob), download: `${partName(st, pid)}${format === 'dxf' || format === 'svg' ? ' flat' : ''}.${ext}` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { toast('Export failed: ' + e.message); }
}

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

// ---- slicers: export STL and open it in an installed slicer (Bambu Studio, Orca, Prusa, Cura...)
let slicerList = null;
export async function loadSlicers() {
  try { slicerList = await fetch('/api/slicers').then((r) => r.json()); } catch { slicerList = []; }
  return slicerList;
}

async function sendToSlicer(slicer, items) {
  toast(`Opening in ${slicer.name}…`, 4000);
  try {
    const r = await fetch('/api/slicer/open', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slicer: slicer.id, items }) });
    const j = await r.json();
    if (!r.ok) toast(j.error || 'Could not open the slicer');
  } catch (e) { toast('Could not open the slicer: ' + e.message); }
}

// Menu entries for one Part Design part
export function slicerMenuForPart(st, pid) {
  return (slicerList || []).map((s) => ({ label: `Open in ${s.name}`, icon: 'print', action: () =>
    sendToSlicer(s, [{ features: engineFeatures(st.features), part: pid, name: partName(st, pid) }]) }));
}

// Menu entries for a whole assembly (every instance at its solved position) or one instance
export function slicerMenuForAssembly(as, mats, only) {
  const items = () => flatInstances(as).filter((i) => !only || nodeOf(i.id) === only).map((i) => {
    const st = tabById(i.studio);
    return st && { features: engineFeatures(st.features), part: i.part, name: i.name.replace(/[<>]/g, '').trim(),
      matrix: mats.get(i.id)?.elements ? Array.from(mats.get(i.id).elements) : null };
  }).filter(Boolean);
  return (slicerList || []).flatMap((s) => [
    { label: `Open assembly in ${s.name}`, icon: 'print', action: () => sendToSlicer(s, items()) },
  ].concat(only ? [{ label: `Open this part in ${s.name}`, icon: 'print', action: () => sendToSlicer(s, items()) }] : []));
}

// Simple floating dialog with the same look as feature dialogs
function miniDialog(title, iconName, body, onOk, onCancel) {
  const host = document.getElementById('dialogHost');
  host.innerHTML = '';
  const close = () => { host.innerHTML = ''; app.emit('dialog', null); };
  const root = el('div', { class: 'fdialog' },
    el('div', { class: 'fd-head' }, el('span', { class: 'ico', html: icons[iconName] }), el('div', { class: 'fd-title' }, title),
      el('button', { class: 'fd-btn ok', html: icons.check, onclick: () => { onOk(); close(); } }),
      el('button', { class: 'fd-btn cancel', html: icons.x, onclick: () => { onCancel?.(); close(); } })),
    el('div', { class: 'fd-body' }, body));
  host.append(root);
  app.miniDialog = { ok: () => { onOk(); close(); }, cancel: () => { onCancel?.(); close(); } };
  app.emit('dialog', app.miniDialog);
  return root;
}

// Insert dialog collapse memory: ids of folder / Part Design / Library groups the user closed
const INS_KEY = 'insertDialog.collapsed';
const insCollapsed = (() => { try { return new Set(JSON.parse(localStorage.getItem(INS_KEY) || '[]')); } catch { return new Set(); } })();
const saveInsCollapsed = () => { try { localStorage.setItem(INS_KEY, JSON.stringify([...insCollapsed].slice(-500))); } catch {} };

// A collapsible row group: caret + icon + name + count, children below
function insGroup(id, iconName, name, count, depth, children) {
  const g = el('div', { class: 'ins-group' + (insCollapsed.has(id) ? ' closed' : '') });
  const head = el('div', { class: 'ins-head', style: { paddingLeft: depth * 14 + 'px' }, title: name },
    el('span', { class: 'ins-caret', html: icons.caret || '›' }), ico(iconName),
    el('span', { class: 'ins-name' }, name), el('span', { class: 'ins-count' }, String(count)));
  head.addEventListener('click', () => {
    const closed = g.classList.toggle('closed');
    if (closed) insCollapsed.add(id); else insCollapsed.delete(id);
    saveInsCollapsed();
  });
  g.append(head, el('div', { class: 'ins-kids' }, ...children));
  return g;
}

export function startInsert(as) {
  const picks = new Set();
  const body = el('div', { class: 'ins-tree' });
  const row = (key, depth, iconName, label, sub) => {
    const cb = el('input', { type: 'checkbox', onchange: (e) => (e.target.checked ? picks.add(key) : picks.delete(key)) });
    return el('label', { class: 'check ins-row', style: { paddingLeft: depth * 14 + 18 + 'px' } }, cb, ico(iconName), label,
      sub ? el('span', { class: 'lib-sub' }, sub) : null);
  };
  // one group per Part Design (its parts) or Library tab (its items), at the given depth
  const tabGroup = (t, depth) => {
    if (t.type === 'partStudio') {
      const parts = displayResult(t.id)?.parts || [];
      const kids = parts.length ? parts.map((p) => row(t.id + '|' + p.id, depth, 'part', partName(t, p.id)))
        : [el('div', { class: 'fd-note', style: { paddingLeft: depth * 14 + 18 + 'px' } }, 'No parts')];
      // a Part Design with joints can come in as one instance whose parts keep moving
      if (parts.length > 1 && liveJoints(t).length) kids.unshift(row(t.id + '|*', depth, 'joint', 'Whole Part Design', 'keeps its motion'));
      return insGroup(t.id, 'partStudio', t.name, parts.length, depth, kids);
    }
    const kids = [];
    for (const it of t.items) {
      const p = (displayResult(it.id)?.parts || [])[0];
      if (p) kids.push(row(it.id + '|' + p.id, depth, 'library', it.name, partName(it, p.id)));
      if ((displayResult(it.id)?.parts || []).length > 1 && liveJoints(it).length) kids.push(row(it.id + '|*', depth, 'joint', it.name, 'whole, keeps its motion'));
    }
    return insGroup(t.id, 'library', t.name, kids.length, depth, kids);
  };
  // tabs in document order; tabs in a tab-bar folder are grouped under that folder (where the folder first appears)
  const tabs = app.doc.tabs.filter((t) => t.type === 'partStudio' || (t.type === 'library' && (t.items || []).length));
  const folders = app.doc.folders || [];
  const done = new Set();
  for (const t of tabs) {
    const f = folders.find((x) => x.id === t.folder);
    if (!f) { body.append(tabGroup(t, 0)); continue; }
    if (done.has(f.id)) continue;
    done.add(f.id);
    const inF = tabs.filter((x) => x.folder === f.id);
    body.append(insGroup(f.id, 'folder', f.name, inF.length, 0, inF.map((x) => tabGroup(x, 1))));
  }
  body.append(el('div', { class: 'fd-note', style: { marginTop: '6px' } }, 'Instances stay linked: edits in the Part Design update the assembly. Right-click a Library instance → Change parameters… for another size.'));
  miniDialog('Insert parts', 'insert', body, () => {
    if (!picks.size) return;
    // place new instances to the right of everything already in the assembly
    const bb = (sid, pid) => {
      const ps = (app.results[sid]?.parts || []).filter((x) => pid === '*' || pid == null || x.id === pid);
      let mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity], n = 0;
      for (const pt of ps) {
        const v = pt.verts || [];
        n += v.length;
        for (let i = 0; i < v.length; i += 3) for (let k = 0; k < 3; k++) { mn[k] = Math.min(mn[k], v[i + k]); mx[k] = Math.max(mx[k], v[i + k]); }
      }
      return n ? { mn, mx } : { mn: [0, 0, 0], mx: [0, 0, 0] };
    };
    let cursorX = -Infinity;
    for (const inst of as.instances) {
      const b = bb(inst.studio, inst.whole ? '*' : inst.part);
      cursorX = Math.max(cursorX, b.mx[0] + (inst.placement?.t?.[0] || 0));
    }
    commit(() => {
      const a = tabById(as.id);
      let k = 0;
      for (const key of picks) {
        const [sid, pid] = key.split('|');
        const st = tabById(sid);
        const whole = pid === '*';
        const count = a.instances.filter((i) => baseId(i.studio) === sid && (whole ? i.whole : i.part === pid)).length + 1;
        const b = bb(sid, pid);
        const x = Number.isFinite(cursorX) ? cursorX + 10 - b.mn[0] : 0;
        // a configured Part Design comes in with the configuration its tab shows, written out in full
        a.instances.push({ id: uid('I'), studio: st?.type === 'partStudio' ? configuredId(sid) : sid, ...(whole ? { whole: true, part: null, joints: {} } : { part: pid }),
          name: `${whole ? st.name : partName(st, pid)} <${count}>`,
          placement: { t: [x, 0, 0], r: [0, 0, 0] }, fixed: a.instances.length === 0 || undefined });
        if (Number.isFinite(cursorX) || true) cursorX = x + b.mx[0];
        k++;
      }
    }, { regen: false });
  });
}

export function startTransform(as, instId) {
  const inst = as.instances.find((i) => i.id === instId);
  if (!inst) return;
  const orig = clone(inst.placement);
  const pl = clone(inst.placement);
  const body = el('div', {});
  const row = (label, arr, i, unit) => {
    const inp = el('input', { type: 'text', value: `${pl[arr][i]} ${unit}` });
    const apply = () => {
      const n = unit === 'deg' ? parseAngle(inp.value) : parseLength(inp.value);
      if (!Number.isFinite(n)) return;
      pl[arr][i] = n;
      inst.placement = clone(pl);
      app.emit('results', as.id);
    };
    inp.addEventListener('change', apply);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.stopPropagation(); } });
    body.append(el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, inp)));
  };
  body.append(el('div', { class: 'selbox-label' }, inst.name));
  ['X', 'Y', 'Z'].forEach((a, i) => row('Translate ' + a, 't', i, 'mm'));
  ['X', 'Y', 'Z'].forEach((a, i) => row('Rotate ' + a, 'r', i, 'deg'));
  miniDialog('Transform', 'transform', body, () => {
    inst.placement = orig;
    commit(() => { tabById(as.id).instances.find((i) => i.id === instId).placement = clone(pl); }, { regen: false });
  }, () => { inst.placement = orig; app.emit('results', as.id); });
}

export function currentAssembly() {
  const t = activeTab();
  return t.type === 'assembly' ? t : null;
}
