"""Mathematical modelling for Groma: a safe expression language, document variables,
airfoil sections and propeller design.

Expression language (also implemented in ui/js/mathx.js for feature fields):
  numbers, names, + - * / // % ** (or ^), comparisons, `a if c else b`, and/or/not,
  function calls from FUNCS, constants pi, e, tau.
  Trig functions take radians; sind/cosd/tand/asind/acosd/atand/atan2d work in degrees.

`run_program` accepts several lines (assignments, def, for/if, lists, comprehensions,
lambda) for the agent's `compute` tool. It is a sandboxed interpreter over Python's AST:
no imports, attributes, or access to anything outside FUNCS.
"""
import ast
import math
import operator

# ======================================================================== evaluator
MAX_STEPS = 2_000_000
MAX_SEQ = 200_000


class MathError(Exception):
    pass


def _deg(fn):
    return lambda x: fn(math.radians(x))


def _adeg(fn):
    return lambda *a: math.degrees(fn(*a))


def linspace(a, b, n=50):
    n = int(n)
    if n < 2:
        return [float(a)]
    if n > MAX_SEQ:
        raise MathError("linspace too long")
    return [a + (b - a) * i / (n - 1) for i in range(n)]


def interp(x, xs, ys):
    """Piecewise-linear interpolation of the table (xs, ys) at x (clamped at the ends)."""
    if len(xs) != len(ys) or not xs:
        raise MathError("interp needs two lists of the same length")
    if x <= xs[0]:
        return ys[0]
    for i in range(1, len(xs)):
        if x <= xs[i]:
            t = (x - xs[i - 1]) / ((xs[i] - xs[i - 1]) or 1e-300)
            return ys[i - 1] + t * (ys[i] - ys[i - 1])
    return ys[-1]


def _range(*a):
    r = range(*[int(v) for v in a])
    if len(r) > MAX_SEQ:
        raise MathError("range too long")
    return r


def _cumsum(v):
    out, s = [], 0
    for x in v:
        s += x
        out.append(s)
    return out


def _trapz(y, x=None):
    if x is None:
        return sum((y[i] + y[i + 1]) / 2 for i in range(len(y) - 1))
    return sum((y[i] + y[i + 1]) / 2 * (x[i + 1] - x[i]) for i in range(len(y) - 1))


def _polyval(c, x):
    s = 0.0
    for k in c:
        s = s * x + k
    return s


def _solve(fn, lo, hi, tol=1e-10):
    """Root of fn between lo and hi (bisection; fn(lo) and fn(hi) must differ in sign)."""
    a, b = float(lo), float(hi)
    fa, fb = fn(a), fn(b)
    if fa == 0:
        return a
    if fb == 0:
        return b
    if (fa > 0) == (fb > 0):
        raise MathError("solve: f(lo) and f(hi) have the same sign")
    for _ in range(200):
        m = (a + b) / 2
        fm = fn(m)
        if fm == 0 or (b - a) / 2 < tol:
            return m
        if (fm > 0) == (fa > 0):
            a, fa = m, fm
        else:
            b = m
    return (a + b) / 2


# ======================================================================== units
# A value with units is a Q: v in base units (mm for length, degrees for angle) and the exponents of
# length (L) and angle (A). A bare number has no units and means the field's default unit (mm or deg)
# where it meets a length or an angle, so '10' in a length field is 10 mm and 'L + 5' adds 5 mm.
# Twin of the Q class in ui/js/mathx.js: keep the two identical (tests/units_cases.json runs on both).
LENGTH_UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "inch": 25.4, "ft": 304.8}
ANGLE_UNITS = {"deg": 1.0, "rad": 180.0 / math.pi}


def _dims_text(L, A):
    def part(u, n):
        return "" if n == 0 else u if n == 1 else "%s%s" % (u, {2: "²", 3: "³"}.get(n, "^%g" % n))
    top = [part("mm", L) if L > 0 else "", part("deg", A) if A > 0 else ""]
    bot = [part("mm", -L) if L < 0 else "", part("deg", -A) if A < 0 else ""]
    t = "·".join(x for x in top if x) or "1"
    b = "·".join(x for x in bot if x)
    return t + ("/" + b if b else "")


class Q:
    __slots__ = ("v", "L", "A")

    def __init__(self, v, L=0, A=0):
        self.v, self.L, self.A = float(v), L, A

    def units(self):
        return _dims_text(self.L, self.A)

    def __repr__(self):
        return "%g %s" % (self.v, self.units())

    def __float__(self):
        return self.v

    def __hash__(self):
        return hash((self.v, self.L, self.A))

    def __bool__(self):
        return self.v != 0

    __add__ = lambda a, b: q_add(a, b)
    __radd__ = lambda a, b: q_add(b, a)
    __sub__ = lambda a, b: q_sub(a, b)
    __rsub__ = lambda a, b: q_sub(b, a)
    __mul__ = lambda a, b: q_mul(a, b)
    __rmul__ = lambda a, b: q_mul(b, a)
    __truediv__ = lambda a, b: q_div(a, b)
    __rtruediv__ = lambda a, b: q_div(b, a)
    __neg__ = lambda a: q_neg(a)
    __lt__ = lambda a, b: q_cmp(operator.lt)(a, b)
    __gt__ = lambda a, b: q_cmp(operator.gt)(a, b)
    __le__ = lambda a, b: q_cmp(operator.le)(a, b)
    __ge__ = lambda a, b: q_cmp(operator.ge)(a, b)


def mk(v, L=0, A=0):
    """Q, or a plain float when nothing is left of the units (mm/mm)."""
    if abs(L) < 1e-12 and abs(A) < 1e-12:
        return float(v)
    return Q(v, round(L, 9), round(A, 9))


def is_q(x):
    return isinstance(x, Q)


def _num(x, what):
    if isinstance(x, EdgeLink):
        raise MathError("Use length(%s), diameter(%s) or radius(%s)" % (x.name, x.name, x.name))
    if isinstance(x, bool) or not isinstance(x, (int, float, Q)):
        raise MathError("%s needs numbers" % what)
    return x


