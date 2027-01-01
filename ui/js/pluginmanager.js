// The Plugins window (engine menu > Plugins…): what is installed, on and off, plugins other people made, and the warning
// that comes before one of those runs. The engine side is engine/userplugins.py (/api/user-plugins/*); loading plugins
// into the window is plugins.js. Changes take effect when the engine restarts.
import { PLUGIN_API_VERSION, pluginErrors } from './plugins.js';
import { api, el, modal, toast } from './util.js';

const call = (action, body = {}) => api('/api/user-plugins/' + action, body);
const USES = { network: 'the internet', files: 'files on this computer', processes: 'other programs' };

async function attempt(fn, done) {
  try {
    const r = await fn();
    if (done) toast(done, 4000);
    return r;
  } catch (e) { toast(e.message, 7000); return null; }
}

// ---------------------------------------------------------------- the warning
const size = (b) => (b > 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} kB`);

// Shows what is about to run and asks. The answer must be a real click: a script or an agent can't press Run it.
async function warn(r) {
  const row = (k, ...v) => el('tr', {}, el('th', {}, k), el('td', {}, ...v));
  const uses = r.permissions.map((p) => (r.new_permissions?.includes(p) ? el('b', {}, `${USES[p]} (new in this version)`) : USES[p]));
  const body = el('div', { class: 'plugin-warning' },
    el('div', { class: 'pw-box' },
      el('b', {}, 'This plugin is not official.'),
      ' GromaCAD did not make it or check it. Run it only if it comes from a source you trust.',
      el('div', {}, 'A plugin can do anything on this computer that you can do, such as reading and changing your files and using the internet.')),
    el('table', {},
      row('Plugin', el('b', {}, r.name), ` ${r.version}`, r.author ? ` by ${r.author}` : ''),
      r.description ? row('What it says', r.description) : null,
      row('Came from', r.source),
      row('It says it uses', ...(uses.length ? uses.flatMap((u, i) => (i ? [', ', u] : [u])) : ['nothing outside GromaCAD'])),
      row('Updates', r.updates_from ? `offered from ${r.updates_from}` : 'none offered', r.updates_moved && r.updates_from ? el('b', {}, ' (a new address)') : ''),
      row('Size', `${r.files} files, ${size(r.bytes)}`),
      r.replaces ? row('Replaces', `${r.replaces}${r.older ? ' (this one is older)' : ''}`) : null,
      r.missing.length ? row('Also needs', `the plugin${r.missing.length > 1 ? 's' : ''} ${r.missing.join(', ')}, not installed here`) : null),
    r.changed ? el('p', {}, 'Its files changed since you allowed it. If you did not change them yourself, don’t run it.') : null,
    r.changelog ? el('details', {}, el('summary', {}, 'What is new'), el('pre', { class: 'upd-log' }, r.changelog)) : null);
  const go = await modal(r.replaces ? `Update “${r.name}” and run it?` : `Run “${r.name}”?`, body,
    [{ label: r.replaces ? `Keep ${r.replaces}` : 'Don’t run', primary: true, value: 'no' }, { label: 'Run it', value: 'go', human: true }]);
  if (go === 'go') {
    return !!await attempt(() => call('accept', { id: r.id, hash: r.hash }), `${r.name} starts when the engine restarts`);
  }
  if (go === 'no' && r.incoming) await attempt(() => call('decline', { id: r.id }));
  return false;
}

// one warning at a time: agents can bring in several plugins
let asking = Promise.resolve();
let redrawOpen = null;         // the open Plugins window
function ask(get) {
  const p = asking.then(async () => {
    const r = await attempt(get);
    const ok = r ? await warn(r) : false;
    await redrawOpen?.();
    return ok;
  });
  asking = p.catch(() => {});
  return p;
}

// an agent brought in a plugin (or turned on one that needs the OK): show its warning, then the list with Restart
export async function askAboutPlugin(id) {
  if (await ask(() => call('review', { id })) && !redrawOpen) showPlugins();
}

// ---------------------------------------------------------------- a line with a bar: uploads and downloads
function progressLine(onStop) {
  const text = el('span', { class: 'pl-text' });
  const fill = el('div');
  const bar = el('div', { class: 'pl-bar' }, fill);
  const line = el('div', { class: 'pl-line', role: 'status' }, text, bar, el('button', { class: 'btn', onclick: onStop }, 'Stop'));
  return { line, set(t, p) {
    text.textContent = t;
    bar.classList.toggle('unknown', p == null);
    fill.style.width = p == null ? '' : `${Math.round(p * 100)}%`;
  } };
}

// send the file with its real progress; fetch() can't tell how far an upload is
function upload(file, show, signal) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    signal.addEventListener('abort', () => x.abort());
    x.open('POST', `/api/user-plugins/upload?name=${encodeURIComponent(file.name)}`);
    x.setRequestHeader('X-Groma-Window', '1');
    x.upload.onprogress = (e) => show(`Reading ${file.name}`, e.lengthComputable ? e.loaded / e.total : null);
    x.upload.onload = () => show('Unpacking and checking it', null);
    x.onabort = () => resolve(null);
    x.onerror = () => reject(new Error('The engine did not answer'));
    x.onload = () => {
      let r = {};
      try { r = JSON.parse(x.responseText); } catch { /* not an answer */ }
      if (x.status === 200) resolve(r); else reject(new Error(r.error || `The file could not be added (${x.status})`));
    };
    x.send(file);
  });
}

async function addFile(file, place) {
  const stop = new AbortController();
  const p = progressLine(() => stop.abort());
  p.set(`Reading ${file.name}`, 0);
  place.replaceChildren(p.line);
  const r = await attempt(() => upload(file, p.set, stop.signal));
  place.replaceChildren();
  if (r) await ask(async () => r);
}

// download an update in the engine, then the same warning as for a file
async function getUpdate(id, place) {
  const job = await attempt(() => call('update', { id }));
  if (!job) return;
  const p = progressLine(() => call('stop', { id: job.job }).catch(() => {}));
  place.replaceChildren(p.line);
  try {
    for (;;) {
      const s = await call('job', { id: job.job });
      if (s.state === 'done') { place.replaceChildren(); await ask(async () => s.result); return; }
      if (s.state === 'stopped') return;
      if (s.state === 'error') throw new Error(s.error);
      p.set(s.stage + (s.bytes ? ` ${size(s.bytes)}${s.total ? ` of ${size(s.total)}` : ''}` : ''), s.progress);
      await new Promise((r) => setTimeout(r, 250));
    }
  } catch (e) { toast(e.message, 7000); } finally { place.replaceChildren(); }
}

// ---------------------------------------------------------------- the list
export function restartRow() {
  return el('div', { class: 'upd-restart', hidden: true }, 'Plugin changes take effect when the engine restarts.',
    el('button', { class: 'btn primary', onclick: async () => (await import('./enginectl.js')).restartEngine('plugin changes') }, 'Restart engine now'));
}

// -> [text, is it a problem]
function status(p) {
  const pend = p.pending;
  if (pend) {
    return [pend.action === 'remove' ? 'Goes when the engine restarts' : pend.action === 'rollback' ? `Goes back to ${pend.version} when the engine restarts`
      : `${p.loaded ? `${pend.version} starts` : 'Starts'} when the engine restarts`, false];
  }
  if (!p.on) return [p.stopped ? `T${p.stopped.slice(1)}` : p.loaded ? 'Turns off when the engine restarts' : 'Turned off', !!p.stopped];
  if (p.accepted) return ['Starts when the engine restarts', false];
  if (p.needs_ok) return [p.needs_ok === 'changed' ? 'Not running: its files changed since you allowed it' : 'Not running: needs your OK', true];
  if (!p.enabled && !p.duplicate) return ['Turns on when the engine restarts', false];
  const err = pluginErrors()[p.id] || p.error;
  if (err) return [`${p.loaded ? 'Running, with a problem' : 'Not running'}: ${err}`, true];
  return [p.loaded ? 'Running' : 'Not running', false];
}

function pluginRow(p, redraw) {
  const [text, bad] = status(p);
  const act = (action, body, done) => async () => { await attempt(() => call(action, { id: p.id, ...body }), done); redraw(); };
  const btn = (label, fn, title) => el('button', { class: 'btn', onclick: fn, title }, label);
  const btns = [];
  if (p.pending) btns.push(btn('Undo', act('cancel')));
  else if (!p.duplicate && !p.official) {
    if (p.needs_ok && !p.accepted) btns.push(btn('Decide…', () => ask(() => call('review', { id: p.id }))));
    if (p.previous) btns.push(btn(`Back to ${p.previous}`, act('rollback')));
    btns.push(btn('Remove', async () => {
      const r = await modal(`Remove ${p.name}?`, el('p', {}, `Documents that use it keep everything, but what it made can’t be rebuilt until it is back. Its files are kept in the plugin-installs/removed folder.`),
        [{ label: 'Keep it', value: 'no' }, { label: 'Remove', primary: true, value: 'go' }]);
      if (r === 'go') act('remove')();
    }));
  }
  const sw = el('input', { type: 'checkbox', role: 'switch', class: 'switch', checked: p.on && !(p.needs_ok && !p.accepted), disabled: !!(p.duplicate || p.pending),
    'aria-label': `${p.name} on`, title: p.on ? 'Turn it off' : 'Turn it on', onchange: async (e) => {
      const r = await attempt(() => call('enable', { id: p.id, on: e.target.checked }));
      if (r?.needs_ok) await ask(() => call('review', { id: p.id }));
      redraw();
    } });
  return el('div', { class: 'pm-row', 'data-plugin': p.id }, sw,
    el('div', { class: 'pm-what' }, el('b', {}, p.name), ` ${p.version || ''}`, p.author ? el('span', { class: 'muted' }, ` by ${p.author}`) : null,
      p.description ? el('div', { class: 'muted' }, p.description) : null,
      el('div', { class: 'pm-status' + (bad ? ' err' : '') }, text)),
    ...btns);
}

export function showPlugins() {
  const list = el('div', {}, el('p', { class: 'muted' }, 'Reading the list…'));
  const restart = restartRow();
  const place = el('div');
  const pick = el('input', { type: 'file', accept: '.zip,application/zip', hidden: true, onchange: async () => {
    const f = pick.files[0];
    pick.value = '';
    if (f) { add.disabled = true; await addFile(f, place); add.disabled = false; redraw(); }
  } });
  const add = el('button', { class: 'btn', onclick: () => pick.click() }, 'Add a plugin from a file…');
  const redraw = async () => {
    let r;
    try { r = await call('list'); } catch (e) { list.replaceChildren(el('p', { class: 'err' }, e.message)); return; }
    const own = r.plugins.filter((p) => p.official), others = r.plugins.filter((p) => !p.official);
    list.replaceChildren(
      ...r.failed.map((t) => el('p', { class: 'err' }, t)),
      el('h4', {}, 'From GromaCAD'), ...own.map((p) => pluginRow(p, redraw)),
      el('h4', {}, 'From other people'),
      ...r.waiting.map((w) => el('div', { class: 'pm-row', 'data-waiting': w.id },
        el('div', { class: 'pm-what' }, el('b', {}, w.name), ` ${w.version}`, el('div', { class: 'pm-status err' }, `From ${w.source}. Waits for your answer`)),
        el('button', { class: 'btn', onclick: () => ask(() => call('review', { id: w.id })) }, 'Decide…'),
        el('button', { class: 'btn', onclick: async () => { await attempt(() => call('decline', { id: w.id })); redraw(); } }, 'Discard'))),
      ...others.map((p) => pluginRow(p, redraw)),
      others.length || r.waiting.length ? '' : el('p', { class: 'muted' }, 'None yet. A plugin is a .zip file that adds tools, features or tabs to GromaCAD.'));
    restart.hidden = !r.restart;
  };
  redrawOpen = redraw;
  redraw();
  const body = el('div', { class: 'plugins-list' }, list, place,
    el('div', { class: 'pm-foot' }, add, pick,
      el('button', { class: 'btn', onclick: async () => (await import('./updates.js')).showUpdates() }, 'Updates…'),
      el('span', { class: 'muted' }, `Plugin API ${PLUGIN_API_VERSION}`)),
    restart);
  return modal('Plugins', body).finally(() => { if (redrawOpen === redraw) redrawOpen = null; });
}

// ---------------------------------------------------------------- their part of the Updates page (updates.js)
export function updateRows(onPending) {
  const box = el('div', { class: 'upd-others' });
  const draw = async () => {
    let r;
    try { r = await call('list'); } catch { return; }
    const others = r.plugins.filter((p) => !p.official && !p.duplicate && !p.needs_ok);
    onPending(others.some((p) => p.pending));
    box.replaceChildren(...(others.length ? [el('h4', {}, 'Plugins from other people')] : []), ...others.map((p) => {
      const text = el('span', { class: 'muted upd-status' }), ver = el('span', { class: 'upd-ver' }, p.version), btns = el('span'), below = el('div');
      if (p.pending) text.textContent = status(p)[0];
      else if (!p.updates) text.textContent = 'does not say where its updates are; add a newer file yourself';
      else {
        text.textContent = `asking ${new URL(p.updates).hostname}…`;
        call('check', { id: p.id }).then((u) => {
          text.textContent = u.reason || (u.available ? `update available from ${u.host}` : 'up to date');
          text.classList.toggle('err', !!u.reason);
          if (!u.available) return;
          ver.textContent = `${u.installed} → ${u.latest}`;
          const b = el('button', { class: 'btn primary', onclick: async () => { b.disabled = true; await getUpdate(p.id, below); draw(); } }, 'Update…');
          btns.append(b);
          if (u.changelog) below.before(el('details', {}, el('summary', {}, 'What is new'), el('pre', { class: 'upd-log' }, u.changelog)));
        }, (e) => { text.textContent = e.message; text.classList.add('err'); });
      }
      return el('div', { class: 'upd-row', 'data-plugin': p.id },
        el('div', { class: 'upd-head' }, el('b', {}, p.name), ver, text, el('span', { class: 'grow' }), btns), below);
    }));
  };
  draw();
  return box;
}
