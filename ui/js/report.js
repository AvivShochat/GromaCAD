// Error reports: when something goes wrong (an uncaught window error, an engine error, an engine that crashed last
// time) a dialog offers to copy the logs and open a pre-filled GitHub issue, so the developer hears about it.
// The engine builds the report (POST /api/report, engine/report.py) with the user name, folders, network
// addresses and the server-mode access code removed. The issue page is opened in the system browser (where the
// user is signed in to GitHub); the URL carries as much of the report as fits and the whole report is on the
// clipboard. A red "Error" pill in the top bar reopens the dialog; "Report a problem" in the engine menu opens it
// any time. Auto-opened at most once a minute, never twice for the same error, never over another dialog.
import { api, el, toast } from './util.js';
import { onLogError, recent } from './log.js';

const ISSUES = 'https://github.com/AvivShochat/GromaCAD/issues/new';
const MAX_URL = 7000;          // GitHub refuses much longer new-issue URLs
const GAP_MS = 60000;          // auto-open at most this often
const QUIET_KEY = 'groma.errReport.quiet';

const pending = [];            // errors not yet seen in the dialog: {msg, src}
const shown = new Set();       // error signatures already shown this session
let lastAuto = 0;
let open = false;
let pill = null;
let waitT = 0;

// ---------------------------------------------------------------- which errors count
const IGNORE = [
  /ResizeObserver loop/i,
  /chrome-extension:|moz-extension:/i,
  /Failed to fetch|NetworkError|Load failed|AbortError|signal is aborted|The operation was aborted/i,   // engine restarting
  /could not reach the engine|"Engine offline"/i,     // the offline banner and Restart button handle these
];

function windowError(msg) {
  if (IGNORE.some((r) => r.test(msg))) return;
  if (!/^uncaught|^unhandled promise rejection| -> 5\d\d:/.test(msg)) return;   // real failures, not user mistakes
  noteError(msg.split('\n')[0], 'window');
}

// the engine's error count (from /api/ui/poll in main.js): new engine errors since this window last looked
export function engineErrors(n, last, boot) {
  if (n == null || !boot) return;
  const key = `groma.errSeen.${boot}`;
  const seen = +(sessionStorage.getItem(key) || 0);
  if (n <= seen) return;
  sessionStorage.setItem(key, String(n));
  noteError(`engine: ${last || 'an error was logged'}${n - seen > 1 ? ` (and ${n - seen - 1} more)` : ''}`, 'engine');
}

// the previous engine crashed (a native crash dump in logs/crash.log): offer a report once per engine start
export function engineCrashed(boot) {
  const key = `groma.crashSeen.${boot}`;
  if (sessionStorage.getItem(key)) return;
  sessionStorage.setItem(key, '1');
  noteError('The GromaCAD engine crashed the last time it ran', 'crash');
}

// "uncaught: Uncaught TypeError: x is null (sketch.js:12)" -> "TypeError: x is null (sketch.js:12)"
function shortMsg(msg) {
  return scrub(msg || '').replace(/^(engine|uncaught|unhandled promise rejection):\s*/i, '').replace(/^Uncaught\s+/, '');
}

function sig(msg) { return msg.replace(/\d+(\.\d+)?/g, '#').slice(0, 160); }

function noteError(msg, src) {
  pending.push({ msg, src });
  if (pending.length > 20) pending.shift();
  showPill();
  const s = sig(msg);
  if (shown.has(s)) return;
  shown.add(s);
  autoOpen();
}

function autoOpen() {
  if (open || sessionStorage.getItem(QUIET_KEY)) return;
  const busy = document.querySelector('.modal-back') ||
    Date.now() - lastAuto < GAP_MS;
  if (busy) {   // wait for the other dialog to close (or the gap to pass) and try again
    clearTimeout(waitT);
    waitT = setTimeout(autoOpen, 2000);
    return;
  }
  if (!pending.length) return;
  lastAuto = Date.now();
  openReport();
}

function showPill() {
  if (!pill) {
    pill = el('button', { class: 'error-pill', id: 'errorPill', title: 'Something went wrong. Click to report it.',
      onclick: () => openReport() });
    document.getElementById('engineStatus')?.before(pill);
  }
  pill.hidden = false;
  pill.textContent = pending.length > 1 ? `${pending.length} errors` : 'Error';
}

