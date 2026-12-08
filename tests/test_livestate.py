from app.operator import Operator


def mk():
    class S:
        def recent(self, n): return []
        def counts_since(self, ts): return 0
        def set_state(self, k, v): pass
        def get_state(self, k, default="0"): return default
    return Operator(None, S(), ".", 1)


def test_system_status_aggregates_and_survives_provider_failure():
    op = mk()
    op.set_live({"الإصدار": lambda: "3.46", "الذاكرة": lambda: (_ for _ in ()).throw(RuntimeError("x"))})
    out = op.command("حالة النظام")
    assert "المشغّل" in out and "الإصدار: 3.46" in out and "الذاكرة: ما توفر (RuntimeError)" in out
    assert mk().command("حالة النظام")  # no providers: still answers


def test_other_commands_untouched():
    op = mk()
    assert "أوقفت المشغّل" in op.command("أوقف المشغّل")
    assert op.command("شو الطقس") is None