def _same(a, b, what):
    """Both sides of + - < etc.: (va, vb, L, A). A bare number takes the other side's units."""
    _num(a, what)
    _num(b, what)
    qa, qb = isinstance(a, Q), isinstance(b, Q)
    if qa and qb:
        if abs(a.L - b.L) > 1e-9 or abs(a.A - b.A) > 1e-9:
            raise MathError("Can't %s %s and %s" % (what, a.units(), b.units()))
        return a.v, b.v, a.L, a.A
    if qa:
        return a.v, float(b), a.L, a.A
    return float(a), b.v, b.L, b.A


def q_add(a, b):
    if not (isinstance(a, Q) or isinstance(b, Q)):
        return a + b
    x, y, L, A = _same(a, b, "add")
    return mk(x + y, L, A)


def q_sub(a, b):
    if not (isinstance(a, Q) or isinstance(b, Q)):
        return a - b
    x, y, L, A = _same(a, b, "subtract")
    return mk(x - y, L, A)


def _parts(x):
    return (x.v, x.L, x.A) if isinstance(x, Q) else (x, 0, 0)


def q_mul(a, b):
    if not (isinstance(a, Q) or isinstance(b, Q)):
        return a * b
    (x, La, Aa), (y, Lb, Ab) = _parts(_num(a, "multiply")), _parts(_num(b, "multiply"))
    return mk(x * y, La + Lb, Aa + Ab)


def q_div(a, b):
    if not (isinstance(a, Q) or isinstance(b, Q)):
        return a / b
    (x, La, Aa), (y, Lb, Ab) = _parts(_num(a, "divide")), _parts(_num(b, "divide"))
    if y == 0:
        raise ZeroDivisionError()
    return mk(x / y, La - Lb, Aa - Ab)


def q_floordiv(a, b):
    if not (isinstance(a, Q) or isinstance(b, Q)):
        return a // b
    r = q_div(a, b)
    return mk(math.floor(r.v), r.L, r.A) if isinstance(r, Q) else float(math.floor(r))


def q_mod(a, b):
    if not (isinstance(a, Q) or isinstance(b, Q)):
        return a % b
    if isinstance(b, Q):
        x, y, L, A = _same(a, b, "take the remainder of")
    else:
        x, y, L, A = a.v, float(_num(b, "%")), a.L, a.A
    if y == 0:
        raise ZeroDivisionError()
    return mk(x - y * math.floor(x / y), L, A)


def q_pow(a, b):
    if isinstance(b, Q):
        raise MathError("A power can't have units (%s)" % b.units())
    if not isinstance(a, Q):
        return operator.pow(a, b)
    b = float(_num(b, "power"))
    return mk(a.v ** b, a.L * b, a.A * b)


def q_neg(a):
    return Q(-a.v, a.L, a.A) if isinstance(a, Q) else -a


def q_cmp(op):
    def f(a, b):
        if isinstance(a, Q) or isinstance(b, Q):
            if isinstance(a, (str, list, tuple, type(None))) or isinstance(b, (str, list, tuple, type(None))):
                return op is operator.ne
            x, y, _, _ = _same(a, b, "compare")
            return op(x, y)
        return op(a, b)
    return f


def unit_value(num, unit):
    """'10in' -> Q(254 mm)."""
    if unit in LENGTH_UNITS:
        return Q(num * LENGTH_UNITS[unit], 1, 0)
    if unit in ANGLE_UNITS:
        return Q(num * ANGLE_UNITS[unit], 0, 1)
    raise MathError("Unknown unit %r" % unit)


def plain(v):
    """A value with its units dropped (mm / deg), for code that wants a float."""
    return v.v if isinstance(v, Q) else v


def _angle_rad(x, fname):
    if isinstance(x, Q):
        if x.L == 0 and x.A == 1:
            return math.radians(x.v)
        raise MathError("%s() needs an angle, not %s" % (fname, x.units()))
    return x


def _angle_deg(x, fname):
    if isinstance(x, Q):
        if x.L == 0 and x.A == 1:
            return x.v
        raise MathError("%s() needs an angle, not %s" % (fname, x.units()))
    return x


def _no_units(fname):
    def f(*a):
        raise MathError("%s() doesn't take units" % fname)
    return f


def _root(n):
    def f(x):
        if not isinstance(x, Q):
            return math.sqrt(x) if n == 2 else math.copysign(abs(x) ** (1 / 3), x)
        if x.v < 0 and n == 2:
            raise MathError("sqrt of a negative value")
        v = math.sqrt(x.v) if n == 2 else math.copysign(abs(x.v) ** (1 / 3), x.v)
        return mk(v, x.L / n, x.A / n)
    return f


def _q_minmax(pick):
    def f(*a):
        if len(a) == 1 and isinstance(a[0], (list, tuple)):
            a = tuple(a[0])
        if not a:
            raise MathError("needs values")
        best = a[0]
        for x in a[1:]:
            if pick(x, best):
                best = x
        return best
    return f


def _q_hypot(*a):
    if not any(isinstance(x, Q) for x in a):
        return math.hypot(*a)
    acc = 0.0
    for x in a:
        acc = q_add(acc, q_mul(x, x))
    return _root(2)(acc)


def _q_atan2(y, x, deg=False):
    if isinstance(y, Q) or isinstance(x, Q):
        y, x, _, _ = _same(y, x, "compare")
    r = math.atan2(y, x)
    return math.degrees(r) if deg else r


