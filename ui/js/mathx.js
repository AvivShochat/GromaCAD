// Expressions in feature fields ("=L/2 + 3"), twin of engine/mathx.py for the subset used in fields:
// numbers, variables, + - * / % ^ **, parentheses, unary minus, function calls.
// Trig takes radians; sind/cosd/tand/asind/acosd/atand/atan2d use degrees.
const D = Math.PI / 180;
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
const CONSTS = { pi: Math.PI, e: Math.E, tau: 2 * Math.PI, g0: 9.80665 };

function tokenize(s) {
  const out = [];
  const re = /\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|(\*\*|[-+*/%^(),]))/y;
  let m;
  re.lastIndex = 0;
  while (re.lastIndex < s.length) {
    const at = re.lastIndex;
    m = re.exec(s);
    if (!m) { if (/^\s*$/.test(s.slice(at))) break; throw new Error(`Unexpected '${s.slice(at).trim()[0]}'`); }
    if (m[1] !== undefined) out.push({ t: 'num', v: parseFloat(m[1]) });
    else if (m[2] !== undefined) out.push({ t: 'id', v: m[2] });
    else out.push({ t: 'op', v: m[3] });
  }
  return out;
}

export function evaluate(text, env = {}) {
  if (typeof text === 'number') return text;
  const toks = tokenize(String(text).replace(/^\s*[=#]/, ''));
  let i = 0;
  const peek = () => toks[i];
  const take = (v) => { const t = toks[i]; if (v && (!t || t.v !== v)) throw new Error(`Expected '${v}'`); i++; return t; };
  const BP = { '+': 10, '-': 10, '*': 20, '/': 20, '%': 20, '^': 30, '**': 30 };
  function nud() {
    const t = take();
    if (!t) throw new Error('Unexpected end');
    if (t.t === 'num') return t.v;
    if (t.t === 'op' && t.v === '(') { const v = parse(0); take(')'); return v; }
    if (t.t === 'op' && t.v === '-') return -parse(25);
    if (t.t === 'op' && t.v === '+') return parse(25);
    if (t.t === 'id') {
      if (peek()?.v === '(') {
        take('(');
        const args = [];
        if (peek()?.v !== ')') { args.push(parse(0)); while (peek()?.v === ',') { take(','); args.push(parse(0)); } }
        take(')');
        const fn = FUNCS[t.v];
        if (!fn) throw new Error(`Unknown function ${t.v}`);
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
      const right = (op === '^' || op === '**') ? parse(BP[op] - 1) : parse(BP[op]);
      left = op === '+' ? left + right : op === '-' ? left - right : op === '*' ? left * right
        : op === '/' ? left / right : op === '%' ? left - right * Math.floor(left / right) : left ** right;
    }
    return left;
  }
  const v = parse(0);
  if (i < toks.length) throw new Error(`Unexpected '${toks[i].v}'`);
  if (!Number.isFinite(v)) throw new Error('Not a finite number');
  return v;
}

/** Variables defined by Variable features before position `upto` of a feature list. */
export function variablesBefore(features, upto = features.length) {
  const env = {};
  for (const f of features.slice(0, upto)) {
    if (f.type !== 'variable' || f.suppressed) continue;
    try { env[f.varName] = evaluate(f.expr, env); } catch { /* reported by the engine */ }
  }
  return env;
}

export const isExpr = (v) => typeof v === 'string' && v.startsWith('=');

/** Number value of a feature field that may hold an expression. */
export function fieldValue(v, env) {
  if (isExpr(v)) { try { return evaluate(v, env); } catch { return NaN; } }
  return +v;
}
