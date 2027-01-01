// Phone viewer: a tab that is a flat sheet (a technical drawing) instead of a 3D model. A plugin's ui/phone.js adds
// the tab kind and answers with an SVG; this shows it: one finger moves it, a pinch zooms, a double tap fits.
import { engineFetch } from './util.js';

const kinds = {};            // tab type -> { label, icon, paper(tab, doc) -> { svg, W, H, notes: [text] } }

// a plugin shows only its own tab types: the ones its manifest provides, and none twice
const add = (p) => (type, spec) => {
  if (!p.provides?.tabs?.includes(type)) throw new Error(`tab type “${type}” is not in the plugin's provides.tabs`);
  if (paperKind(type)) throw new Error(`tab type “${type}” is already there`);
  kinds[type] = spec;
};

// plugins with a ui/phone.js: activate({ addTabKind, engineFetch }) (docs/PLUGINS.md)
export async function loadPhonePlugins(api) {
  let list = [];
  try { list = (await api('/api/plugins')).plugins || []; } catch { return; }
  await Promise.all(list.filter((p) => p.loaded && p.phone).map(async (p) => {
    try { (await import(p.phone)).activate({ id: p.id, addTabKind: add(p), engineFetch }); }
    catch (e) { console.error(`plugin ${p.id} (phone):`, e); }
  }));
}
export const paperKind = (type) => (Object.hasOwn(kinds, type) ? kinds[type] : null);
export const paperTypes = () => Object.keys(kinds);

const el = () => document.getElementById('m-paper');
const at = { x: 0, y: 0, z: 1 };       // where the sheet is on the screen: its corner (px) and px per sheet mm
let size = null, fitZ = 1;

function place() {
  const s = el().firstElementChild;
  if (!s || !size) return;
  // sized rather than scaled, so lines and text stay sharp when zoomed in
  s.style.width = `${size.W * at.z}px`;
  s.style.height = `${size.H * at.z}px`;
  s.style.transform = `translate(${at.x}px, ${at.y}px)`;
}

export function showPaper(on) { el().hidden = !on; if (!on) { el().innerHTML = ''; size = null; } }

// put a sheet on the screen; keep the zoom when it is the same sheet with new content
export function setPaper(r) {
  const keep = size && r && size.id === r.id && size.W === r.W && size.H === r.H;
  el().innerHTML = '';
  size = r?.svg ? { id: r.id, W: r.W, H: r.H } : null;
  if (!size) return;
  el().innerHTML = r.svg;
  const s = el().firstElementChild;
  s.removeAttribute('width'); s.removeAttribute('height');
  if (keep) place(); else fitPaper();
}

export function fitPaper() {
  if (!size) return;
  const w = el().clientWidth, h = el().clientHeight;
  fitZ = at.z = Math.min(w / size.W, h / size.H) * 0.96;
  at.x = (w - size.W * at.z) / 2; at.y = (h - size.H * at.z) / 2;
  place();
}

// the sheet can't be lost: some of it always stays on the screen
function clamp() {
  const w = el().clientWidth, h = el().clientHeight, m = 60;
  at.x = Math.min(w - m, Math.max(m - size.W * at.z, at.x));
  at.y = Math.min(h - m, Math.max(m - size.H * at.z, at.y));
}
export function panPaper(dx, dy) { if (!size) return; at.x += dx; at.y += dy; clamp(); place(); }
export function zoomPaper(clientX, clientY, f) {
  if (!size) return;
  const b = el().getBoundingClientRect(), px = clientX - b.left, py = clientY - b.top;
  const z = Math.min(fitZ * 40, Math.max(fitZ * 0.7, at.z * f)), k = z / at.z;
  at.x = px - (px - at.x) * k; at.y = py - (py - at.y) * k; at.z = z;
  clamp(); place();
}
