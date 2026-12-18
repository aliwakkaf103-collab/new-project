# Rex V1 — isolated local foundation

This directory is a new, reversible V1-A prototype. It does **not** replace or modify the existing Korona application in `app/` and `bots/`.

## What is implemented

- Arabic RTL responsive web UI and an installable PWA shell with static-only offline caching.
- Local accounts with PBKDF2 password hashes, random HTTP-only session cookies, hashed session tokens, expiry, and CSRF checks for mutations.
- Per-user memory create/correct/delete/list/search, with source and confidence metadata.
- Per-user tasks with idempotent creation keys, list/priority metadata, manual/priority/due ordering, and exact overdue filters. Occurrence-scoped complete, reschedule, and cancel operations preserve recurring series and notification deduplication; before/after history supports conflict-checked undo, including deletion undo. A local seven-day follow-up view reports persisted overdue tasks and reminders without inventing promises.
- Deterministic Arabic/Arabizi relative-time reminders. Due reminders are claimed atomically and create durable, per-occurrence in-app notifications; retries and database reopen do not duplicate them. `none`, elapsed-minute `interval`, and local-calendar `daily`/`weekly` recurrence rules are supported; daily/weekly tasks retain a naive local anchor across DST, while fixed intervals retain elapsed-time semantics. Additional overdue occurrences remain queued for subsequent claims rather than being silently skipped. Bounded snooze options retain original due time and history. Per-user quiet hours defer due tasks and snoozed notifications until the next local window end, with deterministic DST gap/fold handling for the quiet window. Delivery is **local only**.
- Text, Markdown, CSV, and JSON file records returned as inert JSON data, with deterministic local analysis, Arabic previews, CSV formula-injection warnings, and explicit rejection of archives, binary content, NUL bytes, and unsupported PDF/office/binary types.
- Local-only search across the current user's memory, tasks, and file names. Web search is disabled.
- Synthetic read-only Calendar/Gmail/Drive fixtures with complete, partial, rate-limited, and unavailable states, plus an honest briefing that names missing sources and never invents failed data.
- Persistent long tasks with pause/resume/cancel, startup interruption recovery, and an atomic step ledger that prevents duplicate local effects after retries or restore.
- Approval cards with canonical payload fingerprints, 15-minute expiry, single-use consumption, payload-change invalidation, and expiry handling.
- Per-user hash-chained audit events and an export/restore round trip for memory, tasks, occurrence ledgers, task/undo history, long tasks, notifications, snooze history, notification preferences, and approvals. Restore remaps IDs and ownership safely and never touches another user's rows. Backups remain open JSON, not encrypted containers.

## Run locally

From the repository root:

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
REX_DATA_DIR=data/rex .venv/bin/uvicorn rex.app:get_app --factory --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000/` for a local run, or use the platform preview when the process is started through Arena. The server binds to `0.0.0.0`; browser code uses same-origin relative URLs.

`REX_DATA_DIR` is a directory. SQLite creates `rex.db` inside it. The current schema is v6; existing v4/v5 task rows are migrated in place, with one-time rows normalized to `none`, older recurring rows retained as fixed `interval` rules, and additive metadata/occurrence/history tables backfilled. The existing `.gitignore` excludes `data/`; do not commit databases, exports, cookies, or real user content.

## Test

```sh
.venv/bin/pytest -q tests/test_rex_store.py tests/test_rex_service.py tests/test_rex_integrations.py tests/test_rex_long_tasks.py tests/test_rex_documents.py tests/test_rex_notifications.py tests/test_rex_scheduling.py tests/test_rex_recurrence.py tests/test_rex_api.py tests/test_rex_lifecycle.py tests/test_rex_lifecycle_api.py
.venv/bin/ruff check rex tests/test_rex_store.py tests/test_rex_service.py tests/test_rex_integrations.py tests/test_rex_long_tasks.py tests/test_rex_documents.py tests/test_rex_notifications.py tests/test_rex_scheduling.py tests/test_rex_recurrence.py tests/test_rex_api.py tests/test_rex_lifecycle.py tests/test_rex_lifecycle_api.py
node --check rex/static/app.js
node --check rex/static/sw.js
```

## Honest V1 boundary

This is a **local foundation**, not a claim of complete V1-A, V1-B, or V1-C readiness. In particular, it does not provide or claim:

- a live free model, live web search, live voice, or a real provider integration;
- PDF/office/binary parsing or execution of uploaded code; long-task steps are inert text simulations, not code execution;
- real OAuth, Telegram, payment, booking, publishing, or external approval submission;
- external notification channels, production-grade notification frequency caps, or live calendar/follow-up synchronization;
- ambiguous natural-language task-title resolution, L2 confirmation for deleting tasks with history, or conversation-promise tracking;
- production-grade identity proofing, a completed WCAG audit, or a public-launch gate;
- monitoring, rollback, domain migration, or tester measurement.

The UI labels the mode `local_mock` and `live: false`. No network client is included in this package, so external egress is disabled by design. All acceptance tests use synthetic identities and data.

## Main API routes

- `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/me`
- `GET|POST /api/memories`, `PATCH|DELETE /api/memories/{key}`
- `GET|POST /api/tasks`, `PATCH|DELETE /api/tasks/{id}` (task payloads support `recurrence=none|interval|daily|weekly`, IANA `timezone`, list/priority metadata, idempotency keys, and the persisted local `recurrence_anchor`; list queries support `list_name`, `sort`, and `overdue`)
- `GET /api/tasks/{id}/occurrences`, `POST /api/tasks/{id}/occurrences/{occurrence_key}/complete|reschedule|cancel`, `POST /api/tasks/{id}/undo`, `GET /api/follow-up?days=7`
- `POST /api/chat`, `POST /api/reminders/parse`, `POST /api/reminders/claim`
- `GET /api/notifications`, `POST /api/notifications/{id}/snooze|read` (snooze choices: 5, 15, 30, 60 minutes)
- `GET|POST /api/notification-preferences` (IANA timezone and local quiet start/end; deferral is reported with `deliver_at`)
- `GET|POST /api/long-tasks`, `GET /api/long-tasks/{id}`, `POST /api/long-tasks/{id}/start|resume|pause|cancel|advance`
- `GET /api/integrations`, `GET /api/integrations/{provider}?scenario=...`, `POST /api/briefing`
- `GET|POST /api/approvals`, `POST /api/approvals/{id}/approve`, `POST /api/approvals/{id}/execute`
- `GET /api/audit`, `GET /api/export`, `POST /api/restore`
- `GET|POST /api/files`, `GET|DELETE /api/files/{id}`, `POST /api/files/{id}/analyse`, `GET /api/search?q=...`

State-changing API calls require the `X-Rex-CSRF` header returned by login/signup/`GET /api/me`.
