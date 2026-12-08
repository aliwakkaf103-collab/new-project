import io

import pytest

from app.analyst import DataAnalyst, is_tabular, wrap
from app.docs import DocReader
from tests.test_extras import R

CSV = b"item,qty,price\na,2,10\nb,3,20\nc,1,5\n"


class LocalRunner:
    """Runs the generated code for real with local pandas (stands in for the E2B sandbox in tests only)."""

    def __init__(self):
        self.calls = 0

    async def run(self, filename, data, code):
        import contextlib

        import pandas  # noqa: F401
        self.calls += 1
        code = code.replace("/home/user/data_file", "/tmp/_analyst_test.csv")
        open("/tmp/_analyst_test.csv", "wb").write(data)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                exec(code, {})  # noqa: S102  test double only
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        return True, buf.getvalue()


class Rt(R):
    def __init__(self, codes):
        super().__init__("المجموع 85")
        self.codes = list(codes)

    async def complete(self, msgs, kind="fast", **k):
        if "محلل بيانات" in msgs[0]["content"]:
            self.users.append(msgs[-1]["content"])
            return type("T", (), {"text": self.codes.pop(0), "provider": "p"})()
        return await R.complete(self, msgs, kind, **k)


def test_is_tabular_and_loader():
    assert is_tabular("a.CSV") and is_tabular("b.xlsx") and not is_tabular("c.pdf")
    assert "read_excel" in wrap("x.xlsx", "") and "read_csv" in wrap("x.csv", "")


async def test_real_pandas_computes_the_number_and_the_model_only_explains_it():
    pytest.importorskip("pandas")
    r = Rt(["print('total', (df.qty*df.price).sum())"])
    out = await DataAnalyst(r, LocalRunner()).analyze(CSV, "s.csv", "كم المجموع؟")
    assert "المجموع 85" in out and "كود فعلي" in out
    assert "total 85" in r.users[-1] or any("total 85" in u for u in r.users)  # the explainer saw the REAL printed number


async def test_one_repair_round_then_graceful_failure():
    pytest.importorskip("pandas")
    run = LocalRunner()
    r = Rt(["print(df.nope.sum())", "print(df.qty.sum())"])
    assert "المجموع 85" in await DataAnalyst(r, run).analyze(CSV, "s.csv", "كم الكمية؟")
    r2 = Rt(["print(df.nope)", "print(df.nope2)"])
    out = await DataAnalyst(r2, LocalRunner()).analyze(CSV, "s.csv", "؟")
    assert "مرتين" in out  # warm failure, never an exception or a made-up number


async def test_dangerous_generated_code_never_reaches_the_runner():
    pytest.importorskip("bandit")
    pytest.importorskip("pandas")
    run = LocalRunner()
    bad = "import subprocess,sys\nsubprocess.call(sys.argv[0], shell=True)"
    out = await DataAnalyst(Rt([bad, bad]), run).analyze(CSV, "s.csv", "x")
    assert run.calls == 1 and "مرتين" in out  # only the profiling call ran


async def test_oversize_and_docreader_routes_tables_but_not_pdfs():
    big = await DataAnalyst(R(), LocalRunner()).analyze(b"x" * (16 * 1024 * 1024), "s.csv", "x")
    assert "15 ميغا" in big

    class A:
        async def analyze(self, data, filename, q):
            return "ANALYZED"
    async def native(*a):
        return "NATIVE"
    d = DocReader(R(), analyst=A(), native_fn=native)
    assert await d.read(CSV, "s.csv", None, "q") == "ANALYZED"
    assert await d.read(b"%PDF", "s.pdf", "application/pdf", "q") == "NATIVE"
