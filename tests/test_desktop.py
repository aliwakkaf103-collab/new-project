import asyncio

from app.desktop import DesktopSkill, DeviceStore


def mk(tmp_path, chat=1):
    st = DeviceStore(str(tmp_path / "d.db"))
    sk = DesktopSkill(st)
    did = st.pair(st.new_pair_code(chat, 0.0), "لابتوب علي", "t" * 20, ["/home/ali/projects"],
                  {"نسخة احتياطية": ["rsync", "-a"], "تنظيف": ["clean.py"]}, 1.0)
    return st, sk, did


def test_pair_flow_and_expiry(tmp_path):
    st = DeviceStore(str(tmp_path / "d.db"))
    code = st.new_pair_code(1, 0.0)
    assert st.pair(code, "pc", "t" * 20, [], {}, 1.0)  # within TTL
    assert st.pair(code, "pc2", "t" * 20, [], {}, 2.0) is None  # one-time
    code2 = st.new_pair_code(2, 0.0)
    assert st.pair(code2, "late", "t" * 20, [], {}, 700.0) is None  # expired
    st2, sk, did = mk(tmp_path)
    assert st2.auth(did, "t" * 20) and not st2.auth(did, "wrong" * 5)
    names = [d["name"] for d in st2.devices(1)]
    assert "لابتوب علي" in names and "pc" in names and st2.devices(2) == []  # per user


def test_pair_command_lists_and_approve_then_queue(tmp_path):
    st, sk, did = mk(tmp_path)
    out = asyncio.run(sk.try_handle(1, "اربط الكمبيوتر"))
    assert "كود الربط" in out and "10 دقائق" in out
    out = asyncio.run(sk.try_handle(1, "الأجهزة"))
    assert "لابتوب علي" in out and "نسخة احتياطية" in out
    out = asyncio.run(sk.try_handle(1, "شغّل نسخة احتياطية على لابتوب علي"))
    assert "بدك أنفّذ" in out and "اي" in out
    assert st.next_job(did) is None  # nothing queued before the yes
    out = asyncio.run(sk.try_handle(1, "اي"))
    assert "مهمة" in out
    job = st.next_job(did)
    assert job["script"] == "نسخة احتياطية" and st.next_job(did) is None
    st.finish(did, job["id"], True, "done 12 files")
    out = asyncio.run(sk.try_handle(1, "نتائج الأجهزة"))
    assert "خلص" in out and "done 12 files" in out


def test_no_means_nothing_queued_and_unknown_script_or_device(tmp_path):
    st, sk, did = mk(tmp_path)
    asyncio.run(sk.try_handle(1, "شغّل تنظيف على لابتوب علي"))
    assert "لغيتها" in asyncio.run(sk.try_handle(1, "لا"))
    assert st.next_job(did) is None
    assert "ما في سكربت" in asyncio.run(sk.try_handle(1, "شغّل اختراق على لابتوب علي"))
    assert "ما لقيت جهاز" in asyncio.run(sk.try_handle(1, "شغّل تنظيف على جهاز غريب"))
    assert asyncio.run(sk.try_handle(1, "شو الطقس")) is None
    assert "ما في أجهزة" in asyncio.run(DesktopSkill(st).try_handle(2, "الأجهزة"))  # other user


def test_client_args_stay_inside_allowed_folders():
    import sys
    sys.path.insert(0, "clients")
    import desktop_agent as da
    folders = ["/home/ali/projects"]
    assert da.args_safe(["-a", "/home/ali/projects/x"], folders)
    assert not da.args_safe(["/etc/passwd"], folders)
    assert not da.args_safe(["/home/ali/projects/../secret"], folders)
    assert da.args_safe([], folders)


def test_pairing_never_grabs_account_connect_phrases(tmp_path):
    """Live bug 2:37: «اربط التقويم» returned the desktop pairing text. Device words only."""
    _st, sk, _did = mk(tmp_path)
    for phrase in ("اربط التقويم", "اربط تقويمي", "اربط لي التقويم", "اربط الايميل", "اربط درايف", "اربط جوجل كالندر"):
        assert asyncio.run(sk.try_handle(1, phrase)) is None, phrase
    for phrase in ("اربط الكمبيوتر", "اربط جهازي", "اربط اللابتوب", "اربط الديسكتوب"):
        out = asyncio.run(sk.try_handle(1, phrase))
        assert out and "كود الربط" in out, phrase
