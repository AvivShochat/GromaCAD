// Parts lists plugin: the table under the 3D view of an assembly. The engine groups the parts and works out sizes and
// masses (engine/rows.py); this module sends it the document and the results the window already has, draws the rows, and
// writes what is typed into the document (partDetails of the Part Design, bom of the assembly; see rows.py).
import { activeTab, app, commit, contextMenu, el, engineFetch, ico, icons, modal, partName, prompt, regenStudio, tabById, toast } from '/js/plugin-sdk.js';

const SHARED = ['material', 'density'];          // kept for all sizes of a part, like rows.SHARED
const TYPED = ['partNumber', 'description', 'material', 'mass'];
const state = { open: false, height: 240, left: false, data: null, sent: '', seq: 0, edit: null, next: null, root: null, error: '' };
let groma = null;

const assembly = () => { const t = activeTab(); return t?.type === 'assembly' ? t : null; };

// ------------------------------------------------------------ what the engine needs
// only what the list depends on: no sketches or imported files, so a big document costs nothing to send
const KEEP = new Set(['standard', 'variable', 'configuration']);
const slim = (s) => ({ id: s.id, type: s.type, name: s.name, partNames: s.partNames, hidden: s.hidden, partDetails: s.partDetails, params: s.params,
  features: (s.features || []).map((f) => (KEEP.has(f.type) ? f : { id: f.id, type: f.type })) });
function request(tab, sids) {
  const tabs = app.doc.tabs.filter((t) => t.type === 'partStudio').map(slim);
  for (const t of app.doc.tabs) if (t.type === 'library') tabs.push({ id: t.id, type: t.type, name: t.name, items: (t.items || []).map(slim) });
  if (tab.type === 'assembly') {
    tabs.push({ id: tab.id, type: tab.type, name: tab.name, bom: tab.bom,
      instances: tab.instances.map(({ id, name, studio, part, whole, suppressed }) => ({ id, name, studio, part, whole, suppressed })) });
  }
  const parts = {};
  for (const sid of sids) {
    const r = app.results[sid];
    if (r) parts[sid] = (r.parts || []).map(({ id, defaultName, volume, size, bbox, info }) => ({ id, defaultName, volume, size, bbox, info }));
  }
  return { doc: { name: app.docName, tabs }, tab: tab.id, parts };
}
const usedBy = (as) => [...new Set(as.instances.filter((i) => !i.suppressed).map((i) => i.studio))];

let due = 0;
export function update() {
  clearTimeout(due);
  due = setTimeout(async () => {
    const as = assembly();
    if (!state.open || !as) { close(false); return; }
    const body = request(as, usedBy(as)), sig = JSON.stringify(body);
    if (sig === state.sent && state.data?.tab === as.id) { draw(); return; }
    state.sent = sig;
    const my = ++state.seq;
    if (state.data && state.data.tab !== as.id) state.data = null;
    try {
      const r = await groma.api('rows', body);
      if (my !== state.seq) return;
      state.data = r; state.error = '';
    } catch (e) {
      if (my !== state.seq) return;
      state.sent = ''; state.error = e.stopped ? 'Stopped.' : e.message;
    }
    draw();
  }, 30);
}