// ---------------------------------------------------------------- scrubbing in the window (engine unreachable)
// The engine scrubs its report; this covers the window's own lines when the engine can't be asked.
export function scrub(s) {
  return String(s)
    .replace(/(bearer\s+)[^\s"',;]+/gi, '$1<hidden>')
    .replace(/([?&](?:code|token|key|access_code)=)[^&\s"']+/gi, '$1<hidden>')
    .replace(/(access code:?\s+)(?!<)\S+/gi, '$1<hidden>')
    .replace(/\b[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}\b/gi, '<access code>')
    .replace(/\b([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)[^\\/\s"':]+/gi, '$1<user>')
    .replace(/(\/home\/|\/Users\/|\/var\/home\/)[^/\s"':]+/g, '$1<user>')
    .replace(/\b[\w.+-]+@[\w-]+\.[\w.-]+\b/g, '<email>')
    .replace(/\b(?!127\.)(?:\d{1,3}\.){3}\d{1,3}\b/g, '<address>')
    .replace(/(https?:\/\/)(?!127\.|localhost|\[::1\])[^/\s:]+/g, '$1<address>');
}

async function buildReport(why) {
  const win = recent.map(scrub);
  try {
    const r = await api('/api/report', { why, window: win });
    return r.text;
  } catch {
    return scrub([
      `GromaCAD error report (${new Date().toISOString().slice(0, 16).replace('T', ' ')})`, '',
      `What happened: ${why}`,
      'The engine could not be reached, so only the window log is here.',
      `Browser: ${navigator.userAgent}`, '',
      '--- Window ---', ...win,
    ].join('\n'));
  }
}

// ---------------------------------------------------------------- the GitHub issue
function issueUrl(title, report) {
  const intro = [
    '**What were you doing when it happened?**', '', '(describe here)', '',
    '**Logs** (made by GromaCAD; user names, folders, addresses and access codes removed)', '',
  ].join('\n');
  const enc = (body) => `${ISSUES}?labels=bug&title=${encodeURIComponent(title)}&body=${encodeURIComponent(body)}`;
  const full = `${intro}\`\`\`\n${report}\n\`\`\`\n`;
  if (enc(full).length <= MAX_URL) return { url: enc(full), cut: false };
  // keep the top of the report (summary, warnings and errors come first) and cut whole lines from the end
  const lines = report.split('\n');
  let lo = 0, hi = lines.length;
  const body = (k) => `${intro}\`\`\`\n${lines.slice(0, k).join('\n')}\n…\n\`\`\`\n` +
    '_The log was too long for the link: the full log is on the clipboard. Paste it here (Ctrl+V)._\n';
  while (lo < hi) {                       // the most lines that fit
    const mid = Math.ceil((lo + hi) / 2);
    if (enc(body(mid)).length <= MAX_URL) lo = mid; else hi = mid - 1;
  }
  return { url: enc(body(lo)), cut: true };
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = el('textarea', { style: { position: 'fixed', left: '-9999px' } });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { /* no clipboard */ }
    ta.remove();
    return ok;
  }
}

// The window is on the engine's own computer (not a remote window from another computer on the network)
const LOCAL = /^(127\.0\.0\.1|localhost|\[::1\])$/.test(location.hostname);

// Called straight from the button's click, so the browser lets this window open the issue tab: a window.open()
// after an await is no longer "from a click" and popup blockers stop it (that broke the button on remote windows).
function openIssue(title, report) {
  const { url, cut } = issueUrl(title, report);
  const copying = copyText(report);           // starts inside the click too (the clipboard also wants one)
  let tab = null;
  if (!LOCAL) {                               // a remote window: open the page here, on the user's computer
    tab = window.open(url, '_blank');         // no 'noopener' here: with it window.open always returns null
    if (tab) { try { tab.opener = null; } catch { /* other origin already */ } }
  }
  (async () => {
    const copied = await copying;
    let opened = !!tab;
    if (LOCAL) {                              // the engine opens the system browser (signed in to GitHub there)
      try { opened = (await api('/api/report/open', { url })).opened; } catch { /* engine down */ }
      if (!opened) opened = !!window.open(url, '_blank');
    }
    toast(!opened ? `Your browser blocked the new tab. The report is ${copied ? 'on the clipboard' : 'in this dialog (Copy logs)'}: ` +
      'post it at github.com/AvivShochat/GromaCAD/issues/new, or allow pop-ups for GromaCAD and press Report on GitHub again.'
      : cut ? (copied ? 'Issue page opened in your browser. The log was long: the full log is on the clipboard, paste it into the issue.'
        : 'Issue page opened in your browser. The log was cut to fit; use "Copy logs" for the rest.')
        : `Issue page opened in your browser. Check it and press "Create". If GitHub asks you to sign in first and the ` +
          `issue comes up empty, ${copied ? 'paste the report from the clipboard' : 'use "Copy logs" and paste it'}.`, 9000);
  })();
}

// ---------------------------------------------------------------- the dialog
export async function openReport(manual = false) {
  if (open) return;
  open = true;
  const errs = pending.splice(0);
  if (pill) pill.hidden = true;
  const first = errs[errs.length - 1]?.msg;
  const why = manual && !errs.length ? 'reported from the menu' : errs.map((e) => e.msg).join(' | ').slice(0, 480);
  const title = manual && !errs.length ? 'Problem report' : `Error: ${shortMsg(first).slice(0, 90)}`;

  const ta = el('textarea', { class: 'report-text', readonly: true, spellcheck: 'false' });
  ta.value = 'Collecting the logs…';
  const quiet = el('input', { type: 'checkbox' });
  const back = el('div', { class: 'modal-back' });
  const close = () => {
    if (quiet.checked) sessionStorage.setItem(QUIET_KEY, '1');
    back.remove();
    document.removeEventListener('keydown', onKey);
    open = false;
    if (pending.length) showPill();
  };
  let text = '';
  const copyBtn = el('button', { class: 'btn', onclick: async () => {
    copyBtn.textContent = (await copyText(text)) ? 'Copied' : 'Copy failed';
    setTimeout(() => { copyBtn.textContent = 'Copy logs'; }, 1500);
  } }, 'Copy logs');
  const ghBtn = el('button', { class: 'btn primary', onclick: () => { openIssue(title, text); close(); } },
    'Report on GitHub');
  copyBtn.disabled = ghBtn.disabled = true;

  const intro = manual && !errs.length
    ? 'Send the GromaCAD logs to the developer as a GitHub issue, so a problem can be found and fixed.'
    : errs.length === 1 && errs[0].src === 'crash' ? 'The GromaCAD engine crashed the last time it ran.'
      : `GromaCAD ran into ${errs.length > 1 ? `${errs.length} errors` : 'an error'}${first ? `: ${shortMsg(first).slice(0, 200)}` : ''}`;
  back.append(el('div', { class: 'modal report-modal' },
    el('h3', {}, manual && !errs.length ? 'Report a problem' : 'Something went wrong'),
    el('div', { class: 'mbody' },
      el('p', {}, intro),
      el('p', { class: 'report-note' },
        '"Report on GitHub" copies these logs and opens a new issue for the GromaCAD developer in your browser. ' +
        'You need a GitHub account and to be signed in there (it\'s free). ' +
        'User names, folders, network addresses and access codes are removed. Issues are public: read it before you post. ' +
        'Your design files are not sent.'),
      ta,
      !manual && el('label', { class: 'report-quiet' }, quiet, ' Don\'t open this by itself again until GromaCAD restarts')),
    el('div', { class: 'mfoot' },
      el('button', { class: 'btn', onclick: close }, 'Close'), copyBtn, ghBtn)));
  back.addEventListener('mousedown', (e) => { if (e.target === back) close(); });
  const onKey = (e) => { if (e.key === 'Escape' && back.isConnected && [...document.querySelectorAll('.modal-back')].pop() === back) close(); };
  document.addEventListener('keydown', onKey);
  document.body.append(back);

  text = await buildReport(why);
  ta.value = text;
  copyBtn.disabled = ghBtn.disabled = false;
  ghBtn.focus();
}

// listen from the moment the window loads (main.js imports this module before it starts)
onLogError(windowError);
