// Update notice: an installed copy checks the release page (engine/updater.py via /api/update/*) at start and
// every few hours. When a newer version is out, a pill in the top bar offers to install it; the engine updates
// the program files, restarts, and the window reloads. Development checkouts never show it.
import { scheduleSave } from './state.js';
import { api, el, modal, toast } from './util.js';

const POLL_MS = 30 * 60 * 1000;
let pill = null;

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
  p.title = `Installed: ${st.current || 'unknown'}. Click to install ${st.latest}.`;
  p._st = st;
}

async function offer() {
  const st = pill._st;
  if (!st) return;
  const r = await modal('Install the update?',
    el('div', {}, `GromaCAD ${st.latest} is out (you have ${st.current || 'an older version'}). ` +
      'Installing restarts the engine; your documents are saved first and are not touched by the update.'),
    [{ label: 'Later', value: null }, { label: 'Install and restart', primary: true, value: 'go' }]);
  if (r !== 'go') return;
  try { await scheduleSave.flush(); } catch { /* nothing to save */ }
  try {
    await api('/api/update/apply', {});
  } catch (e) { toast('Update failed: ' + e.message, 5000); return; }
  show({ ...st, applying: true, available: true });
  toast('Updating GromaCAD… the window reloads when it is done', 8000);
  const t0 = Date.now();
  await new Promise((res) => setTimeout(res, 3000));
  while (Date.now() - t0 < 10 * 60 * 1000) {         // a new FreeCAD runtime can take a while to download
    try { const s = await api('/api/status'); if (s.engine) { location.reload(); return; } } catch { /* still restarting */ }
    await new Promise((res) => setTimeout(res, 2000));
  }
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