// ------------------------------------------------------------ writing what was typed
function setDetails(row, fields) {
  if ('material' in fields && !('density' in fields)) fields = { ...fields, density: '' };
  commit(() => {
    for (const [k, v] of Object.entries(fields)) {
      for (const t of SHARED.includes(k) ? row.shared : row.own) {
        const host = tabById(t.tab);
        if (!host) continue;
        const d = ((host.partDetails ||= {})[t.key] ||= {});
        if (v === '' || v == null) delete d[k]; else d[k] = v;
        if (!Object.keys(d).length) delete host.partDetails[t.key];
      }
    }
  }, { regen: false });
}
const setBom = (fn) => { const id = assembly()?.id; if (id) commit(() => { const a = tabById(id); fn(a.bom ||= {}); }, { regen: false }); };
const findMaterial = (text) => {
  const t = text.trim().toLowerCase();
  return state.data.materials.find((m) => m.id.toLowerCase() === t || m.name.toLowerCase() === t);
};
/** "12.5", "12,5 g", "1.2 kg" -> grams; '' clears; null: not a mass */
export function parseMass(s) {
  if (!s.trim()) return '';
  const m = s.trim().replace(',', '.').match(/^(\d*\.?\d+)\s*(kg|g|mg)?$/i);
  const v = m ? +m[1] * { kg: 1000, g: 1, mg: 0.001 }[(m[2] || 'g').toLowerCase()] : 0;
  return v > 0 ? v : null;
}
async function askDensity(row, name) {
  const s = await prompt(`Density of ${name} in g/cm³ (water is 1, aluminium 2.7, steel 7.85)`, row.density ? String(row.density) : '');
  if (s == null) return;
  const v = parseFloat(s.replace(',', '.'));
  if (!(v > 0)) { toast('The density must be a number above 0'); return; }
  setDetails(row, { material: name, density: v });
}

// ------------------------------------------------------------ the panel
export const fmtMass = (g) => (g == null ? '' : g >= 1000 ? `${(g / 1000).toFixed(2)} kg` : g >= 10 ? `${g.toFixed(1)} g` : g < 1 ? `${+g.toPrecision(2)} g` : `${+g.toFixed(2)} g`);
const isMass = (c) => c.kind === 'mass';
const shown = (row, c) => (isMass(c) ? fmtMass(row[c.key]) : String(row[c.key] ?? ''));
const canEdit = (row, c) => (TYPED.includes(c.key) || c.custom) && !(c.key === 'material' && !row.shared.length);

export function toggle() { if (state.open) close(true); else { state.open = true; update(); draw(); } groma.refresh.toolbar(); }
function close(forget) {
  if (forget) state.open = false;
  state.edit?.hold();
  state.root?.remove(); state.root = null;
  document.getElementById('main').classList.remove('bom-on');
}

function draw() {
  const as = assembly();
  if (!state.open || !as) { close(false); return; }
  const typing = state.edit?.hold();           // someone is typing: the cell stays open with what they typed so far
  const d = state.data;
  if (!state.root) {
    state.root = el('div', { id: 'bomPanel' });
    document.getElementById('main').append(state.root);
    document.getElementById('main').classList.add('bom-on');
  }
  const scroll = state.root.querySelector('.bom-body');
  const at = scroll ? [scroll.scrollLeft, scroll.scrollTop] : [0, 0];
  state.root.style.height = `${Math.min(state.height, Math.round(innerHeight * 0.6))}px`;
  const grip = el('div', { class: 'bom-grip', title: 'Drag to make the list taller or shorter' });
  grip.addEventListener('pointerdown', (e) => {
    grip.setPointerCapture(e.pointerId);
    const y0 = e.clientY, h0 = state.root.offsetHeight;
    grip.onpointermove = (m) => { state.height = Math.max(110, h0 + y0 - m.clientY); state.root.style.height = `${Math.min(state.height, Math.round(innerHeight * 0.6))}px`; };
    grip.onpointerup = () => { grip.onpointermove = null; };
  });
  const sum = d ? [`${d.total.items} item${d.total.items === 1 ? '' : 's'}`, `${d.total.parts} part${d.total.parts === 1 ? '' : 's'}`,
    d.total.mass ? fmtMass(d.total.mass) + (d.total.unknown ? ` without ${d.total.unknown} item${d.total.unknown === 1 ? '' : 's'} that need a material` : '')
      : d.total.items ? 'choose materials to see the mass' : ''].filter(Boolean).join(' · ') : '';
  const waiting = d && d.waiting[0] < d.waiting[1];
  const head = el('div', { class: 'bom-head' }, ico('dwPartsList'), el('span', { class: 'bom-title' }, 'Parts list'),
    el('span', { class: 'bom-sum', title: sum }, waiting ? `Building parts: ${d.waiting[0]} of ${d.waiting[1]} ready` : sum),
    el('button', { class: 'btn', title: 'Choose what the list shows, or add a column of your own', onclick: columnsMenu }, 'Columns'),
    el('button', { class: 'btn', title: 'Save the list for Excel, Google Sheets or LibreOffice', onclick: exportMenu }, 'Export'),
    el('button', { class: 'icon-btn', title: 'How parts lists work', onclick: () => groma.openGuide() }, '?'),
    el('button', { class: 'icon-btn', title: 'Close', html: icons.x, onclick: toggle }));
  const body = el('div', { class: 'bom-body' });
  state.root.replaceChildren(grip, head, ...(waiting ? [el('div', { class: 'bom-wait' }, el('i', { style: { width: `${100 * d.waiting[0] / d.waiting[1]}%` } }))] : []), body);
  if (state.error) body.append(el('div', { class: 'bom-note bad' }, `The list could not be made: ${state.error} `, el('a', { onclick: () => { state.sent = ''; update(); } }, 'Try again')));
  if (!d) return;
  if (!d.rows.length && !d.left_out.length) body.append(el('div', { class: 'bom-note' }, 'This assembly has no parts yet. Insert some first (I).'));
  else body.append(table(d));
  for (const p of d.problems) body.append(el('div', { class: 'bom-note bad' }, p));
  if (d.left_out.length) body.append(el('div', { class: 'bom-note' }, `${d.left_out.length} item${d.left_out.length === 1 ? ' is' : 's are'} left out. `,
    el('a', { onclick: () => { state.left = !state.left; draw(); } }, state.left ? 'Hide' : 'Show')));
  [body.scrollLeft, body.scrollTop] = at;
  mark();
  if (typing) startEdit(typing.ref, typing.key, typing);
  else if (state.next) { const [ref, key] = state.next; state.next = null; startEdit(ref, key); }
}

