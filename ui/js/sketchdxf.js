// A DXF drawing on its way into a sketch: the engine reads the file (engine/dxf.py), this shows where it will lie and
// asks for layers, units and place. sketch.js draws `preview` and `loose`, and takes `built` when the user adds it.
import { api, el, toast } from './util.js';
import { parseField } from './mathx.js';
import { entityPolyline } from './viewport.js';
import { toEngineEntities } from './solver.js';

const UNITS = [['mm', 'Millimeter'], ['cm', 'Centimeter'], ['m', 'Meter'], ['in', 'Inch'], ['ft', 'Foot'], ['um', 'Micrometer'], ['mil', 'Mil (1/1000 inch)'], ['dm', 'Decimeter'], ['yd', 'Yard']];
const row = (label, ...kids) => el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, ...kids));
const count = (n, one, many = one + 's') => `${n.toLocaleString('en')} ${n === 1 ? one : many}`;
const short = (v) => +(v >= 100 ? v.toFixed(1) : v.toFixed(3));

export class DxfPlacing {
  /** env(): the variables formulas can use. changed(first): something new to draw. add(), cancel(): the buttons */
  constructor(file, { env, changed, add, cancel }) {
    Object.assign(this, { file, env, changed, add, cancel, about: null, built: null, preview: [], loose: [], error: '', seq: 0 });
    this.info = el('div', { class: 'fd-note dxf-info' });
    this.addBtn = el('button', { class: 'btn primary', disabled: true, onclick: () => this.add() }, 'Add to sketch');
    this.read();
  }

  get key() { return `dxf:${this.file.name}:${this.about ? 'ready' : this.error ? 'error' : 'reading'}`; }

  async read() {
    try {
      const a = await api('/api/sketch/dxf', this.file, { what: `Reading ${this.file.name}` });
      if (this.gone) return;
      if (!this.opts) {
        this.opts = { layers: a.layers.map((l, i) => (l.shown ? i : -1)).filter((i) => i >= 0), units: a.units || 'mm', place: a.place, x: 0, y: 0, angle: 0, join: 0.01, level: true, dashed: 'construction' };
        if (!this.opts.layers.some((i) => a.layers[i].count)) this.opts.layers = a.layers.map((_, i) => i);      // everything is on hidden layers
      }
      this.about = a;
      await this.build(true);
    } catch (e) { this.fail(e); }
  }

  fail(e) {
    if (this.gone) return;
    if (e.stopped && !this.about) { this.cancel(); return; }
    this.error = e.stopped ? 'Stopped. Change something to try again' : e.message;
    this.built = null; this.preview = []; this.loose = [];
    this.say();
    this.changed(false);
  }

  async build(first) {
    const my = ++this.seq;
    this.built = null;
    this.addBtn.disabled = true;
    try {
      const r = await api('/api/sketch/dxf/lines', { id: this.about.id, ...this.opts }, { what: 'Preparing the lines' });
      if (this.gone || my !== this.seq) return;
      if (r.gone) { await this.read(); return; }
      this.error = '';
      this.built = r;
      this.preview = toEngineEntities(r.sketch).map((e) => (e.type === 'point' ? { p: e.p } : { pl: entityPolyline(e), dashed: e.construction }));
      this.loose = r.loose;
      this.say();
      this.changed(!!first);
    } catch (e) { if (my === this.seq) this.fail(e); }
  }

  say() {
    const b = this.built, a = this.about, out = [];
    this.addBtn.disabled = !b?.count && !Object.keys(b?.sketch.points || {}).length;
    if (this.error) out.push(el('div', { class: 'fd-error' }, this.error));
    else if (b) {
      out.push(el('div', {}, `${short(b.size[0])} × ${short(b.size[1])} mm, ${count(b.count, 'line or curve', 'lines and curves')}`));
      if (b.loose.length) out.push(el('div', { class: 'dxf-loose' }, `${count(b.loose.length, 'end meets', 'ends meet')} nothing (orange dots). Only closed outlines can be extruded.`));
      if (b.doubles) out.push(el('div', {}, `${count(b.doubles, 'line', 'lines')} drawn twice: kept once.`));
    }
    const left = Object.entries(a?.left_out || {}).map(([k, n]) => `${n} ${n === 1 ? k.replace(/ies$/, 'y').replace(/s$/, '') : k}`);
    if (a?.damaged) left.push(`${a.damaged} damaged ${a.damaged === 1 ? 'curve' : 'curves'}`);
    if (left.length) out.push(el('div', {}, `Left out: ${left.join(', ')}.`));
    this.info.replaceChildren(...out);
  }

  set(k, v) { this.opts[k] = v; this.build(); }

