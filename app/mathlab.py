"""Symbolic math (library catalog batch 8: sympy). «احسب 2+3*4»، «حل x^2-4=0»، «اشتق x^3»، «كامل sin(x)»،
«حلل x^2-5x+6»، «بسط (x+1)^2-x^2»، «جذر 16». Arabic digits and ×/÷ and س/ص are translated first.
Safety: the expression is parsed by sympy ONLY after a token whitelist check - letters are limited to
known names (x y sin cos tan sqrt log ln exp pi e abs asin acos atan) so nothing else can eval; hard
problems get a 5s wall and a warm "طولت علي" instead of hanging the bot."""
from __future__ import annotations

import asyncio
import re

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
ALLOWED_NAMES = {"x", "y", "sin", "cos", "tan", "sqrt", "log", "ln", "exp", "pi", "e", "abs", "asin", "acos", "atan"}
ALLOWED_CHARS = re.compile(r"^[0-9a-zA-Z+\-*/^().=, ]+$")
NAME_RE = re.compile(r"[a-zA-Z]+")
KW_CALC = re.compile(r"^(احسب|احسبي|طلع|قديش|كم يساوي)\s+(.*)")
KW_SOLVE = re.compile(r"^(حل|حلي)\s+(المعادلة |هالمعادلة )?(.*)")
KW_DIFF = re.compile(r"^(اشتق|اشتقي|مشتقة|مشتق)\s+(.*)")
KW_INT = re.compile(r"^(كامل|كاملي|تكامل)\s+(.*)")
KW_FACTOR = re.compile(r"^(حلل|حللي)\s*(.*)")
KW_SIMPLIFY = re.compile(r"^(بسط|بسطي)\s*(.*)")
KW_SQRT = re.compile(r"^جذر\s+(.+)")
TIMEOUT = 5.0


def _prep(expr: str) -> str | None:
    t = expr.strip().translate(AR_DIGITS)
    t = t.replace("×", "*").replace("÷", "/").replace("^", "**").replace("اس", "**").replace(",", ".")
    t = re.sub(r"(?<![a-zA-Z])س(?![a-zA-Z])", "x", t)
    t = re.sub(r"(?<![a-zA-Z])ص(?![a-zA-Z])", "y", t)
    if not t or not ALLOWED_CHARS.match(t):
        return None
    if any(n not in ALLOWED_NAMES for n in NAME_RE.findall(t)):
        return None
    return t


def _fmt(obj) -> str:
    return str(obj).replace("**", "^")


def _run(kind: str, expr: str):
    import sympy as sp
    from sympy.parsing.sympy_parser import (
        implicit_multiplication_application,
        parse_expr,
        standard_transformations,
    )

    def P(s):
        return parse_expr(s, transformations=standard_transformations + (implicit_multiplication_application,), evaluate=True)

    if kind == "sqrt":
        return f"جذر {expr} = {_fmt(sp.sqrt(P(expr)))}"
    if kind == "calc":
        e = P(expr)
        if e.free_symbols:
            return f"«{_fmt(e)}» فيها رموز. إذا بدك حل معادلة قول «حل ...»، وللاشتقاق «اشتق ...»."
        v = sp.nsimplify(e) if not e.is_number else e
        out = _fmt(v)
        f = float(e)
        return f"{expr} = {out}" + ("" if out == f"{f:g}" else f"  (≈ {f:g})")
    if kind == "solve":
        left, _, right = expr.partition("=")
        eq = sp.Eq(P(left.strip()), P(right.strip() or "0"))
        syms = sorted(eq.free_symbols, key=str)
        if not syms:
            return "هاد مو معادلة فيها مجهول. مثال: «حل x^2-4=0»."
        sol = sp.solve(eq, syms[0])
        return f"حل «{_fmt(eq)}»: {_fmt(syms[0])} = {_fmt(sol) if sol else 'ما في حل حقيقي'}"
    if kind in ("diff", "int", "factor", "simplify"):
        e = P(expr)
        sym = sorted(e.free_symbols, key=str) or [sp.Symbol("x")]
        if kind == "diff":
            return f"مشتقة {_fmt(e)} بالنسبة لـ {_fmt(sym[0])}: {_fmt(sp.diff(e, sym[0]))}"
        if kind == "int":
            return f"تكامل {_fmt(e)} بالنسبة لـ {_fmt(sym[0])}: {_fmt(sp.integrate(e, sym[0]))} + C"
        if kind == "factor":
            return f"تحليل {_fmt(e)}: {_fmt(sp.factor(e))}"
        return f"تبسيط {_fmt(e)}: {_fmt(sp.simplify(e))}"
    return None


class MathLabSkill:
    """Keyword math only: anything without a math keyword never reaches sympy."""

    async def try_handle(self, chat_id: int, text: str) -> str | None:
        t = text.strip()
        kind, expr = None, None
        for kw, k in ((KW_FACTOR, "factor"), (KW_SIMPLIFY, "simplify"), (KW_SOLVE, "solve"),
                      (KW_DIFF, "diff"), (KW_INT, "int"), (KW_CALC, "calc")):
            m = kw.match(t)
            if m and m.group(m.lastindex):
                kind, expr = k, m.group(m.lastindex).strip()
                break
        if kind is None:
            m = KW_SQRT.match(t)
            if m:
                kind, expr = "sqrt", m.group(1)
        if kind is None or not expr:
            return None
        prepped = _prep(expr)
        if prepped is None:
            return None  # not a clean math expression: let the model handle the words
        if len(prepped) > 120:
            return "المعادلة طويلة كتير. جربها أقصر أو على جزأين."
        try:
            return await asyncio.wait_for(asyncio.to_thread(_run, kind, prepped), timeout=TIMEOUT)
        except TimeoutError:
            return "طولت علي هالحسبة أكتر من ٥ ثواني. جرب صيغة أبسط، أو قسّمها خطوتين."
        except Exception:
            return f"ما قدرت أفهم «{expr}» كرياضيات. أمثلة بفهمها: «احسب 2+3*4»، «حل x^2-4=0»، «اشتق x^3»، «كامل sin(x)»، «حلل x^2-5x+6»، «جذر 16»."
