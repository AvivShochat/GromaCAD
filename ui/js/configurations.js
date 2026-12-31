// Configurations: inputs (List, Number, Checkbox) of a Part Design or an assembly that drive variables, feature
// fields and suppression. A Part Design keeps them in a hidden 'configuration' feature at index 0; its values are
// the configuration the tab shows. An assembly keeps its own in as.config = {inputs, values}; instances pick a
// configuration (or bind it to the assembly's inputs), and instances and mates can be suppressed by an expression.
// Engine side: engine/mathx.py (config_env, resolve_features) and engine/agent.py (studio_by_id, apply_asm_config).
import { app, baseId, cfgStr, commit, configFeature, configValues, configuredId, displayResult, itemValues, partName, regenStudio, tabById } from './state.js';
import { configEnv, evaluate, evaluateAny, evaluateQ, inputKind, isQ, validName, variablesBefore } from './mathx.js';
import { icons } from './icons.js';
import { clone, el, modal, prompt, toast, uid } from './util.js';
import { instanceParams, isLibraryInstance, libraryConfigLabel } from './libitems.js';

const isAsm = (t) => t.type === 'assembly';
export const inputsOf = (t) => (isAsm(t) ? t.config?.inputs : configFeature(t)?.inputs) || [];
const rawValues = (t) => (isAsm(t) ? t.config?.values : configFeature(t)?.values) || {};
export function valuesOf(t) {
  if (!isAsm(t)) return configValues(t);
  try { return configEnvValues(inputsOf(t), rawValues(t)); } catch { return configEnvValues(inputsOf(t), {}); }
}
function configEnvValues(inputs, values) {
  const env = configEnv({ inputs, values });
  return Object.fromEntries(inputs.map((q) => [q.key, env[q.key]]));
}
/** names an assembly's expressions can use */
export function asmEnv(as) {
  try { return configEnv({ inputs: inputsOf(as), values: rawValues(as) }); } catch { try { return configEnv({ inputs: inputsOf(as), values: {} }); } catch { return {}; } }
}
const fmt = (q, v) => (q.type === 'bool' ? `${q.label || q.key}: ${v ? 'yes' : 'no'}` : q.type === 'number' && typeof v === 'number' ? `${+v.toFixed(4)}${q.unit ? ' ' + q.unit : ''}` : String(v));

// ------------------------------------------------------------ the panel above Features / Instances
export function configPanel(t) {
  const ins = inputsOf(t);
  if (!ins.length) return null;
  const vals = valuesOf(t);
  const cf = !isAsm(t) && configFeature(t);
  const err = cf && (cf.__exprError || displayResult(t.id)?.errors?.[cf.id]);
  const sec = el('div', { class: 'cfg-section' },
    el('div', { class: 'panel-head' }, el('span', {}, 'Configuration'),
      el('button', { class: 'icon-btn', title: 'Edit configuration inputs', html: icons.edit, onclick: () => editInputs(t) })));
  for (const q of ins) sec.append(el('div', { class: 'cfg-row', title: q.key }, el('label', {}, q.label || q.key), inputControl(q, vals[q.key], (v) => setValue(t, q.key, v))));
  if (err) sec.append(el('div', { class: 'cfg-error' }, String(err)));
  return sec;
}

function inputControl(q, value, onChange) {
  if (q.type === 'list') {
    return el('select', { onchange: (e) => onChange(e.target.value) }, (q.options || []).map((o) => el('option', { value: o, selected: String(value) === String(o) }, o)));
  }
  if (q.type === 'bool') return el('input', { type: 'checkbox', checked: !!value, onchange: (e) => onChange(e.target.checked) });
  // a number: 12, 2in, 30deg, a formula over the inputs above it (width/2)
  const kind = inputKind(q);
  const range = `${q.min ?? '−∞'} … ${q.max ?? '∞'}${q.unit ? ' ' + q.unit : ''}`;
  const inp = el('input', { type: 'text', value: `${value ?? ''}`, title: range });
  const apply = () => {
    const txt = inp.value.trim() || '0';
    let x;
    try { x = evaluateQ(txt, {}); } catch { x = null; }      // names of other inputs are checked by setValue
    if (x != null && isQ(x) && !(kind && ((kind === 'length' && x.L === 1 && x.A === 0) || (kind === 'angle' && x.A === 1 && x.L === 0)))) {
      inp.classList.add('bad'); toast(`${q.label || q.key} needs ${kind === 'length' ? 'a length' : kind === 'angle' ? 'an angle' : 'a plain number'}, not ${x.units()}`); return;
    }
    // keep what was typed ('2in'); a plain number is stored as a number
    const v = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(txt) ? +txt : txt;
    if (v === value) { inp.classList.remove('bad'); return; }
    if (onChange(v) === false) { inp.classList.add('bad'); return; }
    inp.classList.remove('bad');
  };
  inp.addEventListener('change', apply);
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); e.preventDefault(); e.stopPropagation(); } });
  return el('span', { class: 'cfg-num' }, inp, q.unit && typeof value === 'number' ? el('span', { class: 'cfg-unit' }, q.unit) : null);
}