# Functions that know about units. Every other function in FUNCS refuses a value with units.
UNIT_FUNCS = {
    "sin": lambda x: math.sin(_angle_rad(x, "sin")), "cos": lambda x: math.cos(_angle_rad(x, "cos")),
    "tan": lambda x: math.tan(_angle_rad(x, "tan")),
    "sind": lambda x: math.sin(math.radians(_angle_deg(x, "sind"))), "cosd": lambda x: math.cos(math.radians(_angle_deg(x, "cosd"))),
    "tand": lambda x: math.tan(math.radians(_angle_deg(x, "tand"))),
    "atan2": lambda y, x: _q_atan2(y, x), "atan2d": lambda y, x: _q_atan2(y, x, True),
    "sqrt": _root(2), "cbrt": _root(3), "hypot": _q_hypot,
    "abs": lambda x: Q(abs(x.v), x.L, x.A) if isinstance(x, Q) else abs(x),
    "min": _q_minmax(lambda x, b: q_cmp(operator.lt)(x, b)), "max": _q_minmax(lambda x, b: q_cmp(operator.gt)(x, b)),
    "floor": lambda x: Q(math.floor(x.v), x.L, x.A) if isinstance(x, Q) else math.floor(x),
    "ceil": lambda x: Q(math.ceil(x.v), x.L, x.A) if isinstance(x, Q) else math.ceil(x),
    "round": lambda x, n=0: Q(round(x.v, int(n)), x.L, x.A) if isinstance(x, Q) else (round(x, int(n)) if n else round(x)),
    "sign": lambda x: float((plain(x) > 0) - (plain(x) < 0)),
    "pow": lambda a, b: q_pow(a, b),
    "clamp": lambda x, lo, hi: _q_minmax(lambda p, q: q_cmp(operator.gt)(p, q))(lo, _q_minmax(lambda p, q: q_cmp(operator.lt)(p, q))(hi, x)),
    "lerp": lambda a, b, t: q_add(a, q_mul(q_sub(b, a), t)),
    # radians(30deg) / rad(30deg) -> 0.5236, degrees(...) / deg(...) -> 30: an angle as a plain number
    "radians": lambda x: math.radians(_angle_deg(x, "radians")) if isinstance(x, Q) else math.radians(x),
    "rad": lambda x: math.radians(_angle_deg(x, "rad")) if isinstance(x, Q) else math.radians(x),
    "degrees": lambda x: _angle_deg(x, "degrees") if isinstance(x, Q) else math.degrees(x),
    "deg": lambda x: _angle_deg(x, "deg") if isinstance(x, Q) else math.degrees(x),
    "sum": lambda v, start=0: __import__("functools").reduce(q_add, list(v), start),
    "len": len, "list": list, "sorted": lambda v, **k: sorted(v, key=plain, **{x: y for x, y in k.items() if x == "reverse"}),
    "reversed": lambda v: list(reversed(v)), "zip": lambda *a: list(zip(*a)), "enumerate": lambda v: list(enumerate(v)),
    "tuple": tuple, "any": any, "all": all, "bool": bool, "str": str,
    "float": lambda x: plain(x), "int": lambda x: int(plain(x)),
    "mean": lambda v: q_div(__import__("functools").reduce(q_add, list(v), 0), len(v)),
}


_UNIT_RE = __import__("re").compile(
    r"(?<![A-Za-z0-9_.])((?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)"
    r"(?:\s*(mm|cm|ft|deg|rad|inch|m)(?![A-Za-z0-9_(])|\s*(in)(?![A-Za-z0-9_(])(?!\s*[A-Za-z0-9_\[(\"'])|\s*(°))")


