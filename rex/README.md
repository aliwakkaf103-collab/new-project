# Rex V1 — isolated local foundation

This directory is a new, reversible V1-A prototype. It does **not** replace or modify the existing Korona application in `app/` and `bots/`.

## What is implemented

- Arabic RTL responsive web UI and an installable PWA shell with static-only offline caching.
- Local accounts with PBKDF2 password hashes, random HTTP-only session cookies, hashed session tokens, expiry, and CSRF checks for mutations.
- Per-user memory create/correct/delete/list/search with source, confidence, category, person, origin, consent, source-turn, and revision provenance. Corrections retain immutable before/after snapshots with conflict-checked undo; linked tasks/notifications/brief registrations become `needs_review`, and deletion preview requires confirmation before local derivative invalidation. Audit events contain IDs rather than raw memory keys or values.
- Opt-in per-user Arabic conversation context, disabled by default, with bounded retention, explicit clear/export controls, tenant isolation, and backup/restore. The deterministic follow-up subset handles Arabic/Arabizi negation and correction of saved memory/goals, ordinal goal actions, and one-question clarification for ambiguous reminders; it is not a general NLP or live-model claim.
- Per-user tasks with idempotent creation keys, list/priority metadata, manual/priority/due ordering, and exact overdue filters. Occurrence-scoped complete, reschedule, and cancel operations preserve recurring series and notification deduplication; before/after history supports conflict-checked undo, including deletion undo. A local seven-day follow-up view reports persisted overdue tasks and reminders and derives deduplicated missed-promise prompts from overdue occurrences without inventing commitments.
- Per-user goals with title, description, optional target time, progress, completion, archiving, deletion, tenant isolation, audit events, and validated backup/restore. Syrian chat commands support «هدفي: …», «شو أهدافي», «أنجز هدف …», «احذف هدف …», and «شو بدك تعمل هلق». A read-only proactive brief combines goals, upcoming/overdue tasks, due reminders, deduplicated missed-promise prompts, resumable long tasks, and recent file metadata without external actions. Owner-scoped acknowledgement suppresses only the local prompt; snooze defers only that prompt for 5, 15, 30, or 60 minutes and never completes/reschedules a task, reads/snoozes its notification, or sends anything. Rescheduling an occurrence invalidates its previous prompt decision, while bounded pages and category-fair brief selection prevent a backlog from starving other prompts. An opt-in local schedule/outbox can claim due briefs with quiet-hour deferral, coalesced missed slots, deduplicated delivery ledgers, and fresh owner-scoped snapshots; it requires an explicit claim and provides no background push.
- Deterministic Arabic/Arabizi relative-time reminders. Due reminders are claimed atomically and create durable, per-occurrence in-app notifications; retries and database reopen do not duplicate them. `none`, elapsed-minute `interval`, and local-calendar `daily`/`weekly` recurrence rules are supported; daily/weekly tasks retain a naive local anchor across DST, while fixed intervals retain elapsed-time semantics. Additional overdue occurrences remain queued for subsequent claims rather than being silently skipped. Bounded snooze options retain original due time and history. Per-user quiet hours defer due tasks and snoozed notifications until the next local window end, with deterministic DST gap/fold handling for the quiet window. Delivery is **local only**.
- Inert TXT, Markdown, CSV, JSON, PDF, DOCX, and XLSX records with deterministic local analysis. Uploads use UTF-8 text or compact/whitespace-wrapped base64, are sniffed by content rather than extension alone, and are limited to 5 MiB raw bytes. ZIP/OLE/gzip/Rar/7z containers, macros, external OOXML relationships, XML entities, active PDF features, and archive-expansion limits are rejected before registration.
- Structural PDF page, DOCX paragraph/table/section, and XLSX sheet/row/column overviews are persisted as bounded metadata without extracted page-text previews. Extraction returns verbatim passages with page, paragraph/table, line, or sheet/cell locators. Formulas remain inert text and are counted, never executed.
- C1 bounded editable creation supports inert UTF-8 text, Markdown, CSV, and JSON up to 1 MiB, with JSON/CSV validation and Arabic content preservation. Optional extracted-text retention requires `confirm: true` when enabled (including creation/conversion), has a bounded seven-day-default TTL (1 second to 365 days), and expiry clears only derived text while preserving the raw source file. Backup/restore recomputes retained text from the validated source.
- C2 deterministic conversion supports the same bounded text formats, with line/row-aware CSV/JSON handling, 1 MiB output limits, Arabic preservation, and explicit rejection of binary or ambiguous conversions. It creates a separate inert file and never calls an external converter or executes document content; semantic preservation is not assessed. Enabling retention on the new output requires the same explicit `confirm: true` control.
- C3 exact document comparison returns bounded cited segment diffs (500-character quotes, at most 200 changes), source hashes, and truncation metadata through an owner-scoped CSRF-protected API. It is not semantic entailment, translation, OCR, or a persistent comparison archive.
- C4 simulation-only document preparation adds local PDF structural evidence, a disabled semantic-search design with built-in synthetic fixtures, and non-executing editable-office conversion contracts. OCR, embeddings/vector indexes, semantic ranking, binary office writers, and external converters remain disabled; existing inert text creation/conversion and exact lexical search are unchanged. See the C4 contract details below.
- Local-only search across the current user's memories, tasks, file names, and file contents, with optional `file_id` scope, owner-only permission labels, verbatim (or bounded verbatim-window) quotes, citations, and Arabic normalization/root variants. There is no separate searchable text index and web search is disabled.
- Deterministic extractive summaries with requested item bounds, source citations, key figures, recommendations, and heuristic numeric-contradiction flags. No model or external service is used.
- Synthetic read-only Calendar/Gmail/Drive fixtures with complete, partial, rate-limited, and unavailable states, plus an honest simulated briefing that names missing sources and never invents failed data. The separate `/api/briefs/proactive` brief uses only local user data and is labeled `local_mock` / `live: false`.
- Owner-scoped local calendar lifecycle (list/read/create/update/cancel/confirmed delete), IANA day/week/agenda queries, buffer-aware conflict reports and non-persisting conflict previews, and unsent invitation drafts. Calendar preparation adds a versioned provider-agnostic sync contract, deterministic canonical event fingerprints, local `zoneinfo` normal/fold/gap and DST-sensitive day-range evidence, and synthetic-fixture dry runs for complete/partial/rate-limited/unavailable scenarios. Matching uses exact sync keys or canonical content only; changed or ambiguous matches require review and missing remote rows never imply deletion. Conflict reports and previews are capped at 100 items with a 500-event scan bound and early termination; `limit`/`conflict_limit`, `partial`, `truncated`, and `total_count_exact` make truncation explicit, and partial totals are `null` rather than guessed. Simulations embed only capped conflicts and include partial reasons. Every dry run is non-persisting and reports `applied: false`, `mutated: false`, `network_used: false`, `live: false`, and `external_action: false`. No OAuth, credential lookup, provider client, real account linking, remote write/delete/send, or live calendar synchronization is enabled; the existing `calendar_events` schema and backup format are unchanged.
- Read-only Google integration preparation: a disabled manifest of proposed Calendar/Gmail/Drive `.readonly` scopes and GET-only operations, with `GET /api/integrations/google/readiness`. It performs no OAuth flow, credential lookup, network request, real account linking, or write/send/delete/publish action; live Google API access remains a separate explicitly approved batch. The surface is deepened with per-service readonly scope manifests (`GET /api/integrations/google/manifests?service=…`: scope, GET-only operation list, blocked operations, `consent: {granted: false, status: not_requested}`, shared and per-service activation blockers, synthetic fixture source), a GET-only operation catalog (`GET /api/integrations/google/operations?service=…&scope=…`) whose `validate_readonly_catalog` gate fails closed at import and per call if any operation is not GET on an allowlisted readonly scope or a non-Google endpoint, scope resolution that rejects anything outside the three `.readonly` allowlist entries (`resolve_readonly_scope`), and synthetic fixture evidence (`GET /api/integrations/google/fixture-evidence`) recording per-service item counts, ids, and deterministic payload hashes from the local fixture factory — proving the only data sources are `synthetic://` fixtures with `real_account_data: false` and `network_used: false`. Unknown services, scopes, and operations are rejected with 422 everywhere.
- Offline integration-factory proof: `create_integration()` constructs only the existing synthetic Calendar/Gmail/Drive adapters, with fail-closed result checks and `GET /api/integrations/factory/{provider}`. Factory proposals use owner-scoped, exact-payload approvals: `POST /api/integrations/factory/proposals` creates a pending proposal, `POST /api/integrations/factory/proposals/{id}/approve` records human approval, and `POST /api/integrations/factory/proposals/{id}/execute` consumes it only after approval. Execution returns only validated synthetic fixture data; it has no HTTP client, credential lookup, OAuth flow, live-provider registry, real account connection, or external action. The integration catalog also describes the synthetic factory entries.
- Disabled channel preparation (Telegram and WhatsApp): `GET /api/channels`, `GET /api/channels/telegram/readiness`, and `GET /api/channels/whatsapp/readiness` expose only inactive policy manifests. No bot token or business credential is read or returned, no send/publish/queue route exists, and network/external delivery remains disabled until separate explicit activation approval. WhatsApp preparation adds a five-template Arabic registry (reminder, approval request, task completion, delivery update, support reply) with validated length-limited bidi-safe variables that reject credential-shaped content (direction marks, zero-width characters, BOM, and C1 controls included) and use the correct «ردّ» opt-out verb, explicit owner- and purpose-bound opt-in/opt-out records whose withdrawal propagation is scoped to the same owner, purpose, and contact label (missing labels fail closed), a modelled 24-hour conversation window that rejects future, infinite, and boolean timestamps beyond a small clock-skew tolerance, and a deterministic delivery simulator whose five states stay separate and whose consent gates check both caller identity and template purpose; all of it is `simulated: true` / `live: false`, consent records are process-local (durable consent storage is an explicit activation blocker), and activation blockers name owner approval, official verification, and the zero-spend cost review. Durable consent preparation adds a store design (`GET /api/channels/whatsapp/consent-design`: `whatsapp_consent` current-state table plus append-only `whatsapp_consent_event` audit, `UNIQUE (owner_user_id, purpose, contact_label)` index, CHECK-allowlisted purpose/surface, invariants requiring owner+purpose+contact on every row, `validate_consent_row` fail-closed row validation — phone-shaped owners and labels, unknown fields, non-boolean opt-ins, and non-finite timestamps all rejected — and a schema v7→v8 migration marked `designed_not_applied` with `implemented: false` and `durable_records_written: 0`), withdrawal propagation evidence (`GET /api/channels/whatsapp/withdrawal-evidence`: five deterministic scenarios — exact triple suppression of the matching synthetic queue entries plus four fail-closed incidents for missing owner, missing purpose, missing contact label, and opted-in records — all `passed`, with `messages_sent: 0` and `durable_records_written: 0`), and a template lifecycle (`GET /api/channels/whatsapp/template-lifecycle`, `POST .../template-lifecycle/transition`: seven states, current states measured by running local `validate_template` over shipped sample variables, `active` unreachable regardless of approval flags, `retired` terminal, every transition a simulated label with `activated: false`). Telegram preparation adds a bot command catalog (`GET /api/channels/telegram/commands`: `/start`, `/stop`, `/help`, `/status`, all `prepared_not_wired` with `sending: false` and `messages_sent: 0`), directed-mention rules (`GET /api/channels/telegram/mentions`: groups respond only to explicit @bot mentions, direct replies to the bot, or `/command@botname`; private chats require per-chat consent; ambient chatter, self-authored messages, and repeats are ignored), a local update-decision simulator (`POST /api/channels/telegram/simulate-updates`) that applies loop-guard, duplicate-guard, consent, and mention gates to a synthetic update stream and returns `would_respond`/`ignored` decision labels with `messages_sent: 0` (a decision is not a send), a consent policy (`granted: false`, `status: not_requested`, `per_chat_opt_in_before_any_response_or_send`, `stored: false`) and activation blockers covering token lookup, the consent flow, and directed-mention/loop evidence — all `live: false`, with no token lookup, no network, and no send route.
- Syrian Arabic voice preparation: bounded, normalized owner-supplied text previews with metadata and explicit `live: false`, `audio_generated: false`, and `external_delivery: false` fields. This generates no audio, clones no voice, reads no TTS credential, and contacts no provider; the readiness manifest states future capabilities (speech-to-text, transcript correction, text fallback, TTS only after approval) and activation blockers (owner approval, free-only zero-spend route, measured ar-SY dialect evidence, retention/deletion policy), so any real voice activation requires separate explicit approval. The boundary is deepened with dedicated `GET /api/voice/syrian/stt-readiness` and `GET /api/voice/syrian/tts-readiness` manifests (no audio input accepted, no engine or credential read, `audio_generated: false`), an owner-bound simulated transcript correction flow (`POST /api/voice/syrian/transcript/simulate` and `/correct` — typed stand-in text only, never presented as recognised speech, stateless and never stored), a typed-text fallback path stated inside the STT manifest pointing at the existing preview route, a transcript retention policy (`GET /api/voice/syrian/retention`: `storage: none`, zero durable copies, sha256-only persistent audit, LONG-B08 still blocking hands-free claims), and a planned-but-never-run ar-SY dialect evidence plan (`measured: false`, thresholds fixed before any run, free-only, results and failures to be recorded in the gap analysis before any dialect claim, VOI-B02). Voice evidence deepens this with a hash-only correction audit trail (`POST /api/voice/syrian/transcript/audit` + `/audit/validate`: append-only entries chained entry-by-entry to a `root_sha256`, contiguous `seq`, allowlisted sources, strict field allowlists — any broken chain, bad digest, or raw-text key rejected with 422), a retention deletion certificate (`POST /api/voice/syrian/retention/proof`: recursive raw-text scan before/after, `text_purged: true`, `durable_copies: 0 → 0`, sha256-only `hashes_retained`, deterministic `certificate_sha256`), and an ar-SY measurement harness (`GET /api/voice/syrian/ar-sy-harness`: 30-item synthetic corpus across the plan's six coverage buckets with script-composition metrics measured, while WER/CER/intelligibility stay `status: not_run`, `engines_used: []`, `engine_quality_measured: false` — no audio, no engines, no credentials, no dialect claim).
- Local specialist helpers: deterministic safety and domain reviews of tool proposals, with mutual veto and explicit cross-review metadata. `GET /api/specialists` and `POST /api/specialists/review` return review verdicts only; service proposal responses retain the specialist and cross-review evidence, and a reviewer failure or inconsistent verdict vetoes rather than passing. These routes do not execute tools, create approvals, mutate user data, or form an autonomous agent loop.
- Persistent long tasks with pause/resume/cancel, startup interruption recovery, and an atomic step ledger that prevents duplicate local effects after retries or restore. Text steps remain explicit simulations; optional allowlisted read-only tools (`memory.search`, `file.search`, `reminder.parse`) can execute in a step with a persisted result and the same transactional ledger.
- An allowlisted local tool console with bounded, owner-scoped read tools and approval-gated local writes (`task.create`, `goal.complete`). Write approvals use canonical payload fingerprints, 15-minute expiry, single-use consumption, payload-change invalidation, and transactional rollback on failure; no shell, network, arbitrary-path, or external tool is available.
- Approval cards with canonical payload fingerprints, 15-minute expiry, single-use consumption, payload-change invalidation, and expiry handling. Existing non-tool cards remain explicit simulations.
- Per-user hash-chained audit events and an export/restore round trip for memory values/provenance, memory correction/deletion history and derivative links, tasks, occurrence ledgers, task/undo history, long tasks and their read-only tool attachments/results, notifications, snooze history, owner-scoped missed-promise prompt state, notification preferences, approvals, goals, opt-in conversation preferences/turns, brief schedule/outbox metadata, and user-owned files. Conversation backups validate roles, content, context, and retention; older backups without conversation preferences restore with history disabled. Brief outbox entries are delivery metadata only, with fresh IDs and validated status/timestamps; no brief snapshots or stale references are restored. Goal backups validate status, progress, target/completion times, and ownership. Tool backups reject non-read-only steps, invalid results, and oversized payloads; file references in tool arguments/results are remapped with restored file IDs. File backups include raw content, encoding, byte size, SHA-256, safety status, and recomputed structural overviews; restore validates them again and remaps IDs without touching another user's rows. Legacy open JSON backups remain restorable with defaults; when `REX_STORAGE_KEY` is configured, normal exports use authenticated AES-256-GCM envelopes and SQLite uses SQLCipher.
- Optional at-rest encryption: a high-entropy 32-byte `REX_STORAGE_KEY` (hex or base64url) enables SQLCipher for new databases and AES-256-GCM for backup envelopes. Keys are read only from the process environment, never accepted from browser requests, logged, or committed. Existing plaintext databases require the documented offline migration; wrong or missing keys fail closed instead of falling back to plaintext.

## Run locally

From the repository root:

```sh
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
REX_DATA_DIR=data/rex .venv/bin/uvicorn rex.app:get_app --factory --host 0.0.0.0 --port 8000
```

Open `http://127.0.0.1:8000/` for a local run, or use the platform preview when the process is started through Arena. The server binds to `0.0.0.0`; browser code uses same-origin relative URLs.

`REX_DATA_DIR` is a directory. SQLite creates `rex.db` inside it. The current schema remains v7; existing v4/v5/v6 rows are migrated in place, with one-time rows normalized to `none`, older recurring rows retained as fixed `interval` rules, and additive metadata/occurrence/history tables backfilled. Memory rows receive default provenance metadata; correction history and derivative tables are additive. The document batch adds an additive `file_metadata` table (including bounded structural overview JSON) and backfills existing text-file rows without rewriting their content or changing the schema version. C1 adds nullable/boolean retention columns for optional derived-text TTL; legacy rows default to retention disabled. The goals batch adds an additive `goals` table with the same backward-compatible v7 migration approach. The local-tools batch adds `long_task_tools` without changing the v7 schema version or altering existing text-step behavior. The conversation batch adds opt-in `conversation_preferences` and bounded `conversation_turns` tables with the same additive v7 approach. The scheduled-brief batch adds `brief_schedules` and a bounded `brief_outbox` delivery ledger without changing the v7 schema version. The missed-promise batch adds the additive `missed_promise_states` table with the same backward-compatible v7 approach; it stores occurrence identity, due-time binding, and local prompt timestamps. Per-owner storage, export, and restore share a 1,000-state cap, with resolved/rescheduled/expired-snooze rows pruned when a new write reaches the cap. The existing `.gitignore` excludes `data/`; do not commit databases, exports, cookies, or real user content.

### Optional encryption at rest

Install the declared `sqlcipher3-binary` dependency and inject `REX_STORAGE_KEY` through the process secret manager. The value must encode exactly 32 random bytes as 64 hexadecimal characters or base64url; do not use a password, put the key in source control, shell history, logs, or browser requests.

Set the key before creating a new database. To encrypt an existing plaintext database, stop Rex and run `python -m rex.storage_crypto /path/to/rex.db` with the same environment key. The migration checkpoints and closes the source, exports to a verified encrypted sibling, preserves the schema version, and atomically replaces the original only after verification. It requires no running Rex process and leaves no plaintext backup behind. Starting with a key against an unmigrated plaintext database is intentionally rejected.

When the key is configured, `GET /api/export` and `GET /api/export/encrypted` return `rex-v1-encrypted-backup` envelopes; `POST /api/restore` accepts those envelopes or legacy open JSON backups with explicit confirmation and CSRF. Authentication failures, wrong keys, and tampering are rejected without changing the current user's data. Encryption does not retroactively encrypt old plaintext backup files; securely delete or rotate those separately. Key rotation and a production key-management/backup-recovery drill remain outside this prototype batch.

## Test

```sh
.venv/bin/pytest -q tests/test_rex_*.py
.venv/bin/ruff check rex tests/test_rex_*.py
.venv/bin/bandit -q -r rex
node --check rex/static/app.js
node --check rex/static/sw.js
```

## Honest V1 boundary

This is a **local foundation**, not a claim of complete V1-A, V1-B, or V1-C readiness. In particular, it does not provide or claim:

- live web search, live voice, or a real provider integration. Chat is wired to the free-model brain (`rex/model_brain.py`) only as a fallback after deterministic local commands, and only when a credential is injected via the `REX_GROQ_API_KEY` environment variable together with `REX_GROQ_ZERO_RETENTION_CONFIRMED=true` and `REX_MODEL_PRIVATE_OPT_IN=true`; without them, or on provider error/429, chat degrades honestly to `local_mock` / `live: false`. The model only proposes tools; every proposal passes local review first (the specialist mutual veto when `rex/specialists.py` is present, otherwise the same argument normalization the tool endpoint uses), the local catalog — not the model — decides whether approval is required, and approval payloads carry the normalized arguments so an approved card can actually match and execute. Proposals for tools with no local executor yet (for example `goal.create` or `memory.correct`) or with invalid arguments are returned as `rejected_local_review` with findings and create no approval; write proposals that pass become approval cards and never execute directly. No paid fallback is used, and no superiority over other assistants is claimed without measured blind comparison;
- autonomous specialist-agent orchestration or measured specialist quality; the implemented specialists are deterministic local review helpers with mutual veto, not independent model agents;
- live OCR for image-only PDFs, semantic/vector indexing or semantic ranking, document translation, editable binary office/PDF creation, and binary/office/PDF conversion. C4 provides only disabled manifests, local PDF text/direct-XObject metadata without OCR or recursive image detection, synthetic-fixture label matching, and non-executing conversion plans. C1–C3 remain limited to the bounded editable text workflows and exact structural comparison described above. Uploaded code and macros are rejected rather than executed. Long-task text steps remain simulations; only the declared read-only local tools execute there, and write tools require explicit approval;
- automatic encryption migration without the documented offline procedure, production key rotation/recovery, retroactive encryption of legacy plaintext backups, automatic deletion of raw source files on retention expiry, multipart upload endpoints, folder sharing, or production-grade malware scanning;
- real OAuth, Telegram, payment, booking, publishing, or external approval submission;
- external notification channels, production-grade notification frequency caps, or live calendar/follow-up synchronization;
- general ambiguous natural-language task-title resolution, L2 confirmation for deleting tasks with history, or general conversation-promise tracking. The new missed-promise layer only tracks overdue local occurrences and prompt state; it does not infer or deliver conversation promises. Conversation follow-up support is limited to the deterministic opt-in subset described above, not general Arabic/Arabizi NLP;
- production-grade identity proofing, a completed WCAG audit, or a public-launch gate;
- monitoring, rollback, domain migration, or tester measurement.

The UI labels local answers `local_mock` / `live: false`; a live free-model answer is labelled `live_free` / `live: true` with provider and model named. The only network egress in this package is the allowlisted free-model endpoint, reached solely when the environment credential above is present. All acceptance tests use synthetic identities and data.

## Main API routes

- `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/me`
- `GET|POST /api/memories` (list filters: `query`, `category`, `person`), `PATCH|DELETE /api/memories/{key}` (`DELETE ?confirm=true` is required when derivatives exist)
- `GET /api/memories/{key}/history`, `POST /api/memories/history/{history_id}/undo`, `GET|POST /api/memories/{key}/derivatives`, `GET /api/memories/{key}/deletion-preview`
- `GET|POST /api/calendar/events`, `GET|PATCH|DELETE /api/calendar/events/{event_id}`, `POST /api/calendar/events/{event_id}/cancel`, `POST /api/calendar/events/{event_id}/invitation-draft` (owner-scoped local lifecycle; drafts are never sent)
- `GET /api/calendar/conflicts?limit=1..100`, `POST /api/calendar/conflicts/preview` (owner-scoped, buffer-aware, non-persisting local conflict analysis; optional bounded `conflict_limit`, with `partial`/`truncated` metadata)
- `GET /api/calendar/sync/contracts`, `GET /api/calendar/timezone/evidence?timezone=…&year=…`, `POST /api/calendar/sync/simulate` (disabled sync contract, deterministic local IANA-zone/DST evidence, and synthetic-only dry runs; optional bounded `conflict_limit`; no provider connection or persistence)
- `GET|POST /api/tasks`, `PATCH|DELETE /api/tasks/{id}` (task payloads support `recurrence=none|interval|daily|weekly`, IANA `timezone`, list/priority metadata, idempotency keys, and the persisted local `recurrence_anchor`; list queries support `list_name`, `sort`, and `overdue`)
- `GET /api/tasks/{id}/occurrences`, `POST /api/tasks/{id}/occurrences/{occurrence_key}/complete|reschedule|cancel`, `POST /api/tasks/{id}/undo`, `GET /api/follow-up?days=7`
- `GET /api/missed-promises` (bounded `limit`/`offset` pages with total and pending counts), `POST /api/missed-promises/{id}/acknowledge|snooze` (local prompt state only; snooze choices: 5, 15, 30, 60 minutes; aliases under `/api/promises/{id}/acknowledge|snooze`)
- `GET|POST /api/goals`, `GET|PATCH|DELETE /api/goals/{id}`, `POST /api/goals/{id}/complete`
- `POST /api/chat`, `POST /api/reminders/parse`, `POST /api/reminders/claim`
- `GET /api/conversation`, `PATCH /api/conversation/preferences`, `DELETE /api/conversation`, `GET /api/conversation/export` (history is off until explicitly enabled)
- `GET /api/notifications`, `POST /api/notifications/{id}/snooze|read` (snooze choices: 5, 15, 30, 60 minutes)
- `GET|POST /api/notification-preferences` (IANA timezone and local quiet start/end; deferral is reported with `deliver_at`)
- `GET|POST /api/long-tasks`, `GET /api/long-tasks/{id}`, `POST /api/long-tasks/{id}/start|resume|pause|cancel|advance`
- `GET|POST /api/long-tasks/{id}/tools` (read-only tool attachment and persisted results)
- `GET /api/tools`, `POST /api/tools/execute` (read tools execute locally; write tools return or consume an exact-payload approval)
- `GET /api/specialists`, `POST /api/specialists/review` (deterministic local review only; no execution, approval creation, or data mutation)
- `GET /api/channels`, `GET /api/channels/telegram/readiness`, `GET /api/channels/telegram/commands`, `GET /api/channels/telegram/mentions`, `POST /api/channels/telegram/simulate-updates` (Telegram preparation only; disabled manifests and local decision simulation — no token lookup, no network, no sending, `messages_sent: 0`, unknown/bad update fields rejected with 422)
- `GET /api/channels/whatsapp/readiness`, `GET /api/channels/whatsapp/templates`, `POST /api/channels/whatsapp/validate-template`, `POST /api/channels/whatsapp/simulate`, `GET /api/channels/whatsapp/consent-design`, `GET /api/channels/whatsapp/withdrawal-evidence`, `GET /api/channels/whatsapp/template-lifecycle`, `POST /api/channels/whatsapp/template-lifecycle/transition` (preparation and local simulation only; disabled, no credential lookup, no send/publish/queue route, no external delivery; the durable consent store is designed-not-implemented, withdrawal evidence is recorded over synthetic queues with `messages_sent: 0`, and lifecycle transitions are simulated labels that can never reach `active`)
- `GET /api/voice/syrian/readiness`, `POST /api/voice/syrian/text-preview` (local bounded text only; no audio, TTS, voice cloning, credential lookup, or delivery), `GET /api/voice/syrian/stt-readiness`, `GET /api/voice/syrian/tts-readiness`, `GET /api/voice/syrian/retention` (disabled STT/TTS boundaries, typed-text fallback, and the no-storage transcript retention policy), `POST /api/voice/syrian/transcript/simulate`, `POST /api/voice/syrian/transcript/correct` (owner-bound simulated transcript correction; no audio is processed and nothing is stored), `POST /api/voice/syrian/transcript/audit`, `POST /api/voice/syrian/transcript/audit/validate`, `POST /api/voice/syrian/retention/proof`, `GET /api/voice/syrian/ar-sy-harness` (hash-only chained audit trail with fail-closed validation, deletion certificate with zero durable copies, and a synthetic-corpus harness whose engine metrics stay not_run; no audio, no engines, no credentials, no network)
- `GET /api/integrations`, `GET /api/integrations/factory/{provider}?scenario=...`, `POST /api/integrations/factory/proposals`, `POST /api/integrations/factory/proposals/{id}/approve|execute`, `GET /api/integrations/google/readiness?operation=...`, `GET /api/integrations/google/manifests?service=...`, `GET /api/integrations/google/operations?service=...&scope=...`, `GET /api/integrations/google/fixture-evidence`, `GET /api/integrations/{provider}?scenario=...`, `POST /api/briefing` (factory and existing provider routes are synthetic only; proposal execution requires an approved exact payload and returns fixture data only; Google readiness/manifests/operations are preparation-only, `live: false`, network/OAuth/credential lookup disabled, and unknown services/scopes/operations fail closed with 422)
- `GET|POST /api/briefs/proactive` (alias `POST /api/briefing/local`; local data only)
- `GET|PATCH /api/briefs/schedule`, `POST /api/briefs/claim` (bounded explicit claim; `delivery=local_outbox`, `external_delivery=false`, `live=false`), `GET|DELETE /api/briefs/outbox` (metadata-only ledger)
- `GET|POST /api/approvals`, `POST /api/approvals/{id}/approve`, `POST /api/approvals/{id}/execute`
- `GET /api/audit`, `GET /api/export`, `GET /api/export/encrypted`, `POST /api/restore` (exports are encrypted when `REX_STORAGE_KEY` is configured; restore accepts encrypted and legacy open JSON envelopes)
- `GET|POST /api/files`, `GET|DELETE /api/files/{id}`; JSON upload fields are `name`, `mime`, `content`, and `content_encoding=utf8|base64` (5 MiB decoded limit)
- `POST /api/documents/create`, `POST /api/documents/convert`, `POST /api/documents/compare` (bounded editable text/Markdown/CSV/JSON workflows, optional retention with `confirm: true` when enabled, and exact cited comparison), `POST /api/files/{id}/retention` (confirmed enable/clear), `GET /api/files/{id}/retained-text`, `POST /api/files/retention/cleanup`
- `POST /api/files/{id}/analyse`, `POST /api/files/{id}/extract`, `POST /api/files/{id}/summarise` (alias `/summarize`; optional `max_items=1..20`)
- `GET /api/documents/preparation`, `GET /api/documents/ocr/readiness`, `POST /api/files/{id}/ocr-preparation?page_limit=1..100` (owner-scoped local PDF text/direct-XObject metadata only; no OCR, image extraction, upload, recursive image detection, or retention cleanup)
- `GET /api/documents/semantic-search/design`, `POST /api/documents/semantic-search/simulate` (built-in `synthetic://document-search` fixtures and exact query-key labels only; no user fixture input, embeddings, vector index, semantic ranking, network, or persistence)
- `GET /api/documents/office-conversion/contract`, `POST /api/documents/office-conversion/plan` (format-pair contracts only; no document read, binary output, external conversion, or execution)
- `GET /api/search?q=...&file_id=...` (`file_id` is optional and restricts results to that owned file; existing exact lexical search is unchanged)

State-changing API calls require the `X-Rex-CSRF` header returned by login/signup/`GET /api/me`.

### C4 — simulation-only document preparation

- `GET /api/documents/preparation` catalogs the three separate preparation surfaces and their disabled boundaries. `GET /api/documents/ocr/readiness` states that OCR and image extraction are blocked, consent has not been requested, and no external OCR or network operation is available.
- `POST /api/files/{id}/ocr-preparation` is owner-scoped and CSRF-protected. It reuses the existing inert PDF validation, then reports page text-layer and **direct page `/Resources` → `/XObject` dictionary metadata only**, without returning page text or decoding image bytes. The existing validator extracts text from all PDF pages (up to its established page/text limits) before `page_limit` bounds the returned evidence; `page_limit` does not bound that validation work or repeated extraction. Non-PDF inputs are fully validated before the not-applicable response. The metadata scan counts at most 100 direct XObject entries per page, plus one entry solely to detect over-cap truncation; counts are entries, not placements. Inherited resources, Form XObjects, inline images, annotation appearances, and patterns are not recursively inspected. A textless page without a readable direct image entry is marked unknown and review-required rather than certified empty. `text_layer`, `mixed_text_and_images`, `image_only_candidate`, and unknown/truncated evidence are distinct. Page or image-evidence incompleteness sets `partial`, makes candidate totals non-exact, and returns `total_count: null`; `image_evidence_complete` describes the direct metadata scan, not page-wide image detection. The read-only file lookup does not trigger expired-retention cleanup.
- `GET /api/documents/semantic-search/design` exposes a proposed owner-scoped chunking/embedding/index/ranking/citation pipeline with every future stage unimplemented or blocked. Its three-item `synthetic://document-search` fixture has a deterministic SHA-256 and contains only test-written passages and relevance labels. `POST /api/documents/semantic-search/simulate` accepts only a query and `limit=1..20`, always uses that built-in fixture, and matches normalized exact query-key labels. It returns fixture citations and hashes, never semantic inference. Paraphrases are not silently matched, and no embedding, vector index, external search, durable result, or real account data is involved.
- `GET /api/documents/office-conversion/contract` and `POST /api/documents/office-conversion/plan` define mapping citations, active-content/formula prohibitions, preservation requirements, and activation blockers. Existing text-to-text plans are labelled `existing_local_text_conversion` and remain unchanged; every PDF/DOCX/XLSX involvement is `contract_only` with execution blocked. Planning reads no source document and creates no output.
- All preparation reads require authentication and all simulations/plans require CSRF. They write no file, audit, embedding, index, sync, or conversion state. Existing `/api/search` exact lexical retrieval and `/api/documents/convert` inert text conversion are separate and unchanged.
- Evidence on 2026-12-18 UTC: **18 focused preparation tests** and **41 document-focused tests** passed; the complete repository run passed **1720 passed, 10 skipped, 16 deselected, 30 warnings in 143.40s** (log: `/tmp/document-preparation-followup-full.log`). Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed.
- Limits: this is preparation evidence and simulation, not live OCR, semantic/vector search, binary office/PDF conversion, semantic-preservation measurement, or production malware/quarantine review. Activation requires a separate explicit owner-approved capability batch. Instinct coordinates merges.

### D1 — offline personalization proposals and rollback

- No automatic preference learning is performed by `RexService.chat`; manual proposal
  creation requires an explicit caller request and `consent: true`.
- `GET|POST /api/personalization/corrections` records only explicit preference
  corrections. It never counts imports, undo, restores, model writes, or memory/goal/
  task corrections. The same canonical preference key **and** canonical corrected value
  must occur twice within 30 days; Arabic/English key and value aliases are deduplicated.
  Different values have independent windows. A repeated pair creates an owner-scoped
  proposal with `consent: false`; it does not write a preference. Applying that proposal
  requires both `consent: true` and `confirm: true`. A pending proposal suppresses
  duplicates for the same pair.
- Explicitly preference-marked chat forms such as `صحح تفضيل نبرة: رسمي` /
  `correct preference tone: formal` use the same detector. Unmarked memory/goal/task
  corrections retain their current behavior and never feed it; suggestions such as
  `اقترح نبرة` do not learn.
- `/api/personalization/proposals` records only local `personalization` preferences for
  `tone`, `language`, and `response_length`. Values are allowlisted; Arabic aliases
  `رسمي`, `مختصرة`, `مفصل`, `عربي`, `انجليزي`, `تلقائي`, and `عادي` are normalized.
  `syrian`, `formal`, `concise`, `detailed`, `ar`, `en`, `auto`, and `normal` are also
  supported. Unsupported values are rejected rather than interpreted by a model.
- A proposal captures the previous value, previous consent, and previous confirmation
  timestamp. Apply, rollback, and discard each require a separate JSON body with
  `confirm: true`; omitting it produces HTTP 409. Detector-created proposals additionally
  require `consent: true` in the apply body; manually created consented proposals retain
  the existing apply contract. Only the proposal owner can apply, roll back, or discard
  it. Applied changes affect preference storage only, not chat or external behavior by
  themselves.
- Rollback restores the captured value and consent; if no preference existed before the
  proposal, rollback removes the newly created preference. A proposal has one terminal
  transition: `proposed` -> `applied` -> `rolled_back`, or `proposed` -> `rejected`.
- At most 100 proposal records and 100 correction-pattern rows per owner are retained;
  personal preference bounds remain unchanged. This is deterministic local workflow state,
  not a language-model preference optimizer and not evidence that a live model consumed
  the preference.
- Offline export includes proposal state, rollback metadata, and correction-pattern state.
  Restore validates the complete backup before mutation, replaces owner-scoped proposal
  and pattern records, and generates fresh local proposal ids while remapping pattern
  references. It never accepts another owner's user id or external delivery. Account
  deletion includes both tables in its preview and final owner-scoped cleanup.

### D2 — bounded follow-up resolution, negation, and ambiguity

- D2 remains opt-in through conversation history and uses only the latest user turn plus
  its immediately following local response. Clarification responses carry their candidate
  context forward; a newer substantive response without candidates invalidates older
  context. Candidate ids are checked against current rows owned by the same user.
- Supported ellipsis forms include Arabic pronouns (`ها`, `ه`, `و`), explicit object
  forms such as «أنجز الهدف» / «احذف الذاكرة», English `it`/`that`/`this` and object
  forms, and first-through-fifth ordinal selection. A unique current candidate can be
  completed, deleted, or corrected where the existing local store supports that action.
  Reminder rescheduling/editing still requires an explicit clarification; it is not
  silently inferred.
- Negated local commands (`لا`, `ليس`, `ما` with a recognized command, `not`,
  `don't`, and `do not` forms) are local no-ops with `changed: false`; they never fall
  through to a model or execute a delete/edit. Explicit correction negation supports
  forms such as «لا، English», «ليس، French», «غير صحيح: German», «مش هيك: Spanish»,
  and `no: Italian`. Multiword correction values require a comma/colon so a negated
  command cannot be mistaken for a replacement value. Negation inside a saved fact is
  preserved as content.
- Courtesy phrases are ordinary chat, never corrections and never questions:
  «مو مشكلة», «لا بأس», «لا تمام», «لا شكرا», and `no problem` fall through to the
  normal local/model path with history both on and off — no clarification question and
  no memory mutation — while genuine corrections («لا، English», legacy «لا French»)
  still apply. «لا تنسى» is an ordinary instruction, not a negated-command no-op
  (`forget` is deliberately outside the negation verb set).
- Chat completes tasks through their current open occurrence (an already-due one first,
  else the earliest upcoming), exactly like the canonical occurrence endpoint: a
  recurring series stays `pending`, advances, and reports `series_preserved: true`
  with «السلسلة مستمرة»; a one-shot task still ends `done`. Re-completing an
  already-completed goal or task reports «من مكتمل من قبل» with
  `already_completed: true` instead of claiming a new action.
- Missing, stale, cross-owner, mixed-type, and multiple candidates return
  `clarification: true` with an `ambiguity.reason` and at most five candidate summaries;
  no first-row fallback or mutation occurs. Direct multi-match goal/memory commands use
  the same structured ambiguity response. Ordinary questions such as «ما هي مهامي» are
  not treated as negated commands.
- This is a bounded deterministic command grammar, not complete Arabic/Arabizi NLP or
  general ambiguous task-title resolution. Unknown wording remains unresolved and may
  use the existing honest local/model fallback; no external delivery or autonomous
  execution is added.

### F6 — bounded local authentication rate limits and security headers

- Authentication failures retain the existing five-attempt/15-minute fixed window, keyed
  by a hash of client host and normalized username. Signup duplicate attempts and login
  failures share that window; successful authentication resets only its own key.
- Expired limiter rows are pruned on writes and by the explicit local prune helper. The
  table is capped at 1,000 rows; overflow evicts oldest entries while protecting the
  attempt just recorded. Indexes support window and LRU cleanup without dynamic SQL.
- Security responses now include `X-Frame-Options: DENY` alongside the existing
  `nosniff`, `no-referrer`, API `no-store`, CSRF, and no-cross-origin-CORS controls.
- Evidence: **9 focused security tests**, **231 Rex tests**, and **1618 repository tests**
  passed (**10 skipped, 16 deselected**). Ruff, Bandit, compilation, JavaScript syntax,
  and diff checks passed.
- Limits: this is a per-process SQLite limiter, not distributed rate limiting or a
  production identity/abuse policy. LRU eviction can forget an active local window under
  extreme unique-key pressure; no proxy trust, secret handling, or external service was
  added.

### F7 — PWA accessibility and offline acceptance contracts

- The shell audit now checks every input/select/textarea label, duplicate IDs, button
  types, ARIA references, local-only assets, keyboard focus, reduced-motion CSS, and
  accessible contrast. Input/textarea and skip-link target focus outlines are visible.
- The service-worker contract covers bare `/api` and `/api/*`, non-GET and cross-origin
  bypasses, offline navigation fallback, and offline static assets. Cache version is
  `rex-v1-static-v13`; no push subscription or external delivery was added.
- Evidence on 2026-12-18 UTC (Python 3.11.2, Node v22.22.3): **3/3 focused PWA tests**,
  **231/231 Rex tests**, and **1618/1618 repository tests** passed (**10 skipped, 16
  deselected**). Ruff, Bandit, compilation, JavaScript syntax, and diff checks passed.
- Limits: these are static HTML/CSS assertions and a Node VM service-worker contract,
  not a real browser, screen-reader, declared-device install, or push-limit certification.