function table(d) {
  const list = el('datalist', { id: 'bomMaterials' }, d.materials.map((m) => el('option', { value: m.name })));
  const right = (c) => (c.kind === 'int' || isMass(c) ? 'bom-num' : '');
  const head = el('tr', {}, d.columns.map((c) => el('th', { class: right(c), title: c.key === 'item' ? 'The numbers also used by balloons on drawings' : `Sort by ${c.label.toLowerCase()}`,
    onclick: () => sortBy(c) }, c.label)));
  const rows = [...d.rows, ...(state.left ? d.left_out : [])].map((r) => {
    const tr = el('tr', { class: r.item == null ? 'bom-out' : '', 'data-ref': r.ref });
    for (const c of d.columns) {
      const text = shown(r, c), edit = canEdit(r, c);
      const td = el('td', { class: [right(c), edit ? 'edit' : '', edit && !text ? 'empty' : ''].join(' ').trim(), 'data-key': c.key, title: text || null,
        'data-hint': { material: 'Choose…', partNumber: 'Type…', description: 'Type…' }[c.key] || (c.custom ? 'Type…' : '') },
      c.key === 'material' && r.usual ? el('span', { class: 'usual', title: 'What this part is usually made of. Click to choose another.' }, text) : text);
      if (r.needs && c.key.toLowerCase().endsWith('mass') && !text) td.append(el('a', { title: `The list doesn't know how heavy ${r.material} is`,
        onclick: (e) => { e.stopPropagation(); askDensity(r, r.material); } }, 'Set density'));
      if (edit) td.addEventListener('click', (e) => { e.stopPropagation(); startEdit(r.ref, c.key); });
      tr.append(td);
    }
    tr.addEventListener('click', (e) => pick(r, e.ctrlKey || e.shiftKey));
    tr.addEventListener('contextmenu', (e) => { e.preventDefault(); rowMenu(e, r); });
    return tr;
  });
  return el('table', {}, el('thead', {}, head), el('tbody', {}, rows), list);
}

const rowOf = (ref) => [...(state.data?.rows || []), ...(state.data?.left_out || [])].find((r) => r.ref === ref);

