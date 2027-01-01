// The views of AI agents that work in another project or tab than the user: this app once more, in a hidden frame of the
// window. An agent looks around and takes its pictures there, so the user's own view never moves. The engine asks for one
// (server.py Host._background_window); it polls and answers like a window, saves nothing, and goes when it isn't needed.
import { el } from './util.js';
import { log } from './log.js';

const MOST = 3, IDLE = 180000;      // frames at once; ms without a request until one is closed
const frames = new Map();           // id -> the frame
let timer = 0;

const idleOf = (f) => { try { return f.contentWindow.groma?.idle?.() ?? performance.now() - f.born; } catch { return Infinity; } };
function close(id) {
  frames.get(id)?.remove();
  frames.delete(id);
  navigator.sendBeacon?.('/api/ui/answer', new Blob([JSON.stringify({ closed: id })], { type: 'application/json' }));
}
function tidy() {
  for (const [id, f] of [...frames]) if (idleOf(f) > IDLE) close(id);
  if (!frames.size) { clearInterval(timer); timer = 0; }
}

export async function openBackground({ id, doc, tab }) {
  if (frames.has(id)) { frames.get(id).remove(); frames.delete(id); }
  while (frames.size >= MOST) close([...frames].sort((a, b) => idleOf(b[1]) - idleOf(a[1]))[0][0]);
  const q = new URLSearchParams({ background: id, doc, desktop: '1' });
  if (tab) q.set('tab', tab);
  const f = el('iframe', { class: 'agent-view', 'aria-hidden': 'true', tabindex: '-1', src: `/?${q}` });
  f.inert = true;             // it can't take the keyboard from what the user types
  f.born = performance.now();
  frames.set(id, f);
  document.body.append(f);
  timer ||= setInterval(tidy, 30000);
  log('info', `opened a background view of "${doc}" for an AI agent`);
  return {};
}