def units_src(src):
    """'10in + 2*L' -> '_U(10, "in") + 2*L', leaving quoted text alone. '×' means '*'."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c in "'\"":
            j = src.find(c, i + 1)
            j = n if j < 0 else j + 1
            out.append(src[i:j])
            i = j
            continue
        j = i
        while j < n and src[j] not in "'\"":
            j += 1
        seg = src[i:j].replace("×", "*").replace("÷", "/")
        out.append(_UNIT_RE.sub(lambda m: '_U(%s, "%s")' % (m.group(1), m.group(2) or m.group(3) or "deg"), seg))
        i = j
    return "".join(out)


def field_number(v, kind=None, what="value"):
    """Final value of a feature field. kind: 'length' (mm), 'angle' (deg), 'number' (no units), None (length or angle)."""
    if isinstance(v, bool) or not isinstance(v, (int, float, Q)):
        raise MathError("%s is not a number" % what)
    if isinstance(v, Q):
        ok = {"length": (1, 0), "angle": (0, 1)}
        if kind in ok and (v.L, v.A) == ok[kind]:
            return v.v
        if kind is None and (v.L, v.A) in ((1, 0), (0, 1)):
            return v.v
        need = {"length": "a length", "angle": "an angle", "number": "a plain number"}.get(kind, "a length or an angle")
        raise MathError("%s is in %s; it needs %s" % (what, v.units(), need))
    v = float(v)
    if math.isnan(v) or math.isinf(v):
        raise MathError("%s is not a finite number" % what)
    return v


# keys of feature fields that are angles or plain numbers (any other field takes a length or an angle)
ANGLE_FIELDS = {"angle", "angle2", "twist", "draftAngle", "taper", "csAngle", "tipAngle"}
NUMBER_FIELDS = {"count", "count2", "position", "maxTriangles", "samples", "scale", "kFactor", "startWeight", "endWeight"}


def field_kind(key):
    return "angle" if key in ANGLE_FIELDS else "number" if key in NUMBER_FIELDS else None


FUNCS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "atan2": math.atan2, "sinh": math.sinh, "cosh": math.cosh, "tanh": math.tanh,
    "sind": _deg(math.sin), "cosd": _deg(math.cos), "tand": _deg(math.tan),
    "asind": _adeg(math.asin), "acosd": _adeg(math.acos), "atand": _adeg(math.atan), "atan2d": _adeg(math.atan2),
    "sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "exp": math.exp, "log": math.log,
    "ln": math.log, "log10": math.log10, "log2": math.log2, "pow": math.pow, "hypot": math.hypot,
    "abs": abs, "min": min, "max": max, "floor": math.floor, "ceil": math.ceil, "round": round, "sign": lambda x: (x > 0) - (x < 0),
    "radians": math.radians, "degrees": math.degrees, "rad": math.radians, "deg": math.degrees,
    "clamp": lambda x, lo, hi: max(lo, min(hi, x)), "lerp": lambda a, b, t: a + (b - a) * t,
    "sum": sum, "len": len, "range": _range, "linspace": linspace, "interp": interp, "list": list, "sorted": sorted,
    "reversed": lambda v: list(reversed(v)), "zip": lambda *a: list(zip(*a)), "enumerate": lambda v: list(enumerate(v)),
    "int": int, "float": float, "bool": bool, "str": str, "dict": dict, "tuple": tuple, "any": any, "all": all,
    "mean": lambda v: sum(v) / len(v), "cumsum": _cumsum, "trapz": _trapz, "polyval": _polyval, "solve": _solve,
    "isfinite": math.isfinite, "factorial": math.factorial, "gcd": math.gcd,
    "_U": unit_value,
}
CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf, "g0": 9.80665, "True": True, "False": False, "None": None}
RESERVED = set(FUNCS) | set(CONSTS)

BIN = {ast.Add: q_add, ast.Sub: q_sub, ast.Mult: q_mul, ast.Div: q_div,
       ast.FloorDiv: q_floordiv, ast.Mod: q_mod, ast.Pow: q_pow}
CMP = {ast.Eq: q_cmp(operator.eq), ast.NotEq: q_cmp(operator.ne), ast.Lt: q_cmp(operator.lt), ast.LtE: q_cmp(operator.le),
       ast.Gt: q_cmp(operator.gt), ast.GtE: q_cmp(operator.ge), ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


class EdgeLink:
    """A model edge picked into a field ('length(edge1)'): measured when its feature rebuilds.
    measure(ref) -> (length mm, radius mm or None), raising MathError when the edge is gone."""
    __slots__ = ("name", "ref", "measure")

    def __init__(self, name, ref, measure):
        self.name, self.ref, self.measure = name, ref, measure

    def __repr__(self):
        return self.name


def _link_radius(e):
    r = e.measure(e.ref)[1]
    if r is None:
        raise MathError("%s isn't round, so it has no radius" % e.name)
    return Q(r, 1, 0)


LINK_FUNCS = {"length": lambda e: Q(e.measure(e.ref)[0], 1, 0), "radius": _link_radius,
              "diameter": lambda e: q_mul(2, _link_radius(e))}


def _has_q(args, kw):
    for x in list(args) + list(kw.values()):
        if isinstance(x, Q) or (isinstance(x, (list, tuple)) and any(isinstance(y, Q) for y in x[:1000])):
            return True
    return False


class _Return(Exception):
    def __init__(self, v):
        self.v = v


class Interp:
    def __init__(self, env=None):
        self.env = dict(env or {})
        self.steps = 0

    def tick(self):
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise MathError("Computation too long (step limit)")

    def lookup(self, name, scopes):
        for s in reversed(scopes):
            if name in s:
                return s[name]
        if name in self.env:
            return self.env[name]
        if name in CONSTS:
            return CONSTS[name]
        if name in FUNCS:
            return FUNCS[name]
        raise MathError("Unknown name %r" % name)

    # -- expressions
    def ev(self, n, scopes=()):
        self.tick()
        scopes = list(scopes)
        t = type(n)
        if t is ast.Constant:
            if isinstance(n.value, (int, float, str, bool)) or n.value is None:
                return n.value
            raise MathError("Unsupported constant")
        if t is ast.Name:
            return self.lookup(n.id, scopes)
        if t is ast.BinOp:
            a, b = self.ev(n.left, scopes), self.ev(n.right, scopes)
            if type(n.op) is ast.Pow and isinstance(b, (int, float)) and abs(b) > 1e4 and isinstance(a, int):
                raise MathError("Exponent too large")
            if type(n.op) is ast.BitXor:          # ^ means power, as in most CAD tools
                return q_pow(a, b)
            fn = BIN.get(type(n.op))
            if fn is None:
                raise MathError("Unsupported operator")
            if type(n.op) is ast.Mult:
                seq, k = (a, b) if isinstance(a, (list, tuple, str)) else (b, a)
                if isinstance(seq, (list, tuple, str)) and isinstance(k, int) and len(seq) * k > MAX_SEQ:
                    raise MathError("Sequence too long")
            try:
                return fn(a, b)
            except ZeroDivisionError:
                raise MathError("Division by zero")
        if t is ast.UnaryOp:
            v = self.ev(n.operand, scopes)
            if type(n.op) is ast.USub:
                return q_neg(v)
            if type(n.op) is ast.UAdd:
                return +v
            if type(n.op) is ast.Not:
                return not v
            raise MathError("Unsupported operator")
        if t is ast.BoolOp:
            if type(n.op) is ast.And:
                v = True
                for x in n.values:
                    v = self.ev(x, scopes)
                    if not v:
                        return v
                return v
            v = False
            for x in n.values:
                v = self.ev(x, scopes)
                if v:
                    return v
            return v
        if t is ast.Compare:
            left = self.ev(n.left, scopes)
            for op, c in zip(n.ops, n.comparators):
                right = self.ev(c, scopes)
                if not CMP[type(op)](left, right):
                    return False
                left = right
            return True
        if t is ast.IfExp:
            return self.ev(n.body, scopes) if self.ev(n.test, scopes) else self.ev(n.orelse, scopes)
        if t is ast.Call and type(n.func) is ast.Name and n.func.id in LINK_FUNCS and len(n.args) == 1:
            arg = self.ev(n.args[0], scopes)
            if isinstance(arg, EdgeLink):
                return LINK_FUNCS[n.func.id](arg)
            fn = self.ev(n.func, scopes)
            if not callable(fn):
                raise MathError("Not a function")
            try:
                return fn(arg)
            except (MathError, _Return):
                raise
            except Exception as e:
                raise MathError("%s: %s" % (n.func.id, e))
        if t is ast.Call:
            fn = self.ev(n.func, scopes)
            if not callable(fn):
                raise MathError("Not a function")
            args = []
            for a in n.args:
                if type(a) is ast.Starred:
                    args += list(self.ev(a.value, scopes))
                else:
                    args.append(self.ev(a, scopes))
            kw = {k.arg: self.ev(k.value, scopes) for k in n.keywords if k.arg}
            fname = getattr(n.func, "id", None)
            if fname in FUNCS and fn is FUNCS[fname] and _has_q(args, kw):
                if fname not in UNIT_FUNCS:
                    raise MathError("%s() doesn't take values with units" % fname)
                fn = UNIT_FUNCS[fname]
            try:
                return fn(*args, **kw)
            except (MathError, _Return):
                raise
            except Exception as e:
                raise MathError("%s: %s" % (getattr(n.func, "id", "call"), e))
        if t in (ast.List, ast.Tuple):
            v = [self.ev(x, scopes) for x in n.elts]
            return v if t is ast.List else tuple(v)
        if t is ast.Dict:
            return {self.ev(k, scopes): self.ev(v, scopes) for k, v in zip(n.keys, n.values)}
        if t is ast.Subscript:
            obj = self.ev(n.value, scopes)
            sl = n.slice
            if type(sl) is ast.Slice:
                g = lambda x: None if x is None else self.ev(x, scopes)
                return obj[g(sl.lower):g(sl.upper):g(sl.step)]
            return obj[self.ev(sl, scopes)]
        if t in (ast.ListComp, ast.GeneratorExp):
            out = []
            self.comp(n.generators, 0, dict(), scopes, lambda sc: out.append(self.ev(n.elt, scopes + [sc])))
            return out
        if t is ast.DictComp:
            out = {}
            self.comp(n.generators, 0, dict(), scopes, lambda sc: out.__setitem__(self.ev(n.key, scopes + [sc]), self.ev(n.value, scopes + [sc])))
            return out
        if t is ast.Lambda:
            return self.make_fn([a.arg for a in n.args.args], n.body, scopes, is_expr=True,
                                defaults=[self.ev(d, scopes) for d in n.args.defaults])
        if t is ast.JoinedStr:
            return "".join(str(self.ev(v.value, scopes)) if type(v) is ast.FormattedValue else v.value for v in n.values)
        raise MathError("Unsupported syntax: %s" % t.__name__)

    def comp(self, gens, i, sc, scopes, emit):
        if i == len(gens):
            emit(sc)
            return
        g = gens[i]
        for item in self.ev(g.iter, scopes + [sc]):
            s2 = dict(sc)
            self.assign(g.target, item, s2)
            if all(self.ev(c, scopes + [s2]) for c in g.ifs):
                self.comp(gens, i + 1, s2, scopes, emit)

    def assign(self, target, value, scope):
        if type(target) is ast.Name:
            if target.id in RESERVED:
                raise MathError("%r is a built-in name" % target.id)
            scope[target.id] = value
        elif type(target) in (ast.Tuple, ast.List):
            vals = list(value)
            if len(vals) != len(target.elts):
                raise MathError("Cannot unpack %d values into %d names" % (len(vals), len(target.elts)))
            for t2, v in zip(target.elts, vals):
                self.assign(t2, v, scope)
        elif type(target) is ast.Subscript:
            obj = self.ev(target.value, [scope])
            obj[self.ev(target.slice, [scope])] = value
        else:
            raise MathError("Unsupported assignment target")

    def make_fn(self, names, body, scopes, is_expr, defaults=()):
        interp = self
        captured = list(scopes)

        def fn(*args):
            if len(args) > len(names) or len(args) < len(names) - len(defaults):
                raise MathError("Function expects %d arguments" % len(names))
            full = list(args) + list(defaults)[len(defaults) - (len(names) - len(args)):] if len(args) < len(names) else list(args)
            local = dict(zip(names, full))
            if is_expr:
                return interp.ev(body, captured + [local])
            try:
                interp.block(body, captured + [local])
            except _Return as r:
                return r.v
            return None
        return fn

    # -- statements
    def block(self, stmts, scopes):
        scope = scopes[-1]
        last = None
        for s in stmts:
            self.tick()
            t = type(s)
            if t is ast.Expr:
                last = self.ev(s.value, scopes)
            elif t is ast.Assign:
                v = self.ev(s.value, scopes)
                for tg in s.targets:
                    self.assign(tg, v, scope)
            elif t is ast.AugAssign:
                fn = BIN.get(type(s.op))
                if fn is None:
                    raise MathError("Unsupported operator")
                self.assign(s.target, fn(self.ev(s.target, scopes), self.ev(s.value, scopes)), scope)
            elif t is ast.AnnAssign and s.value is not None:
                self.assign(s.target, self.ev(s.value, scopes), scope)
            elif t is ast.FunctionDef:
                a = s.args
                scope[s.name] = self.make_fn([x.arg for x in a.args], s.body, scopes, False,
                                             defaults=[self.ev(d, scopes) for d in a.defaults])
            elif t is ast.Return:
                raise _Return(self.ev(s.value, scopes) if s.value is not None else None)
            elif t is ast.If:
                last = self.block(s.body if self.ev(s.test, scopes) else s.orelse, scopes)
            elif t is ast.For:
                it = self.ev(s.iter, scopes)
                broke = False
                for item in it:
                    self.assign(s.target, item, scope)
                    try:
                        self.block(s.body, scopes)
                    except _Break:
                        broke = True
                        break
                    except _Continue:
                        continue
                if not broke and s.orelse:
                    self.block(s.orelse, scopes)
            elif t is ast.While:
                while self.ev(s.test, scopes):
                    try:
                        self.block(s.body, scopes)
                    except _Break:
                        break
                    except _Continue:
                        continue
            elif t is ast.Break:
                raise _Break()
            elif t is ast.Continue:
                raise _Continue()
            elif t is ast.Pass:
                pass
            else:
                raise MathError("Unsupported statement: %s" % t.__name__)
        return last


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


_HASH_NAME = __import__("re").compile(r"#(?=[A-Za-z_])")


def _parse(src, mode):
    src = str(src).strip()
    if mode == "eval":
        src = src.lstrip("=#").strip()
        src = _HASH_NAME.sub("", src)     # '#length' inside an expression means the name 'length'
    src = units_src(src)
    try:
        return ast.parse(src, mode=mode)
    except SyntaxError as e:
        raise MathError("Syntax error: %s" % (e.msg,))


def evaluate_q(expr, env=None):
    """One expression -> value, keeping units (a Q for '10in', 'L*2' with L a length)."""
    if isinstance(expr, (int, float, Q)):
        return expr
    tree = _parse(expr, "eval")
    return Interp(env).ev(tree.body)


def evaluate(expr, env=None):
    """One expression -> value, with units turned into plain mm / deg numbers."""
    return plain(evaluate_q(expr, env))


def run_program(src, env=None):
    """Statements -> (variables dict, value of the last expression)."""
    tree = _parse(src, "exec")
    it = Interp()
    scope = dict(env or {})
    try:
        last = it.block(tree.body, [scope])
    except _Return as r:
        last = r.v
    return scope, last


def jsonable(v, depth=0):
    if depth > 6:
        return str(v)
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, Q):
        v = v.v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return str(v)
        return float("%.10g" % v)
    if isinstance(v, (list, tuple, range)):
        return [jsonable(x, depth + 1) for x in v]
    if isinstance(v, dict):
        return {str(k): jsonable(x, depth + 1) for k, x in v.items()}
    if callable(v):
        return "<function>"
    return str(v)


# ======================================================================== document variables
def valid_name(n):
    return isinstance(n, str) and n.isidentifier() and n not in RESERVED and not n.startswith("_")


def input_kind(q):
    """'length', 'angle' or None (a plain number) for a Number input of a configuration."""
    u = str(q.get("unit") or "").strip().lower()
    if u in LENGTH_UNITS or u == "length":
        return "length"
    if u in ANGLE_UNITS or u in ("angle", "°"):
        return "angle"
    return None


def input_number(x, kind, what):
    """A configuration number (value, min or max) as the input's kind: Q for a length/angle, else a float."""
    if isinstance(x, bool) or not isinstance(x, (int, float, Q)):
        raise MathError("%s must be a number" % what)
    if kind is None:
        return field_number(x, "number", what)
    return Q(field_number(x, kind, what), *((1, 0) if kind == "length" else (0, 1)))


