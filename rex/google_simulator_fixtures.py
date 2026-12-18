"""Deterministic synthetic rows for the isolated Google read simulator."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TENANTS = ("tenant-a", "tenant-b")
FIXTURE_VERSION = "google-sim-v1"
TEST_NOW = "2026-12-18T09:00:00+00:00"


@dataclass(frozen=True)
class Row:
    tenant: str
    fields: dict[str, Any]
    shared: bool = False
    visible: bool = True


def fixtures(tenant: str, seed: int) -> dict[str, list[Row]]:
    """Created afresh on reset; no loading or overriding fixture data from outside."""
    if tenant not in TENANTS:
        raise ValueError("unknown synthetic fixture tenant")
    a = tenant == "tenant-a"
    suffix = f"{seed:03d}"

    def row(identity: str, *, shared: bool = False, visible: bool = True, **fields: Any) -> Row:
        return Row(tenant, {"id": identity, **fields}, shared, visible)

    def mail(index: int, subject: str, received_at: str, *, visible: bool = True) -> Row:
        return row(
            f"msg-{index}", visible=visible, thread_id="thread-1" if index in (1, 4) else "thread-2",
            subject=subject, sender_name="مرسل اختباري", sender=f"fixture-{suffix}@example.invalid",
            received_at=received_at, labels=("INBOX", "UNREAD") if index in (1, 3) else ("INBOX",),
            unread=index in (1, 3), body="PAYLOAD-CANARY: محتوى مصطنع لا يُقرأ",
            attachments=("attachment-canary.zip",), raw_mime="RAW-CANARY",
        )

    calendars = [row("work", name="دوام" if a else "تقويم المستأجر ب", timezone="Asia/Damascus")]
    events = [row(
        "evt-1", calendar_id="work", title="منراجع العرض بكرا؟" if a else "حدث تجريبي مختلف",
        start="2026-12-18T14:00:00+03:00", end="2026-12-18T15:00:00+03:00",
        low="2026-12-18T11:00:00+00:00", high="2026-12-18T12:00:00+00:00",
        timezone="Asia/Damascus", all_day=False, time_kind="zoned", status="confirmed",
        description="DESCRIPTION-CANARY", attendees=("fixture-guest@example.invalid",),
    )]
    files = [row(
        "file-1", name="شو ضل علينا؟.txt" if a else "ملف المستأجر ب.txt", mime_type="text/plain",
        size=831, owner="مالك اختباري", parent_id=None, shared=False,
        modified_at="2026-12-18T01:00:00+00:00", content="FILE-CONTENT-CANARY",
    )]
    messages: list[Row] = []  # Tenant B has a genuinely empty mailbox.
    if a:
        messages.extend((
            mail(1, "بكرا منراجع العرض؟", "2026-12-18T01:00:00+00:00"),
            mail(2, f"فاتورة تجريبية {suffix} | Demo", "2026-12-18T02:00:00+00:00"),
            mail(3, "تنبيه تجريبي \u202e | عربية وArabizi", "2026-12-18T03:00:00+00:00"),
            mail(4, "عنصر مخفي من نفس المحادثة", "2026-12-18T04:00:00+00:00", visible=False),
        ))
        calendars.extend((
            row("family", name="أهل البيت", timezone="Asia/Damascus"),
            row("shared", shared=True, name="تقويم مشترك تجريبي", timezone="Europe/Berlin"),
            row("private", visible=False, name="تقويم غير مرئي", timezone="Asia/Damascus"),
        ))
        events.extend((
            row("evt-moved", calendar_id="work", title="جلسة السلسلة المؤجّلة",
                start="2026-12-19T15:00:00+03:00", end="2026-12-19T16:00:00+03:00",
                low="2026-12-19T12:00:00+00:00", high="2026-12-19T13:00:00+00:00",
                timezone="Asia/Damascus", all_day=False, time_kind="zoned", status="confirmed",
                series_id="series-1", occurrence_id="occurrence-1", recurrence="weekly"),
            row("evt-cancelled", calendar_id="work", title="موعد ملغى",
                start="2026-12-20T15:00:00+03:00", end="2026-12-20T16:00:00+03:00",
                low="2026-12-20T12:00:00+00:00", high="2026-12-20T13:00:00+00:00",
                timezone="Asia/Damascus", all_day=False, time_kind="zoned", status="cancelled",
                series_id="series-1", occurrence_id="occurrence-2", recurrence="weekly"),
            row("evt-all-day", calendar_id="family", title="يوم كامل تجريبي",
                start="2026-12-18", end="2026-12-19", low="2026-12-17T21:00:00+00:00",
                high="2026-12-18T21:00:00+00:00", timezone="Asia/Damascus", all_day=True,
                time_kind="date", status="confirmed"),
            row("evt-floating", calendar_id="family", title="مرق عالبيت بعد الاجتماع",
                start="2026-12-19T10:00:00", end="2026-12-19T11:00:00",
                low="2026-12-18T20:00:00+00:00", high="2026-12-20T00:00:00+00:00",
                timezone=None, all_day=False, time_kind="floating", status="tentative"),
            row("evt-ambiguous", calendar_id="shared", title="ساعة برلين الملتبسة",
                start="2026-10-25T02:30:00", end="2026-10-25T02:45:00",
                low="2026-10-25T00:30:00+00:00", high="2026-10-25T01:45:00+00:00",
                timezone="Europe/Berlin", all_day=False, time_kind="ambiguous", status="confirmed",
                possible_offsets=("+02:00", "+01:00")),
        ))
        files.extend((
            row("folder", name="ملفات الشغل", mime_type="application/vnd.google-apps.folder",
                owner="مالك اختباري", parent_id=None, shared=False, modified_at=TEST_NOW),
            row("drafts", name="مسوّدات", mime_type="application/vnd.google-apps.folder",
                owner="مالك اختباري", parent_id="folder", shared=False, modified_at=TEST_NOW),
            row("file-huge", name="أرشيف تجريبي كبير.zip", mime_type="application/zip", size=10**10,
                owner="مالك اختباري", parent_id="drafts", shared=False, modified_at=TEST_NOW),
            row("file-shared", shared=True, name="مستند مشترك.xlsm",
                mime_type="application/vnd.ms-excel.sheet.macroEnabled.12",
                owner="مالك مشترك وهمي", parent_id=None, modified_at=TEST_NOW,
                size=810, content="FILE-CONTENT-CANARY"),
            row("bulk", name="صفحات التحقق", mime_type="application/vnd.google-apps.folder",
                owner="مالك اختباري", parent_id=None, shared=False, modified_at=TEST_NOW),
            row("file-trash", name="ملف محذوف", mime_type="text/plain", trashed=True,
                parent_id=None, shared=False, modified_at=TEST_NOW),
        ))
    if a:
        files.extend(
            row(f"fixture-{index:02d}", name=f"صفحة اختبار {index:02d}.txt", parent_id="bulk",
                mime_type="text/plain", size=index, owner="مالك اختباري", modified_at=TEST_NOW)
            for index in range(1, 12)
        )
    labels = [row("INBOX", name="الوارد"), row("UNREAD", name="غير مقروء"), row("work", name="شغل")]
    return {"messages": messages, "labels": labels, "calendars": calendars, "events": events, "files": files}