function startEdit(ref, key, typed = null) {
  const row = rowOf(ref), td = state.root?.querySelector(`tr[data-ref="${CSS.escape(ref)}"] td[data-key="${CSS.escape(key)}"]`);
  if (!row || !td || state.edit) return;
  const c = state.data.columns.find((x) => x.key === key);
  const was = isMass(c) ? shown(row, c) : row.usual && key === 'material' ? '' : row[key] || '';
  const inp = el('input', { type: 'text', value: was, list: key === 'material' ? 'bomMaterials' : null,
    placeholder: key === 'material' ? row.material || 'Material' : key === 'mass' ? 'e.g. 12.5 g, weighed' : '' });
  td.classList.remove('empty');
  td.replaceChildren(inp);
  let done = false;
  state.edit = { hold() { done = true; state.edit = null; return { ref, key, text: inp.value, at: [inp.selectionStart, inp.selectionEnd] }; } };
  inp.focus(); inp.select();
  if (typed && typed.text !== was) { inp.value = typed.text; inp.setSelectionRange(...typed.at); }
  const finish = (save, next) => {
    if (done) return;
    done = true; state.edit = null; state.next = next || null;
    const text = inp.value.trim();
    if (save && text !== was) {
      const mat = key === 'material' && text ? findMaterial(text) : null;
      const g = key === 'mass' ? parseMass(text) : null;
      if (key === 'mass' && g == null) toast('A mass is a number with g or kg, such as 12.5 g');
      else if (key === 'material' && text && !mat) { draw(); state.next = null; askDensity(row, text); return; }
      else setDetails(row, { [key]: key === 'mass' ? g : mat ? mat.id : text });       // the document changed: update() draws
    }
    draw(); update();
  };
  const beside = (dir) => {                     // the next cell to type in, or the same column of the next row
    const cells = [...state.root.querySelectorAll('td.edit')], i = cells.indexOf(td);
    const to = dir === 'down' ? cells.slice(i + 1).find((x) => x.dataset.key === key) : cells[i + dir];
    return to && [to.parentElement.dataset.ref, to.dataset.key];
  };
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter') { e.preventDefault(); finish(true, beside('down')); }
    else if (e.key === 'Tab') { e.preventDefault(); finish(true, beside(e.shiftKey ? -1 : 1)); }
    else if (e.key === 'Escape') finish(false);
  });
  inp.addEventListener('click', (e) => e.stopPropagation());
  inp.addEventListener('blur', () => finish(true));
}

// ------------------------------------------------------------ together with the model
function pick(row, add) {
  const as = assembly();
  const ids = [...new Set(row.instances.map((x) => x.split('/')[0]))];
  const on = ids.map((id) => ({ kind: 'instance', inst: id, key: 'I|' + id, label: as.instances.find((i) => i.id === id)?.name || id }));
  const all = on.every((s) => app.selection.some((q) => q.key === s.key));
  const rest = add || all ? app.selection.filter((s) => !on.some((q) => q.key === s.key)) : [];
  app.selection = all ? (add ? rest : []) : [...rest, ...on];
  app.emit('selection');
}
/** rows of what is selected in the model */
export function mark() {
  if (!state.root || !state.data) return;
  const sel = new Set(app.selection.filter((s) => s.kind === 'instance').map((s) => s.inst));
  let first = null;
  for (const tr of state.root.querySelectorAll('tbody tr')) {
    const on = !!sel.size && !!rowOf(tr.dataset.ref)?.instances.some((x) => sel.has(x.split('/')[0]));
    tr.classList.toggle('on', on);
    if (on) first ||= tr;
  }
  const body = first?.closest('.bom-body');
  if (body && (first.offsetTop < body.scrollTop + 26 || first.offsetTop + 26 > body.scrollTop + body.clientHeight)) body.scrollTop = first.offsetTop - 40;
}

