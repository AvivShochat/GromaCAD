// What the app is doing right now, for anything that takes longer than a moment: a line at the top of the view with
// what it is, how far it really is, how long it has taken, and Stop. Nobody should ever look at a window that seems to
// do nothing (docs/ARCHITECTURE.md, "Always show what is happening").
//
// Every request to the engine gets such a line by itself once it takes longer than SHOW_AFTER: util.js api() and
// engineFetch() call follow(). WAITS says what to call it. The line asks /api/progress how far the engine is; the
// engine only reports work that is done (engine/progress.py), so the bar never pretends. Without a report there is no
// bar, only the time.
// Rebuilds have their own line (#rebuildChip, main.js paintBusy), drawn with the same paint().

const SHOW_AFTER = 600;      // ms before a line appears, so quick work doesn't flicker

// path -> what the user is waiting for. A path in none of these lists is shown as "Working". tests/waits.test.mjs
// checks that every request the window makes is in one of them.
export const WAITS = {
  '/api/check': 'Checking the design',
  '/api/check/motion': 'Checking the motion',
  '/api/check/surface': 'Measuring the surfaces',
  '/api/edge/max': 'Finding the largest size',
  '/api/measure': 'Measuring',
  '/api/outline': 'Finding the outline',
  '/api/export': 'Exporting',
  '/api/slicer/open': 'Preparing the files for the slicer',
  '/api/import/upload': 'Copying the file',
  '/api/docs': 'Reading your documents',
  '/api/doc': 'Opening the document',
  '/api/rename': 'Renaming',
  '/api/project/results': 'Looking at the simulation results',
  '/api/project/recent': 'Reading your documents',
  '/api/gen/surface': 'Making the surface',
  '/api/gen/file': 'Writing the file',
  '/api/gen/run': 'Starting',
  '/api/sim/run': 'Starting the simulation',
  '/api/sim/catalog': 'Reading the materials',
  '/api/sim/openfoam': 'Looking for OpenFOAM',
  '/api/sim/openfoam/setup': 'Starting the OpenFOAM setup',
  '/api/agent/setup': 'Looking for AI apps',
  '/api/agent/clients': 'Looking for AI apps',
  '/api/agent/permissions': 'Saving what AI agents may do',
  '/api/agent/install': 'Adding Groma to the AI app',
  '/api/agent/call': 'Building',
  '/api/plugins': 'Reading the plugins',
  '/api/slicers': 'Looking for slicers',
  '/api/sketch/dxf': 'Reading the drawing',
  '/api/fonts': 'Reading the fonts',
  '/api/text': 'Drawing the text',
  '/api/p/custom-features/describe': 'Reading the script',
  '/api/p/custom-features/saved': 'Reading your features',
  '/api/p/custom-features/save': 'Saving the feature',
  '/api/p/custom-features/remove': 'Removing the feature',
  '/api/report': 'Collecting the log',
  '/api/report/open': 'Opening the browser',
  '/api/remote': 'Reading the addresses',
  '/api/update/check': 'Looking for updates',
  '/api/update/apply': 'Installing the update',
  '/api/plugin-updates': 'Updating plugins',
  '/api/p/libraries/catalog': 'Reading the library',
  '/api/p/partslist/rows': 'Making the parts list',
  '/api/p/partslist/export': 'Writing the parts list',
  '/api/p/drawings/render': 'Drawing the views',
  '/api/p/drawings/pick': 'Finding the part under the balloon',
  '/api/p/drawings/export': 'Exporting the drawing',
};
// these show their state somewhere else (or wait for the user, like the Open dialog), or nobody waits for them
export const ELSEWHERE = new Set([
  '/api/regen', '/api/regen/progress', '/api/regen/look', '/api/regen/warm', '/api/regen/again', '/api/regen/drop', '/api/mesh/live', '/api/regen/outline', '/api/progress', '/api/stop',
  '/api/project/open', '/api/project/save', '/api/project/unlink', '/api/project/results/export', '/api/project/results/import',
  '/api/ui/poll', '/api/ui/answer', '/api/ui/log', '/api/ui/shot', '/api/status', '/api/ping', '/api/engine/restart', '/api/update/status',
  '/api/sim/job', '/api/sim/cancel', '/api/sim/open_folder', '/api/gen/result', '/api/gen/preview',
  '/api/comments/sign', '/api/comments/check', '/api/comments/picture',
]);

export function label(path, saving = false) {
  const p = String(path).split('?')[0];
  if (ELSEWHERE.has(p)) return null;
  if (p === '/api/doc' && saving) return null;            // the save state beside the name
  return WAITS[p] || WAITS[Object.keys(WAITS).find((k) => p.startsWith(k + '/'))] || 'Working';
}

const host = () => {
  let h = document.getElementById('work');
  if (!h) { h = document.createElement('div'); h.id = 'work'; (document.getElementById('viewport') || document.body).append(h); }
  return h;
};

