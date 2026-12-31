// Expressions in feature fields ("L/2 + 3mm"), twin of engine/mathx.py for the subset used in fields:
// numbers with units (10mm 2.5cm 1m 3in 1ft 30deg 0.5rad 10°), variables, + - * / % ^ **, parentheses,
// unary minus, function calls, comparisons, and / or / not, `a if cond else b`, 'text' and true/false
// (configuration inputs). '#name' means name, '×' means '*'.
// Units: a value with units is a Q (v in mm or deg, exponents L and A). A bare number takes the units of
// what it meets, so in a length field '10' is 10 mm and 'L + 5' adds 5 mm; in an angle field it is degrees.
// Trig takes radians for a bare number and does the right thing for an angle (sin(30deg) = 0.5);
// sind/cosd/tand/asind/acosd/atand/atan2d use degrees. A picked edge in a field is length(edge1),
// diameter(edge1) or radius(edge1) (f.links = {edge1: edge ref}).
// tests/units_cases.json runs on this file and on engine/mathx.py: keep them identical.
const D = Math.PI / 180;

// ---------------------------------------------------------------- units
export const LENGTH_UNITS = { mm: 1, cm: 10, m: 1000, in: 25.4, inch: 25.4, ft: 304.8 };
export const ANGLE_UNITS = { deg: 1, rad: 180 / Math.PI };

function dimsText(L, A) {
  const part = (u, n) => (n === 0 ? '' : n === 1 ? u : u + ({ 2: '²', 3: '³' }[n] || `^${+n.toPrecision(6)}`));
  const top = [L > 0 ? part('mm', L) : '', A > 0 ? part('deg', A) : ''].filter(Boolean).join('·') || '1';
  const bot = [L < 0 ? part('mm', -L) : '', A < 0 ? part('deg', -A) : ''].filter(Boolean).join('·');
  return top + (bot ? '/' + bot : '');
}

export class Q {
  constructor(v, L = 0, A = 0) { this.v = +v; this.L = L; this.A = A; }
  units() { return dimsText(this.L, this.A); }
  toString() { return `${+this.v.toPrecision(6)} ${this.units()}`; }
  valueOf() { return this.v; }            // UI code that only wants the mm / deg number
  toFixed(n) { return this.v.toFixed(n); }
}
const r9 = (x) => Math.round(x * 1e9) / 1e9;
const mk = (v, L = 0, A = 0) => (Math.abs(L) < 1e-12 && Math.abs(A) < 1e-12 ? +v : new Q(v, r9(L), r9(A)));
export const isQ = (x) => x instanceof Q;
/** a value with its units dropped (mm / deg) */
export const plain = (x) => (x instanceof Q ? x.v : x);

export class EdgeLink {
  constructor(name, ref, measure) { this.name = name; this.ref = ref; this.measure = measure; }
  toString() { return this.name; }
}