function setValue(t, key, v) {
  const next = { ...rawValues(t), [key]: v };
  try { configEnv({ inputs: inputsOf(t), values: next }); } catch (e) { toast(e.message, 3500); return false; }
  commit(() => {
    const x = tabById(t.id);
    if (isAsm(x)) x.config = { ...x.config, values: next };
    else configFeature(x).values = next;
  }, { regen: !isAsm(t) });
}

// ------------------------------------------------------------ editing the inputs
const TYPES = { list: 'List', number: 'Number', bool: 'Checkbox' };

export async function editInputs(t) {
  let ins = clone(inputsOf(t));
  const body = el('div', { class: 'cfg-edit' });
  const draw = () => {
    body.innerHTML = '';
    if (!ins.length) body.append(el('div', { class: 'fd-note' }, isAsm(t)
      ? 'Inputs of this assembly. Instances can take their configuration from them, and instances and mates can be suppressed by them.'
      : 'Inputs of this Part Design. Use them by name in any field (=#L * 2), in Variables, and in “Suppress when…” on a feature. Each assembly instance picks its own values.'));
    ins.forEach((q, n) => body.append(inputCard(q, () => { ins.splice(n, 1); draw(); }, draw)));
    const add = (type) => {
      let k = 1;
      while (ins.some((q) => q.key === `input${k}`)) k++;
      ins.push(type === 'list' ? { key: `input${k}`, label: `Input ${k}`, type, options: ['A', 'B'], default: 'A' }
        : type === 'bool' ? { key: `input${k}`, label: `Input ${k}`, type, default: false } : { key: `input${k}`, label: `Input ${k}`, type, default: 10 });
      draw();
    };
    body.append(el('div', { class: 'cfg-add' }, 'Add input: ', ...Object.entries(TYPES).map(([k, l]) => el('button', { class: 'btn', onclick: () => add(k) }, l))));
  };
  for (;;) {
    draw();
    const ok = await modal(isAsm(t) ? `Configuration of ${t.name}` : `Configuration of ${t.name}`, body,
      [{ label: 'Cancel', value: false }, { label: 'Apply', primary: true, value: true }]);
    if (!ok) return;
    const why = checkInputs(t, ins);
    if (!why) break;
    toast(why, 4000);
  }
  ins = ins.map(tidy);
  const keep = (vals) => {
    const out = {};
    for (const q of ins) if (q.key in (vals || {})) out[q.key] = vals[q.key];
    try { configEnv({ inputs: ins, values: out }); return out; } catch { return {}; }
  };
  commit(() => {
    const x = tabById(t.id);
    if (isAsm(x)) { if (ins.length) x.config = { inputs: ins, values: keep(x.config?.values) }; else delete x.config; return; }
    const cf = configFeature(x);
    if (!ins.length) {
      if (!cf) return;
      x.features = x.features.filter((f) => f !== cf);
      if (x.rollback != null) x.rollback = Math.max(0, x.rollback - 1);
    } else if (cf) { cf.inputs = ins; cf.values = keep(cf.values); }
    else {
      x.features.unshift({ id: uid('C'), type: 'configuration', name: 'Configuration', inputs: ins, values: {} });
      if (x.rollback != null) x.rollback += 1;
    }
  }, { regen: !isAsm(t) });
}

