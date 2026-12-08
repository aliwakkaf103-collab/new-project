import asyncio

from app.tasker import TaskerSkill, TaskerStore


def mk(tmp_path, chat=1):
    st = TaskerStore(str(tmp_path / "t.db"))
    sk = TaskerSkill(st)
    pid = st.pair(st.new_pair_code(chat, 0.0), "تليفون علي", "t" * 20,
                  {"سكر البيانات": False, "افتح القفل": True}, 1.0)
    return st, sk, pid


def test_pair_and_per_user(tmp_path):
    st, sk, pid = mk(tmp_path)
    assert pid and st.auth(pid, "t" * 20) and not st.auth(pid, "x" * 20)
    assert st.phones(1)[0]["tasks"] == {"سكر البيانات": False, "افتح القفل": True}
    assert st.phones(2) == []
    assert st.pair(st.new_pair_code(1, 0.0), "late", "t" * 20, {}, 700.0) is None


def test_normal_task_queues_directly_and_reports(tmp_path):
    st, sk, pid = mk(tmp_path)
    out = asyncio.run(sk.try_handle(1, "نفّذ سكر البيانات على التليفون"))
    assert "نزلت" in out and "مهمة" in out
    job = st.next_job(pid)
    assert job["task"] == "سكر البيانات" and st.next_job(pid) is None
    st.finish(pid, job["id"], True, "ok")
    assert "خلصت" in asyncio.run(sk.try_handle(1, "نتائج التليفون"))


def test_sensitive_task_waits_for_yes_and_no_cancels(tmp_path):
    st, sk, pid = mk(tmp_path)
    out = asyncio.run(sk.try_handle(1, "نفّذ افتح القفل على التليفون"))
    assert "حساسة" in out and "اي" in out
    assert st.next_job(pid) is None
    assert "لغيتها" in asyncio.run(sk.try_handle(1, "لا"))
    assert st.next_job(pid) is None
    asyncio.run(sk.try_handle(1, "نفّذ افتح القفل على التليفون"))
    assert "مهمة" in asyncio.run(sk.try_handle(1, "اي"))
    assert st.next_job(pid)["task"] == "افتح القفل"


def test_unknown_task_listing_and_non_trigger(tmp_path):
    st, sk, pid = mk(tmp_path)
    assert "ما في مهمة" in asyncio.run(sk.try_handle(1, "نفّذ اختراق على التليفون"))
    out = asyncio.run(sk.try_handle(1, "مهام التليفون"))
    assert "🔒افتح القفل" in out and "سكر البيانات" in out
    assert asyncio.run(sk.try_handle(1, "مرحبا")) is None
    assert "ما في تليفون" in asyncio.run(sk.try_handle(2, "نفّذ سكر البيانات على التليفون"))