function num(x, what) {
  if (x instanceof EdgeLink) throw new Error(`Use length(${x.name}), diameter(${x.name}) or radius(${x.name})`);
  if (typeof x !== 'number' && !(x instanceof Q)) throw new Error(`${what} needs numbers`);
  return x;
}
function same(a, b, what) {
  num(a, what); num(b, what);
  const qa = a instanceof Q, qb = b instanceof Q;
  if (qa && qb) {
    if (Math.abs(a.L - b.L) > 1e-9 || Math.abs(a.A - b.A) > 1e-9) throw new Error(`Can't ${what} ${a.units()} and ${b.units()}`);
    return [a.v, b.v, a.L, a.A];
  }
  if (qa) return [a.v, b, a.L, a.A];
  return [a, b.v, b.L, b.A];
}
const anyQ = (a, b) => a instanceof Q || b instanceof Q;
const parts = (x) => (x instanceof Q ? [x.v, x.L, x.A] : [x, 0, 0]);
export function qAdd(a, b) {
  if (!anyQ(a, b)) { if (a instanceof EdgeLink || b instanceof EdgeLink) num(a instanceof EdgeLink ? a : b); return a + b; }
  const [x, y, L, A] = same(a, b, 'add'); return mk(x + y, L, A);
}
export function qSub(a, b) {
  if (!anyQ(a, b)) { num(a, '-'); num(b, '-'); return a - b; }
  const [x, y, L, A] = same(a, b, 'subtract'); return mk(x - y, L, A);
}
export function qMul(a, b) {
  if (!anyQ(a, b)) { num(a, '*'); num(b, '*'); return a * b; }
  const [x, La, Aa] = parts(num(a, 'multiply')), [y, Lb, Ab] = parts(num(b, 'multiply'));
  return mk(x * y, La + Lb, Aa + Ab);
}
export function qDiv(a, b) {
  if (!anyQ(a, b)) { num(a, '/'); num(b, '/'); if (b === 0) throw new Error('Division by zero'); return a / b; }
  const [x, La, Aa] = parts(num(a, 'divide')), [y, Lb, Ab] = parts(num(b, 'divide'));
  if (y === 0) throw new Error('Division by zero');
  return mk(x / y, La - Lb, Aa - Ab);
}
function qMod(a, b) {
  let x, y, L, A;
  if (!anyQ(a, b)) { x = num(a, '%'); y = num(b, '%'); L = 0; A = 0; }
  else if (b instanceof Q) [x, y, L, A] = same(a, b, 'take the remainder of');
  else [x, y, L, A] = [a.v, num(b, '%'), a.L, a.A];
  if (y === 0) throw new Error('Division by zero');
  return mk(x - y * Math.floor(x / y), L, A);
}
function qPow(a, b) {
  if (b instanceof Q) throw new Error(`A power can't have units (${b.units()})`);
  num(b, 'power');
  if (!(a instanceof Q)) return num(a, 'power') ** b;
  return mk(a.v ** b, a.L * b, a.A * b);
}
const qNeg = (a) => (a instanceof Q ? new Q(-a.v, a.L, a.A) : -num(a, '-'));
const CMPF = { '==': (a, b) => a === b, '!=': (a, b) => a !== b, '<': (a, b) => a < b, '>': (a, b) => a > b, '<=': (a, b) => a <= b, '>=': (a, b) => a >= b };
function qCmp(op, a, b) {
  if (anyQ(a, b)) {
    const other = a instanceof Q ? b : a;
    if (typeof other !== 'number' && !(other instanceof Q)) return op === '!=';
    const [x, y] = same(a, b, 'compare');
    return CMPF[op](x, y);
  }
  return CMPF[op](a, b);
}

export function unitValue(n, u) {
  if (u in LENGTH_UNITS) return new Q(n * LENGTH_UNITS[u], 1, 0);
  if (u in ANGLE_UNITS) return new Q(n * ANGLE_UNITS[u], 0, 1);
  throw new Error(`Unknown unit '${u}'`);
}
function angleRad(x, f) {
  if (x instanceof Q) { if (x.L === 0 && x.A === 1) return x.v * D; throw new Error(`${f}() needs an angle, not ${x.units()}`); }
  return x;
}
function angleDeg(x, f) {
  if (x instanceof Q) { if (x.L === 0 && x.A === 1) return x.v; throw new Error(`${f}() needs an angle, not ${x.units()}`); }
  return x;
}
const root = (n) => (x) => {
  if (!(x instanceof Q)) return n === 2 ? Math.sqrt(x) : Math.cbrt(x);
  if (x.v < 0 && n === 2) throw new Error('sqrt of a negative value');
  return mk(n === 2 ? Math.sqrt(x.v) : Math.cbrt(x.v), x.L / n, x.A / n);
};
const minmax = (op) => (...a) => {
  if (!a.length) throw new Error('needs values');
  return a.reduce((best, x) => (qCmp(op, x, best) ? x : best));
};
const keep = (fn) => (x, ...r) => (x instanceof Q ? new Q(fn(x.v, ...r), x.L, x.A) : fn(x, ...r));
const atan2q = (y, x) => { if (anyQ(y, x)) [y, x] = same(y, x, 'compare'); return Math.atan2(y, x); };

