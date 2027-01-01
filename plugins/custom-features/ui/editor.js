// The Groma Script editor: a text area over a highlighted copy of its text. It only colours code; the engine checks it.
import { el } from '/js/plugin-sdk.js';

// ------------------------------------------------------------------ highlighting
const KW = new Set(['feature', 'icon', 'build', 'define', 'let', 'if', 'else', 'for', 'in', 'while', 'return', 'break',
  'continue', 'check', 'step', 'and', 'or', 'not', 'min', 'max', 'shown', 'help', 'optional']);
const CONST = new Set(['true', 'false', 'none', 'through', 'pi', 'X', 'Y', 'Z', 'origin', 'top', 'front', 'right']);
const TYPES = new Set(['length', 'angle', 'number', 'integer', 'boolean', 'choice', 'text', 'face', 'faces', 'edge',
  'edges', 'part', 'parts', 'region', 'regions', 'plane', 'axis']);
const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export function highlight(code) {
  const re = /(#[^\n]*|\/\/[^\n]*)|("(?:[^"\\\n]|\\.)*"?)|(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(\s*(?:mm|cm|m|inch|in|deg|rad)\b)?|([A-Za-z_]\w*)(\s*\()?|([^\w\s"#/]+|\/)/g;
  let out = '', last = 0, m;
  while ((m = re.exec(code))) {
    out += esc(code.slice(last, m.index));
    last = re.lastIndex;
    if (m[1]) out += `<span class="gs-com">${esc(m[1])}</span>`;
    else if (m[2]) out += `<span class="gs-str">${esc(m[2])}</span>`;
    else if (m[3]) out += `<span class="gs-num">${m[3]}</span>` + (m[4] ? `<span class="gs-unit">${esc(m[4])}</span>` : '');
    else if (m[5]) {
      const w = m[5];
      const cls = KW.has(w) ? 'gs-kw' : CONST.has(w) ? 'gs-const' : TYPES.has(w) ? 'gs-type' : m[6] ? 'gs-fn' : '';
      out += (cls ? `<span class="${cls}">${w}</span>` : w) + (m[6] ? esc(m[6]) : '');
    } else out += `<span class="gs-op">${esc(m[7])}</span>`;
  }
  return out + esc(code.slice(last)) + '\n';
}

// ------------------------------------------------------------------ the editor
// A textarea over a highlighted copy of the text. onChange(code) fires after edits settle.
export class CodeEditor {
  constructor(host, { code = '', readOnly = false, onChange, onCheck } = {}) {
    this.onChange = onChange;
    this.onCheck = onCheck;
    this.gutter = el('div', { class: 'gs-gutter' });
    this.pre = el('pre', { class: 'gs-hl', 'aria-hidden': 'true' });
    this.ta = el('textarea', { class: 'gs-input', spellcheck: 'false', autocapitalize: 'off', autocomplete: 'off', wrap: 'off' });
    this.ta.readOnly = readOnly;
    this.ta.value = code;
    this.msg = el('div', { class: 'gs-status' });
    this.root = el('div', { class: 'gs-editor' + (readOnly ? ' readonly' : '') },
      el('div', { class: 'gs-scroll' }, this.gutter, el('div', { class: 'gs-code' }, this.pre, this.ta)), this.msg);
    host.append(this.root);
    this.errLines = new Set();
    let t;
    this.ta.addEventListener('input', () => {
      this.paint();
      this.pending = true;                     // typed, not handed over yet
      clearTimeout(t);
      t = setTimeout(() => this.flush(), 400);
    });
    this.ta.addEventListener('keydown', (e) => this.key(e));
    this.paint();
  }

  flush() { if (this.pending) { this.pending = false; this.onChange?.(this.ta.value); } }
  get value() { return this.ta.value; }
  set value(v) { if (v !== this.ta.value) { this.ta.value = v; this.paint(); } }

  paint() {
    this.pre.innerHTML = highlight(this.ta.value);
    const n = this.ta.value.split('\n').length;
    let g = '';
    for (let i = 1; i <= n; i++) g += `<div${this.errLines.has(i) ? ' class="err"' : ''}>${i}</div>`;
    this.gutter.innerHTML = g;
  }

  // errors: [{line, message}] from describe() or a failed run
  showErrors(errors, okText = '') {
    this.errLines = new Set((errors || []).map((e) => e.line).filter(Boolean));
    this.paint();
    this.msg.className = 'gs-status' + (errors?.length ? ' bad' : ' good');
    this.msg.textContent = errors?.length ? errors.map((e) => (e.line ? `Line ${e.line}: ` : '') + e.message).join('\n') : okText;
  }

  key(e) {
    const ta = this.ta;
    if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); e.stopPropagation(); this.flush(); this.onCheck?.(ta.value); return; }
    if (ta.readOnly) return;
    e.stopPropagation();                       // keep app shortcuts out of the editor
    if (e.key === 'Tab') {
      e.preventDefault();
      const { selectionStart: a, selectionEnd: b, value: v } = ta;
      if (a === b && !e.shiftKey) { ta.setRangeText('    ', a, b, 'end'); }
      else {
        const s = v.lastIndexOf('\n', a - 1) + 1;
        const block = v.slice(s, b);
        const next = e.shiftKey ? block.replace(/^ {1,4}/gm, '') : block.replace(/^/gm, '    ');
        ta.setRangeText(next, s, b, 'select');
      }
      ta.dispatchEvent(new Event('input'));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const a = ta.selectionStart;
      const line = ta.value.slice(ta.value.lastIndexOf('\n', a - 1) + 1, a);
      let ind = line.match(/^\s*/)[0];
      if (/\{\s*$/.test(line)) ind += '    ';
      ta.setRangeText('\n' + ind, a, ta.selectionEnd, 'end');
      ta.dispatchEvent(new Event('input'));
    } else if (e.key === '}') {
      const a = ta.selectionStart;
      const s = ta.value.lastIndexOf('\n', a - 1) + 1;
      if (/^\s+$/.test(ta.value.slice(s, a)) && a - s >= 4) {
        e.preventDefault();
        ta.setRangeText('}', a - 4, ta.selectionEnd, 'end');
        ta.dispatchEvent(new Event('input'));
      }
    }
  }

  focusLine(line) {
    const lines = this.ta.value.split('\n');
    const pos = lines.slice(0, Math.max(0, line - 1)).reduce((n, l) => n + l.length + 1, 0);
    this.ta.focus();
    this.ta.setSelectionRange(pos, pos + (lines[line - 1] || '').length);
  }
}
