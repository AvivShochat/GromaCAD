// The tool search at the right of the toolbar: a list under the box as you type. What it knows beside the tools' own
// names is here: a line of help for tools whose tooltip is only a name, and everyday words for them.
import { icons } from './icons.js';
import { el, ico } from './util.js';

const HELP = {
  'tool.sketch': 'Draw a flat shape on a plane or face', 'tool.extrude': 'Pull a sketch area or face into a solid, or cut with it',
  'tool.revolve': 'Turn a sketch round an axis', 'tool.sweep': 'Pull a profile along a path', 'tool.loft': 'Blend from one profile to the next',
  'tool.fillet': 'Round edges', 'tool.chamfer': 'Cut edges off at an angle', 'tool.shell': 'Hollow a part out to a wall thickness',
  'tool.boolean': 'Join parts, or cut one with another', 'tool.split': 'Cut a part in two with a plane or face',
  'tool.linearPattern': 'Repeat in a row', 'tool.circularPattern': 'Repeat round an axis', 'tool.mirror': 'A mirrored copy',
  'tool.plane': 'An extra plane to sketch on or measure from',
  'sk.point': 'A point, for example for a hole', 'sk.line': 'Click point after point', 'sk.rect': 'Two opposite corners', 'sk.centerRect': 'From the middle to a corner',
  'sk.circle': 'The centre, then the edge', 'sk.circle3': 'Three points on the edge', 'sk.ellipse': 'The centre, then both radii', 'sk.arc': 'Both ends, then a point between them',
  'sk.tangentArc': 'Goes on smoothly from the end of a curve', 'sk.centerArc': 'The centre, then both ends', 'sk.slot': 'A long hole with round ends',
  'sk.polygon': 'Equal sides round a centre', 'sk.spline': 'A smooth curve through points', 'sk.construction': 'Helper lines that are not part of the shape',
  'sk.use': 'Copy edges of the part into the sketch', 'sk.offset': 'A copy at a distance', 'sk.mirror': 'A mirrored copy of curves',
  'sk.linearPattern': 'Repeat curves in a row', 'sk.circularPattern': 'Repeat curves round a point', 'sk.dimension': 'Set a size, distance or angle',
  'sk.coincident': 'Put points or lines together', 'sk.concentric': 'Same centre', 'sk.parallel': 'Keep two lines parallel', 'sk.tangent': 'Make two curves meet smoothly',
  'sk.horizontal': 'Keep a line level', 'sk.vertical': 'Keep a line upright', 'sk.perpendicular': 'Keep two lines square to each other', 'sk.equal': 'Same length or radius',
  'sk.midpoint': 'Keep a point in the middle of a line', 'sk.normal': 'A line square to a circle', 'sk.symmetric': 'The same on both sides of a line',
  'sk.pierce': 'Put a point where an edge goes through the sketch', 'sk.fix': 'Hold something where it is',
  'sk.toggleConstraints': 'The small signs beside the curves', 'sk.toggleDimensions': 'The sizes on the sketch',
  'asm.insert': 'Bring parts into this assembly', 'asm.fastened': 'Fix two parts together', 'asm.revolute': 'A hinge: turns about an axis',
  'asm.slider': 'Slides along one direction', 'asm.transform': 'Move or turn a part by typed values',
  'sim.fixed': 'Faces that can not move', 'sim.force': 'Push or pull on faces', 'sim.pressure': 'Load spread over faces', 'sim.gravity': 'The weight of the part itself',
  'sim.run': 'Calculate the result',
};
// everyday words for a tool, and the words other programs use
const WORDS = {
  'tool.fillet': 'round rounded radius smooth edge', 'sk.fillet': 'round rounded radius corner', 'tool.chamfer': 'bevel slope edge', 'sk.chamfer': 'bevel corner',
  'tool.shell': 'hollow empty wall', 'tool.hole': 'drill screw bolt thread tap bore', 'tool.extrude': 'cut remove pull push pad pocket raise extend thicken 3d',
  'tool.revolve': 'lathe turn spin rotate', 'tool.sweep': 'pipe tube path', 'tool.loft': 'blend transition', 'tool.helix': 'spring coil spiral screw',
  'tool.thread': 'screw bolt tap', 'tool.wrap': 'engrave emboss text logo', 'tool.boolean': 'join merge combine union subtract cut unite intersect', 'tool.split': 'cut divide slice half',
  'tool.transform': 'move rotate copy scale position', 'tool.linearPattern': 'array repeat copy row', 'tool.circularPattern': 'array repeat copy ring round', 'tool.mirror': 'flip symmetric copy',
  'tool.import': 'open load file step stl', 'tool.variable': 'parameter formula', 'tool.joint': 'hinge move', 'tool.moveFace': 'push pull direct stretch', 'tool.deleteFace': 'remove erase',
  'tool.draft': 'taper angle mould mold', 'tool.rib': 'web support stiffener', 'tool.thicken': 'wall offset', 'tool.sketch': 'draw new drawing', 'tool.plane': 'workplane datum offset',
  'check.design': 'collision interference overlap errors', 'check.surface': 'thin curvature', 'sk.text': 'letters font words', 'sk.dimension': 'size length measure distance',
  'sk.trim': 'cut erase remove', 'sk.use': 'project copy convert', 'sk.slot': 'oblong', 'sk.polygon': 'hexagon triangle octagon', 'sk.picture': 'image photo trace canvas',
  'sk.rect': 'square box', 'sk.centerRect': 'square box', 'sk.construction': 'helper guide dashed', 'sk.spline': 'curve freeform', 'asm.insert': 'add part component', 'asm.fastened': 'glue fix weld rigid join constraint',
  'asm.revolute': 'hinge pivot rotate', 'asm.slider': 'slide rail', 'asm.transform': 'move rotate position', 'asm.explode': 'apart', 'asm.animate': 'play motion move', 'sim.run': 'start solve calculate analyse fea', 'sim.fixed': 'hold anchor clamp', 'sim.force': 'load push weight',
};

