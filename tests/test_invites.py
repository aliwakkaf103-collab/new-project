import pytest

from app.invites import CONSENT, InviteFlow, InviteSkill, InviteStore


class Allow:
    def __init__(self):
        self.ids, self.admins = set(), {1}

    def add(self, uid):
        self.ids.add(uid)
        return True


class Clock:
    t = 1_000_000.0

    def __call__(self):
        return self.t


def mk():
    c = Clock()
    st = InviteStore(":memory:", clock=c)
    al = Allow()
    return st, InviteFlow(st, al, clock=c), al, c


async def test_only_owner_can_make_invites_and_code_is_not_stored_in_clear():
    st, _, _, _ = mk()
    sk = InviteSkill(st, lambda c: c == 1)
    assert "هالأمر للمالك" in await sk.try_handle(2, "سوي دعوة")
    out = await sk.try_handle(1, "سوي دعوة")
    code = out.split("KR-")[1][:10]
    assert len(code) == 10
    rows = st.db.execute("SELECT code_hash FROM invites").fetchall()
    assert len(rows) == 1 and code not in rows[0][0]
    assert await sk.try_handle(1, "كيف الطقس") is None
    assert await sk.try_handle(1, "سوي دعوة لجارتي اللي بتحب الطبخ كتير وبدها تجرب") is None


def test_full_flow_code_consent_agree_adds_user_once():
    st, flow, al, _ = mk()
    code = st.create()
    assert flow.handle(7, "مرحبا") is None  # stranger: silent
    assert flow.handle(7, f"/start {code}") == CONSENT
    assert 7 not in al.ids
    assert "موافق" in flow.handle(7, "شو هاد؟")  # must answer the consent question
    assert "أهلا" in flow.handle(7, "موافق") and 7 in al.ids
    assert st.consented(7)
    assert "مو صحيح" in flow.handle(8, code)  # one-time: used
    assert 8 not in al.ids


def test_decline_and_english_agree():
    st, flow, al, _ = mk()
    code = st.create()
    flow.handle(7, code)
    assert "لغيت" in flow.handle(7, "لا") and 7 not in al.ids
    flow.handle(7, code)  # still unused: can start again
    assert "Welcome" in flow.handle(7, "I agree") and 7 in al.ids


def test_expired_wrong_and_rate_limited():
    st, flow, al, c = mk()
    code = st.create()
    c.t += 49 * 3600
    assert "مو صحيح" in flow.handle(7, code)
    for _ in range(4):
        assert flow.handle(9, "KR-AAAAAAAAAA")
    assert flow.handle(9, "KR-AAAAAAAAAA") is not None  # 5th still answered
    assert flow.handle(9, "KR-AAAAAAAAAA") is None  # then silence
    assert flow.handle(9, st.create()) is None  # even a good code, until the hour passes
    c.t += 3601
    assert flow.handle(9, st.create()) == CONSENT


def test_pending_consent_times_out_and_start_line_is_throttled():
    st, flow, al, c = mk()
    code = st.create()
    flow.handle(7, code)
    c.t += 16 * 60
    assert flow.handle(7, "موافق") is None and 7 not in al.ids
    assert "خاص" in flow.handle(5, "/start")
    assert flow.handle(5, "/start") is None


@pytest.mark.parametrize("t", ["مرحبا", "شو الأخبار", "KR-123", "KR-short", ""])
def test_strangers_get_nothing(t):
    _, flow, al, _ = mk()
    assert flow.handle(5, t) is None and 5 not in al.ids