def config_env(f, values=None):
    """Values of a Configuration feature's inputs as expression names. A List input gives the option's
    name (text) plus one value per table column, a checkbox True/False, a number a float, or a length / angle
    with units when the input has unit mm / deg. Values, min and max may be expressions over the inputs above
    ('2in', 'width/2'). Raises MathError for a value the input does not allow."""
    vals = dict(f.get("values") or {})
    if values:
        vals.update(values)
    env = {}
    for q in f.get("inputs") or []:
        k = q.get("key")
        label = q.get("label") or k
        if not valid_name(k):
            raise MathError("Invalid input name %r" % k)
        v = vals.get(k, q.get("default"))
        kind = q.get("type", "number")
        if kind == "bool":
            v = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")
        elif kind == "list":
            opts = [str(o) for o in q.get("options") or []]
            if not opts:
                raise MathError("%s has no options" % label)
            v = opts[0] if v in (None, "") else str(v)
            if v not in opts:
                raise MathError("%s has no option %r (options: %s)" % (label, v, ", ".join(opts)))
            row = (q.get("rows") or {}).get(v) or {}
            for col in q.get("columns") or []:
                if not valid_name(col):
                    raise MathError("Invalid column name %r" % col)
                try:
                    x = evaluate_q(row.get(col, 0) if row.get(col, 0) not in (None, "") else 0, env)
                except MathError as e:
                    raise MathError("%s = %s, %s: %s" % (label, v, col, e))
                if isinstance(x, bool) or not isinstance(x, (int, float, Q)):
                    raise MathError("%s = %s: %s is not a number" % (label, v, col))
                env[col] = x if isinstance(x, Q) else float(x)
        else:
            unit = input_kind(q)
            try:
                v = input_number(evaluate_q(v if v not in (None, "") else 0, env), unit, label)
                lo = None if q.get("min") in (None, "") else input_number(evaluate_q(q["min"], env), unit, label + " min")
                hi = None if q.get("max") in (None, "") else input_number(evaluate_q(q["max"], env), unit, label + " max")
            except MathError as e:
                raise MathError(str(e) if str(e).startswith(label) else "%s: %s" % (label, e))
            if (lo is not None and plain(v) < plain(lo) - 1e-9) or (hi is not None and plain(v) > plain(hi) + 1e-9):
                u = {"length": " mm", "angle": " deg"}.get(unit, "")
                raise MathError("%s = %g%s is outside %s to %s" % (label, plain(v), u, "-" if lo is None else "%g" % plain(lo),
                                                                 "-" if hi is None else "%g%s" % (plain(hi), u)))
        env[k] = v
    return env