// "Hole: simple, counterbore…" or "Mirror (pick a line, then curves)" -> its name and the line of help
export function nameAndHelp(id, tip) {
  const m = /^([^:(]+?)\s*(?::\s*(.+)|\((.+)\)\s*)?$/s.exec(tip);
  return m ? [m[1], HELP[id] || m[2] || m[3] || ''] : [tip, HELP[id] || ''];
}

const low = (s) => String(s || '').toLowerCase();
// Smaller is better; 0 = no match. Names first, then everyday words, then the line of help.
function rank(t, q) {
  const name = low(t.name);
  if (name.startsWith(q)) return 1;
  if (name.split(/[\s/]+/).some((w) => w.startsWith(q))) return 2;
  const words = low(t.words).split(' ');
  if (words.includes(q)) return 3;
  if (q.length > 1 && words.some((w) => w.startsWith(q))) return 4;
  if (q.length > 1 && name.includes(q)) return 5;
  const all = `${name} ${low(t.words)} ${low(t.help)}`;
  if (q.length > 2 && q.split(/\s+/).every((w) => all.includes(w))) return 6;
  return 0;
}

export function searchTools(items, text) {
  const q = low(text).trim();
  if (!q) return [];
  return items.map((t, i) => [rank(t, q), i, t]).filter(([r]) => r).sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, , t]) => t);
}

// tools: [id, icon, tip, kbd] of the open tab; extra: { name, help, words, icon, kbd, action } (things that live in menus)
export const searchItems = (tools, extra, run) => [
  ...tools.map(([id, icon, tip, kbd]) => { const [name, help] = nameAndHelp(id, tip); return { id, name, help, words: WORDS[id], icon, kbd, action: () => run(id) }; }),
  ...extra];

// The box itself. It stays in place while the toolbar around it is drawn again, so typing goes on.
export function searchBox(items) {
  const inp = el('input', { type: 'text', placeholder: 'Search tools…', spellcheck: 'false', role: 'combobox', 'aria-expanded': 'false', 'aria-label': 'Search tools' });
  const box = el('label', { class: 'tool-search' }, el('span', { class: 'ts-ico', html: icons.search }), inp);
  let list = null, found = [], at = 0;
  const close = () => { list?.remove(); list = null; inp.setAttribute('aria-expanded', 'false'); };
  const go = (t) => { close(); inp.value = ''; inp.blur(); t.action(); };
  const mark = () => [...list.querySelectorAll('.ts-item')].forEach((r, i) => { r.classList.toggle('on', i === at); if (i === at) r.scrollIntoView({ block: 'nearest' }); });
  const show = () => {
    close();
    const q = inp.value.trim();
    if (!q) return;
    found = searchTools(items(), q).slice(0, 12);
    at = 0;
    list = el('div', { class: 'ts-list', role: 'listbox' });
    found.forEach((t, i) => {
      const row = el('div', { class: 'ts-item', role: 'option' }, ico(t.icon), el('div', { class: 'ts-text' }, el('b', {}, t.name), t.help ? el('span', {}, t.help) : null), t.kbd ? el('span', { class: 'kbd' }, t.kbd) : null);
      row.addEventListener('mousedown', (e) => { e.preventDefault(); e.stopPropagation(); go(t); });
      row.addEventListener('mousemove', () => { if (at !== i) { at = i; mark(); } });
      list.append(row);
    });
    if (!found.length) list.append(el('div', { class: 'ts-none' }, `No tool called “${q}” here`));
    document.getElementById('menuHost').append(list);
    const r = box.getBoundingClientRect();
    list.style.top = r.bottom + 3 + 'px';
    list.style.right = Math.max(4, innerWidth - r.right) + 'px';
    inp.setAttribute('aria-expanded', 'true');
    if (found.length) mark();
  };
  inp.addEventListener('input', show);
  inp.addEventListener('focus', show);
  inp.addEventListener('blur', close);
  inp.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Escape') { close(); inp.value = ''; inp.blur(); }
    if (e.key === 'Enter' && found[at] && list) go(found[at]);
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && found.length && list) {
      at = (at + (e.key === 'ArrowDown' ? 1 : found.length - 1)) % found.length;
      mark(); e.preventDefault();
    }
  });
  return box;
}
