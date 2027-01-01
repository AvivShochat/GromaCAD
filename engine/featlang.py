"""Groma Script: the small language custom features are written in.

A Custom Features tab holds one Groma Script file. The file defines one or more features:

    feature "Bolt circle" icon holes {
        target: face    "Face to drill"
        count:  integer "Count" = 6, min 2, max 64
        pitch:  length  "Pitch diameter" = 40 mm
        build {
            let fr = plane_of(target)
            ...
        }
    }

This module is the whole language: tokenizer, parser, checks, interpreter and the table of CAD functions.

Safety is by construction. Script text is never handed to Python: nothing here calls eval, exec, compile,
getattr/setattr with a script-supplied name, or imports anything a script names. A name in a script
resolves only to the script's own variables, its parameters, its `define`d functions or an entry in BUILTINS.
A member such as `.normal` resolves only through MEMBERS, a fixed table per value type. The CAD functions
make and combine shapes in memory; none of them read or write files, use the network or start processes,
and the FreeCAD objects behind geometry values are never exposed. Budgets (steps, recursion, list and text
sizes, solids, kernel calls, wall time) stop scripts that try to waste time or memory.

Units: lengths are stored in mm, angles in radians. `5 mm`, `2 in`, `30 deg` are literals. A plain number
passed where a length is expected counts as mm, and where an angle is expected as degrees.
"""
import math
import time

try:
    import FreeCAD as App
    import Part
    V = App.Vector
except ImportError:          # parsing and checking work without FreeCAD (tests, mock engine)
    App = Part = None
    V = None

import progress
from elementnames import drop_names

VERSION = 1

# ---------------------------------------------------------------- limits
LIMITS = {
    "steps": 2_000_000,       # interpreter steps per feature run
    "seconds": 20.0,          # wall-clock time per feature run
    "depth": 64,              # nested define calls
    "list": 100_000,          # items in one list or range loop
    "text": 10_000,           # characters in one text value
    "solids": 5_000,          # solids made by builders per run
    "kernel": 20_000,         # kernel operations per run
    "cells": 3_000_000,       # list items and text characters made in total per run
    "source": 200_000,        # characters of source
    "nesting": 60,            # nesting of expressions / blocks in the parser
}

THROUGH_ALL = 10000.0


class ScriptError(Exception):
    """A user-facing error with a position. str() gives 'Line 3: message'."""

    def __init__(self, msg, line=0, col=0):
        Exception.__init__(self, msg)
        self.msg, self.line, self.col = msg, line, col

    def __str__(self):
        return ("Line %d: %s" % (self.line, self.msg)) if self.line else self.msg

    def as_dict(self):
        return {"line": self.line, "col": self.col, "message": self.msg}


class _Fail(Exception):
    """fail("...") / check: the feature stops with this message."""

    def __init__(self, msg, line):
        Exception.__init__(self, msg)
        self.msg, self.line = msg, line


# ================================================================ tokenizer
KEYWORDS = {"feature", "icon", "build", "define", "let", "if", "else", "for", "in", "while", "return",
            "break", "continue", "check", "and", "or", "not", "true", "false", "none", "min", "max",
            "shown", "help", "optional"}
UNITS = {"mm": (1.0, "L"), "cm": (10.0, "L"), "m": (1000.0, "L"), "in": (25.4, "L"), "inch": (25.4, "L"),
         "deg": (math.pi / 180.0, "A"), "rad": (1.0, "A")}
PUNCT = ["..<", "...", "==", "!=", "<=", ">=", "+=", "-=", "*=", "/=", "..", "&&", "||",
         "+", "-", "*", "/", "%", "<", ">", "=", "(", ")", "[", "]", "{", "}", ",", ".", ":", "?", "|", ";", "!"]


class Tok:
    __slots__ = ("kind", "val", "line", "col")

    def __init__(self, kind, val, line, col):
        self.kind, self.val, self.line, self.col = kind, val, line, col

    def __repr__(self):
        return "Tok(%s,%r,%d)" % (self.kind, self.val, self.line)


def tokenize(src):
    if not isinstance(src, str):
        raise ScriptError("Source must be text")
    if len(src) > LIMITS["source"]:
        raise ScriptError("The file is too long (over %d characters)" % LIMITS["source"])
    toks = []
    i, n, line, col = 0, len(src), 1, 1
    depth = 0                      # inside ( or [ newlines are ignored
    while i < n:
        c = src[i]
        if c == "\n":
            if depth == 0:
                toks.append(Tok("nl", "\n", line, col))
            i += 1
            line += 1
            col = 1
            continue
        if c in " \t\r":
            i += 1
            col += 1
            continue
        if c == "#" or src.startswith("//", i):
            while i < n and src[i] != "\n":
                i += 1
            continue
        if c.isdigit() or (c == "." and i + 1 < n and src[i + 1].isdigit()):
            j = i
            while j < n and src[j].isdigit():
                j += 1
            isfloat = False
            if j < n and src[j] == "." and not src.startswith("..", j) and j + 1 < n and src[j + 1].isdigit():
                isfloat = True
                j += 1
                while j < n and src[j].isdigit():
                    j += 1
            if j < n and src[j] in "eE" and j + 1 < n and (src[j + 1].isdigit() or (src[j + 1] in "+-" and j + 2 < n and src[j + 2].isdigit())):
                isfloat = True
                j += 2
                while j < n and src[j].isdigit():
                    j += 1
            txt = src[i:j]
            if len(txt) > 40:
                raise ScriptError("Number too long", line, col)
            toks.append(Tok("num", float(txt) if isfloat else int(txt), line, col))
            col += j - i
            i = j
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            word = src[i:j]
            if not word.isascii():
                raise ScriptError("Names may only use the letters a-z, digits and _", line, col)
            if word.startswith("_"):
                raise ScriptError("Names may not start with _", line, col)
            toks.append(Tok("kw" if word in KEYWORDS else "id", word, line, col))
            col += j - i
            i = j
            continue
        if c == '"':
            j = i + 1
            out = []
            while True:
                if j >= n or src[j] == "\n":
                    raise ScriptError("Text is missing its closing \"", line, col)
                ch = src[j]
                if ch == '"':
                    break
                if ch == "\\":
                    nx = src[j + 1] if j + 1 < n else ""
                    if nx == "n":
                        out.append("\n")
                    elif nx in ('"', "\\"):
                        out.append(nx)
                    else:
                        raise ScriptError("Unknown escape \\%s in text (use \\\" \\\\ or \\n)" % nx, line, col)
                    j += 2
                    continue
                out.append(ch)
                j += 1
            s = "".join(out)
            if len(s) > LIMITS["text"]:
                raise ScriptError("Text too long", line, col)
            toks.append(Tok("str", s, line, col))
            col += j + 1 - i
            i = j + 1
            continue
        for p in PUNCT:
            if src.startswith(p, i):
                if p in ("(", "["):
                    depth += 1
                elif p in (")", "]"):
                    depth = max(0, depth - 1)
                v = {"&&": "and", "||": "or", "!": "not"}.get(p, p)
                toks.append(Tok("kw" if v in ("and", "or", "not") else "op", v, line, col))
                i += len(p)
                col += len(p)
                break
        else:
            raise ScriptError("Unexpected character %r" % c, line, col)
    toks.append(Tok("eof", None, line, col))
    return toks


# ================================================================ parser
# AST nodes are tuples: (kind, line, ...). Kinds are listed in Interp.eval / Interp.exec_stmt.

PARAM_TYPES = {"length", "angle", "number", "integer", "boolean", "choice", "text",
               "face", "faces", "edge", "edges", "part", "parts", "region", "regions", "plane", "axis"}
SELECTION_TYPES = {"face", "faces", "edge", "edges", "part", "parts", "region", "regions", "plane", "axis"}
RESERVED_KEYS = {"id", "type", "name", "code", "fn", "suppressed", "label", "icon"}


