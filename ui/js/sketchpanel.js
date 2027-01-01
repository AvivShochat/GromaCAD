// Options of the sketch tool in use (radius, chamfer distances, text and font…) and whether the sketch is fully
// defined, shown inside the sketch dialog. sketch.js owns the tools; this only draws fields and remembers values.
import { el } from './util.js';
import { fieldText, parseField } from './mathx.js';
import { loadFonts } from './sketchtext.js';

const KEY = 'groma.sketch.tools';
const DEFAULTS = { radius: 3, chamfer: 'equal', d1: 3, d2: 3, angle: 45, sides: 6, around: false, text: 'Text', font: 'Heebo|Regular', height: 10 };

/** Last used values. Lengths are numbers in mm or formulas ('=L/2'). */
export const opts = (() => {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') }; } catch { return { ...DEFAULTS }; }
})();
export function setOpt(k, v) {
  opts[k] = v;
  try { localStorage.setItem(KEY, JSON.stringify(opts)); } catch {}
}

/** An option as { value, expr? } for a dimension, or null when its formula doesn't work here. */
export function optValue(k, env) {
  const kind = k === 'angle' ? 'angle' : 'length', v = opts[k];
  if (typeof v === 'number') return { value: v };
  const r = parseField(v, kind, env);
  return r.error ? null : { value: r.value, expr: v };
}

const row = (label, ...kids) => el('div', { class: 'field' }, el('label', {}, label), el('div', { class: 'grow' }, ...kids));
const seg = (items, cur, on) => el('div', { class: 'seg' }, items.map(([v, label, title]) => el('button', { class: v === cur ? 'on' : '', title: title || '', onclick: () => on(v) }, label)));

function numberRow(label, k, ctx) {
  const unit = k === 'angle' ? 'deg' : 'mm';
  const inp = el('input', { type: 'text', value: fieldText(opts[k], unit), 'data-opt': k, title: 'A value with or without units, or a formula over variables' });
  const apply = () => {
    const r = parseField(inp.value, k === 'angle' ? 'angle' : 'length', ctx.env());
    const bad = r.error || !(r.value > 0);
    inp.style.borderColor = bad ? 'var(--error)' : '';
    inp.title = bad ? r.error || 'Must be more than 0' : '';
    if (!bad) { setOpt(k, r.stored); ctx.onOption(k); }
  };
  inp.addEventListener('input', apply);
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { apply(); inp.value = fieldText(opts[k], unit); inp.blur(); e.preventDefault(); e.stopPropagation(); } });
  return row(label, inp);
}

function textRows(ctx) {
  const t = ctx.text;          // the selected text, or null while placing a new one
  const inp = el('input', { type: 'text', value: t ? t.text : opts.text, 'data-opt': 'text', dir: 'auto', maxlength: 200 });
  inp.addEventListener('input', () => ctx.onText({ text: inp.value }));
  inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') { inp.blur(); e.preventDefault(); e.stopPropagation(); } });
  const font = t ? t.font : opts.font;
  const sel = el('select', { 'data-opt': 'font', onchange: () => ctx.onText({ font: sel.value }) }, el('option', { value: font }, font.replace('|Regular', '').replace('|', ' ')));
  loadFonts().then((list) => {
    const known = list.some((f) => f.id === font);
    const opt = (f) => el('option', { value: f.id, selected: f.id === font }, f.family + (f.style === 'Regular' ? '' : ' ' + f.style));
    sel.replaceChildren(
      ...(known ? [] : [el('option', { value: font, selected: true }, `${font.replace('|', ' ')} (not on this computer)`)]),
      el('optgroup', { label: 'With GromaCAD' }, list.filter((f) => f.bundled).map(opt)),
      el('optgroup', { label: 'On this computer' }, list.filter((f) => !f.bundled).map(opt)));
    sel.value = font;
  }).catch(() => {});
  return [row('Text', inp), row('Font', sel), ...(t ? [] : [numberRow('Height', 'height', ctx)]), el('div', { class: 'fd-error', 'data-err': 'text', hidden: true })];
}

