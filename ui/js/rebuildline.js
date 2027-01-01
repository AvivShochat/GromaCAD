// The rebuild on screen while it runs: its line at the top of the view (activity.js), the feature list ticking along,
// and the faces or edges the engine is working on lit up in the model.
import { activeTab, app, engineFeatures, featureCosts, neededIds, regenStudio, rollbackIndex, tabById } from './state.js';
import { api } from './util.js';
import { detail, paint, time } from './activity.js';
import { icons } from './icons.js';
import { vp } from './viewport.js';
import { lookOf, progress } from './standins.js';

let busy = 0, t0 = 0, timer = null, lastFrac = 0, lastKey = '';

export function initRebuildLine() {
  app.on('busy', (on) => {
    if (on) { if (busy++ === 0) { t0 = performance.now(); lastFrac = 0; lastKey = ''; clearInterval(timer); timer = setInterval(draw, 200); } }
    else if (--busy <= 0) { busy = 0; clearInterval(timer); }
    draw();
  });
  for (const e of ['tab', 'results']) app.on(e, () => { if (!busy) draw(); });
}

/** the build of this tab that the user stopped before there was a model: what builds it again; null when there is none */
export function stoppedBuild(t) {
  if (!t || progress[t.id]) return null;
  if (app.stopped[`${t.id}:p`] && app.previewOwner) return () => app.previewOwner?.runPreview();
  return app.stopped[t.id] ? () => buildAgain(t) : null;
}

/** stop what is being built for the open tab; false when nothing is */
export function stopBuild() {
  const p = progress[activeTab().id];
  if (!busy || !p?.key) return false;
  stop(p.key);
  return true;
}

/** the features a rebuild is about: a dialog's preview has its own list (the edited one in it) */
const featuresOf = (t, p) => p?.features || t.features || [];

function draw() {
  const row = document.getElementById('rebuildChip');
  const secs = busy ? (performance.now() - t0) / 1000 : 0, t = app.doc ? activeTab() : null;
  const p = t ? progress[t.id] : null;
  const again = stoppedBuild(t);
  if (again) {
    rows(t, null); light(null, t);
    row.hidden = false;
    paint(row, { text: 'Build stopped', detail: app.results[t.id] ? 'this is the model from before' : lookOf(t.id) ? 'this is only a draft' : 'there is no model yet', again });
    return;
  }
  row.hidden = secs < 0.35 || (!p?.n && !!document.getElementById('meshLive'));      // a mesh that is converted has its own card (meshlive.js)
  rows(t, secs > 0.6 && p?.n > 1 ? p : null);
  light(secs > 0.6 ? p : null, t);
  if (row.hidden || !t) return;
  const need = t.type === 'assembly' ? [...neededIds()].filter((id) => id !== t.id && tabById(id)?.features) : [];
  const have = need.filter((id) => app.results[id]).length;
  if (have < need.length) {
    paint(row, { text: `Building parts: ${have} of ${need.length} ready`, frac: have / need.length, part: 1 / need.length, secs });
    return;
  }
  if (!p?.n) { paint(row, { text: p?.waiting ? `Waiting for ${p.waiting}` : 'Rebuilding', secs, stop: p?.key ? () => stop(p.key) : null }); return; }
  const fs = featuresOf(t, p), f = fs[p.i], sub = p.at?.[1] ? p.at[0] / p.at[1] : 0;
  const view = p.i >= p.n;
  if (p.key !== lastKey) { lastKey = p.key; lastFrac = 0; }
  // how far: by the time each feature took last time, or a guess from its type. The step it is at is drawn lighter
  const cost = featureCosts(fs).map((c, i) => (app.featureTimes?.[fs[i].id] ? app.featureTimes[fs[i].id] * 100 : c)).slice(0, p.n);
  const sum = (a) => a.reduce((s, c) => s + c, 0);
  const last = app.results[t.id], tail = last?.totalTime > last?.buildTime ? 100 * (last.totalTime - last.buildTime) : 0.2 * sum(cost) + 1;
  const from = Math.min(p.i0, p.n), all = sum(cost.slice(from)) + tail || 1, now = view ? tail : cost[p.i] || 0;
  lastFrac = Math.max(lastFrac, (sum(cost.slice(from, p.i)) + now * sub) / all);
  const was = app.featureTimes?.[f?.id];
  const more = [!view && p.n > 1 ? `${p.i + 1} of ${p.n}` : '', p.at ? detail(...p.at) : '', !view && was >= 2 && p.t >= 1 ? `took ${time(was)} last time` : ''].filter(Boolean).join(' · ');
  paint(row, { text: view ? 'Making the 3D view' : `${f?.type === 'import' ? 'Importing' : 'Building'} ${f?.name || 'feature'}`, detail: more, frac: lastFrac, part: (now * (1 - sub)) / all, secs, stop: () => stop(p.key) });
}

const stop = (key) => fetch(`/api/stop?id=${encodeURIComponent(key)}`, { method: 'POST', body: '{}' }).catch(() => {});

// ---- the feature list: done, being built, still to come
let marked = false;
function rows(t, p) {
  if (!p && !marked) return;
  marked = !!p;
  const list = document.querySelectorAll('#leftPanel .feature-list .row[data-index]');
  for (const r of list) {
    const i = +r.dataset.index, on = !!p && i === p.i, later = !!p && i > p.i && i < p.n;
    r.classList.toggle('building', on);
    r.classList.toggle('waiting', later);
    let s = r.querySelector('.fat');
    const text = on ? (p.at?.[1] ? `${Math.min(p.at[0] + 1, p.at[1])}/${p.at[1]}` : p.t >= 1 ? time(p.t) : '…') : '';
    if (!text) { s?.remove(); continue; }
    if (!s) { s = document.createElement('span'); s.className = 'fat'; r.append(s); }
    if (s.textContent !== text) s.textContent = text;
  }
}

// ---- what it is working on, in the model
let lit = null;
function light(p, t) {
  const f = p && p.i < p.n ? featuresOf(t, p)[p.i] : null, id = f ? `${p.key}|${f.id}` : null;
  if (id === lit) return;
  lit = id;
  const keys = new Set();
  const look = (v, deep) => {
    if (!v || typeof v !== 'object' || deep > 3) return;
    if (typeof v.key === 'string') { keys.add(v.key); return; }
    for (const x of Object.values(v)) look(x, deep + 1);
  };
  if (f && f.type !== 'sketch') look(f, 0);
  vp.workKeys = keys.size ? keys : null;
  vp.applyHighlight();
}

// ---- a feature that was stopped
export const canBuildAgain = (error) => /^(Stopped while|The geometry kernel crashed)/.test(error || '');
export async function buildAgain(st) {
  await api('/api/regen/again', { features: engineFeatures(st.features).slice(0, rollbackIndex(st)) });
  return regenStudio(st);
}
