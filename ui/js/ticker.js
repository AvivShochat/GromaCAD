// Timers that keep running while the window is minimized or covered. A browser slows a hidden page's own timers down to
// as little as once a minute, and an AI agent often works while its own app covers the GromaCAD window; a worker's
// timers go on. Without workers these are ordinary timers.
const SRC = 'onmessage = (e) => setTimeout(() => postMessage(e.data.id), e.data.ms);';
let worker = null, n = 0;
const waiting = new Map();
try {
  worker = new Worker(URL.createObjectURL(new Blob([SRC], { type: 'text/javascript' })));
  worker.onmessage = (e) => { const go = waiting.get(e.data); waiting.delete(e.data); go?.(); };
  worker.onerror = () => { worker = null; for (const go of waiting.values()) go(); waiting.clear(); };
} catch { worker = null; }

export const sleep = (ms) => new Promise((go) => {
  if (!worker) { setTimeout(go, ms); return; }
  waiting.set(++n, go);
  worker.postMessage({ id: n, ms });
});