/** the inside of a line; main.js uses it for #rebuildChip too. part: the share of the present step, drawn lighter */
export function paint(row, { text, detail = '', frac = null, part = 0, secs = 0, stop = null, again = null }) {
  if (!row._made) {
    row._made = true;
    row.innerHTML = '<span class="spin"></span><span class="txt"></span><span class="det"></span><span class="sec"></span>'
      + '<button class="stop" hidden>Stop</button><button class="again" hidden>Build again</button><i class="bar" hidden><b></b><u></u></i>';
    row.querySelector('.stop').addEventListener('click', (e) => { e.target.disabled = true; e.target.textContent = 'Stopping…'; row._stop?.(); });
    row.querySelector('.again').addEventListener('click', () => row._again?.());
  }
  const q = (s) => row.querySelector(s), set = (e, t) => { if (e.textContent !== t) e.textContent = t; };
  set(q('.txt'), text); set(q('.det'), detail);
  set(q('.sec'), secs >= 2 ? time(secs) : '');
  row._stop = stop; row._again = again;
  q('.again').hidden = !again; q('.spin').hidden = !!again;      // again: it was stopped, nothing is going on
  const b = q('.stop');
  b.hidden = !stop || secs < 1.5;
  if (b.hidden && b.disabled) { b.disabled = false; b.textContent = 'Stop'; }
  q('.bar').hidden = frac == null;
  if (frac != null) {
    const pc = (v) => `${Math.round(1000 * Math.max(0, Math.min(1, v))) / 10}%`;
    q('.bar b').style.width = pc(frac);
    q('.bar u').style.width = pc(Math.min(part, 1 - frac));
  }
}
export const time = (s) => (s < 60 ? `${Math.floor(s)} s` : `${Math.floor(s / 60)} min ${Math.floor(s % 60)} s`);

/** what the engine reported, in words: (12, 40, 'edge') -> "edge 13 of 40" */
export function detail(done, total, text = '') {
  if (text.startsWith('%')) return total ? `${text.slice(1)}: ${Math.round(100 * done / total)}%` : '';
  if (!total) return text && done ? `${done} ${text}` : '';
  return `${text} ${Math.min(done + 1, total)} of ${total}`.trim();
}

/** A line of its own. -> { at(done, total, text), end() } */
export function begin(text, { stop = null, after = SHOW_AFTER } = {}) {
  const t0 = performance.now(), s = { done: 0, total: 0, text: '' };
  let row = null, on = true;
  const draw = () => {
    if (!on) return;
    const ms = performance.now() - t0;
    if (ms < after) return;
    if (!row) { row = document.createElement('div'); row.className = 'work-row'; host().append(row); }
    paint(row, { text, detail: detail(s.done, s.total, s.text), frac: s.total ? s.done / s.total : null, part: s.total ? 1 / s.total : 0, secs: ms / 1000, stop });
  };
  const timer = setInterval(draw, 200);
  return {
    at(done, total, what = '') { Object.assign(s, { done, total, text: what }); draw(); },
    get shown() { return !!row; },
    end() { on = false; clearInterval(timer); row?.remove(); },
  };
}

let nth = 0;
/** run go(headers), a request to the engine, with a line that follows it */
export async function follow(path, go, { what = label(path), post = true } = {}) {
  if (!what || typeof document === 'undefined') return go({});
  const id = `w${Date.now().toString(36)}${++nth}`;
  const row = begin(what, { stop: post ? () => fetch(`/api/stop?id=${id}`, { method: 'POST', body: '{}' }).catch(() => {}) : null });
  let on = true;
  const ask = async () => {
    if (!on) return;
    try {
      const p = await fetch(`/api/progress?id=${id}`).then((r) => r.json());
      if (on && !p.gone) row.at(p.done, p.total, p.text);
    } catch { /* the request itself says that the engine is gone */ }
    if (on) setTimeout(ask, 300);
  };
  if (post) setTimeout(ask, SHOW_AFTER - 100);
  try { return await go(post ? { 'X-Progress': id } : {}); } finally { on = false; row.end(); }
}

/** send a file to the engine; the bar is what has been sent */
export function upload(path, file, what) {
  const row = begin(what, { stop: () => x.abort() });
  const mb = (n) => (n / 1e6).toFixed(n < 1e7 ? 1 : 0);
  const x = new XMLHttpRequest();
  return new Promise((ok, no) => {
    x.open('POST', path);
    x.upload.onprogress = (e) => { if (e.lengthComputable) row.at(e.loaded, e.total, `%${mb(e.loaded)} of ${mb(e.total)} MB`); };
    x.onload = () => {
      let j = {};
      try { j = JSON.parse(x.responseText); } catch { /* not JSON */ }
      if (x.status < 400) ok(j); else no(new Error(j.error || x.statusText));
    };
    x.onerror = () => no(new Error('the engine is not running'));
    x.onabort = () => no(new Error('stopped'));
    x.send(file);
  }).finally(() => row.end());
}
