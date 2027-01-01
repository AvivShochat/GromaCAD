// Update notice: an installed copy checks the release page (engine/updater.py via /api/update/*) at start and
// every few hours. When a newer version is out, a pill in the top bar offers to install it; the engine updates
// the program files, restarts, and the window reloads. Development checkouts never show it.
// The Updates page (engine menu > Updates…, showUpdates) lists GromaCAD and its official plugins with their
// changelogs (engine/pluginupdates.py via /api/plugin-updates/*). Nothing installs without a click; plugin changes
// take effect when the engine restarts.
import { scheduleSave } from './state.js';
import { begin } from './activity.js';
import { api, el, modal, toast } from './util.js';

const POLL_MS = 30 * 60 * 1000;
let pill = null;
// v0.30-dev, a build from develop, is shown as "0.30 Experimental"
export const verName = (b) => b && b.replace(/^v(.+)-dev$/, '$1 Experimental');

function ensurePill() {
  if (pill) return pill;
  pill = el('button', { class: 'update-pill', id: 'updatePill', hidden: true });
  document.getElementById('engineStatus').before(pill);
  pill.addEventListener('click', offer);
  return pill;
}

function show(st) {
  const p = ensurePill();
  if (st.pending_restart) {
    p.hidden = false; p.disabled = true;
    p.textContent = 'Close and reopen GromaCAD to finish the update';
    return;
  }
  p.disabled = !!st.applying;
  p.hidden = !st.available;
  p.textContent = st.applying ? 'Updating…' : `Update ${st.latest} available`;
  p.title = `Installed: ${verName(st.current) || 'unknown'}. Click to install ${st.latest}.`;
  p._st = st;
}

// plugins a core update would turn off (installed plugins written for another plugin API)
function breaksNote(st) {
  if (!st.breaks?.length) return null;
  return el('div', { class: 'update-breaks' },
    el('b', {}, `This update turns off ${st.breaks.length === 1 ? 'a plugin' : `${st.breaks.length} plugins`}:`),
    el('ul', {}, st.breaks.map((b) => el('li', {}, `${b.name} ${b.version} (needs plugin API ${b.api}; GromaCAD ${st.latest} has ${st.plugin_api})`))),
    el('div', { class: 'muted' }, 'Their documents keep everything; the features that need them wait until a version that fits is installed.'));
}

async function offer() {
  const st = pill._st;
  if (!st) return;
  const r = await modal('Install the update?',
    el('div', {}, el('div', {}, `GromaCAD ${st.latest} is out (you have ${verName(st.current) || 'an older version'}). ` +
      'Installing restarts the engine; your documents are saved first and are not touched by the update.'), breaksNote(st)),
    [{ label: 'Later', value: null }, { label: 'Install and restart', primary: true, value: 'go' }]);
  if (r !== 'go') return;
  await installCore(st);
}

async function installCore(st) {
  try { await scheduleSave.flush(); } catch { /* nothing to save */ }
  try {
    const r = await api('/api/update/apply', {});       // downloads first, with its own line and Stop
    if (r.error) throw new Error(r.error);
  } catch (e) { toast(e.stopped ? 'Update stopped. Nothing was changed' : 'Update failed: ' + e.message, 5000); return; }
  const wait = begin('Installing the update. The window reloads when it is done', { after: 0 });
  show({ ...st, applying: true, available: true });
  const t0 = Date.now();
  await new Promise((res) => setTimeout(res, 3000));
  while (Date.now() - t0 < 10 * 60 * 1000) {         // a new FreeCAD runtime can take a while to download
    try { const s = await api('/api/status'); if (s.engine) { location.reload(); return; } } catch { /* still restarting */ }
    await new Promise((res) => setTimeout(res, 2000));
  }
  wait.end();
  toast('The engine did not come back; see update.log in the GromaCAD folder', 8000);
}

export async function checkForUpdates(refresh = false) {
  try {
    const st = refresh ? await api('/api/update/check', {}) : await api('/api/update/status');
    if (st.disabled) return st;
    show(st);
    return st;
  } catch { return null; }
}

export function startUpdateChecks() {
  checkForUpdates();
  setInterval(() => checkForUpdates(), POLL_MS);
}

// ---------------------------------------------------------------- the Updates page
let restartNeeded = false;

async function pluginAction(action, body, done) {
  let r;
  try { r = await api('/api/plugin-updates/' + action, body); } catch (e) { toast(e.message, 6000); return null; }
  if (r.error) { toast(r.error, 7000); return null; }
  if (r.restart) restartNeeded = true;
  if (done) toast(done, 4000);
  return r;
}

