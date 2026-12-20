"""Fictional tests for disabled Rex Telegram wiring seams (wave3-5)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from rex import telegram_wiring as tw  # noqa: E402

NOW = 1_000.0
OWNER = 111
GROUP = -222


def claimed_state(scopes=("private_replies", "group_replies", "external_sends")):
    state = {}
    tw.issue_claim_code(state, "fictional-code", NOW + 60)
    result = tw.claim_owner(
        state, chat_type="private", user_id=OWNER, code="fictional-code", now=NOW
    )
    assert result["ok"]
    state["consent"] = tw.grant_consent("v1", scopes, NOW + 3600)
    return state


def group_update(user_id, update_id=1, **kw):
    return {
        "update_id": update_id, "chat_id": GROUP, "chat_type": "supergroup",
        "user_id": user_id, "mentions_bot": True, **kw,
    }


def test_disabled_and_gate_blocked():
    assert tw.ENABLED is False and tw.CHANNEL_LIVE is False
    verdict = tw.activation_verdict({})
    assert not verdict["ready"] and len(verdict["blockers"]) == 8
    truthy = {k: "yes" for k in tw.ACTIVATION_PREREQUISITES}
    assert not tw.activation_verdict(truthy)["ready"]
    wiring = tw.DisabledTelegramWiring(transport=object())
    assert wiring.readiness()["enabled"] is False
    for call in (wiring.poll_once, wiring.send_message, tw.refuse_activation):
        try:
            call()
        except tw.TelegramDisabledError:
            pass
        else:
            raise AssertionError("live operation must refuse")


def test_no_credential_or_network_surface():
    source = pathlib.Path(tw.__file__).read_text()
    for marker in ("api.telegram.org", "os.environ", "getenv", "import socket",
                   "urllib", "requests", "httpx", "BOT_TOKEN"):
        assert marker not in source, marker


def test_owner_locking():
    state = {}
    tw.issue_claim_code(state, "code-1", NOW + 60)
    assert "code-1" not in str(state)  # hash only
    group = tw.claim_owner(state, chat_type="supergroup", user_id=OWNER,
                           code="code-1", now=NOW)
    assert group["reason"] == "private_chat_only"
    wrong = tw.claim_owner(state, chat_type="private", user_id=OWNER,
                           code="nope", now=NOW)
    assert wrong["reason"] == "claim_code_mismatch"
    assert tw.claim_owner(state, chat_type="private", user_id=OWNER,
                          code="code-1", now=NOW)["ok"]
    again = tw.claim_owner(state, chat_type="private", user_id=999,
                           code="code-1", now=NOW)
    assert again["reason"] == "already_claimed"


def test_consent_scopes_and_revoke_trips_kill():
    state = claimed_state(scopes=("private_replies",))
    update = group_update(OWNER)
    assert tw.decide(update, state, NOW)["reason"] == "consent_scope_missing"
    private = {"update_id": 2, "chat_id": OWNER, "chat_type": "private",
               "user_id": OWNER}
    assert tw.decide(private, state, NOW)["action"] == "allow"
    tw.revoke_consent(state)
    assert state["kill_switch"] is True
    assert tw.decide(private, state, NOW)["reason"] == "kill_switch_on"
    expired = tw.grant_consent("v1", ("private_replies",), NOW - 1)
    assert not tw.consent_allows(expired, "private_replies", NOW)


def test_group_round_cap_and_directed_only():
    state = claimed_state()
    stranger_first = tw.decide(group_update(999, 1), state, NOW)
    assert stranger_first["reason"] == "round_not_opened_by_owner"
    undirected = tw.decide(group_update(OWNER, 2, mentions_bot=False), state, NOW)
    assert undirected["reason"] == "not_directed"
    assert tw.decide(group_update(OWNER, 3), state, NOW)["action"] == "allow"
    tw.record_reply(state, GROUP)
    assert tw.decide(group_update(999, 4), state, NOW)["action"] == "allow"
    tw.record_reply(state, GROUP)
    capped = tw.decide(group_update(999, 5), state, NOW)
    assert capped["reason"] == "round_reply_cap"
    # Owner writing again opens a fresh round.
    assert tw.decide(group_update(OWNER, 6), state, NOW)["action"] == "allow"


def test_dedupe_bot_daily_and_disabled_chat():
    state = claimed_state()
    tw.mark_processed(state, 7)
    assert tw.decide(group_update(OWNER, 7), state, NOW)["reason"] == "duplicate_update"
    bot = tw.decide(group_update(OWNER, 8, from_is_bot=True), state, NOW)
    assert bot["reason"] == "bot_sender"
    state["replies_today"] = {GROUP: tw.MAX_REPLIES_PER_CHAT_PER_DAY}
    assert tw.decide(group_update(OWNER, 9), state, NOW)["reason"] == "daily_cap"
    state["disabled_chats"] = (GROUP,)
    assert tw.decide(group_update(OWNER, 10), state, NOW)["reason"] == "chat_disabled"


def test_kill_switch_precedence_and_reenable():
    state = claimed_state()
    assert tw.auto_trip_check(state, errors_last_hour=5, loop_detected=False)
    assert tw.decide(group_update(OWNER, 1), state, NOW)["reason"] == "kill_switch_on"
    assert tw.reenable(state, user_id=999, reason="x")["reason"] == "owner_only"
    assert tw.reenable(state, user_id=OWNER, reason=" ")["reason"] == "reason_required"
    assert tw.reenable(state, user_id=OWNER, reason="checked")["ok"]


def test_send_card_binding_single_use():
    state = claimed_state()
    card = tw.issue_send_card(chat_id=GROUP, text="مرحبا", purpose="notice",
                              expires_at=NOW + 60, nonce="n1")
    tampered = tw.approve_send(card, state, chat_id=GROUP, text="غيرها",
                               purpose="notice", now=NOW, approved_by=OWNER)
    assert tampered["reason"] == "fingerprint_mismatch"
    stranger = tw.approve_send(card, state, chat_id=GROUP, text="مرحبا",
                               purpose="notice", now=NOW, approved_by=999)
    assert stranger["reason"] == "owner_only"
    ok = tw.approve_send(card, state, chat_id=GROUP, text="مرحبا",
                         purpose="notice", now=NOW, approved_by=OWNER)
    assert ok["ok"]
    reuse = tw.approve_send(card, state, chat_id=GROUP, text="مرحبا",
                            purpose="notice", now=NOW, approved_by=OWNER)
    assert reuse["reason"] == "card_already_used"


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