class Parser:
    def __init__(self, toks):
        self.t = toks
        self.i = 0
        self.nest = 0

    # -- helpers
    def peek(self, k=0):
        return self.t[min(self.i + k, len(self.t) - 1)]

    def next(self):
        tok = self.t[self.i]
        if self.i < len(self.t) - 1:
            self.i += 1
        return tok

    def at(self, kind, val=None):
        tok = self.peek()
        return tok.kind == kind and (val is None or tok.val == val)

    def at_unit(self):
        tok = self.peek()
        return tok.kind in ("id", "kw") and tok.val in UNITS

    def at_op(self, val):
        return self.at("op", val)

    def at_kw(self, val):
        return self.at("kw", val)

    def expect(self, kind, val=None, what=None):
        tok = self.peek()
        if tok.kind != kind or (val is not None and tok.val != val):
            raise ScriptError("Expected %s but found %s" % (what or repr(val or kind), self.describe(tok)), tok.line, tok.col)
        return self.next()

    @staticmethod
    def describe(tok):
        if tok.kind == "eof":
            return "the end of the file"
        if tok.kind == "nl":
            return "the end of the line"
        if tok.kind == "str":
            return "text \"%s\"" % tok.val[:20]
        return "'%s'" % tok.val

    def skip_nl(self):
        while self.at("nl") or self.at_op(";"):
            self.next()

    def end_stmt(self):
        if self.at("nl") or self.at_op(";"):
            self.skip_nl()
            return
        if self.at_op("}") or self.at("eof"):
            return
        tok = self.peek()
        raise ScriptError("Expected the end of the line but found %s" % self.describe(tok), tok.line, tok.col)

    def enter(self, tok):
        self.nest += 1
        if self.nest > LIMITS["nesting"]:
            raise ScriptError("Too deeply nested", tok.line, tok.col)

    def leave(self):
        self.nest -= 1

    # -- file
    def parse_file(self):
        features, defines = [], {}
        self.skip_nl()
        while not self.at("eof"):
            tok = self.peek()
            if self.at_kw("feature"):
                features.append(self.parse_feature())
            elif self.at_kw("define"):
                d = self.parse_define()
                if d["name"] in defines:
                    raise ScriptError("'%s' is defined twice" % d["name"], d["line"])
                if d["name"] in BUILTINS:
                    raise ScriptError("'%s' is a built-in function name; pick another name" % d["name"], d["line"])
                defines[d["name"]] = d
            else:
                raise ScriptError("Expected 'feature' or 'define' at the top level, found %s" % self.describe(tok), tok.line, tok.col)
            self.skip_nl()
        labels = set()
        for f in features:
            if f["label"] in labels:
                raise ScriptError("Two features are called \"%s\"" % f["label"], f["line"])
            labels.add(f["label"])
        return {"features": features, "defines": defines}

    def parse_feature(self):
        kw = self.expect("kw", "feature")
        label = self.expect("str", what="the feature's name in quotes").val.strip()
        if not label or len(label) > 60:
            raise ScriptError("A feature name must be 1 to 60 characters", kw.line, kw.col)
        icon = None
        if self.at_kw("icon"):
            self.next()
            tok = self.next()
            if tok.kind not in ("id", "str"):
                raise ScriptError("Expected an icon name after 'icon'", tok.line, tok.col)
            icon = str(tok.val)
        self.skip_nl()
        self.expect("op", "{")
        params, build = [], None
        self.skip_nl()
        while not self.at_op("}"):
            if self.at("eof"):
                raise ScriptError("Feature \"%s\" is missing its closing }" % label, kw.line, kw.col)
            if self.at_kw("build"):
                bt = self.next()
                if build is not None:
                    raise ScriptError("A feature has only one build block", bt.line, bt.col)
                build = self.parse_block()
            else:
                params.append(self.parse_param())
            self.skip_nl()
        self.next()
        if build is None:
            raise ScriptError("Feature \"%s\" needs a build { ... } block" % label, kw.line, kw.col)
        keys = set()
        for p in params:
            if p["key"] in keys:
                raise ScriptError("Parameter '%s' is declared twice" % p["key"], p["line"])
            keys.add(p["key"])
        for p in params:
            si = p.get("shownIf")
            if si and si["key"] not in keys:
                raise ScriptError("'shown if' refers to unknown parameter '%s'" % si["key"], p["line"])
        return {"label": label, "icon": icon, "params": params, "build": build, "line": kw.line}

    def parse_param(self):
        name = self.expect("id", what="a parameter name")
        if name.val in RESERVED_KEYS or name.val in BUILTINS:
            raise ScriptError("'%s' can't be used as a parameter name" % name.val, name.line, name.col)
        self.expect("op", ":")
        tt = self.next()
        if tt.kind not in ("id", "kw") or tt.val not in PARAM_TYPES:
            raise ScriptError("Unknown parameter type %s (use one of: %s)" % (self.describe(tt), ", ".join(sorted(PARAM_TYPES))), tt.line, tt.col)
        ptype = tt.val
        label = self.expect("str", what="the parameter's label in quotes").val
        p = {"key": name.val, "type": ptype, "label": label, "line": name.line}
        if self.at_op("="):
            self.next()
            if ptype == "choice":
                opts = [self.expect("str", what="a choice in quotes").val]
                while self.at_op("|"):
                    self.next()
                    opts.append(self.expect("str", what="a choice in quotes").val)
                p["options"] = opts
                p["default"] = opts[0]
            elif ptype in SELECTION_TYPES:
                raise ScriptError("Selections have no default value", name.line, name.col)
            else:
                p["default"] = self.const_value(ptype)
        elif ptype == "choice":
            raise ScriptError("A choice needs its options: = \"A\" | \"B\"", name.line, name.col)
        while self.at_op(","):
            self.next()
            opt = self.next()
            if opt.kind == "kw" and opt.val in ("min", "max"):
                if ptype not in ("length", "angle", "number", "integer"):
                    raise ScriptError("min/max only apply to numbers", opt.line, opt.col)
                p[opt.val] = self.const_value(ptype)
            elif opt.kind == "kw" and opt.val == "shown":
                self.expect("kw", "if", what="'if' after 'shown'")
                k = self.expect("id", what="a parameter name").val
                op = self.next()
                if op.kind != "op" or op.val not in ("==", "!="):
                    raise ScriptError("'shown if' compares with == or !=", op.line, op.col)
                vt = self.next()
                if vt.kind == "str":
                    val = vt.val
                elif vt.kind == "kw" and vt.val in ("true", "false"):
                    val = vt.val == "true"
                elif vt.kind == "num":
                    val = vt.val
                else:
                    raise ScriptError("'shown if' compares with text, a number, true or false", vt.line, vt.col)
                p["shownIf"] = {"key": k, "op": op.val, "value": val}
            elif opt.kind == "kw" and opt.val == "help":
                p["help"] = self.expect("str", what="help text in quotes").val
            elif opt.kind == "kw" and opt.val == "optional":
                p["optional"] = True
            else:
                raise ScriptError("Unknown parameter option %s (use min, max, shown if, help, optional)" % self.describe(opt), opt.line, opt.col)
        if "default" not in p:
            p["default"] = {"length": 10.0, "angle": 0.0, "number": 0.0, "integer": 1, "boolean": False, "text": ""}.get(ptype)
        if ptype in ("integer",) and p.get("default") is not None:
            p["default"] = int(p["default"])
        self.end_stmt()
        return p

    def const_value(self, ptype):
        """A literal default/min/max: number with an optional unit, true/false, text. Lengths in mm, angles in deg."""
        neg = False
        if self.at_op("-"):
            self.next()
            neg = True
        tok = self.next()
        if tok.kind == "num":
            v = float(tok.val)
            if self.at_unit():
                u = self.next()
                f, kind = UNITS[u.val]
                if (ptype == "length" and kind != "L") or (ptype == "angle" and kind != "A") or ptype not in ("length", "angle"):
                    raise ScriptError("Unit '%s' doesn't fit a %s parameter" % (u.val, ptype), u.line, u.col)
                v = v * f if kind == "L" else v * f * 180.0 / math.pi
            return -v if neg else v
        if neg:
            raise ScriptError("Expected a number after -", tok.line, tok.col)
        if tok.kind == "kw" and tok.val in ("true", "false") and ptype == "boolean":
            return tok.val == "true"
        if tok.kind == "str" and ptype == "text":
            return tok.val
        raise ScriptError("Expected a %s value but found %s" % (ptype, self.describe(tok)), tok.line, tok.col)

    def parse_define(self):
        kw = self.expect("kw", "define")
        name = self.expect("id", what="a function name")
        self.expect("op", "(")
        args = []
        while not self.at_op(")"):
            a = self.expect("id", what="an argument name")
            if a.val in args:
                raise ScriptError("Argument '%s' appears twice" % a.val, a.line, a.col)
            args.append(a.val)
            if not self.at_op(")"):
                self.expect("op", ",")
        self.next()
        body = self.parse_block()
        return {"name": name.val, "args": args, "body": body, "line": kw.line}

    # -- statements
    def parse_block(self):
        self.skip_nl()
        lb = self.expect("op", "{")
        self.enter(lb)
        stmts = []
        self.skip_nl()
        while not self.at_op("}"):
            if self.at("eof"):
                raise ScriptError("This block is missing its closing }", lb.line, lb.col)
            stmts.append(self.parse_stmt())
            self.skip_nl()
        self.next()
        self.leave()
        return stmts

    def parse_stmt(self):
        tok = self.peek()
        L = tok.line
        if tok.kind == "kw":
            v = tok.val
            if v == "let":
                self.next()
                name = self.expect("id", what="a variable name")
                self.expect("op", "=")
                e = self.parse_expr()
                self.end_stmt()
                return ("let", L, name.val, e)
            if v == "if":
                return self.parse_if()
            if v == "for":
                self.next()
                name = self.expect("id", what="a loop variable name")
                self.expect("kw", "in")
                e = self.parse_expr()
                body = self.parse_block()
                return ("for", L, name.val, e, body)
            if v == "while":
                self.next()
                e = self.parse_expr()
                body = self.parse_block()
                return ("while", L, e, body)
            if v == "return":
                self.next()
                e = None if (self.at("nl") or self.at_op("}") or self.at_op(";")) else self.parse_expr()
                self.end_stmt()
                return ("return", L, e)
            if v in ("break", "continue"):
                self.next()
                self.end_stmt()
                return (v, L)
            if v == "check":
                self.next()
                cond = self.parse_expr()
                self.expect("op", ",", what="',' and a message after the condition")
                msg = self.parse_expr()
                self.end_stmt()
                return ("check", L, cond, msg)
        e = self.parse_expr()
        if self.at("op") and self.peek().val in ("=", "+=", "-=", "*=", "/="):
            op = self.next().val
            if e[0] not in ("name", "index", "member"):
                raise ScriptError("Can't assign to this", L, tok.col)
            if e[0] == "name" and e[2] in BUILTINS:
                raise ScriptError("'%s' is a built-in name and can't be changed" % e[2], L, tok.col)
            val = self.parse_expr()
            self.end_stmt()
            return ("assign", L, e, op, val)
        self.end_stmt()
        return ("expr", L, e)

    def parse_if(self):
        tok = self.expect("kw", "if")
        cond = self.parse_expr()
        body = self.parse_block()
        orelse = None
        # 'else' may follow on the next line
        save = self.i
        self.skip_nl()
        if self.at_kw("else"):
            self.next()
            if self.at_kw("if"):
                orelse = [self.parse_if()]
            else:
                orelse = self.parse_block()
        else:
            self.i = save
        return ("if", tok.line, cond, body, orelse)

    # -- expressions
    def parse_expr(self):
        tok = self.peek()
        self.enter(tok)
        e = self.parse_ternary()
        self.leave()
        return e

    def parse_ternary(self):
        c = self.parse_or()
        if self.at_op("?"):
            tok = self.next()
            a = self.parse_expr()
            self.expect("op", ":", what="':' in a ? b : c")
            b = self.parse_expr()
            return ("cond", tok.line, c, a, b)
        return c

    def parse_or(self):
        e = self.parse_and()
        while self.at_kw("or"):
            tok = self.next()
            e = ("or", tok.line, e, self.parse_and())
        return e

    def parse_and(self):
        e = self.parse_not()
        while self.at_kw("and"):
            tok = self.next()
            e = ("and", tok.line, e, self.parse_not())
        return e

    def parse_not(self):
        if self.at_kw("not"):
            tok = self.next()
            self.enter(tok)
            e = ("not", tok.line, self.parse_not())
            self.leave()
            return e
        return self.parse_cmp()

    def parse_cmp(self):
        e = self.parse_range()
        while self.at("op") and self.peek().val in ("==", "!=", "<", "<=", ">", ">="):
            tok = self.next()
            e = ("bin", tok.line, tok.val, e, self.parse_range())
        return e

    def parse_range(self):
        e = self.parse_add()
        if self.at("op") and self.peek().val in ("..<", "..", "..."):
            tok = self.next()
            hi = self.parse_add()
            return ("range", tok.line, e, hi, tok.val != "..<")
        return e

    def parse_add(self):
        e = self.parse_mul()
        while self.at("op") and self.peek().val in ("+", "-"):
            tok = self.next()
            e = ("bin", tok.line, tok.val, e, self.parse_mul())
        return e

    def parse_mul(self):
        e = self.parse_unary()
        while self.at("op") and self.peek().val in ("*", "/", "%"):
            tok = self.next()
            e = ("bin", tok.line, tok.val, e, self.parse_unary())
        return e

    def parse_unary(self):
        if self.at("op") and self.peek().val in ("-", "+"):
            tok = self.next()
            self.enter(tok)
            e = self.parse_unary()
            self.leave()
            return ("neg", tok.line, e) if tok.val == "-" else e
        return self.parse_postfix()

    def parse_postfix(self):
        e = self.parse_primary()
        while True:
            if self.at_op("("):
                tok = self.next()
                args, kwargs = self.parse_args()
                e = ("call", tok.line, e, args, kwargs)
            elif self.at_op("["):
                tok = self.next()
                idx = self.parse_expr()
                self.expect("op", "]")
                e = ("index", tok.line, e, idx)
            elif self.at_op("."):
                tok = self.next()
                name = self.next()
                if name.kind not in ("id", "kw"):
                    raise ScriptError("Expected a name after '.'", name.line, name.col)
                e = ("member", tok.line, e, name.val)
            else:
                return e

    def parse_args(self):
        args, kwargs = [], []
        while not self.at_op(")"):
            if self.at("id") and self.peek(1).kind == "op" and self.peek(1).val == ":":
                k = self.next().val
                self.next()
                if any(k == a for a, _ in kwargs):
                    raise ScriptError("Argument '%s' given twice" % k, self.peek().line)
                kwargs.append((k, self.parse_expr()))
            else:
                if kwargs:
                    raise ScriptError("Named arguments go after the others", self.peek().line, self.peek().col)
                args.append(self.parse_expr())
            if not self.at_op(")"):
                self.expect("op", ",", what="',' or ')'")
        self.next()
        return args, kwargs

    def parse_primary(self):
        tok = self.next()
        L = tok.line
        if tok.kind == "num":
            if self.at_unit():
                u = self.next()
                f, kind = UNITS[u.val]
                return ("const", L, Q(tok.val * f, (1, 0) if kind == "L" else (0, 1)))
            return ("const", L, tok.val)
        if tok.kind == "str":
            return ("const", L, tok.val)
        if tok.kind == "kw":
            if tok.val == "true":
                return ("const", L, True)
            if tok.val == "false":
                return ("const", L, False)
            if tok.val == "none":
                return ("const", L, None)
            if tok.val in ("min", "max"):        # also usable as functions
                return ("name", L, tok.val)
        if tok.kind == "id":
            return ("name", L, tok.val)
        if tok.kind == "op" and tok.val == "(":
            e = self.parse_expr()
            self.expect("op", ")")
            return e
        if tok.kind == "op" and tok.val == "[":
            items = []
            while not self.at_op("]"):
                items.append(self.parse_expr())
                if not self.at_op("]"):
                    self.expect("op", ",", what="',' or ']'")
            self.next()
            return ("list", L, items)
        if tok.kind == "op" and tok.val == "{":
            items = []
            self.skip_nl()
            while not self.at_op("}"):
                k = self.next()
                if k.kind not in ("id", "str", "kw"):
                    raise ScriptError("Expected a field name in a record", k.line, k.col)
                self.expect("op", ":")
                items.append((str(k.val), self.parse_expr()))
                self.skip_nl()
                if not self.at_op("}"):
                    self.expect("op", ",", what="',' or '}'")
                    self.skip_nl()
            self.next()
            return ("record", L, items)
        raise ScriptError("Unexpected %s" % self.describe(tok), tok.line, tok.col)


# ================================================================ static checks
def check_names(program):
    """Every name must be a local, a parameter, a define or a builtin; calls to defines get the right count."""
    defines = program["defines"]

    def walk_block(stmts, scope):
        scope = list(scope)
        for s in stmts:
            walk_stmt(s, scope)

    def walk_stmt(s, scope):
        k = s[0]
        if k == "let":
            walk_expr(s[3], scope)
            if s[2] in BUILTINS:
                raise ScriptError("'%s' is a built-in name; pick another variable name" % s[2], s[1])
            scope.append(s[2])
        elif k == "assign":
            walk_expr(s[2], scope, assign=True)
            walk_expr(s[4], scope)
        elif k == "if":
            walk_expr(s[2], scope)
            walk_block(s[3], scope)
            if s[4]:
                walk_block(s[4], scope)
        elif k == "for":
            walk_expr(s[3], scope)
            walk_block(s[4], scope + [s[2]])
        elif k == "while":
            walk_expr(s[2], scope)
            walk_block(s[3], scope)
        elif k == "return":
            if s[2] is not None:
                walk_expr(s[2], scope)
        elif k == "check":
            walk_expr(s[2], scope)
            walk_expr(s[3], scope)
        elif k == "expr":
            walk_expr(s[2], scope)

    def walk_expr(e, scope, assign=False):
        k = e[0]
        if k == "name":
            nm = e[2]
            if nm in scope:
                return
            if assign:
                raise ScriptError("'%s' isn't defined yet: use 'let %s = ...' first" % (nm, nm), e[1])
            if nm in BUILTINS or nm in defines:
                return
            raise ScriptError("Unknown name '%s'" % nm, e[1])
        if k == "call":
            f = e[2]
            if f[0] == "name" and f[2] not in scope:
                nm = f[2]
                if nm in defines:
                    d = defines[nm]
                    if e[4]:
                        raise ScriptError("'%s' takes no named arguments" % nm, e[1])
                    if len(e[3]) != len(d["args"]):
                        raise ScriptError("'%s' takes %d argument(s), got %d" % (nm, len(d["args"]), len(e[3])), e[1])
                elif nm in BUILTINS:
                    b = BUILTINS[nm]
                    if callable(b) and hasattr(b, "arity"):
                        lo, hi, names = b.arity
                        if len(e[3]) < lo - len(e[4]) or (hi is not None and len(e[3]) > hi):
                            raise ScriptError("%s() takes %s argument(s)" % (nm, lo if lo == hi else "%d to %s" % (lo, hi if hi is not None else "many")), e[1])
                        for kw, _ in e[4]:
                            if kw not in names:
                                raise ScriptError("%s() has no argument named '%s'" % (nm, kw), e[1])
                else:
                    raise ScriptError("Unknown function '%s'" % nm, e[1])
            else:
                walk_expr(f, scope)
            for a in e[3]:
                walk_expr(a, scope)
            for _, a in e[4]:
                walk_expr(a, scope)
            return
        if k in ("bin",):
            walk_expr(e[3], scope)
            walk_expr(e[4], scope)
        elif k in ("and", "or"):
            walk_expr(e[2], scope)
            walk_expr(e[3], scope)
        elif k in ("not", "neg"):
            walk_expr(e[2], scope)
        elif k == "cond":
            walk_expr(e[2], scope)
            walk_expr(e[3], scope)
            walk_expr(e[4], scope)
        elif k == "range":
            walk_expr(e[2], scope)
            walk_expr(e[3], scope)
        elif k == "index":
            walk_expr(e[2], scope, assign)
            walk_expr(e[3], scope)
        elif k == "member":
            walk_expr(e[2], scope, assign)
        elif k == "list":
            for a in e[2]:
                walk_expr(a, scope)
        elif k == "record":
            for _, a in e[2]:
                walk_expr(a, scope)

    for d in defines.values():
        walk_block(d["body"], list(d["args"]))
    for f in program["features"]:
        walk_block(f["build"], [p["key"] for p in f["params"]])


