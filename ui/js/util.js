import { parseValue } from './mathx.js';
import { icons } from './icons.js';
import { log } from './log.js';
import { follow, label } from './activity.js';
import { send } from './later.js';

export function el(tag, attrs = {}, ...children) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'html') e.innerHTML = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'style' && typeof v === 'object') Object.assign(e.style, v);
    else e.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c == null || c === false) continue;
    e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return e;
}

export const ico = (name, cls = 'ico') => el('span', { class: cls, html: icons[name] || '' });

export function debounce(fn, ms) {
  let t;
  const d = (...a) => { clearTimeout(t); t = setTimeout(() => { t = 0; fn(...a); }, ms); };
  d.flush = (...a) => { clearTimeout(t); t = 0; return fn(...a); };
  d.cancel = () => { clearTimeout(t); t = 0; };
  d.waiting = () => !!t;
  return d;
}

export const uid = (p = 'F') => p + Math.random().toString(36).slice(2, 9);

export const clone = (o) => JSON.parse(JSON.stringify(o));

// Engine calls are logged (ui/js/log.js -> logs/engine.log) when they fail or take long; polls only when they fail.
const QUIET = ['/api/ui/poll', '/api/regen/progress', '/api/progress', '/api/regen/look', '/api/mesh/live', '/api/regen/drop', '/api/sim/job', '/api/gen/result', '/api/gen/preview'];
// opt.what: what the user is waiting for, when activity.js WAITS doesn't say it well enough
export async function api(path, body, { what } = {}) {
  const opt = body === undefined ? {} :
    body instanceof Blob ? { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body }      // a file as it is
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const t0 = performance.now();
  const short = String(path).split('?')[0];
  const slow = setTimeout(() => log('warn', `${short} still waiting for the engine after 15 s`), 15000);
  let r;
  try {
    r = await follow(path, (h) => (opt.headers ? send(path, { ...opt, headers: { ...opt.headers, ...h } }) : fetch(path)),
      { what: what || label(path, body !== undefined), post: body !== undefined });
  } catch (e) {
    if (!QUIET.includes(short) || !api.offline) log('error', `${short} could not reach the engine after ${((performance.now() - t0) / 1000).toFixed(1)} s: ${e.message}`);
    if (QUIET.includes(short)) api.offline = true;
    throw e;
  } finally {
    clearTimeout(slow);
  }
  if (QUIET.includes(short) && api.offline) { api.offline = false; log('info', 'engine reachable again'); }
  const dt = (performance.now() - t0) / 1000;
  if (dt > 15) log('warn', `${short} took ${dt.toFixed(1)} s`);
  const ct = r.headers.get('Content-Type') || '';
  if (!ct.includes('json')) return r;
  const j = await r.json();
  if (!r.ok) {
    if (r.status !== 409 && !j.stopped) log(r.status >= 500 ? 'error' : 'warn', `${short} -> ${r.status}: ${j.error || r.statusText}`);
    const err = new Error(j.error || r.statusText);
    err.stopped = !!j.stopped;
    err.status = r.status;     // 4xx: something the user can fix (log.js shows it as a notice, not an error report)
    throw err;
  }
  return j;
}

/** POST to the engine for an answer that isn't JSON (a file): like fetch, with a line that says what is happening */
/** what a promise gives, or `otherwise` when that takes longer than a moment: for menus and panels, which open at once */
export const soon = (promise, otherwise, ms = 150) => Promise.race([promise, new Promise((r) => setTimeout(r, ms, otherwise))]);
export const engineFetch = (path, body, what) => follow(path, (h) => send(path, { method: 'POST', headers: { 'Content-Type': 'application/json', ...h }, body: JSON.stringify(body) }), what ? { what } : {});

let toastT;
export function toast(msg, ms = 2200) {
  const t = document.getElementById('toast');
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastT);
  toastT = setTimeout(() => (t.hidden = true), ms);
}

