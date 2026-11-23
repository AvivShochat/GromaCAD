"""Mathematical modelling for Strata: a safe expression language, document variables,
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
}
CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau, "inf": math.inf, "g0": 9.80665, "True": True, "False": False, "None": None}
RESERVED = set(FUNCS) | set(CONSTS)

BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
       ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}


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
                return operator.pow(a, b)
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
                return -v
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


def _parse(src, mode):
    src = str(src).strip()
    if mode == "eval":
        src = src.lstrip("=#").strip()
    try:
        return ast.parse(src, mode=mode)
    except SyntaxError as e:
        raise MathError("Syntax error: %s" % (e.msg,))


def evaluate(expr, env=None):
    """One expression -> value."""
    if isinstance(expr, (int, float)):
        return expr
    tree = _parse(expr, "eval")
    return Interp(env).ev(tree.body)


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


def resolve_features(features):
    """Evaluate Variable features in order and every '=expression' field of later features.

    Returns new feature dicts (inputs untouched). A feature whose expression fails gets
    '__exprError', which the regenerator reports as that feature's error."""
    env = {}
    out = []
    for f in features:
        if not isinstance(f, dict):
            out.append(f)
            continue
        if f.get("type") == "variable":
            g = dict(f)
            if not f.get("suppressed"):
                name = f.get("varName")
                try:
                    if not valid_name(name):
                        raise MathError("Invalid variable name %r" % name)
                    v = evaluate(f.get("expr", 0), env)
                    if not isinstance(v, (int, float)) or isinstance(v, bool):
                        raise MathError("A variable must be a number")
                    env[name] = float(v)
                    g["value"] = float(v)
                except MathError as e:
                    g["__exprError"] = str(e)
            out.append(g)
            continue
        g = None
        for k, v in f.items():
            if isinstance(v, str) and v.startswith("=") and k not in ("name", "id", "type"):
                if g is None:
                    g = dict(f)
                try:
                    val = evaluate(v, env)
                    if isinstance(val, bool) or not isinstance(val, (int, float)):
                        raise MathError("not a number")
                    g[k] = int(round(val)) if k == "count" else float(val)
                except MathError as e:
                    g["__exprError"] = "%s: %s" % (k, e)
        out.append(g if g is not None else f)
    return out


def variables_of(features, upto=None):
    env = {}
    for f in resolve_features(features[:upto] if upto is not None else features):
        if f.get("type") == "variable" and "value" in f:
            env[f["varName"]] = f["value"]
    return env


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