_COMPILED = {}


def compile_source(src):
    """Parse + check. Returns the program; raises ScriptError. Cached by source text."""
    hit = _COMPILED.get(src)
    if hit is not None:
        if isinstance(hit, ScriptError):
            raise hit
        return hit
    try:
        prog = Parser(tokenize(src)).parse_file()
        check_names(prog)
    except ScriptError as e:
        _remember(src, e)
        raise
    except RecursionError:
        e = ScriptError("Too deeply nested")
        _remember(src, e)
        raise e
    _remember(src, prog)
    return prog


def _remember(src, v):
    _COMPILED[src] = v
    while len(_COMPILED) > 64:
        _COMPILED.pop(next(iter(_COMPILED)))


def param_kind(f, key):
    """What a custom feature's field p_<name> holds: 'length', 'angle', 'number', 'integer', 'text' ... or None."""
    try:
        feat = find_feature(compile_source(f.get("code") or ""), f.get("fn") or "")
    except ScriptError:
        return None
    return next((p["type"] for p in (feat or {}).get("params", ()) if "p_" + p["key"] == key), None)


def describe(src):
    """What the UI and agents need without running geometry: features with their parameter specs, or errors."""
    try:
        prog = compile_source(src)
    except ScriptError as e:
        return {"ok": False, "errors": [e.as_dict()], "features": []}
    feats = []
    for f in prog["features"]:
        ps = []
        for p in f["params"]:
            d = {k: v for k, v in p.items() if k != "line"}
            if p["type"] == "length":
                d["unit"] = "mm"
            elif p["type"] == "angle":
                d["unit"] = "deg"
            ps.append(d)
        feats.append({"label": f["label"], "icon": f["icon"], "params": ps, "line": f["line"]})
    return {"ok": True, "errors": [], "features": feats, "defines": sorted(prog["defines"])}


describe_script = describe          # its name in groma_sdk


# ================================================================ values
class Q:
    """A number with a unit kind: dim = (length power, angle power). Lengths in mm, angles in radians."""
    __slots__ = ("v", "dim")

    def __init__(self, v, dim):
        self.v, self.dim = float(v), dim

    def __repr__(self):
        return "Q(%g,%r)" % (self.v, self.dim)


def mkq(v, dim):
    return v if dim == (0, 0) else Q(v, dim)


DIM_NAMES = {(0, 0): "a plain number", (1, 0): "a length", (2, 0): "an area", (3, 0): "a volume", (0, 1): "an angle"}


def type_name(x):
    if isinstance(x, bool):
        return "true/false"
    if isinstance(x, (int, float)):
        return "a plain number"
    if isinstance(x, Q):
        return DIM_NAMES.get(x.dim, "a number with units")
    if isinstance(x, str):
        return "text"
    if isinstance(x, list):
        return "a list"
    if isinstance(x, dict):
        return "a record"
    if x is None:
        return "none"
    if isinstance(x, Value):
        return x.TYPE
    if isinstance(x, (Closure, Builtin)):
        return "a function"
    if isinstance(x, RangeV):
        return "a range"
    return "a value"


class Value:
    TYPE = "a value"


class Vec(Value):
    TYPE = "a vector"
    __slots__ = ("x", "y", "z")

    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def fc(self):
        return V(self.x, self.y, self.z)

    def length(self):
        return math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

    def unit(self):
        L = self.length()
        if L < 1e-12:
            raise ValueError("a zero-length vector has no direction")
        return Vec(self.x / L, self.y / L, self.z / L)


def vec_of(p):
    return Vec(p.x, p.y, p.z)


class Frame(Value):
    TYPE = "a frame"
    __slots__ = ("o", "x", "y", "n")

    def __init__(self, o, x, y, n):
        self.o, self.x, self.y, self.n = o, x, y, n

    def point(self, p):
        return Vec(self.o.x + self.x.x * p.x + self.y.x * p.y + self.n.x * p.z,
                   self.o.y + self.x.y * p.x + self.y.y * p.y + self.n.y * p.z,
                   self.o.z + self.x.z * p.x + self.y.z * p.y + self.n.z * p.z)

    def dir(self, p):
        return Vec(self.x.x * p.x + self.y.x * p.y + self.n.x * p.z,
                   self.x.y * p.x + self.y.y * p.y + self.n.y * p.z,
                   self.x.z * p.x + self.y.z * p.y + self.n.z * p.z)


def frame_of_tuple(fr):
    o, x, y, n = fr
    return Frame(vec_of(o), vec_of(x), vec_of(y), vec_of(n))


def frame_from(origin, normal, xdir=None):
    n = normal.unit()
    if xdir is None:
        ref = Vec(1, 0, 0) if abs(n.x) < 0.9 else Vec(0, 1, 0)
    else:
        ref = xdir
    # x = ref projected onto the plane
    d = ref.x * n.x + ref.y * n.y + ref.z * n.z
    x = Vec(ref.x - d * n.x, ref.y - d * n.y, ref.z - d * n.z)
    if x.length() < 1e-9:
        ref = Vec(1, 0, 0) if abs(n.x) < 0.9 else Vec(0, 1, 0)
        d = ref.x * n.x + ref.y * n.y + ref.z * n.z
        x = Vec(ref.x - d * n.x, ref.y - d * n.y, ref.z - d * n.z)
    x = x.unit()
    y = Vec(n.y * x.z - n.z * x.y, n.z * x.x - n.x * x.z, n.x * x.y - n.y * x.x)
    return Frame(origin, x, y, n)


class Solid(Value):
    """A shape made in the script (not yet a part)."""
    TYPE = "a solid"
    __slots__ = ("shape",)

    def __init__(self, shape):
        self.shape = shape


class PartH(Value):
    TYPE = "a part"
    __slots__ = ("pid", "ctx")

    def __init__(self, pid, ctx):
        self.pid, self.ctx = pid, ctx

    def shape(self):
        sh = self.ctx.studio.parts.get(self.pid)
        if sh is None:
            raise ValueError("this part no longer exists")
        return sh


class FaceH(Value):
    TYPE = "a face"
    __slots__ = ("face", "pid", "ctx")

    def __init__(self, face, pid, ctx):
        self.face, self.pid, self.ctx = face, pid, ctx


class EdgeH(Value):
    TYPE = "an edge"
    __slots__ = ("edge", "pid", "ctx")

    def __init__(self, edge, pid, ctx):
        self.edge, self.pid, self.ctx = edge, pid, ctx


class RegionH(Value):
    TYPE = "a sketch region"
    __slots__ = ("face", "normal")

    def __init__(self, face, normal):
        self.face, self.normal = face, normal


class AxisV(Value):
    TYPE = "an axis"
    __slots__ = ("o", "d")

    def __init__(self, o, d):
        self.o, self.d = o, d


class Profile(Value):
    """A 2D outline drawn in a frame: lines and arcs that close into a loop, plus whole circles/rectangles."""
    TYPE = "a profile"
    __slots__ = ("frame", "loops", "cur", "start", "last")

    def __init__(self, frame):
        self.frame = frame
        self.loops = []        # closed FreeCAD wires
        self.cur = []          # edges of the open loop being drawn
        self.start = None      # 2D start point of the open loop
        self.last = None       # 2D pen position


class PathV(Value):
    """A curve in space to sweep along."""
    TYPE = "a path"
    __slots__ = ("wire",)

    def __init__(self, wire):
        self.wire = wire


class RangeV:
    __slots__ = ("a", "b", "incl")

    def __init__(self, a, b, incl):
        self.a, self.b, self.incl = a, b, incl

    def items(self):
        hi = self.b + 1 if self.incl else self.b
        return range(self.a, hi)


class Closure:
    __slots__ = ("d",)

    def __init__(self, d):
        self.d = d


class Builtin:
    """A CAD/maths function. arity = (min positional, max positional or None, allowed keyword names)."""
    __slots__ = ("fn", "arity", "name", "needs_ctx")

    def __init__(self, name, fn, lo, hi, kw=(), needs_ctx=False):
        self.name, self.fn, self.arity, self.needs_ctx = name, fn, (lo, hi, tuple(kw)), needs_ctx


# ---------------------------------------------------------------- conversions used by builtins
class ArgError(Exception):
    pass


def as_len(x, what="a length"):
    if isinstance(x, bool):
        raise ArgError("expected %s, got true/false" % what)
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, Q) and x.dim == (1, 0):
        return x.v
    raise ArgError("expected %s, got %s" % (what, type_name(x)))


def as_angle(x):
    """radians; a plain number counts as degrees"""
    if isinstance(x, bool):
        raise ArgError("expected an angle, got true/false")
    if isinstance(x, (int, float)):
        return math.radians(x)
    if isinstance(x, Q) and x.dim == (0, 1):
        return x.v
    raise ArgError("expected an angle, got %s" % type_name(x))


def as_num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise ArgError("expected a plain number, got %s" % type_name(x))
    return x


def as_int(x, what="a whole number"):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x != int(x):
        raise ArgError("expected %s, got %s" % (what, type_name(x) if not isinstance(x, (int, float)) else repr(x)))
    return int(x)


def as_vec(x, what="a point or vector"):
    if isinstance(x, Vec):
        return x
    raise ArgError("expected %s, got %s" % (what, type_name(x)))


def as_bool(x):
    if isinstance(x, bool):
        return x
    raise ArgError("expected true or false, got %s" % type_name(x))


def as_text(x):
    if isinstance(x, str):
        return x
    raise ArgError("expected text, got %s" % type_name(x))


def as_list(x):
    if isinstance(x, list):
        return x
    raise ArgError("expected a list, got %s" % type_name(x))


def as_frame(x):
    if isinstance(x, Frame):
        return x
    raise ArgError("expected a frame (from plane_of, frame or a plane parameter), got %s" % type_name(x))


def shape_of(x, ctx):
    """FreeCAD shape behind a solid/part value (copies for parts, so the original is never changed in place)."""
    if isinstance(x, Solid):
        return x.shape
    if isinstance(x, PartH):
        return x.shape().copy()
    raise ArgError("expected a solid or a part, got %s" % type_name(x))


def shapes_of(x, ctx):
    if isinstance(x, list):
        if not x:
            raise ArgError("the list of tools is empty")
        return [shape_of(i, ctx) for i in x]
    return [shape_of(x, ctx)]


# ================================================================ interpreter
class _Return(Exception):
    def __init__(self, v):
        self.v = v


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class _StepStop(Exception):
    """step(...) reached the build step the user wants to look at: the rest of the build is left out."""


class Ctx:
    """One run of one feature: budgets, output, and the studio the feature works on."""

    def __init__(self, studio, feature, limits=None):
        self.studio = studio
        self.feature = feature
        self.fid = feature.get("id", "custom") if feature else "custom"
        self.limits = dict(LIMITS, **(limits or {}))
        self.steps = 0
        self.t0 = time.time()
        self.solids = 0
        self.kernel = 0
        self.cells = 0
        self.part_n = 0
        self.log = []
        self.warnings = []
        self.changed = []
        self.build_steps = []          # names given to step(), in order
        stop = feature.get("showStep") if feature else None
        self.stop_at = stop if isinstance(stop, int) and not isinstance(stop, bool) and stop > 0 else None

    def kernel_op(self, n=1):
        self.kernel += n
        progress.report(self.kernel, 0, "shape operations done")      # shown in the window, and where Stop takes effect
        if self.kernel > self.limits["kernel"]:
            raise ArgError("too many geometry operations (limit %d)" % self.limits["kernel"])
        if time.time() - self.t0 > self.limits["seconds"]:
            raise ArgError("the feature took longer than %g s" % self.limits["seconds"])

    def made(self, shape):
        self.solids += 1
        if self.solids > self.limits["solids"]:
            raise ArgError("too many solids made (limit %d)" % self.limits["solids"])
        self.kernel_op()
        return Solid(drop_names(shape))     # a loop of cuts must not pile up element names


