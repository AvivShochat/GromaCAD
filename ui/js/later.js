// Requests to the engine that can take long, without holding on to a connection while they do.
//
// A browser opens at most six connections to the engine, for all its windows together. Six slow requests would make
// everything else wait: saving, the Open dialog, help, even a second window. So the engine answers a request that takes
// longer than half a second with "later" (202) and goes on working (engine/later.py); this asks now and then, with one
// small request for all of them, which answers are ready and fetches those.

const waiting = new Map();      // id -> { ok, no }
const me = Math.random().toString(36).slice(2, 10);
const builds = new Set();       // ids of the rebuilds that are on their way
let nth = 0, asking = false, wait = 60, missed = 0;

async function ask() {
  if (asking) return;
  asking = true;
  while (waiting.size) {
    await new Promise((r) => setTimeout(r, wait));
    wait = Math.min(250, wait * 1.2);
    const ids = [...waiting.keys()];
    let s;
    try { s = await fetch(`/api/later?ids=${ids.join()}`).then((r) => r.json()); missed = 0; } catch (e) {
      if (++missed < 4) continue;        // a moment without Wi-Fi
      missed = 0;
      for (const id of ids) { waiting.get(id).no(e); waiting.delete(id); }
      break;
    }
    for (const id of s.ready || []) {
      const w = waiting.get(id);
      waiting.delete(id);
      fetch(`/api/later?take=${id}`).then(w.ok, w.no);
    }
    for (const id of s.gone || []) { waiting.get(id).no(new Error('the engine was restarted')); waiting.delete(id); }
  }
  asking = false;
}

window.addEventListener('pagehide', () => { if (waiting.size) navigator.sendBeacon?.(`/api/bye?window=${me}`); });

/** fetch() for a request to the engine that may take long */
export async function send(path, opt) {
  const id = `${me}-${++nth}`;
  if (!path.startsWith('/api/regen')) return follow(id, path, opt);
  builds.add(id);
  try { return await follow(id, path, opt); } finally { builds.delete(id); }
}

/** another document opens: the engine ends the rebuilds of the one that was open, so the new one doesn't wait for them */
export function leaveBuilds() {
  if (builds.size) fetch(`/api/bye?ids=${[...builds].join()}`, { method: 'POST', body: '{}' }).catch(() => {});
  builds.clear();
}

async function follow(id, path, opt) {
  const r = await fetch(path, { ...opt, headers: { ...opt.headers, 'X-Later': id } });
  if (r.status !== 202) return r;
  return new Promise((ok, no) => { waiting.set(id, { ok, no }); wait = 60; ask(); });
}