function pluginRow(p, redraw) {
  const btns = [];
  const pend = p.pending;
  if (pend) {
    btns.push(el('button', { class: 'btn', onclick: async () => { await pluginAction('cancel', { id: p.id }); redraw(); } }, 'Cancel'));
  } else {
    if (p.available && p.compatible) {
      btns.push(el('button', { class: 'btn primary', onclick: async (e) => {
        e.target.disabled = true; e.target.textContent = 'Downloading…';
        await pluginAction('install', { id: p.id, version: p.latest }, `${p.name} ${p.latest} is ready: restart the engine to finish`);
        redraw();
      } }, p.new ? 'Add' : 'Update'));
    }
    if (p.previous) btns.push(el('button', { class: 'btn', title: `Go back to ${p.previous}`, onclick: async () => { await pluginAction('rollback', { id: p.id }); redraw(); } }, `Back to ${p.previous}`));
    if (p.source === 'update') btns.push(el('button', { class: 'btn', title: 'Use the version that came with GromaCAD', onclick: async () => { await pluginAction('remove', { id: p.id }); redraw(); } }, 'Use bundled'));
  }
  const ver = p.installed ? (p.available ? `${p.installed} → ${p.latest}` : p.installed) : `new: ${p.latest}`;
  const status = pend ? (pend.action === 'install' ? `${pend.version} downloaded and checked: restart the engine to finish`
    : pend.action === 'rollback' ? `going back to ${pend.version} when the engine restarts` : 'the bundled version comes back when the engine restarts')
    : p.reason || (p.available ? (p.dev ? 'development build' : 'update available') : p.installed ? 'up to date' : '');
  return el('div', { class: 'upd-row', 'data-plugin': p.id },
    el('div', { class: 'upd-head' }, el('b', {}, p.name), el('span', { class: 'upd-ver' }, ver),
      el('span', { class: 'muted upd-status' + (p.reason ? ' err' : '') }, status), el('span', { class: 'grow' }), ...btns),
    p.changelog && p.available ? el('details', {}, el('summary', {}, 'What is new'), el('pre', { class: 'upd-log' }, p.changelog)) : null);
}

export async function showUpdates() {
  const body = el('div', { class: 'updates-page' }, el('p', { class: 'muted' }, 'Checking…'));
  const redraw = async () => {
    let core = null, pl = null;
    [core, pl] = await Promise.all([
      api('/api/update/check', {}).catch((e) => ({ error: e.message })),
      api('/api/plugin-updates/check', {}).catch((e) => ({ error: e.message, plugins: [] })),
    ]);
    const coreRow = el('div', { class: 'upd-row', 'data-plugin': 'core' },
      el('div', { class: 'upd-head' }, el('b', {}, 'GromaCAD'),
        el('span', { class: 'upd-ver' }, core.available ? `${verName(core.current) || '?'} → ${core.latest}` : (verName(core.current) || 'development copy')),
        el('span', { class: 'muted upd-status' }, core.disabled ? `updates are off here (${core.disabled})` : core.error ? core.error : core.available ? 'update available' : 'up to date'),
        el('span', { class: 'grow' }),
        core.available ? el('button', { class: 'btn primary', onclick: async () => {
          const r = await modal('Install the update?', el('div', {}, el('div', {}, `Install GromaCAD ${core.latest}? Installing restarts the engine.`), breaksNote(core)),
            [{ label: 'Later', value: null }, { label: 'Install and restart', primary: true, value: 'go' }]);
          if (r === 'go') installCore(core);
        } }, 'Update…') : null),
      breaksNote(core));
    const devBox = el('input', { type: 'checkbox', checked: !!pl.dev, onchange: async (e) => { await pluginAction('settings', { dev: e.target.checked }); redraw(); } });
    body.replaceChildren(...[
      coreRow,
      el('h4', {}, 'Plugins'),
      pl.error ? el('p', { class: 'muted err' }, pl.error) : null,
      pl.refused?.length ? el('p', { class: 'err' }, `Refused (bad signature): ${pl.refused.join(', ')}`) : null,
      ...(pl.plugins || []).map((p) => pluginRow(p, redraw)),
      (pl.plugins || []).length ? null : el('p', { class: 'muted' }, 'No plugin updates.'),
      el('label', { class: 'upd-dev' }, devBox, ' Show development builds of plugins (may be unfinished)'),
      restartNeeded || (pl.plugins || []).some((p) => p.pending)
        ? el('div', { class: 'upd-restart' }, 'Plugin changes take effect when the engine restarts.',
          el('button', { class: 'btn primary', onclick: async () => {
            try { await scheduleSave.flush(); } catch { /* nothing to save */ }
            const { restartEngine } = await import('./enginectl.js');
            restartEngine('plugin update');
          } }, 'Restart engine now'))
        : null].filter(Boolean));
  };
  redraw();
  return modal('Updates', body);
}
