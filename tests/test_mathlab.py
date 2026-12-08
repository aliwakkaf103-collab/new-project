import asyncio

from app.mathlab import MathLabSkill, _prep

S = MathLabSkill()


def go(text):
    return asyncio.run(S.try_handle(1, text))


def test_calc_and_arabic_digits_and_symbols():
    assert go("احسب 2+3*4") == "2+3*4 = 14"
    assert "14" in go("احسب ٢+٣×٤")
    assert "0.5" in go("احسب 1÷2")
    assert go("احسب 2+3*x").startswith("«")  # symbols: guided to solve/diff


def test_solve_diff_int_factor_simplify_sqrt():
    assert "x = [-2, 2]" in go("حل x^2-4=0")
    assert "3*x^2 + 2" in go("اشتق x^3+2x")
    assert "-cos(x)" in go("كامل sin(x)")
    assert "(x - 3)*(x - 2)" in go("حلل x^2-5x+6")
    assert "2*x + 1" in go("بسط (x+1)^2-x^2")
    assert "جذر 16 = 4" in go("جذر 16")
    assert "x" in go("حل س^2=9") and "3" in go("حل س^2=9")  # Arabic variable س


def test_not_math_or_unsafe_or_broken_passes_or_warm():
    assert go("شو أخبار الطقس اليوم") is None
    assert go("حل مشكلتي مع رفيقي") is None  # letters not in whitelist -> model
    assert _prep("__import__('os')") is None
    assert _prep("x.__class__") is None
    assert go("اشتق x^^2") and "ما قدرت أفهم" in go("اشتق x^^2")
    assert "طويلة كتير" in go("احسب " + "1+" * 200 + "1")


def test_prep_rejects_unknown_names():
    assert _prep("sin(x)+1") == "sin(x)+1"
    assert _prep("open('f')") is None
    assert _prep("") is None