class Interp:
    def __init__(self, program, ctx):
        self.prog = program
        self.ctx = ctx
        self.depth = 0
        self.line = 0

    def err(self, msg, line=None):
        return ScriptError(msg, line if line is not None else self.line)

    def step(self, line):
        c = self.ctx
        c.steps += 1
        self.line = line
        if c.steps > c.limits["steps"]:
            raise self.err("The feature ran too long (more than %d steps). Is there an endless loop?" % c.limits["steps"])
        if c.steps & 1023 == 0:
            progress.report(c.kernel, 0, "shape operations done")
        if c.steps & 1023 == 0 and time.time() - c.t0 > c.limits["seconds"]:
            raise self.err("The feature took longer than %g s" % c.limits["seconds"])

    # -- statements
    def run_block(self, stmts, env):
        for s in stmts:
            self.exec_stmt(s, env)

    def exec_stmt(self, s, env):
        k = s[0]
        self.step(s[1])
        if k == "expr":
            self.eval(s[2], env)
        elif k == "let":
            env[s[2]] = self.eval(s[3], env)
        elif k == "assign":
            self.assign(s, env)
        elif k == "if":
            c = self.truth(self.eval(s[2], env), s[1])
            if c:
                self.run_block(s[3], env)
            elif s[4]:
                self.run_block(s[4], env)
        elif k == "for":
            seq = self.eval(s[3], env)
            if isinstance(seq, RangeV):
                items = seq.items()
                if len(items) > self.ctx.limits["list"]:
                    raise self.err("This loop is too long (%d times, limit %d)" % (len(items), self.ctx.limits["list"]), s[1])
            elif isinstance(seq, list):
                items = list(seq)
            else:
                raise self.err("for ... in needs a list or a range like 0 ..< n, got %s" % type_name(seq), s[1])
            for v in items:
                env[s[2]] = v
                try:
                    self.run_block(s[4], env)
                except _Break:
                    break
                except _Continue:
                    continue
        elif k == "while":
            while self.truth(self.eval(s[2], env), s[1]):
                self.step(s[1])
                try:
                    self.run_block(s[3], env)
                except _Break:
                    break
                except _Continue:
                    continue
        elif k == "return":
            raise _Return(None if s[2] is None else self.eval(s[2], env))
        elif k == "break":
            raise _Break()
        elif k == "continue":
            raise _Continue()
        elif k == "check":
            if not self.truth(self.eval(s[2], env), s[1]):
                m = self.eval(s[3], env)
                raise _Fail(m if isinstance(m, str) else show(m), s[1])
        else:
            raise self.err("Unknown statement")

    def assign(self, s, env):
        target, op, val = s[2], s[3], self.eval(s[4], env)
        L = s[1]
        if op != "=":
            cur = self.eval(target, env)
            val = self.binop(op[0], cur, val, L)
        if target[0] == "name":
            if target[2] not in env:
                raise self.err("'%s' isn't defined yet: use 'let %s = ...' first" % (target[2], target[2]), L)
            env[target[2]] = val
        elif target[0] == "index":
            obj = self.eval(target[2], env)
            idx = self.eval(target[3], env)
            if isinstance(obj, list):
                obj[self.list_index(obj, idx, L)] = val
            elif isinstance(obj, dict):
                if not isinstance(idx, str):
                    raise self.err("Record fields are named by text", L)
                self.set_field(obj, idx, val, L)
            else:
                raise self.err("Can't set an item of %s" % type_name(obj), L)
        elif target[0] == "member":
            obj = self.eval(target[2], env)
            if not isinstance(obj, dict):
                raise self.err("Only record fields can be set, not members of %s" % type_name(obj), L)
            self.set_field(obj, target[3], val, L)

    def set_field(self, rec, key, val, L):
        if key not in rec and len(rec) >= self.ctx.limits["list"]:
            raise self.err("Record too big", L)
        rec[key] = val

    @staticmethod
    def truth(v, L):
        if isinstance(v, bool):
            return v
        if v is None:
            return False
        if isinstance(v, (Value, list, dict, str, int, float, Q)):
            # values are true; none is false; explicit conditions are encouraged
            if isinstance(v, (int, float)):
                return v != 0
            if isinstance(v, Q):
                return v.v != 0
            if isinstance(v, (list, str, dict)):
                return len(v) > 0
            return True
        return bool(v)

    def list_index(self, lst, idx, L):
        if isinstance(idx, bool) or not isinstance(idx, (int, float)) or idx != int(idx):
            raise self.err("A list index must be a whole number, got %s" % type_name(idx), L)
        i = int(idx)
        if i < 0:
            i += len(lst)
        if not 0 <= i < len(lst):
            raise self.err("Index %d is outside the list (it has %d items)" % (int(idx), len(lst)), L)
        return i

    # -- expressions
    def eval(self, e, env):
        k = e[0]
        L = e[1]
        self.step(L)
        if k == "const":
            return e[2]
        if k == "name":
            nm = e[2]
            if nm in env:
                return env[nm]
            if nm in self.prog["defines"]:
                return Closure(self.prog["defines"][nm])
            b = BUILTINS.get(nm)
            if b is not None:
                return b
            raise self.err("Unknown name '%s'" % nm, L)
        if k == "bin":
            return self.binop(e[2], self.eval(e[3], env), self.eval(e[4], env), L)
        if k == "and":
            a = self.eval(e[2], env)
            return self.eval(e[3], env) if self.truth(a, L) else a
        if k == "or":
            a = self.eval(e[2], env)
            return a if self.truth(a, L) else self.eval(e[3], env)
        if k == "not":
            return not self.truth(self.eval(e[2], env), L)
        if k == "neg":
            v = self.eval(e[2], env)
            if isinstance(v, bool):
                raise self.err("Can't negate true/false (use not)", L)
            if isinstance(v, (int, float)):
                return -v
            if isinstance(v, Q):
                return Q(-v.v, v.dim)
            if isinstance(v, Vec):
                return Vec(-v.x, -v.y, -v.z)
            raise self.err("Can't negate %s" % type_name(v), L)
        if k == "cond":
            return self.eval(e[3], env) if self.truth(self.eval(e[2], env), L) else self.eval(e[4], env)
        if k == "range":
            a, b = self.eval(e[2], env), self.eval(e[3], env)
            try:
                return RangeV(as_int(a, "a whole number"), as_int(b, "a whole number"), e[4])
            except ArgError as x:
                raise self.err("Ranges count whole numbers: %s" % x, L)
        if k == "list":
            items = [self.eval(a, env) for a in e[2]]
            self.check_size(items, L)
            return items
        if k == "record":
            return {key: self.eval(a, env) for key, a in e[2]}
        if k == "index":
            obj = self.eval(e[2], env)
            idx = self.eval(e[3], env)
            if isinstance(obj, list):
                return obj[self.list_index(obj, idx, L)]
            if isinstance(obj, str):
                return obj[self.list_index(obj, idx, L)]
            if isinstance(obj, dict):
                if not isinstance(idx, str) or idx not in obj:
                    raise self.err("The record has no field %s" % show(idx), L)
                return obj[idx]
            raise self.err("Can't index %s" % type_name(obj), L)
        if k == "member":
            obj = self.eval(e[2], env)
            return self.member(obj, e[3], L)
        if k == "call":
            return self.call(e, env)
        raise self.err("Unknown expression")

    def member(self, obj, name, L):
        if isinstance(obj, dict):
            if name in obj:
                return obj[name]
            raise self.err("The record has no field '%s'" % name, L)
        table = MEMBERS.get(member_type(obj))
        if table is None or name not in table:
            raise self.err("%s has no '%s'%s" % (cap(type_name(obj)), name, hint_members(obj)), L)
        kind, fn = table[name]
        if kind == "prop":
            try:
                return fn(obj, self.ctx)
            except ArgError as x:
                raise self.err("%s: %s" % (name, x), L)
            except _Fail:
                raise
            except Exception as x:
                raise self.err("%s failed: %s" % (name, clean_msg(x)), L)
        return BoundMethod(obj, name, fn)

    def call(self, e, env):
        L = e[1]
        f = self.eval(e[2], env)
        args = [self.eval(a, env) for a in e[3]]
        kwargs = {k: self.eval(a, env) for k, a in e[4]}
        if isinstance(f, Closure):
            d = f.d
            if kwargs:
                raise self.err("'%s' takes no named arguments" % d["name"], L)
            if len(args) != len(d["args"]):
                raise self.err("'%s' takes %d argument(s), got %d" % (d["name"], len(d["args"]), len(args)), L)
            self.depth += 1
            if self.depth > self.ctx.limits["depth"]:
                raise self.err("Too many nested calls (limit %d). Is '%s' calling itself forever?" % (self.ctx.limits["depth"], d["name"]), L)
            local = dict(zip(d["args"], args))
            try:
                self.run_block(d["body"], local)
                result = None
            except _Return as r:
                result = r.v
            except (_Break, _Continue):
                raise self.err("break/continue outside a loop", L)
            finally:
                self.depth -= 1
            self.line = L
            return result
        if isinstance(f, (Builtin, BoundMethod)):
            try:
                if isinstance(f, Builtin):
                    lo, hi, names = f.arity
                    if len(args) < lo - sum(1 for k in kwargs if k in names[:max(0, lo - len(args))]) or (hi is not None and len(args) > hi):
                        raise ArgError("takes %s argument(s), got %d" % (lo if lo == hi else "%d to %s" % (lo, hi if hi is not None else "many"), len(args)))
                    for k in kwargs:
                        if k not in names:
                            raise ArgError("has no argument named '%s'" % k)
                    out = f.fn(self.ctx, *args, **kwargs) if f.needs_ctx else f.fn(*args, **kwargs)
                else:
                    out = f.call(self.ctx, args, kwargs)
            except ArgError as x:
                raise self.err("%s: %s" % (f.name if isinstance(f, Builtin) else f.name, x), L)
            except _Fail as x:
                if not x.line:
                    x.line = L
                raise
            except (ScriptError, _Return, _Break, _Continue, _StepStop):
                raise
            except TypeError as x:
                raise self.err("%s: wrong arguments (%s)" % (f.name, clean_msg(x)), L)
            except RecursionError:
                raise self.err("Too deeply nested", L)
            except Exception as x:   # kernel failures and the like
                raise self.err("%s failed: %s" % (f.name, clean_msg(x)), L)
            self.check_size(out, L)
            return out
        raise self.err("%s can't be called like a function" % cap(type_name(f)), L)

    def check_size(self, v, L):
        c = self.ctx
        if isinstance(v, list):
            if len(v) > c.limits["list"]:
                raise self.err("List too long (limit %d items)" % c.limits["list"], L)
            c.cells += len(v)
        elif isinstance(v, str):
            if len(v) > c.limits["text"]:
                raise self.err("Text too long (limit %d characters)" % c.limits["text"], L)
            c.cells += len(v) // 8
        else:
            return
        if c.cells > c.limits["cells"]:
            raise self.err("The feature used too much memory (made over %d list items)" % c.limits["cells"], L)

    # -- arithmetic
    def binop(self, op, a, b, L):
        try:
            out = binop(op, a, b)
        except ArgError as x:
            raise self.err(str(x), L)
        except ZeroDivisionError:
            raise self.err("Division by zero", L)
        except OverflowError:
            raise self.err("Number too big", L)
        self.check_size(out, L)
        return out


def num_parts(x):
    """(value, dim) for numbers; None for anything else"""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x), (0, 0)
    if isinstance(x, Q):
        return x.v, x.dim
    return None