  number(label, k, kind = 'length', least = -Infinity) {
    const inp = el('input', { type: 'text', value: `${this.opts[k]} ${kind === 'angle' ? 'deg' : 'mm'}`, 'data-dxf': k });
    const apply = () => {
      const r = parseField(inp.value, kind, this.env());
      const bad = r.error || (r.value < least && `Must be at least ${least}`);
      inp.style.borderColor = bad ? 'var(--error)' : '';
      inp.title = bad || '';
      if (!bad && r.value !== this.opts[k]) this.set(k, r.value);
    };
    inp.addEventListener('change', apply);
    inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); inp.blur(); e.preventDefault(); e.stopPropagation(); } });
    return row(label, inp);
  }

  check(label, on, set) {
    return el('label', { class: 'check' }, el('input', { type: 'checkbox', checked: on, onchange: (e) => set(e.target.checked) }), label);
  }

  layerList() {
    const a = this.about, all = a.layers.map((l, i) => [l, i]).filter(([l]) => l.count);
    if (all.length < 2) return [];
    const boxes = all.map(([l, i]) => {
      const c = el('input', { type: 'checkbox', checked: this.opts.layers.includes(i), 'data-layer': l.name, onchange: () => pick() });
      return { i, c, row: el('label', { class: 'check', title: l.shown ? '' : 'Hidden in the drawing' }, c, el('span', { class: 'grow', dir: 'auto' }, l.name), el('span', { class: 'dim' }, String(l.count))) };
    });
    const pick = (every) => {
      if (every !== undefined) for (const b of boxes) b.c.checked = every;
      this.set('layers', boxes.filter((b) => b.c.checked).map((b) => b.i));
    };
    return [el('div', { class: 'dxf-head' }, el('span', { class: 'grow' }, 'Layers'), el('button', { class: 'link', onclick: () => pick(true) }, 'All'), el('button', { class: 'link', onclick: () => pick(false) }, 'None')),
      el('div', { class: 'dxf-layers' }, boxes.map((b) => b.row))];
  }

  nodes() {
    const name = el('div', { class: 'dxf-name', title: this.file.name }, this.file.name);
    const stop = el('button', { class: 'btn', onclick: () => this.cancel() }, this.about ? 'Cancel' : 'Close');
    if (!this.about) { this.say(); return [name, this.error ? this.info : el('div', { class: 'fd-note' }, 'Reading the drawing…'), el('div', { class: 'sk-buttons' }, stop)]; }
    const a = this.about, units = el('select', { 'data-dxf': 'units', onchange: () => this.set('units', units.value) },
      UNITS.map(([v, l]) => el('option', { value: v, selected: v === this.opts.units }, l + (v === a.units ? ' (from the file)' : ''))));
    const places = [['file', 'As drawn', 'Keep the coordinates of the drawing'], ['center', 'Centered', 'Its middle on the origin'], ['corner', 'Corner', 'Its lower left corner on the origin']];
    const seg = el('div', { class: 'seg' }, places.map(([v, l, t]) => el('button', { class: v === this.opts.place ? 'on' : '', title: t, 'data-place': v,
      onclick: () => { seg.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.place === v)); this.set('place', v); } }, l)));
    this.say();
    return [name, ...this.layerList(), row('Units', units), a.units ? null : el('div', { class: 'fd-note' }, 'The file does not say its units. Check the size below.'),
      seg, this.number('Right', 'x'), this.number('Up', 'y'), this.number('Turn', 'angle', 'angle'), this.number('Join ends within', 'join', 'length', 0),
      this.check('Keep level and upright lines that way', this.opts.level, (v) => this.set('level', v)),
      a.dashed ? this.check('Dashed lines as construction lines', this.opts.dashed === 'construction', (v) => this.set('dashed', v ? 'construction' : 'line')) : null,
      this.info, el('div', { class: 'sk-buttons' }, stop, this.addBtn)].filter(Boolean);
  }
}

/** ask for a file: a promise of it, or null */
export function chooseFile(accept) {
  return new Promise((ok) => {
    const inp = el('input', { type: 'file', accept, style: { display: 'none' }, 'data-choose': accept });
    inp.addEventListener('change', () => { ok(inp.files[0] || null); inp.remove(); });
    inp.addEventListener('cancel', () => { ok(null); inp.remove(); });
    document.body.append(inp);
    inp.click();
  });
}

export const isDxf = (f) => /\.(dxf|dwg)$/i.test(f?.name || '');      // (a DWG gets told what to do instead)
export const added = (n) => toast(`Added ${count(n, 'line or curve', 'lines and curves')}. Ctrl+Z takes them out again`, 4000);