function inputCard(q, remove, redraw) {
  const txt = (v, on, attrs = {}) => el('input', { type: 'text', value: v ?? '', ...attrs, onchange: (e) => on(e.target.value) });
  const card = el('div', { class: 'cfg-card' },
    el('div', { class: 'cfg-line' },
      txt(q.label, (v) => { q.label = v; }, { placeholder: 'Label', class: 'cfg-label' }),
      txt(q.key, (v) => { q.key = v.replace(/^#/, '').trim(); }, { placeholder: 'name', class: 'cfg-key', title: 'Name used in expressions (#name)' }),
      el('select', { onchange: (e) => { q.type = e.target.value; if (q.type === 'list' && !q.options?.length) q.options = ['A', 'B']; redraw(); } },
        Object.entries(TYPES).map(([k, l]) => el('option', { value: k, selected: q.type === k }, l))),
      el('button', { class: 'icon-btn', title: 'Remove input', html: icons.trash, onclick: remove })));
  if (q.type === 'number') {
    card.append(el('div', { class: 'cfg-line' },
      el('label', {}, 'Default'), txt(q.default, (v) => { q.default = v; }),
      el('label', {}, 'Min'), txt(q.min, (v) => { q.min = v; }),
      el('label', {}, 'Max'), txt(q.max, (v) => { q.max = v; }),
      el('label', {}, 'Type'), el('select', { title: 'A length or an angle has its units checked: type 2in, 30deg, …', onchange: (e) => { q.unit = e.target.value; } },
        [['mm', 'Length'], ['deg', 'Angle'], ['', 'Number'], ...(q.unit && !['mm', 'deg', ''].includes(q.unit) ? [[q.unit, q.unit]] : [])]
          .map(([v, l]) => el('option', { value: v, selected: (q.unit ?? '') === v }, l)))));
  } else if (q.type === 'bool') {
    card.append(el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: !!q.default, onchange: (e) => { q.default = e.target.checked; } }), 'On by default'));
  } else {
    card.append(el('div', { class: 'cfg-line' }, el('label', {}, 'Columns'),
      txt((q.columns || []).join(', '), (v) => { q.columns = v.split(/[,\s]+/).map((s) => s.replace(/^#/, '')).filter(Boolean); redraw(); },
        { placeholder: 'optional: number columns, e.g. L, D', title: 'Each column is a number per option, used by name in expressions' })));
    const cols = q.columns || [];
    q.rows ||= {};
    const tbl = el('table', { class: 'cfg-table' }, el('tr', {}, el('th', {}, 'Option'), cols.map((c) => el('th', {}, c)), el('th', {}, 'Default'), el('th')));
    (q.options || []).forEach((o, n) => {
      tbl.append(el('tr', {},
        el('td', {}, txt(o, (v) => {
          v = v.trim();
          if (!v) return;
          if (q.rows[o]) { q.rows[v] = q.rows[o]; delete q.rows[o]; }
          if (q.default === o) q.default = v;
          q.options[n] = v;
        })),
        cols.map((c) => el('td', {}, txt(q.rows[o]?.[c] ?? '', (v) => { (q.rows[q.options[n]] ||= {})[c] = v; }, { class: 'cfg-short' }))),
        el('td', {}, el('input', { type: 'radio', name: 'def-' + q.key, checked: String(q.default ?? q.options[0]) === o, onchange: () => { q.default = q.options[n]; } })),
        el('td', {}, el('button', { class: 'icon-btn', title: 'Remove option', html: icons.x, disabled: q.options.length < 2,
          onclick: () => { const [gone] = q.options.splice(n, 1); delete q.rows[gone]; if (q.default === gone) q.default = q.options[0]; redraw(); } }))));
    });
    card.append(tbl, el('button', { class: 'btn cfg-addopt', onclick: () => {
      let k = q.options.length + 1;
      while (q.options.includes(`Option ${k}`)) k++;
      q.options.push(`Option ${k}`); redraw();
    } }, 'Add option'));
  }
  return card;
}

const numOr = (v) => (v === '' || v == null ? undefined : Number.isNaN(+v) ? v : +v);
function tidy(q) {
  const out = { key: q.key, label: q.label || q.key, type: q.type };
  if (q.type === 'list') {
    out.options = q.options.map(String);
    out.default = out.options.includes(String(q.default)) ? String(q.default) : out.options[0];
    if ((q.columns || []).length) {
      out.columns = q.columns;
      out.rows = Object.fromEntries(out.options.map((o) => [o, Object.fromEntries(q.columns.map((c) => [c, numOr(q.rows?.[o]?.[c]) ?? 0]))]));
    }
  } else if (q.type === 'bool') out.default = !!q.default;
  else {
    for (const f of ['min', 'max']) if (numOr(q[f]) !== undefined) out[f] = numOr(q[f]);
    out.default = numOr(q.default) ?? out.min ?? 0;
    if (q.unit) out.unit = q.unit;
  }
  return out;
}

function checkInputs(t, ins) {
  const names = new Set();
  const vars = new Set(isAsm(t) ? [] : t.features.filter((f) => f.type === 'variable').map((f) => f.varName));
  for (const q of ins) {
    for (const n of [q.key, ...(q.type === 'list' ? q.columns || [] : [])]) {
      if (!validName(n)) return `“${n}” can't be a name: use letters, digits and _, starting with a letter`;
      if (names.has(n)) return `“${n}” is used twice`;
      if (vars.has(n)) return `There is already a Variable named ${n}`;
      names.add(n);
    }
    if (q.type === 'list' && new Set(q.options).size !== q.options.length) return `${q.label || q.key} has the same option twice`;
    // default, min, max and table cells may be values with units or formulas over the inputs above ('2in', 'width/2'):
    // configEnv below checks them
    if (q.type === 'number' && q.min !== '' && q.max !== '' && q.min != null && q.max != null && !Number.isNaN(+q.min) && !Number.isNaN(+q.max) && +q.min > +q.max) return `${q.label || q.key}: min is above max`;
  }
  try { configEnv({ inputs: ins.map(tidy), values: {} }); } catch (e) { return e.message; }
  for (const q of ins) {      // every option of a List must work, not only the default one
    if (q.type !== 'list' || !(q.columns || []).length) continue;
    for (const o of q.options) {
      try { configEnv({ inputs: ins.map(tidy), values: { [q.key]: o } }); } catch (e) { return e.message; }
    }
  }
  return null;
}

// ------------------------------------------------------------ "Suppress when…"
/** kind: 'feature' (t = Part Design, id = feature id), 'instance' or 'mate' (t = assembly) */
export async function suppressWhen(t, kind, id) {
  const list = kind === 'feature' ? t.features : kind === 'instance' ? t.instances : t.mates;
  const x = list.find((o) => o.id === id);
  if (!x) return;
  const env = kind === 'feature' ? variablesBefore(t.features, t.features.indexOf(x)) : asmEnv(t);
  const names = Object.keys(env);
  const hint = names.length ? `names: ${names.join(', ')}` : 'add configuration inputs first';
  const v = await prompt(`Suppress ${x.name} when… (e.g. not holes, size == "Long"; ${hint}). Empty to stop.`, (x.suppressedWhen || '').replace(/^=/, ''));
  if (v == null) return;
  let now = false;
  if (v) { try { now = !!evaluateAny(v, env); } catch (e) { toast(`That expression doesn't work: ${e.message}`, 4000); return; } }
  commit(() => {
    const y = (kind === 'feature' ? tabById(t.id).features : kind === 'instance' ? tabById(t.id).instances : tabById(t.id).mates).find((o) => o.id === id);
    if (v) { y.suppressedWhen = v; y.suppressed = now; } else { delete y.suppressedWhen; y.suppressed = false; }
  }, { regen: kind === 'feature' });
}

// a mate's value from an expression over the assembly's inputs
export async function mateValueExpr(as, mt) {
  const env = asmEnv(as);
  const v = await prompt(`Value of ${mt.name} from an expression (e.g. =angle * 2; names: ${Object.keys(env).join(', ') || 'none'}). Empty to stop.`, mt.valueExpr || '');
  if (v == null) return;
  const e = v && (v.startsWith('=') ? v : '=' + v);
  if (e) { try { evaluate(e, env); } catch (x) { toast(`That expression doesn't work: ${x.message}`, 4000); return; } }
  commit(() => {
    const m = tabById(as.id).mates.find((x) => x.id === mt.id);
    if (e) m.valueExpr = e; else delete m.valueExpr;
  }, { regen: false });
}

// ------------------------------------------------------------ instances
const sourceInputs = (st) => {
  const cf = configFeature(st);
  if (cf) return cf.inputs || [];
  return (st?.params || []).map((p) => ({ ...p, type: p.type === 'choice' ? 'list' : p.type || 'number' }));
};
export const isConfigurable = (inst) => sourceInputs(tabById(baseId(inst.studio))).length > 0;

/** "Long · 5 mm · Holes: yes" for an instance of a configured Part Design (Library: its parameters) */
export function instanceConfigLabel(inst) {
  if (isLibraryInstance(inst)) return libraryConfigLabel(inst);
  const st = tabById(baseId(inst.studio));
  const cf = configFeature(st);
  if (!cf?.inputs?.length) return '';
  const vals = configValues(st, inst.studio);
  return cf.inputs.map((q) => fmt(q, vals[q.key])).join(' · ');
}

/** pick an instance's configuration, or bind it to the assembly's inputs */
export async function instanceConfig(as, inst) {
  const base = tabById(baseId(inst.studio));
  const asmIns = inputsOf(as);
  if (base?.lib && !asmIns.length && !inst.configExpr) return instanceParams(as, inst);
  const ins = sourceInputs(base);
  if (!ins.length) { toast('Its Part Design has no configuration inputs'); return; }
  const vals = configFeature(base) ? configValues(base, inst.studio) : itemValues(base, inst.studio);
  const expr = { ...(inst.configExpr || {}) };
  const body = el('div', { class: 'cfg-edit' });
  for (const q of ins) {
    body.append(el('div', { class: 'cfg-row' }, el('label', {}, q.label || q.key),
      inputControl(q, vals[q.key], (v) => { vals[q.key] = v; }),
      asmIns.length ? el('input', { type: 'text', class: 'cfg-expr', placeholder: '= from assembly', value: expr[q.key] || '',
        title: `An expression over this assembly's inputs (${asmIns.map((a) => a.key).join(', ')}), e.g. =size`,
        onchange: (e) => { const v = e.target.value.trim(); if (v) expr[q.key] = v.startsWith('=') ? v : '=' + v; else delete expr[q.key]; } }) : null));
  }
  if (asmIns.length) body.append(el('div', { class: 'fd-note' }, 'Fill “= from assembly” to have the assembly’s configuration drive this value.'));
  const ok = await modal(`${inst.name}: configuration`, body, [{ label: 'Cancel', value: false }, { label: 'Apply', primary: true, value: true }]);
  if (!ok) return;
  const env = asmEnv(as);
  for (const [k, e] of Object.entries(expr)) {
    try { vals[k] = evaluateAny(e, env); } catch (x) { toast(`${k}: ${x.message}`, 4000); return; }
  }
  const sid = configuredId(base.id, Object.fromEntries(Object.entries(vals).map(([k, v]) => [k, typeof v === 'boolean' ? v : cfgStr(v)])));
  const st = tabById(sid);
  await regenStudio(st);
  const res = app.results[sid];
  if (Object.keys(res?.errors || {}).length) { toast('That configuration fails: ' + Object.values(res.errors)[0], 5000); return; }
  if (!inst.whole && !res?.parts?.length) { toast('That configuration has no parts', 4000); return; }
  commit(() => {
    const i = tabById(as.id).instances.find((x) => x.id === inst.id);
    const oldName = i.whole ? null : partName(tabById(i.studio), i.part);
    i.studio = sid;
    if (Object.keys(expr).length) i.configExpr = expr; else delete i.configExpr;
    if (!i.whole) {
      const p = res.parts.find((x) => x.id === i.part) || res.parts[0];
      i.part = p.id;
      const nn = partName(st, p.id, res);
      if (oldName && i.name.startsWith(oldName)) i.name = nn + i.name.slice(oldName.length);
    }
  }, { regen: false });
}

// usesFeature helper: the names a configuration feature defines
export const configNames = (f) => (f.inputs || []).flatMap((q) => [q.key, ...(q.type === 'list' ? q.columns || [] : [])]);