_SKIP_FIELDS = ("name", "id", "type", "suppressedWhen")


def _uses(expr, names):
    import re
    return any(re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(n), expr) for n in names)


def _custom_kind(f, k):
    """the kind of a custom feature's own field: its script says so"""
    if f.get("type") != "custom" or not k.startswith("p_"):
        return None
    import featlang
    return featlang.param_kind(f, k)


def _field(f, k, v, env):
    kind = _custom_kind(f, k)
    if kind in ("text", "choice"):
        return v
    val = evaluate_q(v, env)
    val = field_number(val, field_kind(k) if kind is None else kind if kind in ("length", "angle") else "number", k)
    return int(round(val)) if k == "count" else float(val)


def resolve_env(features):
    """(resolved feature dicts, names defined after the last of them). See resolve_features."""
    env = {}
    out = []
    for f in features:
        if not isinstance(f, dict):
            out.append(f)
            continue
        if f.get("type") == "configuration":
            g = dict(f)
            try:
                env.update(config_env(f))
            except MathError as e:
                g["__exprError"] = str(e)
                try:      # the rest of the studio builds with the inputs' defaults
                    env.update(config_env(dict(f, values={})))
                except MathError:
                    pass
            out.append(g)
            continue
        if f.get("type") == "variable":
            g = dict(f)
            if not f.get("suppressed"):
                name = f.get("varName")
                try:
                    if not valid_name(name):
                        raise MathError("Invalid variable name %r" % name)
                    v = evaluate_q(f.get("expr", 0), env)
                    if isinstance(v, bool) or not isinstance(v, (int, float, Q)):
                        raise MathError("A variable must be a number")
                    if not math.isfinite(plain(v)):
                        raise MathError("Not a finite number")
                    env[name] = v if isinstance(v, Q) else float(v)
                    g["value"] = float(plain(v))
                    g["unit"] = v.units() if isinstance(v, Q) else ""
                except MathError as e:
                    g["__exprError"] = str(e)
            out.append(g)
            continue
        g = None
        cond = f.get("suppressedWhen")
        if isinstance(cond, str) and cond.strip().lstrip("=").strip():
            g = dict(f)
            try:
                g["suppressed"] = bool(evaluate_q(cond, env))
            except MathError as e:
                g["__exprError"] = "Suppress when: %s" % e
        links = f.get("links") if isinstance(f.get("links"), dict) else {}
        for k, v in f.items():
            if isinstance(v, str) and v.startswith("=") and k not in _SKIP_FIELDS and not (k == "code" and f.get("type") == "custom"):
                if g is None:
                    g = dict(f)
                if links and _uses(v, links):       # measured on the model when this feature rebuilds
                    g.setdefault("__deferred", {})[k] = v
                    g["__env"] = dict(env)
                    continue
                try:
                    g[k] = _field(f, k, v, env)
                except MathError as e:
                    g["__exprError"] = "%s: %s" % (k, e)
        out.append(g if g is not None else f)
    return out, env