def binop(op, a, b):
    if op in ("==", "!="):
        eq = equal(a, b)
        return eq if op == "==" else not eq
    na, nb = num_parts(a), num_parts(b)
    if op in ("<", "<=", ">", ">="):
        if na and nb:
            if na[1] != nb[1]:
                raise ArgError("Can't compare %s with %s" % (type_name(a), type_name(b)))
            x, y = na[0], nb[0]
        elif isinstance(a, str) and isinstance(b, str):
            x, y = a, b
        else:
            raise ArgError("Can't compare %s with %s" % (type_name(a), type_name(b)))
        return {"<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[op]
    if op == "+":
        if isinstance(a, str) or isinstance(b, str):
            if isinstance(a, str) and isinstance(b, str):
                return a + b
            raise ArgError("Can't add text and %s (use text(x) to turn a value into text)" % type_name(b if isinstance(a, str) else a))
        if isinstance(a, list) and isinstance(b, list):
            return a + b
        if isinstance(a, Vec) and isinstance(b, Vec):
            return Vec(a.x + b.x, a.y + b.y, a.z + b.z)
    if op == "-" and isinstance(a, Vec) and isinstance(b, Vec):
        return Vec(a.x - b.x, a.y - b.y, a.z - b.z)
    if op in ("+", "-"):
        if na and nb:
            if na[1] != nb[1]:
                raise ArgError("Can't %s %s and %s%s" % ("add" if op == "+" else "subtract", type_name(a), type_name(b), unit_hint(na, nb)))
            v = na[0] + nb[0] if op == "+" else na[0] - nb[0]
            if na[1] == (0, 0):
                return int(v) if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool) else v
            return Q(v, na[1])
        raise ArgError("Can't %s %s and %s" % ("add" if op == "+" else "subtract", type_name(a), type_name(b)))
    if op == "*":
        if isinstance(a, Vec) and nb:
            s = vec_scale(nb)
            return Vec(a.x * s, a.y * s, a.z * s)
        if isinstance(b, Vec) and na:
            s = vec_scale(na)
            return Vec(b.x * s, b.y * s, b.z * s)
        if na and nb:
            v = na[0] * nb[0]
            dim = (na[1][0] + nb[1][0], na[1][1] + nb[1][1])
            if dim == (0, 0) and isinstance(a, int) and isinstance(b, int):
                return int(v)
            return mkq(v, dim)
        raise ArgError("Can't multiply %s by %s" % (type_name(a), type_name(b)))
    if op == "/":
        if isinstance(a, Vec) and nb:
            s = vec_scale(nb)
            if s == 0:
                raise ZeroDivisionError()
            return Vec(a.x / s, a.y / s, a.z / s)
        if na and nb:
            if nb[0] == 0:
                raise ZeroDivisionError()
            return mkq(na[0] / nb[0], (na[1][0] - nb[1][0], na[1][1] - nb[1][1]))
        raise ArgError("Can't divide %s by %s" % (type_name(a), type_name(b)))
    if op == "%":
        if na and nb:
            if na[1] != nb[1] and nb[1] != (0, 0):
                raise ArgError("Can't take %s modulo %s" % (type_name(a), type_name(b)))
            if nb[0] == 0:
                raise ZeroDivisionError()
            v = math.fmod(na[0], nb[0])
            if isinstance(a, int) and isinstance(b, int):
                return int(a % b)
            return mkq(v, na[1])
        raise ArgError("Can't take %s modulo %s" % (type_name(a), type_name(b)))
    raise ArgError("Unknown operator %s" % op)


def vec_scale(n):
    """a vector times a number: a plain number scales; a length scales a unit vector to that length"""
    if n[1] not in ((0, 0), (1, 0)):
        raise ArgError("A vector can only be scaled by a plain number or a length")
    return n[0]


def unit_hint(na, nb):
    if (0, 0) in (na[1], nb[1]):
        return " (write a unit, e.g. 2 mm or 15 deg)"
    return ""


def equal(a, b):
    na, nb = num_parts(a), num_parts(b)
    if na and nb:
        return na[1] == nb[1] and abs(na[0] - nb[0]) <= 1e-9 * max(1.0, abs(na[0]), abs(nb[0]))
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, str) and isinstance(b, str):
        return a == b
    if a is None or b is None:
        return a is b
    if isinstance(a, Vec) and isinstance(b, Vec):
        return abs(a.x - b.x) < 1e-9 and abs(a.y - b.y) < 1e-9 and abs(a.z - b.z) < 1e-9
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if isinstance(a, PartH) and isinstance(b, PartH):
        return a.pid == b.pid
    if isinstance(a, FaceH) and isinstance(b, FaceH):
        return a.face.isSame(b.face)
    if isinstance(a, EdgeH) and isinstance(b, EdgeH):
        return a.edge.isSame(b.edge)
    return a is b


def cap(s):
    return s[:1].upper() + s[1:]


def clean_msg(x):
    m = str(x) or x.__class__.__name__
    return m.splitlines()[0][:200]


def fmt_num(v):
    if abs(v - round(v)) < 1e-9 and abs(v) < 1e15:
        return str(int(round(v)))
    return ("%.6g" % v)


def show(x, depth=0):
    if depth > 4:
        return "..."
    if isinstance(x, bool):
        return "true" if x else "false"
    if x is None:
        return "none"
    if isinstance(x, (int, float)):
        return fmt_num(x)
    if isinstance(x, Q):
        if x.dim == (1, 0):
            return fmt_num(x.v) + " mm"
        if x.dim == (0, 1):
            return fmt_num(math.degrees(x.v)) + " deg"
        if x.dim == (2, 0):
            return fmt_num(x.v) + " mm²"
        if x.dim == (3, 0):
            return fmt_num(x.v) + " mm³"
        return fmt_num(x.v) + " (units %r)" % (x.dim,)
    if isinstance(x, str):
        return x
    if isinstance(x, list):
        items = [show(i, depth + 1) for i in x[:20]]
        return "[" + ", ".join(items) + (", ..." if len(x) > 20 else "") + "]"
    if isinstance(x, dict):
        return "{" + ", ".join("%s: %s" % (k, show(v, depth + 1)) for k, v in list(x.items())[:20]) + "}"
    if isinstance(x, Vec):
        return "vec(%s, %s, %s)" % (fmt_num(x.x), fmt_num(x.y), fmt_num(x.z))
    if isinstance(x, PartH):
        return "part %s" % x.pid
    return "<%s>" % type_name(x)


# ================================================================ members
def member_type(obj):
    for cls in (Vec, Frame, FaceH, EdgeH, PartH, Solid, RegionH, AxisV, Profile, PathV):
        if isinstance(obj, cls):
            return cls
    if isinstance(obj, list):
        return list
    if isinstance(obj, str):
        return str
    if isinstance(obj, RangeV):
        return RangeV
    return None


def hint_members(obj):
    table = MEMBERS.get(member_type(obj))
    if not table:
        return ""
    return " (it has: %s)" % ", ".join(sorted(table))


class BoundMethod:
    __slots__ = ("obj", "name", "fn")

    def __init__(self, obj, name, fn):
        self.obj, self.name, self.fn = obj, name, fn

    def call(self, ctx, args, kwargs):
        if kwargs:
            raise ArgError("takes no named arguments")
        return self.fn(self.obj, ctx, *args)


def L(v):
    return Q(v, (1, 0))


def A(v):
    return Q(v, (0, 1))


def bbox_rec(bb):
    return {"min": Vec(bb.XMin, bb.YMin, bb.ZMin), "max": Vec(bb.XMax, bb.YMax, bb.ZMax),
            "center": Vec(bb.Center.x, bb.Center.y, bb.Center.z),
            "size": Vec(bb.XLength, bb.YLength, bb.ZLength)}


def _face_normal(face):
    u0, u1, v0, v1 = face.ParameterRange
    n = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
    return Vec(n.x, n.y, n.z)


def _face_center(face):
    c = face.CenterOfMass
    return Vec(c.x, c.y, c.z)


def _is_planar(face):
    from regen import is_planar      # not at the top: regen needs FreeCAD, the language itself doesn't
    return is_planar(face)


def _face_frame(face):
    if not _is_planar(face):
        return None
    n = _face_normal(face)
    return frame_from(_face_center(face), n)


def _edge_kind(e):
    return e.Curve.TypeId


def _edge_mid(e):
    p = e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)
    return Vec(p.x, p.y, p.z)


def _list_add(lst, ctx, item):
    if len(lst) >= ctx.limits["list"]:
        raise ArgError("list too long (limit %d)" % ctx.limits["list"])
    lst.append(item)
    return lst


def _list_join(lst, ctx, other):
    other = as_list(other)
    if len(lst) + len(other) > ctx.limits["list"]:
        raise ArgError("list too long (limit %d)" % ctx.limits["list"])
    ctx.cells += len(other)
    if ctx.cells > ctx.limits["cells"]:
        raise ArgError("the feature used too much memory")
    lst.extend(other)
    return lst


def _volume(shape):
    import regen
    return regen.part_volume(shape)


def _area(face):
    import regen
    return regen.part_area(face)


def _faces_list(shape, pid, ctx):
    return [FaceH(f, pid, ctx) for f in shape.Faces]


def _edges_list(shape, pid, ctx):
    return [EdgeH(e, pid, ctx) for e in shape.Edges]


def _prof_pt(p):
    v = as_vec(p, "a 2D point (vec or polar)")
    return v


def _prof_world(pr, p):
    return pr.frame.point(Vec(p.x, p.y, 0)).fc()


def _prof_move(pr, ctx, p):
    if pr.cur:
        raise ArgError("close() the current outline before starting another")
    pr.start = _prof_pt(p)
    pr.last = pr.start
    return pr


def _prof_line(pr, ctx, p):
    p = _prof_pt(p)
    if pr.start is None:
        raise ArgError("start the outline with move(point) first")
    a, b = _prof_world(pr, pr.last), _prof_world(pr, p)
    if (a - b).Length > 1e-7:
        pr.cur.append(Part.LineSegment(a, b).toShape())
        ctx.kernel_op()
    pr.last = p
    return pr


def _prof_arc(pr, ctx, through, end):
    through, end = _prof_pt(through), _prof_pt(end)
    if pr.start is None:
        raise ArgError("start the outline with move(point) first")
    pr.cur.append(Part.Arc(_prof_world(pr, pr.last), _prof_world(pr, through), _prof_world(pr, end)).toShape())
    ctx.kernel_op()
    pr.last = end
    return pr