// ------------------------------------------------------------ menus
const refs = (rows) => rows.flatMap((r) => r.refs);
/** the rows in the order the document has now: a fast second click comes before the engine has answered the first */
function rowsNow() {
  const at = new Map((assembly()?.bom?.order || []).map((ref, i) => [ref, i])), pos = (r) => Math.min(...r.refs.map((x) => at.get(x) ?? Infinity));
  return at.size ? [...state.data.rows].sort((a, b) => pos(a) - pos(b) || 0) : [...state.data.rows];
}
function sortBy(c) {
  const d = state.data, num = c.kind !== 'text';
  const val = (r) => (num ? r[c.key] ?? Infinity : shown(r, c));
  const cmp = (a, b) => (num ? val(a) - val(b) || 0 : val(a).localeCompare(val(b), undefined, { numeric: true }));
  const now = rowsNow();
  let rows = c.key === 'item' ? null : [...now].sort(cmp);
  if (rows && rows.every((r, i) => r.ref === now[i].ref)) rows = [...now].sort((a, b) => cmp(b, a));       // already so: the other way round
  setBom((b) => { if (rows) b.order = refs([...rows, ...d.left_out]); else delete b.order; });
}
function rowMenu(e, r) {
  const d = state.data, i = d.rows.findIndex((x) => x.ref === r.ref);
  const move = (to) => { const rows = rowsNow(); rows.splice(to, 0, ...rows.splice(rows.findIndex((x) => x.ref === r.ref), 1)); setBom((b) => { b.order = refs([...rows, ...d.left_out]); }); };
  const c = d.rows.length;
  contextMenu(e.clientX, e.clientY, [
    { header: r.name },
    { label: 'Select in the model', icon: 'part', action: () => { app.selection = []; pick(r, false); } },
    { label: r.item == null ? 'Put back in the list' : 'Leave out of the list', icon: r.item == null ? 'eye' : 'eyeOff',
      action: () => setBom((b) => { const set = new Set(r.refs); b.skip = [...(b.skip || []).filter((x) => !set.has(x)), ...(r.item == null ? [] : r.refs)]; }) },
    '-',
    { label: 'Move up', icon: 'caret', disabled: i < 1, action: () => move(i - 1) },
    { label: 'Move down', icon: 'caret', disabled: i < 0 || i >= c - 1, action: () => move(i + 1) },
    r.material && r.materialId == null && r.shared.length && r.material !== 'Mixed' ? { label: `Density of ${r.material}…`, icon: 'edit', action: () => askDensity(r, r.material) } : null,
  ]);
}
function below(e) { const r = e.currentTarget.getBoundingClientRect(); return [r.left, r.bottom + 2]; }
function columnsMenu(e) {
  const d = state.data;
  if (!d) return;
  const on = d.columns.map((c) => c.key), all = d.all_columns.map((c) => c.key);
  const show = (key) => setBom((b) => { b.columns = on.includes(key) ? on.filter((k) => k !== key) : all.filter((k) => k === key || on.includes(k)); });
  contextMenu(...below(e), [
    ...d.all_columns.map((c) => ({ label: c.label, icon: on.includes(c.key) ? 'check' : null, disabled: on.length === 1 && on[0] === c.key, action: () => show(c.key) })),
    '-',
    { label: 'Add a column of your own…', icon: 'insert', action: addColumn },
    ...d.all_columns.filter((c) => c.custom).map((c) => ({ label: `Remove “${c.label}”`, icon: 'trash',
      action: () => setBom((b) => { b.custom = b.custom.filter((x) => x.key !== c.key); b.columns = on.filter((k) => k !== c.key); }) })),
    d.hasWhole || d.wholeAsOne ? '-' : null,
    d.hasWhole || d.wholeAsOne ? { label: 'Count a whole Part Design as one item', icon: d.wholeAsOne ? 'check' : null, action: () => setBom((b) => { b.wholeAsOne = !d.wholeAsOne; }) } : null,
  ]);
}
async function addColumn() {
  const d = state.data, label = await prompt('Name of the column (such as Supplier, Price or Finish)', '');
  if (!label) return;
  if (d.all_columns.some((c) => c.label.toLowerCase() === label.toLowerCase())) { toast(`There is already a column “${label}”`); return; }
  const base = 'x_' + (label.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'col');
  let key = base;
  for (let n = 2; d.all_columns.some((c) => c.key === key); n++) key = `${base}_${n}`;
  setBom((b) => { (b.custom ||= []).push({ key, label }); b.columns = [...d.columns.map((c) => c.key), key]; });
}

