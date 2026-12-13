// Custom features: Custom Features tabs (Groma Script code), the code editor, the dialogs built
// from a feature's declared parameters, and .groma-feature packages for sharing.
//
// The engine owns the language (engine/featlang.py). This module only asks it to describe code
// (/api/custom/describe) and never runs script code in the browser.
import { icons } from './icons.js';
import { api, el } from './util.js';

export const TAB_TYPE = 'customFeatures';
export const PACKAGE_FORMAT = 'groma-feature/1';
export const PACKAGE_EXT = '.groma-feature';

export const STARTER = `# Groma Script: each feature below shows up in the Part Design toolbar under Custom.
# Parameters become dialog fields. The build block makes the geometry.

feature "Bolt circle" icon circularPattern {
    target: face    "Face to drill"
    count:  integer "Count" = 6, min 2, max 64
    pitch:  length  "Pitch diameter" = 40 mm
    hole:   length  "Hole diameter" = 5 mm, min 0.1
    ends:   choice  "End" = "Through all" | "Blind"
    depth:  length  "Depth" = 10 mm, shown if ends == "Blind"

    build {
        let fr = plane_of(target)
        check fr, "Pick a planar face"
        let deep = ends == "Through all" ? through : depth
        let holes = []
        for i in 0 ..< count {
            let at = fr.point(polar(pitch / 2, i * 360 deg / count))
            holes.add(cylinder(at, -fr.normal, hole / 2, deep))
        }
        subtract(target.part, holes)
    }
}
`;

// ------------------------------------------------------------------ tabs and definitions
export const isCustomTab = (t) => t?.type === TAB_TYPE;
export const customTabs = (doc) => (doc?.tabs || []).filter(isCustomTab);

export function newCustomTab(doc, uidFn) {
  const n = customTabs(doc).length;
  return { id: uidFn('T'), type: TAB_TYPE, name: n ? `Custom Features ${n + 1}` : 'Custom Features', code: STARTER };
}

// describe() results, keyed by the code text
const described = new Map();
const pending = new Map();

export function describeCached(code) { return described.get(code || '') || null; }

export async function describeCode(code) {
  code = code || '';
  if (described.has(code)) return described.get(code);
  if (pending.has(code)) return pending.get(code);
  const p = api('/api/custom/describe', { code })
    .then((r) => { remember(code, r); return r; })
    .catch((e) => ({ ok: false, errors: [{ line: 0, col: 0, message: 'Could not check the code: ' + e.message }], features: [] }))
    .finally(() => pending.delete(code));
  pending.set(code, p);
  return p;
}

function remember(code, r) {
  described.set(code, r);
  while (described.size > 40) described.delete(described.keys().next().value);
}

// Every feature defined in the document's Custom Features tabs: [{tab, fn, label, icon, params}]
export function customFeatureDefs(doc) {
  const out = [];
  for (const t of customTabs(doc)) {
    const d = describeCached(t.code);
    if (!d?.ok) continue;
    for (const f of d.features) out.push({ tab: t.id, tabName: t.name, fn: f.label, label: f.label, icon: f.icon, params: f.params, locked: !!t.source });
  }
  return out;
}

// Ask the engine about every tab whose code it hasn't described yet. Resolves once all are known.
export async function refreshDefs(doc) {
  await Promise.all(customTabs(doc).map((t) => describeCode(t.code)));
  return customFeatureDefs(doc);
}

export function findDef(doc, def) {
  const t = customTabs(doc).find((x) => x.id === def?.tab);
  if (!t) return { error: 'The Custom Features tab this feature came from was deleted' };
  const d = describeCached(t.code);
  if (!d) return { pending: true, tab: t };
  if (!d.ok) return { error: `${t.name} has an error: ${d.errors[0]?.message}`, tab: t };
  const f = d.features.find((x) => x.label === def.fn);
  if (!f) return { error: `${t.name} no longer defines "${def.fn}"`, tab: t };
  return { tab: t, feature: f };
}

export const safeIcon = (name) => (name && Object.hasOwn(icons, name) ? icons[name] : icons.sparkle);

// ------------------------------------------------------------------ feature instances
export function customDefaults(spec) {
  const f = {};
  for (const p of spec?.params || []) {
    if (['face', 'edge', 'part', 'region', 'plane', 'axis'].includes(p.type)) f['p_' + p.key] = null;
    else if (['faces', 'edges', 'parts', 'regions'].includes(p.type)) f['p_' + p.key] = [];
    else f['p_' + p.key] = p.default;
  }
  return f;
}