const HINT = {
  fillet: 'Click a corner, or two lines or arcs. Every corner you round now gets the same radius; double-click its dimension to change them together.',
  chamfer: 'Click a corner, or two lines. With two different sizes, click the line for the first one first.',
  text: 'Click where the text starts. The height is that of a capital letter.',
  line: 'Type a length while drawing to set it exactly.',
  circle: 'Type a diameter while drawing to set it exactly.',
  rect: 'Type width, height while drawing to set them exactly.',
  centerRect: 'Type width, height while drawing to set them exactly.',
  alignedRect: 'Click both ends of one side, then the width.',
  circle3: 'Click three points on the circle.',
  dimension: 'A size that other dimensions already fix is added as a reference, in brackets.',
};

let shown = null;
/** Draw the panel. ctx: { own: { key, nodes() } for a tool with a panel of its own, tool, text (selected text curve or null), dof, env(), onOption(key), onText({text|font}) } */
export function paintPanel(host, ctx) {
  if (!host) return;
  if (ctx.own) {
    if (shown?.host !== host || shown.key !== ctx.own.key) { host.replaceChildren(...ctx.own.nodes()); shown = { host, key: ctx.own.key }; }
    return;
  }
  const what = ctx.text ? 'text:' + ctx.text.id : ctx.tool || '';
  const key = `${what}|${opts.chamfer}|${opts.around}`;
  if (shown?.host !== host || shown.key !== key) {
    const tool = ctx.text ? 'text' : ctx.tool;
    const again = (k, v) => { setOpt(k, v); ctx.onOption(k); paintPanel(host, ctx); };
    const kids = [];
    if (tool === 'fillet') kids.push(numberRow('Radius', 'radius', ctx));
    if (tool === 'chamfer') {
      kids.push(seg([['equal', 'Equal', 'The same distance on both sides'], ['two', 'Two sizes', 'A distance for each side'], ['angle', 'Angle', 'A distance and an angle']], opts.chamfer, (v) => again('chamfer', v)),
        numberRow('Distance', 'd1', ctx));
      if (opts.chamfer === 'two') kids.push(numberRow('Second', 'd2', ctx));
      if (opts.chamfer === 'angle') kids.push(numberRow('Angle', 'angle', ctx));
    }
    if (tool === 'polygon') {
      const n = el('input', { type: 'text', value: opts.sides, 'data-opt': 'sides', oninput: () => { const v = Math.round(+n.value); if (v >= 3 && v <= 60) { setOpt('sides', v); ctx.onOption('sides'); } } });
      kids.push(row('Sides', n), seg([[false, 'Corners on circle'], [true, 'Sides on circle']], opts.around, (v) => again('around', v)));
    }
    if (tool === 'text') kids.push(...textRows(ctx));
    const hint = ctx.text ? 'Double-click the height to change it. Drag the text to move it.' : HINT[tool];
    if (hint) kids.push(el('div', { class: 'fd-note' }, hint));
    const status = el('div', { class: 'sk-status' });
    host.replaceChildren(...kids, status);
    shown = { host, key, status };
  }
  const n = ctx.dof;
  shown.status.hidden = n == null;
  shown.status.classList.toggle('done', n === 0);
  shown.status.textContent = n === 0 ? 'Fully defined' : `Not fully defined: ${n} ${n === 1 ? 'size or position' : 'sizes or positions'} still free`;
}

/** Show (or clear) a problem with the text being typed. */
export function textError(host, msg) {
  const e = host?.querySelector('[data-err="text"]');
  if (e) { e.textContent = msg || ''; e.hidden = !msg; }
}
// (after the click that placed or picked the text has finished moving the focus)
export function focusText(host) { setTimeout(() => { const i = host?.querySelector('[data-opt="text"]'); if (i) { i.focus(); i.select(); } }, 30); }