const FUNCS = {
  sin: Math.sin, cos: Math.cos, tan: Math.tan, asin: Math.asin, acos: Math.acos, atan: Math.atan, atan2: Math.atan2,
  sinh: Math.sinh, cosh: Math.cosh, tanh: Math.tanh,
  sind: (x) => Math.sin(x * D), cosd: (x) => Math.cos(x * D), tand: (x) => Math.tan(x * D),
  asind: (x) => Math.asin(x) / D, acosd: (x) => Math.acos(x) / D, atand: (x) => Math.atan(x) / D, atan2d: (y, x) => Math.atan2(y, x) / D,
  sqrt: Math.sqrt, cbrt: Math.cbrt, exp: Math.exp, log: (x, b) => (b ? Math.log(x) / Math.log(b) : Math.log(x)), ln: Math.log,
  log10: Math.log10, log2: Math.log2, pow: Math.pow, hypot: Math.hypot, abs: Math.abs, min: Math.min, max: Math.max,
  floor: Math.floor, ceil: Math.ceil, round: (x, n = 0) => Math.round(x * 10 ** n) / 10 ** n, sign: Math.sign,
  radians: (x) => x * D, degrees: (x) => x / D, rad: (x) => x * D, deg: (x) => x / D,
  clamp: (x, a, b) => Math.max(a, Math.min(b, x)), lerp: (a, b, t) => a + (b - a) * t,
};
// Functions that know about units. Every other function refuses a value with units.
const UNIT_FUNCS = {
  sin: (x) => Math.sin(angleRad(x, 'sin')), cos: (x) => Math.cos(angleRad(x, 'cos')), tan: (x) => Math.tan(angleRad(x, 'tan')),
  sind: (x) => Math.sin(angleDeg(x, 'sind') * D), cosd: (x) => Math.cos(angleDeg(x, 'cosd') * D), tand: (x) => Math.tan(angleDeg(x, 'tand') * D),
  atan2: atan2q, atan2d: (y, x) => atan2q(y, x) / D,
  sqrt: root(2), cbrt: root(3),
  hypot: (...a) => root(2)(a.reduce((acc, x) => qAdd(acc, qMul(x, x)), 0)),
  abs: keep(Math.abs), floor: keep(Math.floor), ceil: keep(Math.ceil), round: keep(FUNCS.round),
  min: minmax('<'), max: minmax('>'), sign: (x) => Math.sign(plain(x)), pow: qPow,
  clamp: (x, lo, hi) => minmax('>')(lo, minmax('<')(hi, x)), lerp: (a, b, t) => qAdd(a, qMul(qSub(b, a), t)),
  radians: (x) => (x instanceof Q ? angleDeg(x, 'radians') * D : x * D), rad: (x) => (x instanceof Q ? angleDeg(x, 'rad') * D : x * D),
  degrees: (x) => (x instanceof Q ? angleDeg(x, 'degrees') : x / D), deg: (x) => (x instanceof Q ? angleDeg(x, 'deg') : x / D),
};
function linkRadius(e) {
  const r = e.measure(e.ref)[1];
  if (r == null) throw new Error(`${e.name} isn't round, so it has no radius`);
  return new Q(r, 1, 0);
}
const LINK_FUNCS = { length: (e) => new Q(e.measure(e.ref)[0], 1, 0), radius: linkRadius, diameter: (e) => qMul(2, linkRadius(e)) };

const CONSTS = { pi: Math.PI, e: Math.E, tau: 2 * Math.PI, g0: 9.80665, True: true, False: false, true: true, false: false };
const WORDS = new Set(['and', 'or', 'not', 'if', 'else']);

