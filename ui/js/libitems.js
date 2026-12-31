// Library items in the document model: each item of a Library tab is a small Part Design with parameters, and an
// assembly instance of a configured item uses the studio id "<item id>@size=M3;length=12" (state.js libStudio).
// This part stays in the core because assemblies, configurations and the feature panel use it; the Library tab itself
// (catalogue, adding items, the parameter panel) is the Libraries plugin (plugins/libraries).
import { app, commit, configId, itemDefaults, itemValues, parseConfig, partName, regenStudio, tabById } from './state.js';
import { el, modal, toast } from './util.js';

export const paramText = (it, vals) => (it.params || []).map((p) => `${vals[p.key]}${p.type === 'number' && p.unit ? ' ' + p.unit : ''}`).join(' · ');

export function paramField(prm, value, onChange) {
  let input;
  if (prm.type === 'choice') {
    input = el('select', { onchange: (e) => onChange(e.target.value) },
      (prm.options || []).map((o) => el('option', { value: o, selected: String(value) === String(o) }, o)));
  } else {
    input = el('input', { type: 'text', value: `${value}${prm.unit ? ' ' + prm.unit : ''}` });
    const apply = () => {
      const n = parseFloat(input.value);
      if (!Number.isFinite(n) || (prm.min != null && n < prm.min)) { input.style.borderColor = 'var(--error)'; return; }
      input.style.borderColor = ''; onChange(n);
    };
    input.addEventListener('change', apply);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.preventDefault(); e.stopPropagation(); } });
  }
  return el('div', { class: 'field' }, el('label', {}, prm.label || prm.key), el('div', { class: 'grow' }, input));
}

// ------------------------------------------------------------ editing an item with the Part Design tools
export function editItem(t, it) {
  (app.libSel ||= {})[t.id] = it.id;
  app.libEdit = it.id;
  app.selection = [];
  app.emit('tab');
}

export function doneEditing() {
  if (app.libEdit && app.libValues) delete app.libValues[app.libEdit];   // the model's own values may have changed: show them again
  app.libEdit = null;
  app.selection = [];
  app.emit('tab');
}

// change the parameters of a Library instance in an assembly
export async function instanceParams(as, inst) {
  const base = inst.studio.split('@')[0];
  const it = tabById(base);
  if (!it?.lib) return;
  const vals = itemValues(it, inst.studio);
  const body = el('div', {}, (it.params || []).map((p) => paramField(p, vals[p.key], (v) => { vals[p.key] = v; })));
  if (!(it.params || []).length) body.append(el('div', { class: 'fd-note' }, 'This model has no parameters.'));
  const ok = await modal(`${inst.name}: ${it.name}`, body, [{ label: 'Cancel', value: false }, { label: 'Apply', primary: true, value: true }]);
  if (!ok) return;
  const def = itemDefaults(it);
  const same = Object.keys(vals).every((k) => String(vals[k]) === String(def[k]));
  const sid = same ? it.id : `${it.id}@${configId(vals)}`;
  const st = tabById(sid);
  await regenStudio(st);
  const res = app.results[sid];
  if (Object.keys(res?.errors || {}).length) { toast('That combination fails: ' + Object.values(res.errors)[0], 5000); return; }
  commit(() => {
    const i = tabById(as.id).instances.find((x) => x.id === inst.id);
    const oldName = partName(tabById(i.studio), i.part);
    i.studio = sid;
    const p = res.parts.find((x) => x.id === i.part) || res.parts[0];
    i.part = p.id;
    const nn = partName(st, p.id, res);
    if (i.name.startsWith(oldName)) i.name = nn + i.name.slice(oldName.length);
  }, { regen: false });
}

export const isLibraryInstance = (inst) => !!tabById(inst.studio.split('@')[0])?.lib;
export const libraryConfigLabel = (inst) => {
  const at = inst.studio.indexOf('@');
  if (at < 0) return '';
  const it = tabById(inst.studio.slice(0, at));
  const cfg = parseConfig(inst.studio.slice(at + 1));
  return it?.params?.length ? paramText(it, { ...itemDefaults(it), ...cfg }) : Object.values(cfg).join(' · ');   // in the panel's order, e.g. "M8 · 16 mm"
};