// The engine gets each custom feature's code injected next to it (the document keeps it in the tab).
export function injectCode(features, doc) {
  return features.map((f) => {
    if (f.type !== 'custom') return f;
    const t = customTabs(doc).find((x) => x.id === f.def?.tab);
    return { ...f, code: t ? t.code : '', fn: f.def?.fn || '' };
  });
}

const SEL = {
  face: { kinds: ['face'], single: true, ph: 'Select a face…' },
  faces: { kinds: ['face'], ph: 'Select faces…' },
  edge: { kinds: ['edge'], single: true, ph: 'Select an edge…' },
  edges: { kinds: ['edge', 'face'], ph: 'Select edges (or faces for all their edges)…' },
  part: { kinds: ['part', 'face', 'edge'], single: true, asPart: true, ph: 'Select a part…' },
  parts: { kinds: ['part', 'face', 'edge'], asPart: true, ph: 'Select parts…' },
  region: { kinds: ['region', 'face'], single: true, planar: true, ph: 'Select a sketch region or planar face…' },
  regions: { kinds: ['region', 'face'], planar: true, ph: 'Select sketch regions…' },
  plane: { kinds: ['plane', 'face'], single: true, planar: true, ph: 'Select a plane or planar face…' },
  axis: { kinds: ['edge', 'face', 'skline'], single: true, ph: 'Select a straight or round edge…' },
};
const planarOnly = (r) => r.kind !== 'face' || r.planar !== false;

function shown(p, f) {
  const s = p.shownIf;
  if (!s) return true;
  const v = f['p_' + s.key];
  return s.op === '==' ? v === s.value : v !== s.value;
}

// Build a custom feature's dialog from its declared parameters (FeatureDialog `d`).
export function buildCustomDialog(d, doc) {
  const r = findDef(doc, d.f.def);
  if (r.pending) {
    d.note('Reading the feature…');
    describeCode(r.tab.code).then(() => d.rebuild());
    return;
  }
  if (r.error) { d.note(r.error); return; }
  for (const p of r.feature.params) {
    if (!shown(p, d.f)) continue;
    const key = 'p_' + p.key;
    if (!(key in d.f)) d.f[key] = customDefaults({ params: [p] })[key];
    const sel = SEL[p.type];
    if (sel) {
      d.selField(p.label + (p.optional ? ' (optional)' : ''), key, sel.kinds,
        { single: !!sel.single, asPart: !!sel.asPart, filter: sel.planar ? planarOnly : null, placeholder: sel.ph });
    } else if (p.type === 'choice') {
      d.select(p.label, key, p.options.map((o) => [o, o]));
    } else if (p.type === 'boolean') {
      d.checkbox(p.label, key);
    } else if (p.type === 'text') {
      d.text(p.label, key);
    } else {
      const unit = p.type === 'length' ? 'mm' : p.type === 'angle' ? 'deg' : '';
      d.number(p.label, key, { unit, min: p.min ?? -1e9 });
    }
    if (p.help) d.note(p.help);
  }
  if (r.tab.source) d.note(`From the ${r.tab.source.name} package, version ${r.tab.source.version || '?'}.`);
}

// ------------------------------------------------------------------ highlighting
const KW = new Set(['feature', 'icon', 'build', 'define', 'let', 'if', 'else', 'for', 'in', 'while', 'return', 'break',
  'continue', 'check', 'and', 'or', 'not', 'min', 'max', 'shown', 'help', 'optional']);
const CONST = new Set(['true', 'false', 'none', 'through', 'pi', 'X', 'Y', 'Z', 'origin', 'top', 'front', 'right']);
const TYPES = new Set(['length', 'angle', 'number', 'integer', 'boolean', 'choice', 'text', 'face', 'faces', 'edge',
  'edges', 'part', 'parts', 'region', 'regions', 'plane', 'axis']);
const UNITS = new Set(['mm', 'cm', 'm', 'in', 'inch', 'deg', 'rad']);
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
      const cls = KW.has(w) ? 'gs-kw' : CONST.has(w) ? 'gs-const' : TYPES.has(w) ? 'gs-type' : UNITS.has(w) ? 'gs-unit' : m[6] ? 'gs-fn' : '';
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
      clearTimeout(t);
      t = setTimeout(() => this.onChange?.(this.ta.value), 400);
    });
    this.ta.addEventListener('keydown', (e) => this.key(e));
    this.paint();
  }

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
    if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); this.onCheck?.(ta.value); return; }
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

// ------------------------------------------------------------------ packages
async function sha256(text) {
  const data = new TextEncoder().encode(text);
  // crypto.subtle exists only in secure contexts: a window on another computer reaching a server-mode engine over
  // plain http://<address> has none, so hash in plain JS there (same result).
  const buf = globalThis.crypto?.subtle ? new Uint8Array(await crypto.subtle.digest('SHA-256', data)) : sha256js(data);
  return [...buf].map((b) => b.toString(16).padStart(2, '0')).join('');
}