const UNIT_AFTER = /(?:\s*(mm|cm|ft|deg|rad|inch|m)(?![A-Za-z0-9_(])|\s*(in)(?![A-Za-z0-9_(])(?!\s*[A-Za-z0-9_[("'])|\s*(°))/y;
function tokenize(s) {
  const out = [];
  const re = /\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|"([^"]*)"|'([^']*)'|(\*\*|==|!=|<=|>=|[-+*/%^(),<>]))/y;
  let m;
  re.lastIndex = 0;
  while (re.lastIndex < s.length) {
    const at = re.lastIndex;
    m = re.exec(s);
    if (!m) { if (/^\s*$/.test(s.slice(at))) break; throw new Error(`Unexpected '${s.slice(at).trim()[0]}'`); }
    if (m[1] !== undefined) {
      const prev = s[at + m[0].length - m[1].length - 1];
      let v = parseFloat(m[1]);
      UNIT_AFTER.lastIndex = re.lastIndex;
      const u = !(prev && /[A-Za-z0-9_.]/.test(prev)) && UNIT_AFTER.exec(s);
      if (u) { v = unitValue(v, u[1] || u[2] || 'deg'); re.lastIndex = UNIT_AFTER.lastIndex; }
      out.push({ t: 'num', v });
    } else if (m[2] !== undefined) out.push({ t: WORDS.has(m[2]) ? 'op' : 'id', v: m[2] });
    else if (m[3] !== undefined || m[4] !== undefined) out.push({ t: 'str', v: m[3] ?? m[4] });
    else out.push({ t: 'op', v: m[5] });
  }
  return out;
}

const BP = { if: 1, or: 2, and: 3, '==': 5, '!=': 5, '<': 5, '>': 5, '<=': 5, '>=': 5, '+': 10, '-': 10, '*': 20, '/': 20, '%': 20, '^': 30, '**': 30 };

// outside quotes: '×' -> '*', '÷' -> '/', '#name' -> name
function prep(text) {
  return String(text).replace(/^\s*[=#]/, '').split(/("[^"]*"|'[^']*')/)
    .map((p, i) => (i % 2 ? p : p.replace(/×/g, '*').replace(/÷/g, '/').replace(/#(?=[A-Za-z_])/g, ''))).join('');
}

/** Any value of an expression, keeping units: a number, a Q, true/false or text. */
export function evaluateQ(text, env = {}) {
  if (typeof text === 'number' || typeof text === 'boolean' || text instanceof Q) return text;
  const toks = tokenize(prep(text));
  let i = 0;
  const peek = () => toks[i];
  const take = (v) => { const t = toks[i]; if (v && (!t || t.v !== v)) throw new Error(`Expected '${v}'`); i++; return t; };
  function nud() {
    const t = take();
    if (!t) throw new Error('Unexpected end');
    if (t.t === 'num' || t.t === 'str') return t.v;
    if (t.t === 'op' && t.v === '(') { const v = parse(0); take(')'); return v; }
    if (t.t === 'op' && t.v === '-') return qNeg(parse(25));
    if (t.t === 'op' && t.v === '+') return num(parse(25), '+');
    if (t.t === 'op' && t.v === 'not') return !parse(4);
    if (t.t === 'id') {
      if (peek()?.v === '(') {
        take('(');
        const args = [];
        if (peek()?.v !== ')') { args.push(parse(0)); while (peek()?.v === ',') { take(','); args.push(parse(0)); } }
        take(')');
        if (t.v in LINK_FUNCS && args.length === 1 && args[0] instanceof EdgeLink) return LINK_FUNCS[t.v](args[0]);
        const fn = FUNCS[t.v];
        if (!fn) throw new Error(`Unknown function ${t.v}`);
        if (args.some((a) => a instanceof Q || a instanceof EdgeLink)) {
          if (!UNIT_FUNCS[t.v]) throw new Error(`${t.v}() doesn't take values with units`);
          return UNIT_FUNCS[t.v](...args);
        }
        return fn(...args);
      }
      if (t.v in env) return env[t.v];
      if (t.v in CONSTS) return CONSTS[t.v];
      throw new Error(`Unknown name ${t.v}`);
    }
    throw new Error(`Unexpected '${t.v}'`);
  }
  function parse(rbp) {
    let left = nud();
    while (peek() && peek().t === 'op' && BP[peek().v] > rbp) {
      const op = take().v;
      if (op === 'if') {       // a if cond else b
        const cond = parse(1);
        take('else');
        const other = parse(0);
        left = cond ? left : other;
        continue;
      }
      if (op === 'and' || op === 'or') { const right = parse(BP[op]); left = op === 'and' ? (left && right) : (left || right); continue; }
      if (CMPF[op]) { left = qCmp(op, left, parse(BP[op])); continue; }
      const right = (op === '^' || op === '**') ? parse(BP[op] - 1) : parse(BP[op]);
      left = op === '+' ? qAdd(left, right) : op === '-' ? qSub(left, right) : op === '*' ? qMul(left, right)
        : op === '/' ? qDiv(left, right) : op === '%' ? qMod(left, right) : qPow(left, right);
    }
    return left;
  }
  const v = parse(0);
  if (i < toks.length) throw new Error(`Unexpected '${toks[i].v}'`);
  return v;
}

/** Any value of an expression with units dropped (mm / deg): a number, true/false or text. */
export function evaluateAny(text, env = {}) { return plain(evaluateQ(text, env)); }

/** Number value of an expression (mm / deg). */
export function evaluate(text, env = {}) {
  if (typeof text === 'number') return text;
  const v = evaluateAny(text, env);
  if (typeof v !== 'number' || !Number.isFinite(v)) throw new Error(typeof v === 'number' ? 'Not a finite number' : 'Not a number');
  return v;
}

/** Final value of a field: kind 'length' (mm), 'angle' (deg), 'number' (no units) or null (length or angle). */
export function fieldNumber(v, kind = null, what = 'value') {
  if (v instanceof Q) {
    const want = { length: [1, 0], angle: [0, 1] }[kind];
    if (want ? v.L === want[0] && v.A === want[1] : kind == null && ((v.L === 1 && v.A === 0) || (v.L === 0 && v.A === 1))) return v.v;
    const need = { length: 'a length', angle: 'an angle', number: 'a plain number' }[kind] || 'a length or an angle';
    throw new Error(`${what} is in ${v.units()}; it needs ${need}`);
  }
  if (typeof v !== 'number') throw new Error(`${what} is not a number`);
  if (!Number.isFinite(v)) throw new Error(`${what} is not a finite number`);
  return v;
}
// keys of feature fields that are angles or plain numbers (twin of engine/mathx.py)
const ANGLE_FIELDS = new Set(['angle', 'angle2', 'twist', 'draftAngle', 'taper', 'csAngle', 'tipAngle']);
const NUMBER_FIELDS = new Set(['count', 'count2', 'position', 'maxTriangles', 'samples', 'scale', 'kFactor', 'startWeight', 'endWeight']);
export const fieldKind = (key) => (ANGLE_FIELDS.has(key) ? 'angle' : NUMBER_FIELDS.has(key) ? 'number' : null);
/** the field kind for a dialog unit label */
export const kindOfUnit = (unit) => (unit === 'mm' ? 'length' : unit === 'deg' ? 'angle' : 'number');

const validName = (n) => typeof n === 'string' && /^[A-Za-z][A-Za-z0-9_]*$/.test(n) && !(n in FUNCS) && !(n in CONSTS) && !WORDS.has(n);
export { validName };

/** 'length', 'angle' or null (plain number) for a configuration Number input */
export function inputKind(q) {
  const u = String(q?.unit ?? '').trim().toLowerCase();
  if (u in LENGTH_UNITS || u === 'length') return 'length';
  if (u in ANGLE_UNITS || u === 'angle' || u === '°') return 'angle';
  return null;
}
function inputNumber(x, kind, what) {
  if (typeof x !== 'number' && !(x instanceof Q)) throw new Error(`${what} must be a number`);
  if (kind == null) return fieldNumber(x, 'number', what);
  return new Q(fieldNumber(x, kind, what), ...(kind === 'length' ? [1, 0] : [0, 1]));
}

/** Values of a Configuration feature's inputs (twin of engine/mathx.py config_env), with units for
 * length / angle inputs. Throws for a value the input does not allow. */
export function configEnv(f, values) {
  const vals = { ...(f.values || {}), ...(values || {}) };
  const env = {};
  for (const q of f.inputs || []) {
    const k = q.key, label = q.label || k;
    let v = k in vals ? vals[k] : q.default;
    if (q.type === 'bool') v = typeof v === 'boolean' ? v : ['1', 'true', 'yes', 'on'].includes(String(v).trim().toLowerCase());
    else if (q.type === 'list') {
      const opts = (q.options || []).map(String);
      if (!opts.length) throw new Error(`${label} has no options`);
      v = v == null || v === '' ? opts[0] : String(v);
      if (!opts.includes(v)) throw new Error(`${label} has no option '${v}'`);
      const row = q.rows?.[v] || {};
      for (const c of q.columns || []) {
        let x;
        try { x = evaluateQ(row[c] == null || row[c] === '' ? 0 : row[c], env); } catch (e) { throw new Error(`${label} = ${v}, ${c}: ${e.message}`); }
        if (typeof x !== 'number' && !(x instanceof Q)) throw new Error(`${label} = ${v}: ${c} is not a number`);
        env[c] = x;
      }
    } else {
      const kind = inputKind(q);
      let lo, hi;
      try {
        v = inputNumber(evaluateQ(v == null || v === '' ? 0 : v, env), kind, label);
        lo = q.min == null || q.min === '' ? null : inputNumber(evaluateQ(q.min, env), kind, `${label} min`);
        hi = q.max == null || q.max === '' ? null : inputNumber(evaluateQ(q.max, env), kind, `${label} max`);
      } catch (e) { throw new Error(e.message.startsWith(label) ? e.message : `${label}: ${e.message}`); }
      if ((lo != null && plain(v) < plain(lo) - 1e-9) || (hi != null && plain(v) > plain(hi) + 1e-9)) {
        const u = { length: ' mm', angle: ' deg' }[kind] || '';
        throw new Error(`${label} = ${+plain(v).toPrecision(6)}${u} is outside ${lo == null ? '−' : +plain(lo).toPrecision(6)} to ${hi == null ? '−' : +plain(hi).toPrecision(6) + u}`);
      }
    }
    env[k] = v;
  }
  return env;
}

/** Variables (and configuration inputs) defined before position `upto` of a feature list, with units. */
export function variablesBefore(features, upto = features.length) {
  const env = {};
  for (const f of features.slice(0, upto)) {
    if (f.type === 'configuration') {
      try { Object.assign(env, configEnv(f)); } catch { try { Object.assign(env, configEnv({ ...f, values: {} })); } catch { /* reported by the engine */ } }
      continue;
    }
    if (f.type !== 'variable' || f.suppressed) continue;
    try {
      const v = evaluateQ(f.expr, env);
      if ((typeof v === 'number' && Number.isFinite(v)) || (v instanceof Q && Number.isFinite(v.v))) env[f.varName] = v;
    } catch { /* reported by the engine */ }
  }
  return env;
}

/** Whether a feature (or instance, mate) is suppressed now: its own flag, or its "Suppress when" expression. */
export function isSuppressed(f, env) {
  if (f.suppressedWhen && String(f.suppressedWhen).replace(/^\s*=/, '').trim()) {
    try { return !!plain(evaluateQ(f.suppressedWhen, env)); } catch { return !!f.suppressed; }
  }
  return !!f.suppressed;
}

export const isExpr = (v) => typeof v === 'string' && v.startsWith('=');

/** env for a feature's own picked edges: measure(ref) -> [length, radius|null] (values seen when picked,
 * or `live(ref)` from the model on screen) */
export function linkEnv(f, env, live) {
  const links = f?.links;
  if (!links || !Object.keys(links).length) return env;
  const out = { ...env };
  const measure = (ref) => live?.(ref) || [ref.len, ref.r ?? null];
  for (const [n, ref] of Object.entries(links)) out[n] = new EdgeLink(n, ref, measure);
  return out;
}

/** Number value of a feature field that may hold an expression (mm / deg; NaN when it does not work). */
export function fieldValue(v, env, kind = null) {
  if (isExpr(v)) { try { return fieldNumber(evaluateQ(v, env), kind); } catch { return NaN; } }
  return +v;
}

/**
 * What a person typed into a number field -> { value (mm / deg / plain), stored, error }.
 * stored is a plain number when the text is just a number in the field's own unit ('12', '12 mm'),
 * otherwise the text kept as an expression ('=3in', '=L/2'), so the field shows what was typed.
 */
export function parseField(text, kind, env = {}) {
  const raw = String(text ?? '').trim().replace(/^[=#]\s*/, '');
  if (!raw) return { error: 'Empty' };
  let q;
  try { q = evaluateQ(raw, env); } catch (e) { return { error: e.message }; }
  let value;
  try { value = fieldNumber(q, kind, 'That'); } catch (e) { return { error: e.message }; }
  const own = kind === 'length' ? 'mm' : kind === 'angle' ? '(?:deg|°)' : '';
  const plainNum = new RegExp(`^[-+]?(?:\\d+\\.?\\d*|\\.\\d+)(?:[eE][-+]?\\d+)?\\s*${own ? `(?:${own})?` : ''}$`);
  return { value, stored: plainNum.test(raw) ? value : '=' + raw };
}

/** a stored field as the person typed it: '=3in' -> '3in', 12 -> '12 mm' */
export function fieldText(v, unit = '') {
  if (isExpr(v)) return v.slice(1).trim();
  if (v === '' || v == null || Number.isNaN(+v)) return '';
  return `${+(+v).toFixed(4)}${unit ? ' ' + unit : ''}`;
}

/** A typed value as a plain number (mm / deg / plain; NaN when it does not work): '3in', '2*L', '30deg'. */
export function parseValue(text, kind = 'length', env = {}) {
  const r = parseField(text, kind, env);
  return r.error ? NaN : r.value;
}

export const dimKind = (k) => (k.type === 'angle' ? 'angle' : 'length');

/** Sketch dimensions typed as formulas (k.expr) take their values from the variables above the sketch.
 * Returns the first error ('L*2: Unknown name L'), or null. Changes k.value only. */
export function refreshDimValues(sk, env) {
  let err = null;
  for (const k of sk.cons || []) {
    if (!k.expr) continue;
    const r = parseField(k.expr, dimKind(k), env);
    if (r.error) { err ||= `${k.expr.replace(/^=/, '')}: ${r.error}`; continue; }
    k.value = r.value;
  }
  return err;
}