def resolve_features(features):
    """Evaluate Variable features in order and every '=expression' field of later features.

    A Configuration feature (always first) puts its inputs into the names, and a feature with
    'suppressedWhen' (an expression) is suppressed while it is true.
    Values may carry units ('=10in', '=30deg'); a field ends up as a plain mm / deg number.
    A field that uses a picked edge (f['links'] = {name: edge ref}, '=2*length(edge1)') is left for
    resolve_deferred, which the regenerator calls when it reaches the feature.
    Returns new feature dicts (inputs untouched). A feature whose expression fails gets
    '__exprError', which the regenerator reports as that feature's error."""
    return resolve_env(features)[0]


def resolve_deferred(f, measure):
    """Fields of f that use picked edges. measure(ref) -> (length, radius or None). Returns the new dict.
    Raises MathError (message names the field)."""
    if not f.get("__deferred"):
        return f
    g = dict(f)
    env = dict(f.get("__env") or {})
    for name, ref in (f.get("links") or {}).items():
        env[name] = EdgeLink(name, ref, measure)
    for k, v in f["__deferred"].items():
        try:
            g[k] = _field(f, k, v, env)
        except MathError as e:
            raise MathError("%s: %s" % (k, e))
    g.pop("__deferred", None)
    g.pop("__env", None)
    return g


def variables_of(features, upto=None):
    """Variables and configuration inputs as plain numbers (mm / deg), for agents."""
    env = resolve_env(features[:upto] if upto is not None else features)[1]
    return {k: plain(v) for k, v in env.items()}


def env_of(features, upto=None):
    """Like variables_of, keeping units."""
    return resolve_env(features[:upto] if upto is not None else features)[1]


# ======================================================================== airfoils
def naca4(code, n=36, closed_te=False):
    """NACA 4-digit section, chord 1, Selig order (TE upper -> LE -> TE lower), cosine spacing."""
    code = str(code).strip().upper().replace("NACA", "").strip()
    if len(code) != 4 or not code.isdigit():
        raise MathError("NACA 4-digit code expected, e.g. '2412'")
    m, p, t = int(code[0]) / 100.0, int(code[1]) / 10.0, int(code[2:]) / 100.0
    if t <= 0:
        raise MathError("Thickness must be > 0")
    a4 = -0.1036 if closed_te else -0.1015
    n = max(8, min(int(n), 200))
    xs = [0.5 * (1 - math.cos(math.pi * i / n)) for i in range(n + 1)]   # 0 (LE) .. 1 (TE)
    up, lo = [], []
    for x in xs:
        yt = 5 * t * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x * x + 0.2843 * x ** 3 + a4 * x ** 4)
        if m > 0 and p > 0:
            if x < p:
                yc = m / p ** 2 * (2 * p * x - x * x)
                dy = 2 * m / p ** 2 * (p - x)
            else:
                yc = m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * x - x * x)
                dy = 2 * m / (1 - p) ** 2 * (p - x)
        else:
            yc, dy = 0.0, 0.0
        th = math.atan(dy)
        up.append((x - yt * math.sin(th), yc + yt * math.cos(th)))
        lo.append((x + yt * math.sin(th), yc - yt * math.cos(th)))
    pts = list(reversed(up)) + lo[1:]
    return pts


def normalize_coords(coords):
    """User coordinates (Selig or Lednicer order, any chord) -> chord 1 from LE (0,0), Selig order."""
    pts = [(float(p[0]), float(p[1])) for p in coords]
    if len(pts) < 6:
        raise MathError("An airfoil needs at least 6 coordinate points")
    x0 = min(p[0] for p in pts)
    x1 = max(p[0] for p in pts)
    c = (x1 - x0) or 1.0
    pts = [((x - x0) / c, y / c) for x, y in pts]
    # Lednicer (two runs starting at LE): reorder to Selig
    if pts[0][0] < 0.5 and pts[-1][0] > 0.5:
        k = next((i for i in range(1, len(pts)) if pts[i][0] < pts[i - 1][0]), None)
        if k:
            upper, lower = pts[:k], pts[k:]
            if lower and lower[0][0] <= 1e-6 and upper[0][0] <= 1e-6:
                lower = lower[1:]
            pts = list(reversed(upper)) + lower
    return pts


def airfoil_points(spec, n=36):
    """spec: {'naca': '2412'} or {'coords': [[x,y],...]} -> chord-1 points in Selig order."""
    if spec.get("coords"):
        return normalize_coords(spec["coords"])
    return naca4(spec.get("naca", "0012"), n=spec.get("points", n), closed_te=bool(spec.get("sharp_te")))


def place_airfoil(pts, chord, x, y, angle=0.0, pivot=0.25, mirror=False):
    """Scale to chord, put the pivot (fraction of chord) at (x, y), rotate `angle` degrees CCW.
    mirror=True points the leading edge toward +x instead of -x."""
    a = math.radians(angle)
    ca, sa = math.cos(a), math.sin(a)
    out = []
    for px, py in pts:
        u = (px - pivot) * chord
        v = py * chord
        if mirror:
            u = -u
        out.append((x + u * ca - v * sa, y + u * sa + v * ca))
    return out


# ======================================================================== propeller design
FLUIDS = {"air": {"rho": 1.225, "nu": 1.48e-5}, "water": {"rho": 998.0, "nu": 1.0e-6}}