// ------------------------------------------------------------ export
function exportMenu(e) {
  contextMenu(...below(e), [
    { label: 'Excel workbook (.xlsx)', icon: 'export', action: () => download('xlsx') },
    { label: 'CSV (.csv)', icon: 'export', action: () => download('csv') },
    { label: 'Copy the table', icon: 'dwPartsList', action: copy },
    '-',
    { header: 'For a PDF, make a drawing of the assembly' },
  ]);
}
async function download(format) {
  const as = assembly();
  const sids = usedBy(as), missing = sids.filter((s) => !app.results[s] && tabById(s));
  if (missing.length) await Promise.all(missing.map((s) => regenStudio(tabById(s), { unchanged: true })));      // the whole list, not what is built so far
  try {
    const r = await engineFetch('/api/p/partslist/export', { ...request(as, sids), format });
    if (!r.ok) { toast((await r.json().catch(() => ({}))).error || 'Export failed', 4000); return; }
    const a = el('a', { href: URL.createObjectURL(await r.blob()), download: `${as.name} parts list.${format}` });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (err) { if (!err.stopped) toast('Export failed: ' + err.message, 4000); }
}
async function copy() {
  const d = state.data;
  const text = [d.columns.map((c) => c.label), ...d.rows.map((r) => d.columns.map((c) => shown(r, c).replace(/[\t\n]/g, ' ')))].map((r) => r.join('\t')).join('\n');
  try { await navigator.clipboard.writeText(text); } catch {          // not allowed on a plain http address
    const ta = el('textarea', { style: { position: 'fixed', opacity: 0 } }); ta.value = text;
    document.body.append(ta); ta.select(); document.execCommand('copy'); ta.remove();
  }
  toast('Copied. Paste it into a spreadsheet or a document.');
}

// ------------------------------------------------------------ the same details from a part's own menu
export async function partDialog(st, pid) {
  let d;
  try { d = await groma.api('rows', request(st, [st.id])); } catch (e) { if (!e.stopped) toast(e.message, 4000); return; }
  const r = d.rows.find((x) => x.instances.includes(pid));
  if (!r) { toast('Show this part first'); return; }
  const line = (label, inp) => el('div', { class: 'sim-field' }, el('label', {}, label), inp);
  const inp = (v, ph = '') => el('input', { type: 'text', value: v ?? '', placeholder: ph });
  const mat = inp(r.usual ? '' : r.material, r.material || 'Choose or type'), pn = inp(r.partNumber), desc = inp(r.description), rho = inp(r.materialId ? '' : r.density ?? '', 'for a material not in the list');
  mat.setAttribute('list', 'bomMaterialsDlg');
  const body = el('div', { class: 'dw-form' }, line('Material', mat), line('Density (g/cm³)', rho), line('Part number', pn), line('Description', desc),
    el('datalist', { id: 'bomMaterialsDlg' }, d.materials.map((m) => el('option', { value: m.name }))),
    el('div', { class: 'sim-note' }, r.mass ? `Mass now: ${fmtMass(r.mass)}, counted as solid.` : 'The mass follows from the material.'));
  if (await modal(`${partName(st, pid)}: material and part number`, body, [{ label: 'Cancel', value: null }, { label: 'OK', primary: true, value: 'ok' }]) !== 'ok') return;
  const text = mat.value.trim(), known = d.materials.find((m) => [m.id.toLowerCase(), m.name.toLowerCase()].includes(text.toLowerCase()));
  const density = parseFloat(rho.value.replace(',', '.'));
  if (rho.value.trim() && !(density > 0)) { toast('The density must be a number above 0', 4000); return; }
  setDetails(r, { material: known ? known.id : text, density: text && density > 0 ? density : '', partNumber: pn.value.trim(), ...(desc.value.trim() !== r.description ? { description: desc.value.trim() } : {}) });
}

export function init(g) { groma = g; }
export const isOpen = () => state.open && !!assembly();