def _prof_spline(pr, ctx, pts):
    """a smooth curve from the pen position through the points"""
    pts = [_prof_pt(p) for p in as_list(pts)]
    if pr.start is None:
        raise ArgError("start the outline with move(point) first")
    w = [_prof_world(pr, pr.last)]
    for p in pts:
        q = _prof_world(pr, p)
        if (q - w[-1]).Length > 1e-7:
            w.append(q)
    if len(w) < 2:
        raise ArgError("needs at least one point away from the pen position")
    pr.cur.append(_curve_through(w))
    ctx.kernel_op(1 + len(w) // 50)
    pr.last = pts[-1]
    return pr


def _curve_through(w):
    if len(w) == 2:
        return Part.LineSegment(w[0], w[1]).toShape()
    c = Part.BSplineCurve()
    c.interpolate(w)
    return c.toShape()


def _prof_close(pr, ctx):
    if pr.start is None or not pr.cur:
        raise ArgError("nothing to close: draw with move() and line()/arc() first")
    if (_prof_world(pr, pr.last) - _prof_world(pr, pr.start)).Length > 1e-7:
        _prof_line(pr, ctx, pr.start)
    pr.loops.append(Part.Wire(pr.cur))
    pr.cur, pr.start = [], None
    return pr


def _prof_circle(pr, ctx, c, r):
    c = _prof_pt(c)
    r = as_len(r, "a radius")
    if r <= 0:
        raise ArgError("the radius must be greater than zero")
    pr.loops.append(Part.Wire([Part.makeCircle(r, _prof_world(pr, c), pr.frame.n.fc())]))
    ctx.kernel_op()
    return pr


def _prof_rect(pr, ctx, a, b):
    a, b = _prof_pt(a), _prof_pt(b)
    if abs(a.x - b.x) < 1e-7 or abs(a.y - b.y) < 1e-7:
        raise ArgError("the rectangle has no area")
    pts = [_prof_world(pr, Vec(x, y)) for x, y in ((a.x, a.y), (b.x, a.y), (b.x, b.y), (a.x, b.y), (a.x, a.y))]
    pr.loops.append(Part.makePolygon(pts))
    ctx.kernel_op()
    return pr


def _prof_polygon(pr, ctx, pts):
    pts = [_prof_pt(p) for p in as_list(pts)]
    if len(pts) < 3:
        raise ArgError("a polygon needs at least 3 points")
    w = [_prof_world(pr, p) for p in pts]
    w.append(w[0])
    pr.loops.append(Part.makePolygon(w))
    ctx.kernel_op()
    return pr


MEMBERS = {
    Vec: {
        "x": ("prop", lambda v, c: L(v.x)), "y": ("prop", lambda v, c: L(v.y)), "z": ("prop", lambda v, c: L(v.z)),
        "length": ("prop", lambda v, c: L(v.length())),
        "unit": ("prop", lambda v, c: v.unit()),
        "dot": ("method", lambda v, c, w: mkq(v.x * as_vec(w).x + v.y * as_vec(w).y + v.z * as_vec(w).z, (0, 0))),
        "cross": ("method", lambda v, c, w: Vec(v.y * as_vec(w).z - v.z * as_vec(w).y, v.z * w.x - v.x * w.z, v.x * w.y - v.y * w.x)),
        "angle_to": ("method", lambda v, c, w: A(math.acos(max(-1.0, min(1.0, (v.x * as_vec(w).x + v.y * w.y + v.z * w.z) / max(1e-12, v.length() * w.length())))))),
        "distance_to": ("method", lambda v, c, w: _distance(v, w)),
    },
    Frame: {
        "origin": ("prop", lambda f, c: f.o), "x": ("prop", lambda f, c: f.x), "y": ("prop", lambda f, c: f.y),
        "normal": ("prop", lambda f, c: f.n),
        "point": ("method", lambda f, c, p: f.point(as_vec(p))),
        "dir": ("method", lambda f, c, p: f.dir(as_vec(p))),
        "offset": ("method", lambda f, c, d: Frame(Vec(f.o.x + f.n.x * as_len(d), f.o.y + f.n.y * as_len(d), f.o.z + f.n.z * as_len(d)), f.x, f.y, f.n)),
        "flipped": ("prop", lambda f, c: Frame(f.o, f.x, Vec(-f.y.x, -f.y.y, -f.y.z), Vec(-f.n.x, -f.n.y, -f.n.z))),
    },
    FaceH: {
        "normal": ("prop", lambda f, c: _face_normal(f.face)),
        "center": ("prop", lambda f, c: _face_center(f.face)),
        "area": ("prop", lambda f, c: Q(_area(f.face), (2, 0))),
        "planar": ("prop", lambda f, c: _is_planar(f.face)),
        "part": ("prop", lambda f, c: PartH(f.pid, c)),
        "edges": ("prop", lambda f, c: _edges_list(f.face, f.pid, c)),
        "frame": ("prop", lambda f, c: _face_frame(f.face)),
        "kind": ("prop", lambda f, c: f.face.Surface.TypeId.replace("Part::Geom", "").lower()),
    },
    EdgeH: {
        "length": ("prop", lambda e, c: L(e.edge.Length)),
        "mid": ("prop", lambda e, c: _edge_mid(e.edge)),
        "start": ("prop", lambda e, c: vec_of(e.edge.Vertexes[0].Point)),
        "end": ("prop", lambda e, c: vec_of(e.edge.Vertexes[-1].Point)),
        "is_line": ("prop", lambda e, c: _edge_kind(e.edge) in ("Part::GeomLine", "Part::GeomLineSegment")),
        "is_circle": ("prop", lambda e, c: _edge_kind(e.edge) == "Part::GeomCircle"),
        "radius": ("prop", lambda e, c: L(e.edge.Curve.Radius) if _edge_kind(e.edge) == "Part::GeomCircle" else None),
        "center": ("prop", lambda e, c: vec_of(e.edge.Curve.Center) if _edge_kind(e.edge) == "Part::GeomCircle" else _edge_mid(e.edge)),
        "axis": ("prop", lambda e, c: _edge_axis(e.edge)),
        "part": ("prop", lambda e, c: PartH(e.pid, c)),
    },
    PartH: {
        "volume": ("prop", lambda p, c: Q(_volume(p.shape()), (3, 0))),
        "bbox": ("prop", lambda p, c: bbox_rec(p.shape().BoundBox)),
        "faces": ("prop", lambda p, c: _faces_list(p.shape(), p.pid, c)),
        "edges": ("prop", lambda p, c: _edges_list(p.shape(), p.pid, c)),
        "solid": ("prop", lambda p, c: Solid(p.shape().copy())),
        "name": ("prop", lambda p, c: c.studio.part_default_names.get(p.pid, p.pid)),
    },
    Solid: {
        "volume": ("prop", lambda s, c: Q(_volume(s.shape), (3, 0))),
        "bbox": ("prop", lambda s, c: bbox_rec(s.shape.BoundBox)),
        "faces": ("prop", lambda s, c: _faces_list(s.shape, None, c)),
        "edges": ("prop", lambda s, c: _edges_list(s.shape, None, c)),
        "moved": ("method", lambda s, c, v: _moved(s, c, v)),
        "rotated": ("method", lambda s, c, p, d, a: _rotated(s, c, p, d, a)),
        "mirrored": ("method", lambda s, c, fr: _mirrored(s, c, fr)),
    },
    RegionH: {
        "area": ("prop", lambda r, c: Q(_area(r.face), (2, 0))),
        "center": ("prop", lambda r, c: _face_center(r.face)),
        "normal": ("prop", lambda r, c: vec_of(r.normal)),
    },
    AxisV: {"origin": ("prop", lambda a, c: a.o), "dir": ("prop", lambda a, c: a.d)},
    Profile: {
        "move": ("method", _prof_move), "line": ("method", _prof_line), "arc": ("method", _prof_arc),
        "close": ("method", _prof_close), "circle": ("method", _prof_circle), "rect": ("method", _prof_rect),
        "polygon": ("method", _prof_polygon), "spline": ("method", _prof_spline), "frame": ("prop", lambda p, c: p.frame),
    },
    PathV: {
        "length": ("prop", lambda p, c: L(p.wire.Length)),
        "start_frame": ("prop", lambda p, c: _path_frame(p)),
    },
    list: {
        "add": ("method", _list_add), "join": ("method", _list_join),
        "length": ("prop", lambda l, c: len(l)),
        "first": ("prop", lambda l, c: l[0] if l else None), "last": ("prop", lambda l, c: l[-1] if l else None),
    },
    str: {"length": ("prop", lambda s, c: len(s))},
    RangeV: {"length": ("prop", lambda r, c: len(r.items()))},
}


def _edge_axis(e):
    t = _edge_kind(e)
    if t == "Part::GeomCircle":
        a = e.Curve.Axis
        return Vec(a.x, a.y, a.z)
    if t in ("Part::GeomLine", "Part::GeomLineSegment"):
        a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
        return Vec(b.x - a.x, b.y - a.y, b.z - a.z).unit()
    return None


def _moved(s, ctx, v):
    v = as_vec(v)
    sh = s.shape.copy()
    sh.translate(v.fc())
    return ctx.made(sh)


def _rotated(s, ctx, p, d, a):
    sh = s.shape.copy()
    sh.rotate(as_vec(p).fc(), as_vec(d).unit().fc(), math.degrees(as_angle(a)))
    return ctx.made(sh)


def _mirrored(s, ctx, fr):
    fr = as_frame(fr)
    return ctx.made(s.shape.mirror(fr.o.fc(), fr.n.fc()))


# ================================================================ builtins
BUILTINS = {}


def builtin(name, lo, hi=None, kw=(), ctx=False):
    def deco(fn):
        BUILTINS[name] = Builtin(name, fn, lo, hi if hi is not None else lo, kw, ctx)
        return fn
    return deco


def builtin_var(name, lo, kw=(), ctx=False):
    def deco(fn):
        BUILTINS[name] = Builtin(name, fn, lo, None, kw, ctx)
        return fn
    return deco


# -- constants
BUILTINS["pi"] = math.pi
BUILTINS["through"] = Q(THROUGH_ALL, (1, 0))


def _const_vecs():
    BUILTINS["X"] = Vec(1, 0, 0)
    BUILTINS["Y"] = Vec(0, 1, 0)
    BUILTINS["Z"] = Vec(0, 0, 1)
    BUILTINS["origin"] = Vec(0, 0, 0)
    BUILTINS["top"] = Frame(Vec(0, 0, 0), Vec(1, 0, 0), Vec(0, 1, 0), Vec(0, 0, 1))
    BUILTINS["front"] = Frame(Vec(0, 0, 0), Vec(1, 0, 0), Vec(0, 0, 1), Vec(0, -1, 0))
    BUILTINS["right"] = Frame(Vec(0, 0, 0), Vec(0, 1, 0), Vec(0, 0, 1), Vec(1, 0, 0))


_const_vecs()


# -- maths
def _trig(fn):
    return lambda x: fn(as_angle(x))


for _n, _f in (("sin", math.sin), ("cos", math.cos), ("tan", math.tan)):
    BUILTINS[_n] = Builtin(_n, _trig(_f), 1, 1)
for _n, _f in (("asin", math.asin), ("acos", math.acos), ("atan", math.atan)):
    BUILTINS[_n] = Builtin(_n, (lambda f: lambda x: A(f(as_num(x))))(_f), 1, 1)


@builtin("atan2", 2)
def _atan2(y, x):
    ny, nx = num_parts(y), num_parts(x)
    if not ny or not nx or ny[1] != nx[1]:
        raise ArgError("needs two numbers of the same kind")
    return A(math.atan2(ny[0], nx[0]))


@builtin("sqrt", 1)
def _sqrt(x):
    n = num_parts(x)
    if not n:
        raise ArgError("needs a number")
    if n[0] < 0:
        raise ArgError("can't take the square root of a negative number")
    if n[1][0] % 2 or n[1][1]:
        raise ArgError("can only take the square root of a plain number or an area")
    return mkq(math.sqrt(n[0]), (n[1][0] // 2, 0))


@builtin("abs", 1)
def _abs(x):
    n = num_parts(x)
    if not n:
        raise ArgError("needs a number")
    return abs(x) if not isinstance(x, Q) else Q(abs(x.v), x.dim)


def _minmax(pick, args):
    if len(args) == 1 and isinstance(args[0], list):
        args = args[0]
    if not args:
        raise ArgError("needs at least one value")
    best = args[0]
    nb = num_parts(best)
    if not nb:
        raise ArgError("needs numbers")
    for a in args[1:]:
        na = num_parts(a)
        if not na or na[1] != nb[1]:
            raise ArgError("all values must be the same kind of number")
        if pick(na[0], nb[0]):
            best, nb = a, na
    return best


BUILTINS["min"] = Builtin("min", lambda *a: _minmax(lambda x, y: x < y, a), 1, None)
BUILTINS["max"] = Builtin("max", lambda *a: _minmax(lambda x, y: x > y, a), 1, None)


def _round_like(fn):
    def f(x, step=None):
        n = num_parts(x)
        if not n:
            raise ArgError("needs a number")
        if step is None:
            if n[1] != (0, 0):
                raise ArgError("give a step for numbers with units, e.g. round(x, 0.5 mm)")
            return int(fn(n[0]))
        s = num_parts(step)
        if not s or s[1] != n[1] or s[0] <= 0:
            raise ArgError("the step must be a positive number of the same kind")
        return mkq(fn(n[0] / s[0]) * s[0], n[1])
    return f


BUILTINS["round"] = Builtin("round", _round_like(round), 1, 2)
BUILTINS["floor"] = Builtin("floor", _round_like(math.floor), 1, 2)
BUILTINS["ceil"] = Builtin("ceil", _round_like(math.ceil), 1, 2)


@builtin("pow", 2)
def _pow(x, p):
    x, p = as_num(x), as_num(p)
    if abs(p) > 64 or abs(x) > 1e100:
        raise ArgError("numbers too big")
    try:
        return float(x) ** float(p)
    except (ValueError, ZeroDivisionError, OverflowError):
        raise ArgError("can't compute %s to the power %s" % (fmt_num(x), fmt_num(p)))


@builtin("len", 1)
def _len(x):
    if isinstance(x, (list, str, dict)):
        return len(x)
    if isinstance(x, RangeV):
        return len(x.items())
    raise ArgError("needs a list or text, got %s" % type_name(x))


@builtin("text", 1)
def _text(x):
    return show(x)


@builtin("mm", 1)
def _mm(x):
    """the plain number of millimetres in a length (for maths that needs plain numbers)"""
    return as_len(x)


@builtin("degrees", 1)
def _degrees(x):
    return math.degrees(as_angle(x))


@builtin("sum", 1)
def _sum(lst):
    lst = as_list(lst)
    if not lst:
        return 0
    out = lst[0]
    for v in lst[1:]:
        out = binop("+", out, v)
    return out


@builtin("reversed", 1)
def _reversed(lst):
    return list(reversed(as_list(lst)))


@builtin("contains", 2)
def _contains(lst, v):
    return any(equal(x, v) for x in as_list(lst))


# -- output
@builtin_var("print", 0, ctx=True)
def _print(ctx, *args):
    if len(ctx.log) < 200:
        ctx.log.append(" ".join(show(a) for a in args)[:500])
    return None


@builtin_var("warn", 1, ctx=True)
def _warn(ctx, *args):
    if len(ctx.warnings) < 20:
        ctx.warnings.append(" ".join(show(a) for a in args)[:300])
    return None


@builtin_var("fail", 1)
def _fail(*args):
    raise _Fail(" ".join(show(a) for a in args)[:300], 0)


# -- vectors and frames
@builtin("vec", 2, 3)
def _vec(x, y, z=0):
    return Vec(as_len(x, "a coordinate"), as_len(y, "a coordinate"), as_len(z, "a coordinate"))


@builtin("polar", 2)
def _polar(r, a):
    r, a = as_len(r, "a radius"), as_angle(a)
    return Vec(r * math.cos(a), r * math.sin(a), 0)


@builtin("frame", 2, 3)
def _frame(origin, normal, xdir=None):
    try:
        return frame_from(as_vec(origin), as_vec(normal), as_vec(xdir) if xdir is not None else None)
    except ValueError as e:
        raise ArgError(str(e))


@builtin("plane_of", 1)
def _plane_of(x):
    if isinstance(x, Frame):
        return x
    if isinstance(x, FaceH):
        return _face_frame(x.face)
    if isinstance(x, RegionH):
        n = x.normal
        return frame_from(_face_center(x.face), Vec(n.x, n.y, n.z))
    raise ArgError("needs a face, a region or a plane, got %s" % type_name(x))


@builtin("distance", 2)
def _distance(a, b):
    a, b = as_vec(a), as_vec(b)
    return L(math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2))


@builtin("lerp", 3)
def _lerp(a, b, t):
    a, b, t = as_vec(a), as_vec(b), as_num(t)
    return Vec(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t, a.z + (b.z - a.z) * t)


@builtin("rotate", 3)
def _rotate_vec(v, axis, angle):
    """rotate a vector about an axis direction through the origin"""
    v, k = as_vec(v), as_vec(axis).unit()
    a = as_angle(angle)
    c, s = math.cos(a), math.sin(a)
    d = k.x * v.x + k.y * v.y + k.z * v.z
    cx = (k.y * v.z - k.z * v.y, k.z * v.x - k.x * v.z, k.x * v.y - k.y * v.x)
    return Vec(v.x * c + cx[0] * s + k.x * d * (1 - c), v.y * c + cx[1] * s + k.y * d * (1 - c), v.z * c + cx[2] * s + k.z * d * (1 - c))


# -- geometry queries on parts
def _part_arg(x):
    if isinstance(x, PartH):
        return x
    if isinstance(x, (FaceH, EdgeH)) and x.pid:
        return PartH(x.pid, x.ctx)
    raise ArgError("needs a part, got %s" % type_name(x))


@builtin("faces_of", 1, 1, kw=("normal", "planar", "kind"), ctx=True)
def _faces_of(ctx, part, normal=None, planar=None, kind=None):
    p = _part_arg(part)
    out = []
    want_n = as_vec(normal).unit() if normal is not None else None
    for f in p.shape().Faces:
        if planar is not None and _is_planar(f) != as_bool(planar):
            continue
        if kind is not None and f.Surface.TypeId.replace("Part::Geom", "").lower() != as_text(kind).lower():
            continue
        if want_n is not None:
            n = _face_normal(f)
            if n.x * want_n.x + n.y * want_n.y + n.z * want_n.z < 0.999:
                continue
        out.append(FaceH(f, p.pid, ctx))
    return out


@builtin("edges_of", 1, 1, kw=("circle", "line"), ctx=True)
def _edges_of(ctx, x, circle=None, line=None):
    if isinstance(x, FaceH):
        edges, pid = x.face.Edges, x.pid
    else:
        p = _part_arg(x)
        edges, pid = p.shape().Edges, p.pid
    out = []
    for e in edges:
        t = _edge_kind(e)
        if circle is not None and (t == "Part::GeomCircle") != as_bool(circle):
            continue
        if line is not None and (t in ("Part::GeomLine", "Part::GeomLineSegment")) != as_bool(line):
            continue
        out.append(EdgeH(e, pid, ctx))
    return out


@builtin("nearest_face", 2, ctx=True)
def _nearest_face(ctx, part, point):
    p, pt = _part_arg(part), as_vec(point)
    best, bd = None, 1e300
    for f in p.shape().Faces:
        c = f.CenterOfMass
        d = (c.x - pt.x) ** 2 + (c.y - pt.y) ** 2 + (c.z - pt.z) ** 2
        if d < bd:
            best, bd = f, d
    return FaceH(best, p.pid, ctx) if best is not None else None


@builtin("nearest_edge", 2, ctx=True)
def _nearest_edge(ctx, part, point):
    p, pt = _part_arg(part), as_vec(point)
    best, bd = None, 1e300
    for e in p.shape().Edges:
        m = _edge_mid(e)
        d = (m.x - pt.x) ** 2 + (m.y - pt.y) ** 2 + (m.z - pt.z) ** 2
        if d < bd:
            best, bd = e, d
    return EdgeH(best, p.pid, ctx) if best is not None else None


@builtin("parts", 0, ctx=True)
def _parts(ctx):
    return [PartH(pid, ctx) for pid in ctx.studio.part_order if pid in ctx.studio.parts]


# -- solid builders
def _need_kernel():
    if Part is None:
        raise ArgError("geometry needs the FreeCAD engine")


def _pos(x, what):
    v = as_len(x, what)
    if not (v > 0):
        raise ArgError("%s must be greater than zero" % what)
    if v > 1e6:
        raise ArgError("%s is too big" % what)
    return v


@builtin("box", 3, 3, kw=("at", "centered"), ctx=True)
def _box(ctx, w, d, h, at=None, centered=None):
    """w x d x h; at = a frame (default top); centered in x and y on the frame origin unless centered: false"""
    _need_kernel()
    w, d, h = _pos(w, "width"), _pos(d, "depth"), _pos(h, "height")
    fr = as_frame(at) if at is not None else BUILTINS["top"]
    cen = True if centered is None else as_bool(centered)
    x0, y0 = (-w / 2, -d / 2) if cen else (0, 0)
    base = fr.point(Vec(x0, y0, 0))
    sh = Part.makeBox(w, d, h)
    m = App.Matrix(fr.x.x, fr.y.x, fr.n.x, base.x, fr.x.y, fr.y.y, fr.n.y, base.y, fr.x.z, fr.y.z, fr.n.z, base.z, 0, 0, 0, 1)
    sh = _place(sh, m)
    return ctx.made(sh)


def _place(sh, m):
    sh = sh.copy()
    sh.transformShape(m)
    return sh


@builtin("cylinder", 4, ctx=True)
def _cylinder(ctx, base, direction, r, h):
    _need_kernel()
    return ctx.made(Part.makeCylinder(_pos(r, "radius"), _pos(h, "height"), as_vec(base).fc(), as_vec(direction).unit().fc()))


@builtin("cone", 5, ctx=True)
def _cone(ctx, base, direction, r1, r2, h):
    _need_kernel()
    r1, r2 = as_len(r1, "radius"), as_len(r2, "radius")
    if r1 < 0 or r2 < 0 or (r1 == 0 and r2 == 0):
        raise ArgError("radii must be zero or more, and not both zero")
    return ctx.made(Part.makeCone(r1, r2, _pos(h, "height"), as_vec(base).fc(), as_vec(direction).unit().fc()))


@builtin("sphere", 2, ctx=True)
def _sphere(ctx, center, r):
    _need_kernel()
    return ctx.made(Part.makeSphere(_pos(r, "radius"), as_vec(center).fc()))


@builtin("torus", 4, ctx=True)
def _torus(ctx, center, direction, big, small):
    _need_kernel()
    R, r = _pos(big, "ring radius"), _pos(small, "tube radius")
    if r >= R:
        raise ArgError("the tube radius must be smaller than the ring radius")
    return ctx.made(Part.makeTorus(R, r, as_vec(center).fc(), as_vec(direction).unit().fc()))


@builtin("profile", 1)
def _profile(fr):
    _need_kernel()
    return Profile(as_frame(fr))


def _profile_faces(pr):
    if not isinstance(pr, (Profile, RegionH, FaceH)):
        raise ArgError("needs a profile, a sketch region or a planar face, got %s" % type_name(pr))
    if isinstance(pr, RegionH):
        return [pr.face], vec_of(pr.normal)
    if isinstance(pr, FaceH):
        if not _is_planar(pr.face):
            raise ArgError("only planar faces can be extruded")
        return [pr.face], _face_normal(pr.face)
    if pr.cur:
        raise ArgError("the profile has an outline that isn't closed: call close()")
    if not pr.loops:
        raise ArgError("the profile is empty")
    faces = []
    try:
        f = Part.Face(pr.loops, "Part::FaceMakerBullseye")   # outer loop with holes inside
        faces = [f]
    except Exception:
        for w in pr.loops:
            faces.append(Part.Face(w))
    return faces, pr.frame.n


@builtin("extrude", 2, 2, kw=("symmetric",), ctx=True)
def _extrude(ctx, pr, h, symmetric=None):
    _need_kernel()
    faces, n = _profile_faces(pr)
    hv = as_len(h, "a height")
    if hv == 0:
        raise ArgError("the height can't be zero")
    nv = n.unit()
    out = []
    for f in faces:
        f = f.copy()
        if symmetric is not None and as_bool(symmetric):
            f.translate(V(nv.x, nv.y, nv.z) * (-hv / 2.0))
        out.append(f.extrude(V(nv.x, nv.y, nv.z) * hv))
        ctx.kernel_op()
    sh = out[0] if len(out) == 1 else out[0].fuse(out[1:])
    return ctx.made(sh)


@builtin("revolve", 3, 4, ctx=True)
def _revolve(ctx, pr, point, direction, angle=None):
    _need_kernel()
    faces, _ = _profile_faces(pr)
    ang = 360.0 if angle is None else math.degrees(as_angle(angle))
    out = [f.revolve(as_vec(point).fc(), as_vec(direction).unit().fc(), ang) for f in faces]
    ctx.kernel_op(len(out))
    sh = out[0] if len(out) == 1 else out[0].fuse(out[1:])
    return ctx.made(sh)


@builtin("loft", 1, 1, kw=("ruled",), ctx=True)
def _loft(ctx, profiles, ruled=None):
    _need_kernel()
    lst = as_list(profiles)
    if len(lst) < 2:
        raise ArgError("needs a list of at least 2 profiles")
    wires = []
    for p in lst:
        if not isinstance(p, Profile) or len(p.loops) != 1 or p.cur:
            raise ArgError("each profile must hold exactly one closed outline")
        wires.append(p.loops[0])
    ctx.kernel_op(len(wires))
    return ctx.made(Part.makeLoft(wires, True, bool(ruled) if ruled is not None else False))


def _path_frame(p):
    """the plane at the start of a path, its normal along the path: where a swept profile is drawn"""
    e = p.wire.OrderedEdges[0]
    a, b = e.FirstParameter, e.LastParameter
    if e.Orientation == "Reversed":
        a, b = b, a
    o, t = e.valueAt(a), e.tangentAt(a)
    return frame_from(vec_of(o), vec_of(t) if b >= a else Vec(-t.x, -t.y, -t.z))


@builtin("path", 1, 1, kw=("smooth",), ctx=True)
def _path(ctx, points, smooth=None):
    """a curve in space through a list of points: smooth (default) or straight pieces"""
    _need_kernel()
    w = []
    for p in as_list(points):
        q = as_vec(p).fc()
        if not w or (q - w[-1]).Length > 1e-7:
            w.append(q)
    if len(w) < 2:
        raise ArgError("needs at least 2 different points")
    ctx.kernel_op(1 + len(w) // 50)
    if smooth is None or as_bool(smooth):
        return PathV(Part.Wire([_curve_through(w)]))
    return PathV(Part.makePolygon(w))


@builtin("helix", 5, ctx=True)
def _helix(ctx, base, direction, r, pitch, h):
    """a coil around an axis: base point, axis direction, radius, rise per turn, height"""
    _need_kernel()
    r, pitch, h = _pos(r, "radius"), _pos(pitch, "pitch"), _pos(h, "height")
    if h / pitch > 500:
        raise ArgError("too many turns (limit 500)")
    fr = frame_from(as_vec(base), as_vec(direction))
    sh = Part.makeHelix(pitch, h, r)
    m = App.Matrix(fr.x.x, fr.y.x, fr.n.x, fr.o.x, fr.x.y, fr.y.y, fr.n.y, fr.o.y, fr.x.z, fr.y.z, fr.n.z, fr.o.z, 0, 0, 0, 1)
    sh = sh.copy()
    sh.transformShape(m)
    ctx.kernel_op(1 + int(h / pitch))
    return PathV(Part.Wire(sh.Edges))


@builtin("sweep", 2, ctx=True)
def _sweep(ctx, pr, along):
    """a profile carried along a path. Draw the profile on path.start_frame"""
    _need_kernel()
    if not isinstance(along, PathV):
        raise ArgError("needs a path (from path(points) or helix(...)), got %s" % type_name(along))
    faces, _ = _profile_faces(pr)
    out = []
    for f in faces:
        def pipe(wire):
            ctx.kernel_op(5)
            sh = along.wire.makePipeShell([wire], True, True)
            if not sh.Solids:
                raise ArgError("the profile doesn't sweep along this path (is it too big for the bends?)")
            return sh
        sh = pipe(f.OuterWire)
        holes = [pipe(w) for w in f.Wires if not w.isSame(f.OuterWire)]
        out.append(sh.cut(holes) if holes else sh)
    return ctx.made(out[0] if len(out) == 1 else out[0].fuse(out[1:]))


# -- build steps people can look at one by one
def _show_shapes(x, out):
    """FreeCAD shapes for what step() was given: solids, profiles, paths, faces, points and lists of them"""
    if isinstance(x, list):
        for i in x:
            _show_shapes(i, out)
    elif isinstance(x, Solid):
        out["shapes"].append(x.shape.copy())
    elif isinstance(x, Profile):
        for w in x.loops:
            try:
                out["shapes"].append(Part.Face(w))
            except Exception:
                out["wires"].append(w)
        if x.cur:
            out["wires"].append(Part.Wire(x.cur))
    elif isinstance(x, PathV):
        out["wires"].append(x.wire)
    elif isinstance(x, (RegionH, FaceH)):
        out["shapes"].append(x.face.copy())
    elif isinstance(x, EdgeH):
        out["wires"].append(Part.Wire([x.edge.copy()]))
    elif isinstance(x, Vec):
        out["points"].append(x.fc())
    elif isinstance(x, Frame):
        out["points"].append(x.o.fc())
    elif x is not None and not isinstance(x, PartH):        # a part is in the model anyway
        raise ArgError("can show solids, profiles, paths, faces, edges, points and lists of them, not %s" % type_name(x))


@builtin_var("step", 1, ctx=True)
def _step(ctx, name, *things):
    """a build step people can look at: its name, then what was made in it (points, profiles, solids)"""
    nm = as_text(name).strip()[:80]
    if not nm:
        raise ArgError("needs the step's name")
    out = {"shapes": [], "wires": [], "points": []}
    _show_shapes(list(things), out)
    if len(ctx.build_steps) < 100:
        ctx.build_steps.append(nm)
    if ctx.stop_at is None or len(ctx.build_steps) < ctx.stop_at or Part is None:
        return None
    # the step to look at: its lines and points get a little thickness, so they show like any part
    size = 0.0
    for s in out["shapes"] + out["wires"]:
        size = max(size, s.BoundBox.DiagonalLength)
    if len(out["points"]) > 1:
        bb = App.BoundBox()
        for p in out["points"]:
            bb.add(p)
        size = max(size, bb.DiagonalLength)
    r = max(0.02, (size or 20.0) / 160.0)
    shown, fine = list(out["shapes"]), []        # all points and lines are one part: a hundred of them would fill the parts list
    for w in out["wires"]:
        for e in w.Edges:
            n = 2 if e.Curve.TypeId in ("Part::GeomLine", "Part::GeomLineSegment") else 60
            pts = e.discretize(n)
            fine += [Part.makeCylinder(r / 3, (b - a).Length, a, b - a) for a, b in zip(pts, pts[1:]) if (b - a).Length > 1e-6]
    fine += [Part.makeSphere(r, p) for p in out["points"][:400]]
    if fine:
        shown.append(Part.makeCompound(fine))
    for k, s in enumerate(shown):
        ctx.studio.add_part("%s.step%d" % (ctx.fid, k), s)
        ctx.studio.part_default_names["%s.step%d" % (ctx.fid, k)] = nm
    raise _StepStop()


@builtin("prism", 3, ctx=True)
def _prism(ctx, points, fr, h):
    pr = Profile(as_frame(fr))
    _prof_polygon(pr, ctx, points)
    return _extrude(ctx, pr, h)


@builtin("unite", 1, ctx=True)
def _unite(ctx, solids):
    shapes = shapes_of(solids, ctx)
    ctx.kernel_op(len(shapes))
    sh = shapes[0] if len(shapes) == 1 else shapes[0].fuse(shapes[1:]).removeSplitter()
    return ctx.made(sh)


@builtin("cut", 2, ctx=True)
def _cut(ctx, a, tools):
    base = shape_of(a, ctx)
    ts = shapes_of(tools, ctx)
    ctx.kernel_op(len(ts))
    return ctx.made(base.cut(ts).removeSplitter())


@builtin("common", 2, ctx=True)
def _common(ctx, a, b):
    base = shape_of(a, ctx)
    ts = shapes_of(b, ctx)
    ctx.kernel_op(len(ts))
    return ctx.made(base.common(ts).removeSplitter())


@builtin("move", 2, ctx=True)
def _move(ctx, s, v):
    return _moved(_as_solid(s, ctx), ctx, v)


@builtin("rotate_solid", 4, ctx=True)
def _rotate_solid(ctx, s, p, d, a):
    return _rotated(_as_solid(s, ctx), ctx, p, d, a)


@builtin("mirror", 2, ctx=True)
def _mirror(ctx, s, fr):
    return _mirrored(_as_solid(s, ctx), ctx, fr)


def _as_solid(s, ctx):
    if isinstance(s, Solid):
        return s
    if isinstance(s, PartH):
        return Solid(s.shape().copy())
    raise ArgError("needs a solid or a part, got %s" % type_name(s))


# -- operations on the Part Design (these change the model)
def _solids_check(shape):
    s = shape.Solids
    if not s:
        raise ArgError("the result has no solid volume")
    return shape


def _set_part(ctx, pid, shape):
    _solids_check(shape)
    if len(shape.Solids) == 1:
        shape = shape.Solids[0]
    ctx.studio.set_part_result(pid, shape)
    if pid not in ctx.changed:
        ctx.changed.append(pid)


@builtin("add", 2, ctx=True)
def _add(ctx, part, tools):
    p = _part_arg(part)
    ts = shapes_of(tools, ctx)
    ctx.kernel_op(len(ts))
    _set_part(ctx, p.pid, p.shape().fuse(ts).removeSplitter())
    return p


@builtin("subtract", 2, ctx=True)
def _subtract(ctx, part, tools):
    p = _part_arg(part)
    ts = shapes_of(tools, ctx)
    ctx.kernel_op(len(ts))
    _set_part(ctx, p.pid, p.shape().cut(ts).removeSplitter())
    return p


@builtin("intersect", 2, ctx=True)
def _intersect(ctx, part, tools):
    p = _part_arg(part)
    ts = shapes_of(tools, ctx)
    ctx.kernel_op(len(ts))
    _set_part(ctx, p.pid, p.shape().common(ts).removeSplitter())
    return p


@builtin("new_part", 1, 2, ctx=True)
def _new_part(ctx, solid, name=None):
    if not isinstance(solid, Solid):
        raise ArgError("needs a solid (from box, cylinder, extrude, ...), got %s" % type_name(solid))
    sh = _solids_check(solid.shape)
    pid = "%s.%d" % (ctx.fid, ctx.part_n)
    ctx.part_n += 1
    if len(sh.Solids) == 1:
        sh = sh.Solids[0]
    ctx.studio.add_part(pid, sh)
    if name is not None:
        nm = as_text(name).strip()[:80]
        if nm:
            ctx.studio.part_default_names[pid] = nm
    ctx.changed.append(pid)
    return PartH(pid, ctx)


@builtin("delete_part", 1, ctx=True)
def _delete_part(ctx, part):
    p = _part_arg(part)
    ctx.studio.remove_part(p.pid)
    return None


def _edges_by_part(edges, ctx):
    lst = edges if isinstance(edges, list) else [edges]
    if not lst:
        raise ArgError("no edges given")
    out = {}
    for e in lst:
        if isinstance(e, FaceH):
            for x in e.face.Edges:
                out.setdefault(e.pid, []).append(x)
        elif isinstance(e, EdgeH):
            if not e.pid:
                raise ArgError("those edges belong to a solid that isn't a part yet")
            out.setdefault(e.pid, []).append(e.edge)
        else:
            raise ArgError("needs edges (or faces), got %s" % type_name(e))
    return out


@builtin("fillet", 2, ctx=True)
def _fillet(ctx, edges, r):
    r = _pos(r, "radius")
    for pid, es in _edges_by_part(edges, ctx).items():
        sh = PartH(pid, ctx).shape()
        ctx.kernel_op(len(es))
        _set_part(ctx, pid, sh.makeFillet(r, _match(sh, es)))
    return None


@builtin("chamfer", 2, ctx=True)
def _chamfer(ctx, edges, d):
    d = _pos(d, "distance")
    for pid, es in _edges_by_part(edges, ctx).items():
        sh = PartH(pid, ctx).shape()
        ctx.kernel_op(len(es))
        _set_part(ctx, pid, sh.makeChamfer(d, _match(sh, es)))
    return None


def _match(shape, edges):
    out = []
    for e in edges:
        for x in shape.Edges:
            if x.isSame(e):
                out.append(x)
                break
        else:
            raise ArgError("an edge is no longer on its part (did an earlier step change it?)")
    return out


@builtin("shell", 3, ctx=True)
def _shell(ctx, part, faces, t):
    p = _part_arg(part)
    t = _pos(t, "thickness")
    fl = faces if isinstance(faces, list) else [faces]
    sh = p.shape()
    rm = []
    for f in fl:
        if not isinstance(f, FaceH):
            raise ArgError("needs faces to remove, got %s" % type_name(f))
        for x in sh.Faces:
            if x.isSame(f.face):
                rm.append(x)
                break
    ctx.kernel_op(3)
    _set_part(ctx, p.pid, sh.makeThickness(rm, -t, 1e-3))
    return p


# Builtins are frozen after this point: scripts can't add to or change them.
BUILTIN_NAMES = frozenset(BUILTINS)


# ================================================================ running a feature
def find_feature(prog, label):
    for f in prog["features"]:
        if f["label"] == label:
            return f
    if len(prog["features"]) == 1 and not label:
        return prog["features"][0]
    return None


def param_value(p, raw, ctx, studio):
    t = p["type"]
    label = p["label"]
    if t in SELECTION_TYPES:
        empty = raw is None or raw == [] or raw == ""
        if empty:
            if p.get("optional"):
                return [] if t.endswith("s") else None
            raise _Fail("Select %s" % label, 0)
        try:
            return selection_value(t, raw, ctx, studio)
        except _Fail:
            raise
        except Exception as e:
            raise _Fail("%s: %s" % (label, clean_msg(e)), 0)
    if raw is None:
        raw = p.get("default")
    if t in ("length", "angle", "number", "integer"):
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            try:
                raw = float(raw)
            except (TypeError, ValueError):
                raise _Fail("%s must be a number" % label, 0)
        if not math.isfinite(raw):
            raise _Fail("%s must be a finite number" % label, 0)
        if "min" in p and raw < p["min"] - 1e-9:
            raise _Fail("%s must be at least %s" % (label, fmt_num(p["min"])), 0)
        if "max" in p and raw > p["max"] + 1e-9:
            raise _Fail("%s must be at most %s" % (label, fmt_num(p["max"])), 0)
        if t == "length":
            return Q(raw, (1, 0))
        if t == "angle":
            return Q(math.radians(raw), (0, 1))
        if t == "integer":
            if abs(raw - round(raw)) > 1e-9:
                raise _Fail("%s must be a whole number" % label, 0)
            return int(round(raw))
        return float(raw)
    if t == "boolean":
        return bool(raw)
    if t == "choice":
        if raw not in p["options"]:
            raw = p["options"][0]
        return raw
    if t == "text":
        return str(raw)[:LIMITS["text"]]
    raise _Fail("Unknown parameter type %s" % t, 0)


def selection_value(t, raw, ctx, st):
    refs = raw if isinstance(raw, list) else [raw]
    many = t.endswith("s")
    if t in ("face", "faces"):
        out = []
        for r in refs:
            if not isinstance(r, dict) or r.get("kind") != "face":
                raise _Fail("Select faces", 0)
            out.append(FaceH(st.resolve_face(r), r.get("part"), ctx))
        return out if many else out[0]
    if t in ("edge", "edges"):
        out = []
        for r in refs:
            if not isinstance(r, dict) or r.get("kind") not in ("edge", "face"):
                raise _Fail("Select edges", 0)
            for pid, es in st.resolve_edges([r]).items():
                out += [EdgeH(e, pid, ctx) for e in es]
        return out if many else out[0]
    if t in ("part", "parts"):
        pids = st.resolve_parts(refs)
        if not pids:
            raise _Fail("Select parts", 0)
        out = [PartH(p, ctx) for p in pids]
        return out if many else out[0]
    if t in ("region", "regions"):
        out = []
        for r in refs:
            if not isinstance(r, dict):
                raise _Fail("Select sketch regions", 0)
            if r.get("kind") == "face":
                face = st.resolve_face(r)
                out.append(RegionH(face, _face_normal(face).fc()))
            else:
                face, n = st.resolve_region(r)
                out.append(RegionH(face, n))
        return out if many else out[0]
    if t == "plane":
        r = refs[0]
        return frame_of_tuple(st.resolve_frame(r))
    if t == "axis":
        o, d = st.resolve_direction(refs[0])
        return AxisV(vec_of(o), vec_of(d))
    raise _Fail("Unknown selection type", 0)


def run_feature(studio, f, limits=None):
    """Run a custom feature on a studio (engine/regen.Studio). f = {id, code, fn, p_<key>: value ...}.

    Returns {"log": [...], "warnings": [...], "changed": [part ids], "steps", "seconds"}.
    Raises ScriptError (code problems, with a line) or _Fail-derived FeatureFailed (fail()/check/bad inputs)."""
    prog = compile_source(f.get("code") or "")
    feat = find_feature(prog, f.get("fn") or "")
    if feat is None:
        raise FeatureFailed("This file has no feature called \"%s\"" % (f.get("fn") or ""))
    ctx = Ctx(studio, f, limits)
    try:
        env = {}
        for p in feat["params"]:
            env[p["key"]] = param_value(p, f.get("p_" + p["key"]), ctx, studio)
        it = Interp(prog, ctx)
        try:
            it.run_block(feat["build"], env)
        except _Return:
            pass
        except _StepStop:
            pass
        except (_Break, _Continue):
            raise ScriptError("break/continue outside a loop", it.line)
        except RecursionError:
            raise ScriptError("Too deeply nested", it.line)
    except _Fail as e:
        msg = e.msg
        raise FeatureFailed(msg, e.line or 0, ctx)
    except ScriptError as e:
        e.ctx = ctx
        raise
    return {"log": ctx.log, "build_steps": ctx.build_steps, "warnings": ctx.warnings, "changed": ctx.changed, "steps": ctx.steps,
            "seconds": round(time.time() - ctx.t0, 3)}


class FeatureFailed(Exception):
    def __init__(self, msg, line=0, ctx=None):
        Exception.__init__(self, msg)
        self.msg, self.line, self.ctx = msg, line, ctx

    def __str__(self):
        return self.msg


def run_script_only(src, label, values=None, limits=None):
    """Run a feature without a studio (no selections): for tests of the language itself."""

    class _Studio:
        parts, part_order, part_default_names = {}, [], {}

        def add_part(self, pid, shape):
            self.parts[pid] = shape
            self.part_order.append(pid)

        def set_part_result(self, pid, shape):
            self.parts[pid] = shape

        def remove_part(self, pid):
            self.parts.pop(pid, None)

    st = _Studio()
    st.parts, st.part_order, st.part_default_names = {}, [], {}
    f = {"id": "T", "code": src, "fn": label}
    for k, v in (values or {}).items():
        f["p_" + k] = v
    out = run_feature(st, f, limits)
    out["parts"] = {pid: st.parts[pid] for pid in st.part_order if pid in st.parts}
    return out