// ---- context menus
let openMenu = null;
export function closeMenu() { if (openMenu) { openMenu.remove(); openMenu = null; } }
/** above: the menu opens upwards and y is its lower edge (buttons at the bottom of the window), at most 70% of the window high */
export function contextMenu(x, y, items, { above = false } = {}) {
  closeMenu();
  const m = el('div', { class: 'ctx' }), pad = (it) => (it.indent ? { paddingLeft: 10 + 14 * it.indent + 'px' } : {});
  for (const it of items) {
    if (!it) continue;
    if (it === '-') { if (m.lastChild) m.append(el('div', { class: 'sep' })); continue; }
    if (it.header) { m.append(el('div', { class: 'hdr', style: pad(it) }, it.folder ? ico('folder') : null, it.header)); continue; }
    const row = el('div', { class: 'mi' + (it.disabled ? ' disabled' : '') + (it.current ? ' current' : ''), style: pad(it) },
      it.icon ? ico(it.icon) : el('span', { class: 'ico' }), it.label, it.kbd ? el('span', { class: 'kbd' }, it.kbd) : null);
    if (!it.disabled) row.addEventListener('mousedown', (e) => { e.stopPropagation(); e.preventDefault(); closeMenu(); it.action(); });
    m.append(row);
  }
  // a menu taller than the window scrolls inside it instead of running off the top or bottom
  m.style.maxHeight = (above ? Math.min(y - 4, innerHeight * .7) : innerHeight - 8) + 'px';
  m.style.overflowY = 'auto';
  document.getElementById('menuHost').append(m);
  const r = m.getBoundingClientRect();
  m.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 4)) + 'px';
  m.style.top = Math.max(4, Math.min(above ? y - r.height : y, innerHeight - r.height - 4)) + 'px';
  m.querySelector('.current')?.scrollIntoView({ block: 'nearest' });
  openMenu = m;
  return m;
}
window.addEventListener('mousedown', (e) => { if (openMenu && !openMenu.contains(e.target)) closeMenu(); });

export function modal(title, body, buttons = [{ label: 'Close', primary: true }]) {
  return new Promise((resolve) => {
    const back = el('div', { class: 'modal-back' });
    const close = (v) => { removeEventListener('keydown', esc, true); back.remove(); resolve(v); };
    // Esc closes the newest window only, and the app under it doesn't see the key
    const esc = (e) => { if (e.key !== 'Escape' || [...document.querySelectorAll('.modal-back')].pop() !== back) return; e.preventDefault(); e.stopPropagation(); close(null); };
    addEventListener('keydown', esc, true);
    const foot = el('div', { class: 'mfoot' }, buttons.map((b) =>
      el('button', { class: 'btn' + (b.primary ? ' primary' : ''), onclick: () => close(b.value ?? b.label) }, b.label)));
    back.append(el('div', { class: 'modal' }, el('h3', {}, title), el('div', { class: 'mbody' }, body), foot));
    back.addEventListener('mousedown', (e) => { if (e.target === back) close(null); });
    document.body.append(back);
    const inp = back.querySelector('input');
    if (inp) { inp.focus(); inp.select(); inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') close(buttons.find((b) => b.primary)?.value ?? 'OK'); }); }
  });
}

export async function prompt(title, value = '') {
  const inp = el('input', { type: 'text', value, style: { width: '100%', height: '28px', padding: '0 6px', border: '1px solid #d7dbdf' } });
  const r = await modal(title, inp, [{ label: 'Cancel', value: null }, { label: 'OK', primary: true, value: 'ok' }]);
  return r === 'ok' ? inp.value.trim() : null;
}

// Parse "25", "25 mm", "1 in", "2*3+1" -> mm
// A typed length / angle ('12', '3in', '2.5 cm', '10*2', '30deg', '0.5rad') as mm / deg, NaN when it does not work.
export function parseLength(s, env) { return typeof s === 'number' ? s : parseValue(s, 'length', env); }
export function parseAngle(s, env) { return typeof s === 'number' ? s : parseValue(s, 'angle', env); }

export const fmt = (v, unit = 'mm') => `${+(+v).toFixed(3)} ${unit}`;
