// Assembly dialogs (Insert, Transform) and part export.
import { activeTab, app, commit, displayResult, engineFeatures, partName, studios, tabById } from './state.js';
import { clone, el, ico, parseLength, toast, uid } from './util.js';
import { icons } from './icons.js';

export async function exportPart(st, pid, format) {
  try {
    const r = await fetch('/api/export', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ features: engineFeatures(st.features), part: pid, format, name: partName(st, pid) }) });
    if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.error || 'Export failed'); return; }
    const blob = await r.blob();
    const a = el('a', { href: URL.createObjectURL(blob), download: `${partName(st, pid)}.${format === 'step' ? 'step' : 'stl'}` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (e) { toast('Export failed: ' + e.message); }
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

// Menu entries for one Part Studio part
export function slicerMenuForPart(st, pid) {
  return (slicerList || []).map((s) => ({ label: `Open in ${s.name}`, icon: 'print', action: () =>
    sendToSlicer(s, [{ features: engineFeatures(st.features), part: pid, name: partName(st, pid) }]) }));
}

// Menu entries for a whole assembly (every instance at its solved position) or one instance
export function slicerMenuForAssembly(as, mats, only) {
  const items = () => as.instances.filter((i) => !only || i.id === only).map((i) => {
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

export function startInsert(as) {
  const picks = new Set();
  const body = el('div', {});
  for (const st of studios()) {
    const parts = displayResult(st.id)?.parts || [];
    body.append(el('div', { class: 'selbox-label', style: { marginTop: '4px', fontWeight: 600 } }, st.name));
    if (!parts.length) body.append(el('div', { class: 'fd-note' }, 'No parts'));
    for (const p of parts) {
      const key = st.id + '|' + p.id;
      const cb = el('input', { type: 'checkbox', onchange: (e) => (e.target.checked ? picks.add(key) : picks.delete(key)) });
      body.append(el('label', { class: 'check', style: { height: '24px' } }, cb, ico('part'), partName(st, p.id)));
    }
  }
  for (const lib of app.doc.tabs.filter((x) => x.type === 'library' && (x.items || []).length)) {
    body.append(el('div', { class: 'selbox-label', style: { marginTop: '8px', fontWeight: 600 } }, lib.name));
    for (const it of lib.items) {
      const parts = displayResult(it.id)?.parts || [];
      for (const p of parts.slice(0, 1)) {
        const key = it.id + '|' + p.id;
        const cb = el('input', { type: 'checkbox', onchange: (e) => (e.target.checked ? picks.add(key) : picks.delete(key)) });
        body.append(el('label', { class: 'check', style: { height: '24px' } }, cb, ico('library'), it.name,
          el('span', { class: 'lib-sub' }, partName(it, p.id))));
      }
    }
  }
  body.append(el('div', { class: 'fd-note', style: { marginTop: '6px' } }, 'Instances stay linked: edits in the Part Studio update the assembly. Right-click a Library instance → Change parameters… for another size.'));
  miniDialog('Insert parts', 'insert', body, () => {
    if (!picks.size) return;
    // place new instances to the right of everything already in the assembly
    const bb = (sid, pid) => {
      const v = app.results[sid]?.parts?.find((x) => x.id === pid)?.verts || [];
      let mn = [Infinity, Infinity, Infinity], mx = [-Infinity, -Infinity, -Infinity];
      for (let i = 0; i < v.length; i += 3) for (let k = 0; k < 3; k++) { mn[k] = Math.min(mn[k], v[i + k]); mx[k] = Math.max(mx[k], v[i + k]); }
      return v.length ? { mn, mx } : { mn: [0, 0, 0], mx: [0, 0, 0] };
    };
    let cursorX = -Infinity;
    for (const inst of as.instances) {
      const b = bb(inst.studio, inst.part);
      cursorX = Math.max(cursorX, b.mx[0] + (inst.placement?.t?.[0] || 0));
    }
    commit(() => {
      const a = tabById(as.id);
      let k = 0;
      for (const key of picks) {
        const [sid, pid] = key.split('|');
        const st = tabById(sid);
        const count = a.instances.filter((i) => i.part === pid && i.studio === sid).length + 1;
        const b = bb(sid, pid);
        const x = Number.isFinite(cursorX) ? cursorX + 10 - b.mn[0] : 0;
        a.instances.push({ id: uid('I'), studio: sid, part: pid, name: `${partName(st, pid)} <${count}>`,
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
      const n = unit === 'deg' ? parseFloat(inp.value) : parseLength(inp.value);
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
