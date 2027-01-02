"""Numbers that remember their formula, so what an AI agent makes from "=width/2" goes on following the variable.

A Live is an ordinary float for whatever works with it. It also carries the expression it came from, through + - * / and
abs, and its value with slightly different variables (alt): two numbers mean the same only when they agree in both, so 40
and "=width" are told apart while width happens to be 40. Plain Python, no FreeCAD."""
import math
import re

import mathx

_ATOM = re.compile(r"[A-Za-z_]\w*|\d+(\.\d+)?")
_NAME = r"(?<![\w.])%s(?!\w)"


class Live(float):
    __slots__ = ("alt", "text")

    def __new__(cls, value, alt=None, text=None):
        o = float.__new__(cls, value)
        o.alt = float(value if alt is None else alt)
        o.text = text if text is not None else _plain(float(value))
        return o

    def __add__(self, b):
        return self if _zero(b) else _op(self, b, "+", lambda x, y: x + y)

    def __radd__(self, a):
        return self if _zero(a) else _op(a, self, "+", lambda x, y: x + y)

    def __sub__(self, b):
        return self if _zero(b) else _op(self, b, "-", lambda x, y: x - y)

    def __rsub__(self, a):
        return -self if _zero(a) else _op(a, self, "-", lambda x, y: x - y)

    def __mul__(self, b):
        return _times(self, b)

    def __rmul__(self, a):
        return _times(self, a)

    def __truediv__(self, b):
        return self if _plain_is(b, 1) else _op(self, b, "/", lambda x, y: x / y)

    def __rtruediv__(self, a):
        return _op(a, self, "/", lambda x, y: x / y)

    def __neg__(self):
        m = re.fullmatch(r"-([\w.]+(?: ?[*/] ?[\w.]+)*)", self.text)
        return Live(-float(self), -self.alt, m.group(1) if m else "-" + _part(self))

    def __bool__(self):
        return True         # it was given, also while it happens to be 0 (x or default)

    def __pos__(self):
        return self

    def __abs__(self):
        # no abs() in the formula: a size that turns negative later has to be refused, not quietly drawn on the other side
        return -self if float(self) < 0 else self

    def __reduce__(self):
        return Live, (float(self), self.alt, self.text)


def _plain(v):
    if v == int(v) and abs(v) < 1e15:
        return repr(int(v))
    short = float("%.12g" % v)
    return repr(short if abs(short - v) < 1e-11 * max(1.0, abs(v)) else v)


def _plain_is(v, n):
    return not isinstance(v, Live) and v == n


def _zero(v):
    return _plain_is(v, 0)


def _part(v):
    t = v.text if isinstance(v, Live) else _plain(float(v))
    return t if _ATOM.fullmatch(t) else "(%s)" % t


def _alt(v):
    return v.alt if isinstance(v, Live) else float(v)


def _op(a, b, sign, fn):
    return Live(fn(float(a), float(b)), fn(_alt(a), _alt(b)), "%s %s %s" % (_part(a), sign, _part(b)))


def _times(a, b):
    if _plain_is(b, 1):
        return a
    if _plain_is(b, -1):
        return -a
    return 0.0 if _zero(b) else _op(a, b, "*", lambda x, y: x * y)


def num(v):
    """float(v) that keeps a Live"""
    return v if isinstance(v, Live) else float(v)


def whole(v):
    """int(v) that keeps a Live (a count is rounded when its feature is built)"""
    return v if isinstance(v, Live) else int(v)


def same(a, b, tol=1e-9):
    return abs(float(a) - float(b)) < tol and abs(_alt(a) - _alt(b)) < tol


def stored(v):
    """a number as a feature field keeps it"""
    return "=" + v.text if isinstance(v, Live) else v


def _nudged(features):
    """the names of a Part Design with every variable a little different, those made from others following them"""
    env, n = {}, 0

    def nudge(v):
        nonlocal n
        n += 1
        k = 1.01 + 0.01 * (n * 0.618034 % 1)
        q = isinstance(v, mathx.Q)
        x = v.v if q else v
        x = x * k if x else 0.01 * k
        return mathx.Q(x, v.L, v.A) if q else x
    for f in features:
        if f.get("type") == "configuration":
            try:
                got = mathx.config_env(f)
            except mathx.MathError:
                continue
            env.update({k: v if isinstance(v, (bool, str)) else nudge(v) for k, v in got.items()})
        elif f.get("type") == "variable" and not f.get("suppressed"):
            e = f.get("expr", 0)
            try:
                v = mathx.evaluate_q(e, env)
            except mathx.MathError:
                continue
            if isinstance(v, (int, float, mathx.Q)) and not isinstance(v, bool):
                env[f.get("varName")] = v if any(_has(e, k) for k in env) else nudge(v)
    return env


def _has(expr, name):
    return isinstance(expr, str) and re.search(_NAME % re.escape(name), expr) is not None


class Env(dict):
    """The names an expression can use, as plain numbers. live(text) gives the number with its formula."""

    def __init__(self, features, own=None):
        feats = [f for f in features if isinstance(f, dict) and f.get("type") in ("variable", "configuration")]
        self.units = mathx.env_of(feats)
        self.names = set(self.units)           # names of the document: the others are this call's own
        self.alt = _nudged(feats) if self.names else {}
        super().__init__({k: mathx.plain(v) for k, v in self.units.items()})
        self.own, self.once = {}, []          # once: expressions worked out once, which won't follow their variable
        for k, v in (own or {}).items():
            if isinstance(v, str):
                v = self.live(v)
            self.own[k] = v
            self[k] = float(v) if isinstance(v, Live) else v

    def uses(self, text, but=None):
        """does an expression use a variable of the document (other than the name 'but')?"""
        return any(_has(text, k) for k in self.names if k not in self.own and k != but)

    def live(self, text):
        """"=expression" -> a Live when it uses a variable of the document, else just the number. Raises MathError."""
        t = str(text).strip().lstrip("=").strip()
        t = re.sub(r"#(?=[A-Za-z_])", "", t)
        for k, v in self.own.items():
            if _has(t, k) and isinstance(v, (int, float)) and not isinstance(v, bool):
                t = re.sub(_NAME % re.escape(k), lambda m, v=v: _part(v) if float(v) >= 0 or isinstance(v, Live) else "(%s)" % _plain(float(v)), t)
        try:
            v = mathx.field_number(mathx.evaluate_q(t, self.units), None, "It")
        except mathx.MathError:
            v = mathx.evaluate(t, self)        # a list of this call, text ...: a number once, or the real error
            if self.uses(t) and t not in self.once:
                self.once.append(t)
            return v
        if not any(_has(t, k) for k in self.names if k not in self.own):
            return v
        try:
            alt = mathx.field_number(mathx.evaluate_q(t, self.alt), None, "It")
        except mathx.MathError:
            alt = math.nan
        return Live(v, alt, t)
