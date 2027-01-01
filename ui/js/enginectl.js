// "Restart engine": a way out when the engine is stuck (a rebuild that never ends, a simulation that hangs).
// Click the engine pill (top right) for the menu; a long "Rebuilding…" and the "Engine offline" banner offer the
// same button. The engine stops its simulations, starts a fresh copy of itself and exits (POST /api/engine/restart,
// no engine lock needed); this window saves first, waits for the new engine and reloads.
import { app, scheduleSave } from './state.js';
import { api, contextMenu, el, modal, toast } from './util.js';
import { log } from './log.js';
import { openReport } from './report.js';
import { MENU_ITEMS } from './plugins.js';
import { showPlugins } from './pluginmanager.js';
import { showUpdates } from './updates.js';

const STUCK_AFTER = 20;   // seconds of "Rebuilding…" before the chip offers a restart
let restarting = false;

async function status() {
  const r = await fetch('/api/status', { cache: 'no-store', signal: AbortSignal.timeout?.(3000) });
  return r.json();
}

export async function restartEngine(why = 'button') {
  if (restarting) return;
  let st = null;
  try { st = await status(); } catch { /* engine not answering at all */ }
  if (!st) {
    await modal('The engine is not running',
      el('p', {}, 'Groma cannot restart an engine that has stopped. Close this window and open Groma again from its shortcut; it starts a new engine.'));
    return;
  }
  if (st.simulations) {
    const ok = await modal('Restart the engine?',
      el('p', {}, `${st.simulations} simulation${st.simulations > 1 ? 's are' : ' is'} running and will be stopped. Your documents are saved.`),
      [{ label: 'Cancel', value: false }, { label: 'Restart engine', primary: true, value: true }]);
    if (!ok) return;
  }
  restarting = true;
  log('warn', `restart engine clicked (${why})${st.busy ? `; engine busy with ${st.busy} for ${st.busy_s} s` : ''}`);
  try { await scheduleSave.flush?.(); } catch { /* the engine may be stuck: the document file is still there */ }
  const pill = document.getElementById('engineStatus');
  pill.className = 'engine-pill restarting';
  pill.textContent = 'Restarting engine…';
  toast('Restarting the engine…', 4000);
  try {
    await api('/api/engine/restart', { why });
  } catch (e) {
    restarting = false;
    toast('Could not restart the engine: ' + e.message, 5000);
    return;
  }
  // wait for the new engine (a new boot id), then reload so every tab is rebuilt from the saved document
  const t0 = Date.now();
  while (Date.now() - t0 < 90000) {
    await new Promise((r) => setTimeout(r, 700));
    try {
      const s = await status();
      if (s.boot && s.boot !== st.boot) { location.reload(); return; }
    } catch { /* still starting */ }
  }
  restarting = false;
  pill.textContent = 'Engine offline';
  toast('The engine did not come back. Open Groma again from its shortcut.', 8000);
}

function engineMenu(e) {
  const r = e.currentTarget.getBoundingClientRect();
  contextMenu(r.left, r.bottom + 4, [
    { header: 'Engine' },
    { label: 'Restart engine (stops simulations)', action: () => restartEngine('engine menu') },
    { label: 'Report a problem…', action: () => openReport(true) },
    { header: 'Plugins' },
    { label: 'Plugins…', action: () => showPlugins() },
    { label: 'Updates…', action: () => showUpdates() },
    ...MENU_ITEMS.engine.map((m) => ({ label: m.label, icon: m.icon, action: m.action })),
  ]);
}

export function initEngineControls() {
  const pill = document.getElementById('engineStatus');
  pill.classList.add('clickable');
  pill.title = 'Engine: click to restart it if Groma is stuck';
  pill.addEventListener('click', engineMenu);

  // a rebuild that keeps waiting: offer the restart right on the chip
  const chip = document.getElementById('rebuildChip');
  const btn = el('button', { class: 'chip-restart', title: 'The engine may be stuck. Restart it (running simulations stop).',
    onclick: () => restartEngine('stuck rebuild') }, 'Restart engine');
  btn.hidden = true;
  chip.append(btn);
  setInterval(() => {
    const m = /(\d+)\s*s/.exec(chip.querySelector('.txt')?.textContent || '');
    btn.hidden = chip.hidden || !m || +m[1] < STUCK_AFTER;
  }, 1000);

  // "Engine offline": a button next to the message (the banner text is rewritten on each state change)
  app.on('engine', () => setTimeout(() => {
    if (app.engine !== 'down') return;
    const b = document.getElementById('banner');
    if (b.hidden || b.querySelector('.banner-restart')) return;
    b.append(' ', el('button', { class: 'banner-restart', onclick: () => restartEngine('offline banner') }, 'Restart engine'));
  }, 0));
}