function sha256js(msg) {
  const K = [];
  const H = [];
  const frac = (x) => ((x - Math.floor(x)) * 2 ** 32) >>> 0;
  for (let n = 2, i = 0; i < 64; n++) {
    let prime = true;
    for (let d = 2; d * d <= n; d++) if (n % d === 0) { prime = false; break; }
    if (!prime) continue;
    if (i < 8) H.push(frac(n ** 0.5));
    K.push(frac(n ** (1 / 3)));
    i++;
  }
  const len = msg.length;
  const total = ((len + 9 + 63) >> 6) << 6;
  const m = new Uint8Array(total);
  m.set(msg);
  m[len] = 0x80;
  const dv = new DataView(m.buffer);
  dv.setUint32(total - 8, Math.floor(len / 2 ** 29));
  dv.setUint32(total - 4, (len << 3) >>> 0);
  const w = new Uint32Array(64);
  const ror = (x, n) => (x >>> n) | (x << (32 - n));
  for (let o = 0; o < total; o += 64) {
    for (let t = 0; t < 16; t++) w[t] = dv.getUint32(o + t * 4);
    for (let t = 16; t < 64; t++) {
      const s0 = ror(w[t - 15], 7) ^ ror(w[t - 15], 18) ^ (w[t - 15] >>> 3);
      const s1 = ror(w[t - 2], 17) ^ ror(w[t - 2], 19) ^ (w[t - 2] >>> 10);
      w[t] = (w[t - 16] + s0 + w[t - 7] + s1) >>> 0;
    }
    let [a, b, c, d, e, f, g, h] = H;
    for (let t = 0; t < 64; t++) {
      const t1 = (h + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[t] + w[t]) >>> 0;
      const t2 = ((ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
      h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    [a, b, c, d, e, f, g, h].forEach((v, i) => { H[i] = (H[i] + v) >>> 0; });
  }
  const out = new Uint8Array(32);
  H.forEach((v, i) => new DataView(out.buffer).setUint32(i * 4, v));
  return out;
}

export async function makePackage(tab, meta = {}) {
  const d = await describeCode(tab.code);
  if (!d.ok) throw new Error('Fix the errors in the code before exporting');
  const src = tab.source || {};
  return {
    format: PACKAGE_FORMAT,
    name: (meta.name || src.name || tab.name).slice(0, 80),
    version: meta.version || src.version || '1.0',
    author: meta.author ?? src.author ?? '',
    description: meta.description ?? src.description ?? '',
    license: meta.license ?? src.license ?? '',
    features: d.features.map((f) => ({ fn: f.label, label: f.label, icon: f.icon })),
    code: tab.code,
    sha256: await sha256(tab.code),
  };
}

export async function downloadPackage(tab, meta) {
  const pkg = await makePackage(tab, meta);
  const blob = new Blob([JSON.stringify(pkg, null, 2)], { type: 'application/json' });
  const a = el('a', { href: URL.createObjectURL(blob), download: pkg.name.replace(/[^\w .-]+/g, '_') + PACKAGE_EXT });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  return pkg;
}

// Check a package file and turn it into a locked Custom Features tab. Throws with a readable message.
export async function readPackage(text, uidFn) {
  let pkg;
  try { pkg = JSON.parse(text); } catch { throw new Error('This is not a Groma feature package'); }
  if (!pkg || pkg.format !== PACKAGE_FORMAT || typeof pkg.code !== 'string') throw new Error('This is not a Groma feature package');
  if (pkg.code.length > 200000) throw new Error('The package is too big');
  if (pkg.sha256 && (await sha256(pkg.code)) !== pkg.sha256) throw new Error('The package is damaged (its checksum does not match)');
  const d = await describeCode(pkg.code);
  if (!d.ok) throw new Error('The package code has an error: ' + (d.errors[0]?.message || 'unknown'));
  const str = (v, n) => (typeof v === 'string' ? v.slice(0, n) : '');
  const source = { name: str(pkg.name, 80) || 'Imported', version: str(pkg.version, 20), author: str(pkg.author, 80),
    description: str(pkg.description, 2000), license: str(pkg.license, 80), sha256: pkg.sha256 || (await sha256(pkg.code)) };
  return { id: uidFn('T'), type: TAB_TYPE, name: source.name, code: pkg.code, source };
}

// A locked package tab becomes an ordinary tab you can edit (features keep pointing at it).
export function makeEditable(tab) {
  delete tab.source;
  return tab;
}
