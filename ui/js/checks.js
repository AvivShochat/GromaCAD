// Check design: overlapping parts in a Part Studio, interfering instances in an Assembly, failed features,
// bad geometry and mate mistakes (engine/analysis.py does the geometry).
import { app, engineFeatures, partName, rollbackIndex, tabById } from './state.js';
import { api, el, modal, toast } from './util.js';

const SEV = { error: '⛔', warning: '⚠', info: 'ℹ' };

export async function runCheck(t) {
  toast('Checking…', 30000);
  let flags = [];
  try {
    if (t.type === 'assembly') flags = await checkAssembly(t);
    else flags = await checkStudio(t);
  } catch (e) { toast('Check failed: ' + e.message, 4000); return; }
  toast(flags.length ? `${flags.length} finding${flags.length > 1 ? 's' : ''}` : 'No problems found', 1500);
  app.checkFlags = { tab: t.id, flags };
  showFlags(t, flags);
}

async function checkStudio(st) {
  const res = app.results[st.id];
  const partNames = Object.fromEntries((res?.parts || []).map((p) => [p.id, partName(st, p.id, res)]));
  const featureNames = Object.fromEntries(st.features.map((f) => [f.id, f.name]));
  const r = await api('/api/check', { features: engineFeatures(st.features), rollback: rollbackIndex(st), partNames, featureNames });
  return r.flags || [];
}

async function checkAssembly(as) {
  const flags = [];
  const fixed = as.instances.filter((i) => i.fixed);
  if (fixed.length > 1) flags.push({ severity: 'warning', code: 'several_fixed', message: `${fixed.length} instances are fixed (${fixed.map((i) => i.name).join(', ')}). Fix only one and mate the rest.`, insts: fixed.map((i) => i.id) });
  const mated = new Set();
  for (const m of as.mates || []) if (!m.suppressed) { mated.add(m.a?.inst); mated.add(m.b?.inst); }
  for (const i of as.instances) {
    if (!i.fixed && !mated.has(i.id)) flags.push({ severity: 'info', code: 'floating', message: `${i.name} is neither fixed nor mated`, insts: [i.id] });
    if (!tabById(i.studio)) flags.push({ severity: 'error', code: 'missing_source', message: `${i.name}: its Part Studio or Library model was deleted`, insts: [i.id] });
  }
  const bodies = as.instances.filter((i) => !i.suppressed && tabById(i.studio)).map((i) => ({
    id: i.id, name: i.name, part: i.part, features: engineFeatures(tabById(i.studio).features),
    matrix: app.asmMats?.get?.(i.id)?.elements ? Array.from(app.asmMats.get(i.id).elements) : null,
  }));
  const r = await api('/api/check', { bodies });
  for (const f of r.flags || []) flags.push({ ...f, insts: [f.a, f.b].filter(Boolean) });
  return flags;
}

function showFlags(t, flags) {
  const pick = (f) => {
    if (t.type === 'assembly') {
      app.selection = (f.insts || []).map((id) => ({ kind: 'instance', inst: id, key: 'I|' + id, label: t.instances.find((i) => i.id === id)?.name }));
    } else {
      const ids = [f.a, f.b, f.part].filter(Boolean);
      app.selection = ids.map((id) => ({ kind: 'part', part: id, key: 'P|' + id, label: partName(t, id) }));
      if (f.feature) app.selection = [{ kind: 'feature', id: f.feature, key: 'F|' + f.feature, label: f.feature_name || f.feature }];
    }
    app.emit('selection');
  };
  const body = el('div', { class: 'check-list' });
  if (!flags.length) body.append(el('div', { class: 'fd-note' }, 'No problems found: no overlaps, failed features or broken geometry.'));
  const order = { error: 0, warning: 1, info: 2 };
  for (const f of [...flags].sort((a, b) => order[a.severity] - order[b.severity])) {
    const row = el('div', { class: 'check-row ' + f.severity, title: 'Select the parts involved' },
      el('span', { class: 'sev' }, SEV[f.severity] || '•'), el('span', {}, f.message));
    row.addEventListener('click', () => { pick(f); row.closest('.modal-back')?.remove(); });
    body.append(row);
  }
  modal(t.type === 'assembly' ? `Check: ${t.name}` : `Check: ${t.name}`, body);
}