def design_propeller(diameter, rpm, speed, thrust=None, power=None, blades=2, hub_diameter=None, stations=12,
                     cl=0.7, cd=0.012, alpha=None, airfoil="4412", medium="air", rho=None, min_chord=None):
    """Minimum-induced-loss propeller (Adkins & Liebeck 1994 design method).

    diameter, hub_diameter in mm, rpm, speed = design flight speed (m/s, > 0), thrust (N) or
    power (W). cl/cd = design lift/drag coefficients of the section, alpha = its angle of
    attack in degrees (default: thin-airfoil estimate from the NACA camber). Returns blade
    stations (radius, chord, pitch angle) plus predicted thrust, power, torque, efficiency."""
    if speed is None or speed <= 0:
        raise MathError("speed (design flight/inflow speed, m/s) must be > 0. For hovering use the expected "
                        "induced velocity, about sqrt(T / (2 rho A)).")
    if (thrust is None) == (power is None):
        raise MathError("Give exactly one of thrust (N) or power (W)")
    B = int(blades)
    R = float(diameter) / 2000.0
    Rh = (float(hub_diameter) / 2000.0) if hub_diameter else 0.15 * R
    if not 0 < Rh < R:
        raise MathError("hub_diameter must be smaller than diameter")
    fl = FLUIDS.get(str(medium).lower(), FLUIDS["air"])
    rho = float(rho or fl["rho"])
    V = float(speed)
    Om = float(rpm) * 2 * math.pi / 60.0
    lam = V / (Om * R)
    xi0 = Rh / R
    eps = float(cd) / float(cl)
    if alpha is None:
        code = str(airfoil).upper().replace("NACA", "").strip()
        camber = int(code[0]) / 100.0 if code[:1].isdigit() else 0.0
        a0 = -math.degrees(2.0 * camber) * 1.05            # thin-airfoil zero-lift angle (approx.)
        alpha = a0 + math.degrees(float(cl) / (2 * math.pi * 0.9))
    alpha = float(alpha)
    N = 60
    xis = [xi0 + (1 - xi0) * (0.5 * (1 - math.cos(math.pi * (i + 0.5) / N))) for i in range(N)]
    zeta = 0.0
    for _ in range(100):
        rows = []
        for xi in xis:
            x = xi / lam
            tphit = lam * (1 + zeta / 2)
            phi = math.atan(tphit / xi)
            f = B / 2.0 * (1 - xi) / math.sin(math.atan(tphit))
            F = 2 / math.pi * math.acos(min(1.0, math.exp(-f)))
            G = F * x * math.cos(phi) * math.sin(phi)
            tp = math.tan(phi)
            I1 = 4 * xi * G * (1 - eps * tp)
            I2 = lam * (I1 / (2 * xi)) * (1 + eps / tp) * math.sin(phi) * math.cos(phi)
            J1 = 4 * xi * G * (1 + eps / tp)
            J2 = (J1 / 2) * (1 - eps * tp) * math.cos(phi) ** 2
            rows.append((xi, phi, F, G, I1, I2, J1, J2))
        # integrate over xi (midpoint rule on the cosine grid)
        w = []
        edges = [xi0] + [(xis[i] + xis[i + 1]) / 2 for i in range(N - 1)] + [1.0]
        w = [edges[i + 1] - edges[i] for i in range(N)]
        I1, I2, J1, J2 = (sum(r[k] * w[i] for i, r in enumerate(rows)) for k in (4, 5, 6, 7))
        if thrust is not None:
            Tc = 2 * float(thrust) / (rho * V * V * math.pi * R * R)
            disc = (I1 / (2 * I2)) ** 2 - Tc / I2
            if disc < 0:
                raise MathError("This thrust is not reachable at this speed, rpm and size. Increase rpm or diameter, or lower thrust.")
            new = I1 / (2 * I2) - math.sqrt(disc)
            Pc = J1 * new + J2 * new * new
        else:
            Pc = 2 * float(power) / (rho * V ** 3 * math.pi * R * R)
            new = -J1 / (2 * J2) + math.sqrt((J1 / (2 * J2)) ** 2 + Pc / J2)
            Tc = I1 * new - I2 * new * new
        if abs(new - zeta) < 1e-7:
            zeta = new
            break
        zeta = new
    # stations for the CAD model
    K = max(3, int(stations))
    st = []
    for i in range(K):
        xi = xi0 + (1 - xi0) * (0.5 * (1 - math.cos(math.pi * i / (K - 1)))) if K > 1 else 1.0
        xi = min(xi, 0.995) if i == K - 1 else xi
        x = xi / lam
        tphit = lam * (1 + zeta / 2)
        phi = math.atan(tphit / xi)
        f = B / 2.0 * (1 - xi) / math.sin(math.atan(tphit))
        F = 2 / math.pi * math.acos(min(1.0, math.exp(-f)))
        G = F * x * math.cos(phi) * math.sin(phi)
        Wc = 4 * math.pi * lam * G * V * R * zeta / (float(cl) * B)
        a = zeta / 2 * math.cos(phi) ** 2 * (1 - eps * math.tan(phi))
        W = V * (1 + a) / math.sin(phi)
        c = Wc / W
        Re = W * c / fl["nu"]
        st.append({"radius": round(xi * R * 1000, 3), "r_over_R": round(xi, 4), "chord": round(c * 1000, 3),
                   "pitch_angle": round(math.degrees(phi) + alpha, 3), "inflow_angle": round(math.degrees(phi), 3),
                   "reynolds": int(Re)})
    if min_chord:
        for s in st:
            s["chord"] = max(s["chord"], float(min_chord))
    T = Tc * rho * V * V * math.pi * R * R / 2
    P = Pc * rho * V ** 3 * math.pi * R * R / 2
    n = rpm / 60.0
    D = 2 * R
    J = V / (n * D)
    out = {
        "method": "Adkins-Liebeck minimum induced loss design",
        "inputs": {"diameter_mm": diameter, "hub_diameter_mm": round(Rh * 2000, 2), "rpm": rpm, "speed_m_s": V, "blades": B,
                   "cl": cl, "cd": cd, "alpha_deg": round(alpha, 3), "airfoil": airfoil, "rho": rho},
        "thrust_N": round(T, 4), "power_W": round(P, 3), "torque_Nm": round(P / Om, 5),
        "efficiency": round(Tc / Pc, 4) if Pc > 0 else None, "advance_ratio_J": round(J, 4),
        "ct": round(T / (rho * n * n * D ** 4), 5), "cp": round(P / (rho * n ** 3 * D ** 5), 5),
        "tip_speed_m_s": round(Om * R, 2), "tip_mach": round(Om * R / 343.0, 3) if str(medium).lower() == "air" else None,
        "displacement_velocity_ratio": round(zeta, 5),
        "geometric_pitch_mm": round(2 * math.pi * 0.75 * R * math.tan(math.radians(
            next(s["pitch_angle"] for s in sorted(st, key=lambda s: abs(s["r_over_R"] - 0.75)))) ) * 1000, 2),
        "stations": st,
        "notes": [],
    }
    if out["tip_mach"] and out["tip_mach"] > 0.7:
        out["notes"].append("Tip Mach %.2f is high: expect compressibility losses and noise. Lower rpm or diameter." % out["tip_mach"])
    if min(s["reynolds"] for s in st) < 5e4:
        out["notes"].append("Low Reynolds number (<50k) near the hub or tip: real cd is higher than assumed.")
    return out
