// Window log: errors, failed or slow engine calls, engine state changes and long rebuilds, sent to the engine's
// log (logs/engine.log, lines start with "window <id>:") so one file tells what both sides saw and when.
// Dependency-free: util.js and state.js import it.

const queue = [];
let client = 'ui';
let timer = 0;
let sending = false;
let dropped = 0;
const MAX_QUEUE = 200;

// the last lines this window logged (for error reports) and who wants to hear about errors (ui/js/report.js)
export const recent = [];
const errorListeners = [];
export function onLogError(fn) { errorListeners.push(fn); }

export function setLogClient(id) { client = id || client; }

export function log(level, msg) {
  msg = String(msg).slice(0, 1500);
  recent.push(`${new Date().toISOString().slice(11, 23)} ${level.toUpperCase()} ${msg}`);
  if (recent.length > 100) recent.shift();
  if (level === 'error') for (const fn of errorListeners) { try { fn(msg); } catch { /* never let reporting throw */ } }
  if (queue.length >= MAX_QUEUE) { dropped++; return; }
  queue.push({ t: Date.now(), level, msg });
  (level === 'error' ? console.error : level === 'warn' ? console.warn : console.info).call(console, '[groma]', msg);
  if (!timer) timer = setTimeout(flush, level === 'error' ? 200 : 2000);
}
export const logInfo = (m) => log('info', m);
export const logWarn = (m) => log('warn', m);
export const logError = (m) => log('error', m);

function body() {
  const lines = queue.splice(0, 50);
  if (dropped) { lines.push({ t: Date.now(), level: 'warn', msg: `${dropped} log lines dropped (too many at once)` }); dropped = 0; }
  return JSON.stringify({ client, lines });
}

async function flush() {
  timer = 0;
  if (sending || !queue.length) return;
  sending = true;
  const b = body();
  try {
    // plain fetch, not api(): a failing log call must not log itself
    await fetch('/api/ui/log', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: b });
  } catch {
    // engine unreachable: put the lines back (oldest first) and try again later
    try { queue.unshift(...JSON.parse(b).lines.slice(0, MAX_QUEUE - queue.length)); } catch { /* ignore */ }
    sending = false;
    timer = setTimeout(flush, 5000);
    return;
  }
  sending = false;
  if (queue.length) timer = setTimeout(flush, 300);
}

// uncaught errors anywhere in the window
window.addEventListener('error', (e) => {
  const where = e.filename ? ` (${e.filename.split('/').pop()}:${e.lineno})` : '';
  logError(`uncaught: ${e.message}${where}${e.error?.stack ? '\n' + e.error.stack.split('\n').slice(0, 6).join('\n') : ''}`);
});
window.addEventListener('unhandledrejection', (e) => {
  const r = e.reason;
  if (r?.status >= 400 && r.status < 500) {
    // the engine said no for a reason the user can fix (a missing pick, a bad name): show its message, don't report it
    log('warn', `not done: ${r.message}`);
    if (r.status !== 409) notice(r.message);
    return;
  }
  logError(`unhandled promise rejection: ${r?.message || r}${r?.stack ? '\n' + String(r.stack).split('\n').slice(0, 6).join('\n') : ''}`);
});
// a plain message in the toast line (util.js's toast; this file can't import util.js, util.js imports it)
let noticeT = 0;
function notice(msg) {
  const t = document.getElementById('toast');
  if (!t || !msg) return;
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(noticeT);
  noticeT = setTimeout(() => (t.hidden = true), Math.min(9000, 2500 + msg.length * 40));
}
// the window closes or reloads: send what is left
window.addEventListener('pagehide', () => {
  log('info', 'window closing or reloading');
  if (queue.length) navigator.sendBeacon?.('/api/ui/log', new Blob([body()], { type: 'application/json' }));
});
