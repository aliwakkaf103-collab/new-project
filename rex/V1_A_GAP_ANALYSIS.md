# Rex V1-A gap analysis and batch plan

This is a working inventory against the uploaded specification, not a claim that the prototype is tier-complete. Live providers, payments, publishing, real account access, and external approvals remain disabled.

> **Historical note (WhatsApp):** By owner decision on 2026-12-18, WhatsApp was removed from the Rex scope entirely. Every WhatsApp section below — the disabled channel/voice preparation batch, the WhatsApp consent binding/validation fixes, and the durable WhatsApp consent preparation — is retained only as a historical record of work that was later deleted (modules, routes, and tests removed). Those sections are superseded and no longer operative: they describe no current surface, no planned activation, and no remaining work. Do not implement, restore, or link WhatsApp from them.

## Completed batch B1: owner-scoped provenance registry and consent records (additive v7 tables)

Implemented and tested together:

1. A local people registry with canonical names, normalized alias lookup, owner isolation, and duplicate-identity rejection.
2. Confirmed local merges that retain aliases, canonicalize affected memory person labels, preserve correction history, and mark linked derivatives for review. Merges never contact an external service.
3. Explicit-consent personal preferences and promises with category/status filters, bounded storage, metadata-only audit events, and confirmed local deletion/status changes.
4. New additive SQLite tables; the established v7 schema version and existing memory rows are preserved.

Evidence: the focused provenance suite passed **5 tests**; the complete Rex suite passed **176 tests**; the full repository run passed **1563 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: this is an API/store increment, not a new browser workflow. External or unregistered derivative purges remain later work; backup/restore coverage for people/preferences/promises is completed in F4 below. Open-format import preview/apply is covered in B2. No live model, linking, publishing, payment, or secret handling was added.

## Completed batch B2: bounded open-format import preview and confirmed apply

Implemented and tested together:

1. Local JSON and JSONL parsing with a 1 MB content bound, 200-item bound, field validation, and Unicode-preserving Arabic values.
2. Identity-based duplicate detection, existing-memory/task conflict reporting, explicit-consent blocking for memories, and pending-task-only import scope.
3. Persistent preview batches and an explicitly confirmed, atomic local apply. Conflicts are skipped rather than overwritten; invalid or unsupported rows never execute.
4. Existing memory/task validators and audit/history paths are reused; import preview metadata is not an external delivery or publishing action.

Evidence: the combined provenance/import focused suite passed **10 tests**; the complete Rex suite passed **181 tests**; the full repository run passed **1568 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: occurrence/history import and automatic conflict resolution are not implemented. Transient import-batch preview metadata is intentionally not restored; provenance/consent backup sections are covered in F4. There is no browser import control or external derivative purge. No live provider, payment, secret, linking, or publishing path was added.

## Completed batch F1: persistent authentication failure windows and security-header evidence

Implemented and tested together:

1. SQLite-backed authentication failure windows keyed by a hash of client host and normalized username; raw usernames and passwords are not stored in the rate-limit table.
2. Five-failure/15-minute bound, generic 429 responses with `Retry-After`, window expiry, persistence across reopen, and reset after successful signup/login.
3. Regression coverage for CSRF rejection, `no-store`, `nosniff`, `no-referrer`, and the deliberate absence of cross-origin CORS permission.

Evidence: the focused security suite passed **4 tests**; the complete Rex suite passed **185 tests**; the full repository run passed **1572 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: this is a local prototype control, not production-grade distributed rate limiting. Device accessibility/offline tests, production key rotation/recovery, and clean-environment encrypted-restore drills remain later F work. Cross-origin CORS remains disabled by design.

## Completed batch F2: confirmed account deletion across derived local stores

Implemented and tested together:

1. A deletion preview enumerates every owner-scoped table through parameterized schema inspection and constant SQL count queries; indirect rows use the existing foreign-key cascade boundary.
2. Explicit confirmation is required. Deletion runs in one transaction, deletes the user, verifies no owner rows or foreign-key violations remain, and rolls back on an incomplete result.
3. The API requires CSRF, clears the current session cookie, and returns `external_action: false`. Tests populate memories, tasks/notifications, goals, approvals, long tasks, files/metadata, conversation state, provenance, preferences, promises, and import previews, while preserving another user's data.

Evidence: the focused security suite passed **6 tests**; the complete Rex suite passed **187 tests**; the full repository run passed **1574 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: deletion is local and does not erase external derivatives or prove secure deletion of backups/caches. Authentication rate-limit hashes are not a substitute for a production identity-deletion/recovery policy. Device accessibility/offline tests and clean-environment restore drills remain later F work.

## Completed batch F3: local PWA accessibility and offline-shell contracts

Implemented and tested together:

1. Added a keyboard skip link and a focusable main landmark; retained Arabic RTL live regions and verified labeled visible inputs without positive tabindex values.
2. Corrected warning-gold and focus-outline colors to meet the tested AA text and 3:1 non-text contrast thresholds on the shell backgrounds.
3. Added local manifest assertions and a mocked service-worker contract test proving offline navigation falls back to the cached shell while `/api/` requests are not intercepted. No push subscription or external delivery was added.

Evidence: the focused PWA suite passed **3 tests**; the complete Rex suite passed **190 tests**; the full repository run passed **1577 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: these are static and mocked-browser contracts, not a declared-device keyboard/screen-reader/contrast matrix or a real install/push-limit test. Production key rotation/recovery and clean-environment encrypted-restore drills remain later F work.

## Completed batch F4: provenance-aware portable backup and fresh-store restore

Implemented and tested together:

1. Added additive, version-compatible `people`, `personal_preferences`, and `personal_promises` backup sections without user IDs, passwords, sessions, or database identifiers.
2. Restore validates bounds, Arabic text, alias uniqueness, explicit consent, timestamps, and statuses before deleting anything; it reinserts fresh person/promise IDs inside the existing transaction.
3. Fresh-store tests verify Arabic values, aliases, consent, memory person labels, another user's preservation, audit verification, legacy backups without the new sections, and atomic rejection of unconfirmed or duplicate records.

Evidence: the focused portability/provenance/store set passed **16 tests**; the complete Rex suite passed **193 tests**; the full repository run passed **1580 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: transient import-preview batches are intentionally not restored. This is an open-format fresh-store drill, not a production key rotation/recovery certification. External/cache/backup secure erasure remains outside local deletion. F5 adds a synthetic fresh-process encrypted-restore drill below.

## Completed batch F5: fresh-process encrypted recovery and expiry evidence

Implemented and tested together:

1. A subprocess opens a SQLCipher database with a synthetic test key, restores an authenticated Arabic memory/preference/person export into a new user, and verifies the recovered records without retaining the source process state.
2. Session and approval expiry are checked after closing and reopening the database; expired approvals remain non-executable and are marked expired.
3. Existing wrong-key/tamper rejection coverage remains intact; no production key rotation, credential recovery, or external service was added.

Evidence: the focused recovery suite passed **2 tests**; the complete Rex suite passed **195 tests**; the full repository run passed **1582 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: this is one synthetic local recovery drill, not a production key rotation/recovery runbook, secure erasure certification, or declared-device acceptance matrix.

## Completed batch E1: local calendar events, conflict buffers, and unsent invitation drafts

Implemented and tested together:

1. Added owner-scoped persistent calendar events with Arabic text, IANA time zones, day/week/agenda queries, editing, confirmed deletion, and bounded buffers.
2. Buffer-aware overlap analysis requires explicit `confirm_conflicts` before saving a conflicting local event; cancelled events are excluded and updates do not conflict with themselves.
3. Invitation drafts contain local event details but explicitly set `send: false`, `live: false`, and `external_action: false`; audit events contain only the event ID and never recipient/message content.
4. Calendar events are included in portable backup/restore and confirmed account-deletion enumeration with fresh restore IDs and tenant isolation.

Evidence: the focused calendar/security/portability set passed **14 tests**; the complete Rex suite passed **200 tests**; the full repository run passed **1587 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: this is a local calendar API/store increment, not a synced Google Calendar integration or sent invitation. Grouped notification digests/frequency caps were addressed in E2; the later E3 batch adds local missed-promise prompts.

## Completed batch E1b: simulation-only calendar sync preparation

Implemented and tested together:

1. Added a versioned, provider-agnostic local sync contract with owner scope, canonical UTC/IANA event fields, deterministic content fingerprints, exact sync-key/content matching, and explicit review for changed or ambiguous matches. Missing fixture rows never imply deletion.
2. Added deterministic timezone/DST evidence from the installed local IANA `zoneinfo` data: normal times, fold selection, nearest-valid-minute gap resolution, second-refined offset transitions, and DST-sensitive local day ranges (including 23/25-hour and half-hour variants). Midnight gaps resolve forward within the same date for day-range evidence. The evidence is not a provider timezone response or a downloaded tzdata claim.
3. Added owner-scoped, buffer-aware conflict reports and non-persisting create/update conflict previews. Previews share the existing candidate validation and conflict semantics with real local writes, exclude cancelled/self/other-owner events, and do not insert rows or audit events.
4. Added synthetic-fixture dry runs for complete, partial, rate-limited, and unavailable scenarios. They return explicit would-create/would-import/review/non-action labels with no persistence, network, real account data, or external action. Added owner-scoped event read/cancel APIs and regression coverage for tenant isolation, CSRF, malformed fixtures, and duplicate matches.
5. Kept the existing `calendar_events` table and calendar backup format unchanged. No OAuth flow, credential lookup, HTTP/provider client, real account linking, remote write/delete/send, or live calendar synchronization was added.
6. Bounded conflict responses at 100 report/preview items and 500 confirmed events scanned, with pairwise early termination. Added bounded `limit`/`conflict_limit` controls, `partial`/`truncated` flags, exact-only totals, and simulation metadata/reasons; partial totals remain `null` instead of being guessed. Added exact-limit, cap-plus-one, dense-calendar, event-scan, and API validation boundary tests.

Evidence: the new focused calendar-preparation suite passed **15 tests**; the combined calendar/scheduling/recurrence focused set passed **32 tests**. The full repository run passed **1691 passed, 10 skipped, 16 deselected, 30 warnings in 138.46s**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. Full-run log: `/tmp/calendar-conflict-caps-full.log`. A 500-event synthetic probe returned 100 report items (26,723 JSON bytes) and 100 simulation conflict items (81,928 JSON bytes), with both paths marked partial.

Limits: this is preparation and local simulation only. A future live read or write requires a separately approved provider contract, explicit owner consent, least-privilege scope review, credential/network/retention/recovery controls, and new tests; it is not enabled by this batch.

## Completed batch E2a: grouped inbox and consented per-type controls

Implemented and tested together:

1. Added grouped task/brief inbox views while retaining the established flat notification items for compatibility.
2. Added persistent per-type enable controls for task reminders and local briefs. Opting out defers work without consuming it; re-enabling delivers it, and another tenant's controls are unchanged.
3. Added bounded digest-delay, frequency-cap, and window fields plus explicit in-app channel consent. Non-in-app channels and missing consent are rejected; no external channel was enabled.
4. Included controls in portable backup/restore and account-deletion enumeration with owner isolation.

Evidence: the focused notification/control/security/portability/calendar set passed **28 tests**; the complete Rex suite passed **204 tests**; the full repository run passed **1591 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: E2a persists digest/cap preferences but does not yet enforce digest delivery or frequency caps during `deliver_due`; E2b covers task enforcement below. Brief digest/cap scheduling was later enforced in `claim_due_briefs` (PR #65); E3 provides only local missed-promise acknowledgement/snooze, not reschedule/complete/drop actions.

## Completed batch E2b: task digest release and frequency-cap enforcement

Implemented and tested together:

1. New task reminders can be inserted in `digest` status with a bounded release time; due digest rows transition to unread exactly once and record `digest_delivered` history/audit metadata.
2. Quiet hours and per-type opt-out defer due digest rows without losing them; re-enabling or quiet-window release delivers them once.
3. A positive per-window frequency cap defers new task claims with `reason: frequency_cap`, leaving tasks pending until the window expires. Existing occurrence deduplication and task recurrence advancement remain transactional.
4. `digest` is accepted by notification backup validation, with fresh-store restore and exactly-once release coverage.

Evidence: the focused delivery/control/notification/scheduling set passed **18 tests**; the complete Rex suite passed **208 tests**; the full repository run passed **1595 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: digest grouping is per notification and in-app only; no external channel is sent. Brief outbox digest-delay/frequency-cap scheduling was later enforced in `claim_due_briefs` (PR #65); E3 adds local missed-promise prompt tracking.

## Completed batch E3: owner-scoped local missed-promise prompts

Implemented and tested together:

1. Derived read-only missed-promise items from overdue pending/fired task occurrences, joining their existing reminders without duplicating a task and its notification. Occurrence keys provide stable per-occurrence IDs across reminder snooze and recurrence; due-time binding makes rescheduling invalidate the old acknowledgement/snooze decision.
2. Added the additive v7 `missed_promise_states` table with owner, task/occurrence identity, due-time binding, and local acknowledgement/snooze timestamps. It does not store task completion or notification delivery state. The per-owner 1,000-state cap is shared by writes, export, and restore; writes reaching the cap prune resolved, rescheduled, and expired-snooze rows, and over-cap legacy exports fail closed rather than emitting an unrestorable backup.
3. Added owner-scoped acknowledgement and bounded snooze transitions using 5, 15, 30, or 60 minutes. Acknowledgement suppresses only the local prompt, and snooze defers only that prompt. Neither action completes/reschedules a task, reads/snoozes its notification, or performs external delivery.
4. Added bounded list pages with total counts and indexed single-occurrence action lookup. The proactive brief fetches only visible prompts and fairly interleaves missed, goal, and paused-task groups within its 20-item cap. Authenticated, CSRF-protected local list/acknowledge/snooze routes do not repurpose consent-based `/api/promises` CRUD.
5. Added validated backup/restore with fresh task/occurrence ID remapping, legacy-backup compatibility, due-binding migration coverage, strict snooze/timestamp/extra-field validation, and account-deletion enumeration/cascade coverage.

Evidence: the focused missed-promise regression set passed **13 tests**; the final complete repository run passed **1665 passed, 10 skipped, 16 deselected, 30 warnings in 133.26s**. Ruff, Bandit, Python compilation, JavaScript syntax checks, query-plan inspection, and `git diff --check` passed. Full-run log: `/tmp/missed-promise-review-final.log`.

Limits: this is a local prompt-state layer, not general conversation-promise tracking, external delivery, notification synchronization, or a substitute for explicit task completion/rescheduling. Production device/offline acceptance remains separate work (brief digest/cap scheduling was later enforced, PR #65).

## Completed batch C1: bounded editable document creation and retention

Implemented and tested together:

1. Added deterministic creation for inert UTF-8 text, Markdown, CSV, and JSON documents, with Arabic content preserved and JSON/CSV structure validated before registration.
2. Creation is limited to 1 MiB and rejects binary, macro/active, path-like, malformed, and oversized inputs. No code or formula is executed.
3. Added optional extracted-text retention with explicit confirmation for creation/conversion enable and for later enable/clear, a 1-second to 365-day TTL (seven-day default), bounded retained JSON, and expiry cleanup that preserves the raw inert source file.
4. Added owner-scoped creation, retained-text, retention-update, and cleanup APIs. Retention state is included in validated backup/restore; derived text is recomputed from the source instead of trusted from backup data.

Evidence: the focused creation/document/portability/security set passed **27 tests**; the complete Rex suite passed **213 tests**; the full repository run passed **1600 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: creation is not a word-processor or office/PDF generator. Raw files retain the existing per-user count/byte limits and are deleted only explicitly; expiry applies only to optional derived text. OCR, semantic indexing, multipart upload, and production malware/quarantine review remain unimplemented.

## Completed batch C2: deterministic safe text conversion

Implemented and tested together:

1. Added bounded conversion among inert text, Markdown, CSV, and JSON using local standard-library parsers/serializers only.
2. Text/Markdown conversion is line-oriented, CSV conversion preserves rows, and JSON is handled as data with Arabic text preserved. CSV output uses deterministic quoting and line endings.
3. Binary office/PDF sources, unsupported target formats, malformed input, ambiguous JSON-to-CSV shapes, and outputs above 1 MiB are rejected. No model, external converter, upload, macro, or code execution is involved.
4. `POST /api/documents/convert` requires an owned source file, creates a separate inert output file, supports the same optional retention controls as C1 (including `confirm: true` when enabling), and leaves the source unchanged.

Evidence: the focused creation/conversion/document/portability/security set passed **30 tests**; the complete Rex suite passed **216 tests**; the full repository run passed **1603 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: conversion is structural, not semantic; semantic preservation is explicitly `not_assessed`. JSON-to-CSV accepts only arrays of rows/objects or the converter's row envelope. Office/PDF conversion, translation, OCR, and external upload remain unimplemented.

## Completed batch C3: bounded cited document comparison

Implemented and tested together:

1. Added deterministic exact-segment comparison for two owned inert documents, with source hashes, formats, segment counts, and page/line/cell locators where available.
2. Comparison returns bounded quotes (500 characters per side), at most 200 changes by default/request limit, explicit change counts, and truncation metadata. It does not claim semantic equivalence, translation, or entailment.
3. `POST /api/documents/compare` requires CSRF and owner access to both files, records only IDs/hashes/counts in audit, and performs no external action or persistent comparison archive.

Evidence: the focused creation/conversion/comparison/document/portability/security set passed **32 tests**; the complete Rex suite passed **218 tests**; the full repository run passed **1605 tests, 10 skipped, 16 deselected**. Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed.

Limits: comparison is an exact structural diff, not semantic analysis. It does not persist a comparison report, provide OCR, perform semantic/vector ranking, or enable folder sharing/external upload. C1–C3 are complete for the declared bounded text workflows; binary/office/PDF creation and conversion remain outside scope.

## Completed batch C4: simulation-only document preparation contracts

Implemented and tested together:

1. Added an authenticated preparation catalog and disabled OCR readiness manifest. Owner-scoped, CSRF-protected `POST /api/files/{id}/ocr-preparation` reuses inert PDF validation and returns bounded local text-layer/direct-XObject metadata without OCR, image decoding/extraction/upload, or external service calls. The existing validator extracts all PDF pages before the response `page_limit` is applied; that limit bounds returned evidence, not validator work, and non-PDF inputs are fully validated before the not-applicable response. At most 100 direct XObject entries are inspected per page, with one additional entry used only for over-cap detection; counts are entries, not placements. Inherited resources, Form XObjects, inline images, annotation appearances, and patterns are not recursively inspected. Malformed/unreadable containers and unsupported subtypes stay unknown, and a textless page without a readable direct image entry is review-required rather than certified empty. Text, mixed, image-only, and unknown/truncated evidence remain distinct. Incomplete page or image evidence produces `partial`, non-exact candidate totals, and `total_count: null`; `image_evidence_complete` describes only the direct metadata scan, and the read-only lookup does not trigger retention cleanup.
2. Added a disabled semantic-search design and a deterministic three-item `synthetic://document-search` fixture with SHA-256, explicit citations, and test-written relevance labels. `POST /api/documents/semantic-search/simulate` always uses the built-in fixture and matches normalized exact query-key labels only, with a 1–20 result bound. It does not accept caller fixture content or infer paraphrases. No embedding model, vector index, semantic ranking, external search, durable result, or real account data is used.
3. Added editable-office conversion contract and format-pair planning routes. Mapping citations, active-content/formula prohibitions, preservation requirements, and activation blockers are explicit. Existing text-to-text conversion is labelled unchanged; every PDF/DOCX/XLSX involvement is contract-only with execution blocked. Planning reads no source document and creates no binary output or external conversion.
4. Added regression coverage for text/scanned/mixed PDFs, unsafe PDF rejection, page and XObject caps, real malformed-PDF fixtures with string/number/null/array `/XObject` containers, unreadable/incomplete image evidence, and textless pages with inconclusive direct metadata. The tests verify unknown counts, review-required flags, partial totals, and null non-exact totals rather than merely monkeypatching the scanner. Synthetic fixture validation/result caps, conversion contract matrices, unchanged exact search/text conversion, authentication/CSRF, cross-owner isolation, and absence of file/audit/retention writes are also covered. All preparation responses retain explicit `live: false`, no-network/no-provider-write, and non-persistence metadata.

Evidence on 2026-12-18 UTC: the new focused preparation suite passed **18 tests**; the combined document suite passed **41 tests**. The final complete repository run passed **1720 passed, 10 skipped, 16 deselected, 30 warnings in 143.40s**. Full-run log: `/tmp/document-preparation-followup-full.log`. Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed.

Limits: this is preparation evidence and simulation only, not live OCR, semantic/vector search, binary office/PDF creation or conversion, semantic-preservation measurement, or production malware/quarantine review. No external document/OCR/search/conversion service, provider write, OAuth, credential lookup, network synchronization, or durable sync state was added. Existing inert text creation/conversion and exact-search execution paths are unchanged. Activation requires a separate explicit owner-approved capability batch; Instinct, not the agent, coordinates merges.

## Completed batch: task and reminder lifecycle (schema v6)

Implemented and focused-tested together:

1. Idempotent task creation and explicit task/list/priority metadata.
2. Stable manual ordering, urgency sorting with rationale, and exact overdue filters.
3. Occurrence-scoped complete, reschedule, and cancel operations that preserve recurring series and deduplicate notifications.
4. Before/after task history, undo, and a missed/overdue follow-up view.

Acceptance focus: T-A-017, T-A-018, T-A-019, T-A-020, and T-A-026, plus restart/no-duplicate and tenant-isolation regressions.

Evidence: 66 focused Rex tests passed, including new lifecycle store/API coverage; Ruff, JavaScript syntax checks, and Bandit passed with no findings. The final full repository run reached 1447 passed, 11 skipped, 16 deselected, with three failures outside Rex: linkguard freshness, Python tar restore compatibility, and the unavailable tree-sitter dependency. This is a lifecycle milestone, not a claim that V1-A is complete. Remaining lifecycle gaps include ambiguous-title resolution, L2 confirmation for deleting tasks with history, and conversation-promise tracking.

## Completed batch: memory provenance, corrections, and derivative deletion (schema v7)

Implemented and tested together:

1. User-scoped provenance metadata (category, person, origin, consent, source turn, confirmation time, revision, and review reason), normalized local filters, and metadata-only audit events.
2. Immutable correction supersession snapshots, conflict-checked correction undo, and retained deletion history. Linked derivatives become `needs_review` after correction.
3. Derivative preview and confirmed local deletion for task, notification, and brief registrations. Task/occurrence/notification cancellation is atomic and records non-undoable `memory.invalidated` history so a stale reminder cannot be resurrected by ordinary task undo.
4. Optional v1-backup sections for memory history and derivative links, with safe reference remapping and defaults for older backups.

Acceptance focus: memory provenance, correction history, tenant isolation, derivative-aware deletion, backup/restore, and honest `local_mock` / `live: false` behavior.

Evidence: the complete Rex suite passed **75 tests in 9.36s**; Ruff reported all checks passed, Bandit reported no findings, and Python/JavaScript syntax checks passed. The final full repository run reached **1456 passed, 11 skipped, 16 deselected, 3 failed in 161.86s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-frozen.log`. This is a partial V1-A milestone, not full V1-A completion.

## Completed batch: safe local documents and cited retrieval (additive v7 file metadata)

Implemented and tested together:

1. Bounded UTF-8/base64 intake with magic-byte and extension/MIME checks, a 5 MiB raw limit, archive/member/expansion limits, and rejection of macros, external OOXML relationships, XML entities, active PDF features, and unsupported containers before registration.
2. Structural PDF page, DOCX paragraph/table/section, and XLSX sheet/row/column inspection. Bounded overviews persist without extracted page-text previews; extraction returns verbatim passages with page, paragraph/table, line, or sheet/cell locators. Formulas are counted and kept inert.
3. Owner-scoped full-text file search with optional file scope, verbatim quotes or bounded verbatim windows, citations, and Arabic normalization/root variants. No separate text index or web search is used.
4. Deterministic extractive summaries with requested item bounds, citations, figures, recommendations, and heuristic numeric-contradiction flags. File export/restore includes raw content, encoding, size, hash, safety status, and recomputed overviews; tampered metadata is rejected. Upload/scan/rejection/search/extract/summary audit events remain metadata-only.

Acceptance focus: CAP-A-035 structural intake, CAP-A-036 tenant-scoped verbatim retrieval, and CAP-A-037 deterministic extraction/summarization. CAP-A-038 document creation and CAP-A-039 conversion remain outside this batch.

Evidence: the complete Rex suite passed **86 tests in 10.66s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1468 passed, 10 skipped, 16 deselected, 3 failed in 165.06s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-frozen-documents.log`. This is a partial V1-A milestone, not full V1-A completion.

## Completed batch: goals and proactive personal briefs (additive v7 goals)

Implemented and tested together:

1. Tenant-scoped goal CRUD with title, description, optional target time, progress, completion, archiving, deletion, validation, a 1,000-goal per-user cap, and metadata-only audit events.
2. Syrian Arabic chat commands for creating, listing, completing, and deleting goals, plus a local proactive-brief request.
3. A read-only proactive brief combining goals, upcoming/overdue tasks, due reminders, resumable long tasks, and recent file metadata. It never contacts a provider or performs an external action.
4. Goals in export/restore with fresh IDs, ownership checks, status/progress/timestamp validation, and tamper rejection. The additive goals table preserves the existing v7 migration assertions.

Acceptance focus: an integrated personal workflow rather than isolated goal storage; Arabic/Syrian RTL chat, goals, tasks, reminders, files, long tasks, audit, and backup/restore remain connected through the same user-scoped product.

Evidence: the complete Rex suite passed **91 tests in 13.72s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and diff checks passed. The full repository run reached **1473 passed, 10 skipped, 16 deselected, 3 failed in 167.97s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-goals-final.log`. This is a partial V1-A milestone, not a claim of complete product parity.

## Completed batch: safe local tools and durable read-only tool steps

Implemented and tested together:

1. An allowlisted tool catalog with bounded owner-scoped memory search, cited file search, reminder parsing, and approval-gated local task/goal writes. No shell, network, arbitrary-path, or provider tool is exposed.
2. Exact-payload tool approvals with expiry, single-use consumption, payload-change invalidation, transactional rollback on failure, and idempotent pending-card reuse. Existing non-tool approval cards remain simulations.
3. Optional read-only tool attachments on long-task steps. Tool results and progress commit with the existing effect ledger, preserving pause/resume, restart recovery, and no-duplicate behavior.
4. Tool attachments/results in validated backup/restore, including file-ID and citation remapping, non-read-only tool rejection, and a 100 KB result bound. The RTL UI includes a tool console and optional read-only tool attachment controls.

Acceptance focus: safe local tools are integrated with the existing personal data, approvals, audit, long-running tasks, and backup rather than presented as an isolated demo.

Evidence: the complete Rex suite passed **97 tests in 14.59s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1479 passed, 10 skipped, 16 deselected, 3 failed in 166.86s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-tools-final.log`. This remains a partial V1-A milestone, not a claim of complete product parity or a live model/integration.

## Completed batch: opt-in conversation context and Syrian follow-ups

Implemented and tested together:

1. Conversation history is disabled by default. Explicit opt-in enables bounded per-user user/assistant turns; disabling stops new retention without silently deleting existing history, and a confirmed clear action removes it.
2. A deterministic follow-up subset handles Arabic/Arabizi negation and correction of saved memory/goals, ordinal goal completion/deletion, and one-question clarification for ambiguous reminder changes. It does not claim general NLP or live-model understanding.
3. Owner-scoped conversation list/export/clear APIs and validated backup/restore. Conversation roles, content, context, and retention are bounded; older backups without conversation preferences restore with history disabled. Audit events contain metadata rather than message content.
4. RTL chat controls for consent, retained-history status, clear, and export.

Evidence: the complete Rex suite passed **100 tests in 16.54s**; Ruff, Bandit, Python/JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1482 passed, 10 skipped, 16 deselected, 3 failed in 168.60s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-conversation-final.log`. This is a partial V1-A milestone; persistent history does not imply a live model, cross-user sharing, or general conversation branching.

## Completed batch: optional encryption at rest

Implemented and tested together:

1. A strict 32-byte hex/base64url `REX_STORAGE_KEY` parser; keys come from the process environment, are not accepted from browser requests, and are never logged or committed.
2. Optional SQLCipher whole-file database encryption for new databases, with immediate wrong-key verification and fail-closed behavior when the key is missing.
3. Offline plaintext-to-SQLCipher migration that checkpoints and closes the source, exports to an encrypted sibling, preserves the schema version, verifies the result, and atomically replaces the original only after success.
4. AES-256-GCM authenticated backup envelopes with tamper/wrong-key rejection. When a key is configured, normal and explicit encrypted exports use the envelope; restore accepts encrypted and legacy open JSON backups with CSRF and explicit confirmation.
5. RTL backup-status labeling and documentation of the remaining limits. Legacy plaintext backup files are not retroactively encrypted, and production key rotation/recovery remains outside this prototype batch.

Evidence: the complete Rex suite passed **110 tests in 16.39s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1492 passed, 10 skipped, 16 deselected, 3 failed in 169.77s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-storage-encryption-final.log`. This is a partial V1-A security milestone, not a production key-management or clean-environment recovery claim.

## Remaining V1-A batches

### B — Memory, provenance, and deletion (partial)

- People registry with name variants and confirmed merges; promises and preferences with explicit consent and category filters (the v7 batch has basic category/person/consent metadata, not the full registry or promise model). Goals now have a separate additive CRUD/brief batch, not a full goal-planning or commitment engine.
- Verified purge for external or otherwise unregistered derivative stores; v7 covers registered local task/notification/brief links and backup round trips, not external services.
- Open-format memory/task import preview, identity deduplication, conflict handling, and lossless Arabic round trips.
- Memory undo is intentionally limited to corrections; deletion undo and automatic natural-language derivation of task/brief links remain unimplemented. Brief derivative rows are local registrations, not external brief mutations.

### C — Safe files and document workflows (partial)

- OCR for image-only/scanned PDFs, semantic/vector ranking, folder sharing, and a persistent encrypted search index are not implemented. Search extracts from the owned source on demand. SQLite/JSON storage is plaintext by default; optional SQLCipher/AES-256-GCM requires an explicit high-entropy environment key and offline migration for an existing database, and legacy plaintext backups are not retroactively encrypted.
- Multipart upload endpoints and production malware scanning/quarantine review remain outside the bounded JSON/base64 intake path. C1 adds optional expiring extracted-text retention; raw source files remain until explicit deletion.
- Summary focus/output-language controls and translation are not implemented; contradiction detection is a conservative numeric-label heuristic, not a general semantic entailment check.
- C1 editable creation (CAP-A-038), C2 bounded text conversion (CAP-A-039), and C3 exact cited comparison (CAP-A-040) are complete for the declared text workflows. Binary/office/PDF creation/conversion, OCR, semantic ranking, sharing, and persistent comparison archives remain outside scope.

### D — Conversation and personalization

- Persistent opt-in conversation state and the bounded deterministic D2 subset are implemented: context-checked pronoun/object/ordinal references, explicit negated-command no-ops, correction negation, and structured ambiguity for goals, tasks, and memories. General Arabic/Arabizi NLP, every possible negation, and one-question clarification for every ambiguous intent remain unimplemented.
- D1 consent-based tone/preference proposals, explicit apply, rollback/discard, and backup/deletion integration are implemented; chat does not silently learn durable preferences.
- Open conversation export is implemented without system prompts or cross-user data; conversation branching and inherited external approvals remain unimplemented.
- Live free-model routing remains declared degradation. The environment probe found no local `transformers`/`torch`/`ollama` runtime, LiteLLM could not reach its model-cost endpoint, and no authorized free provider credential is available; no paid fallback or real account connection is enabled.
- Syrian Arabic voice preparation is limited to bounded owner-supplied text normalization, a SHA-256 audit digest, and explicit readiness flags. `GET /api/voice/syrian/readiness` and `POST /api/voice/syrian/text-preview` generate no audio, clone no voice, read no TTS credential, contact no provider, and perform no external delivery; real voice activation requires separate explicit approval.
- Evidence: the complete Rex suite passed **122 tests in 19.65s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The final full repository run reached **1504 passed, 10 skipped, 16 deselected, 3 failed in 170.32s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-voice-final.log`. This is local text-preparation evidence only, not live voice, pronunciation, or quality evidence.
- Local specialist helpers provide deterministic safety and domain verdicts for existing tool proposals. `GET /api/specialists` and `POST /api/specialists/review` cross-check both verdicts with mutual veto and return normalized arguments only when both approve. They do not execute tools, create approvals, mutate data, contact providers, or constitute autonomous agent orchestration.
- Evidence: the complete Rex suite passed **125 tests in 17.69s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1507 passed, 10 skipped, 16 deselected, 3 failed in 171.18s**; the failures remain outside Rex in the same three known tests. Full-run log: `/tmp/rex-full-repo-specialists.log`. This is local review-boundary evidence, not measured specialist or model quality.
- Proactive briefs are on-demand, read-only snapshots of local state. An opt-in local schedule can claim fresh briefs with quiet-hour deferral, coalesced missed slots, and a bounded metadata-only outbox ledger; it requires an explicit claim and does not provide background push, external delivery, channels, or specialist-agent orchestration.
- Evidence: the scheduled-brief batch passed **105 Rex tests in 15.87s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The final full repository run reached **1487 passed, 10 skipped, 16 deselected, 3 failed in 169.04s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-brief-schedule-final.log`. This is a partial V1-A milestone; the outbox is a local metadata ledger, not external delivery or a brief-content archive.

### E — Calendar, follow-up, and notification control

- Read-only Google preparation is limited to a disabled manifest of proposed `.readonly` scopes and GET-only Calendar/Gmail/Drive operations. `GET /api/integrations/google/readiness` performs no OAuth, credential lookup, network request, real account linking, or write/send/delete/publish action; a live Google integration requires separate explicit approval.
- Evidence: the complete Rex suite passed **113 tests in 16.90s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1495 passed, 10 skipped, 16 deselected, 3 failed in 170.04s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-google-readonly.log`. This is preparation evidence only, not a measured live Google integration or quality claim.
- Offline integration-factory proof constructs only the existing synthetic Calendar/Gmail/Drive adapters. `create_integration()` rejects unknown/live providers and scenarios, and `SyntheticIntegration.fetch()` fails closed if an adapter returns live, network-enabled, non-data-only, or non-synthetic metadata. `GET /api/integrations/factory/{provider}` and the integration catalog expose only these simulations; no HTTP client, credential lookup, OAuth flow, live-provider registry, or real account connection is enabled.
- Evidence: the complete Rex suite passed **129 tests in 17.97s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1511 passed, 10 skipped, 16 deselected, 3 failed in 170.53s**; the failures remain outside Rex in the same three known tests. Full-run log: `/tmp/rex-full-repo-factory.log`. This proves offline factory wiring only, not a live integration or provider quality.
- Telegram channel preparation is a disabled catalog/readiness manifest only. It reads no bot token, exposes no send/publish route, and performs no network or external delivery; activation requires separate explicit approval.
- Evidence: the complete Rex suite passed **115 tests in 17.22s**; Ruff, Bandit, Python compilation, JavaScript syntax checks, and `git diff --check` passed. The full repository run reached **1497 passed, 10 skipped, 16 deselected, 3 failed in 168.61s**; the failures remain outside Rex in `test_linkguard.py::test_health_blocklist_freshness_check`, `test_ops.py::test_backup_then_restore_really_recovers`, and `test_repair.py::test_syntax_error_never_reaches_sandbox`. Full-run log: `/tmp/rex-full-repo-channels.log`. This is disabled-preparation evidence only, not an activated channel or delivery test.
- Local day/week/agenda calendar, event creation/editing, conflict/buffer analysis, and invitation drafts without sending (E1 is complete above; live calendar sync remains disabled).
- Grouped notification center, per-type disable controls, task digest timing/frequency caps, and consented in-app channel preferences (E2a/E2b complete; brief digest/cap scheduling enforced in PR #65).
- Owner-scoped local missed-promise acknowledgement and snooze are complete (E3); neutral reschedule/complete/drop actions and external delivery remain outside scope.

### F — Security, PWA, portability, and acceptance evidence

- External/cache/backup erasure assurance and production key rotation/recovery (F1 authentication/security evidence, F2 local derived-store deletion, F3 local PWA contracts, F4 open-format fresh-store provenance restore, and F5 synthetic fresh-process encrypted recovery/expiry evidence are complete above).
- Real keyboard/screen-reader/contrast and install/offline/push-limit tests on declared devices (F3 local markup, contrast, manifest, and mocked offline-shell contracts are complete above).
- Production key rotation/recovery and production deletion/expiry certification remain outside the optional encryption batch; authenticated backup envelopes, offline SQLCipher migration, F4 open-format fresh-store restore, and F5 synthetic fresh-process encrypted recovery/session/approval expiry checks are implemented locally.
- End-to-end synthetic acceptance evidence with numerator, denominator, environment, data type, and date.

## Later tiers and external boundaries

- V1-B: invited tester consent/isolation, measured real tasks, defect closure, and officially authorized read-only integrations only.
- V1-C: deployment, monitoring, alerts, rollback, kill switches, domain/legal verification, and public-launch gates.
- No live Google/Telegram/voice/model/search/provider connection, payment, publishing, or real external approval is enabled in this repository batch.

## D1 — consent-gated personalization workflows

- Added `rex/personalization.py` and the `Store(PersonalizationMixin)` integration.
  Proposal creation is an explicit offline operation; chat does not automatically infer
  or save preferences. Proposal state includes owner, category/key, proposed value,
  previous value/consent/confirmation time, and `proposed`, `applied`, `rolled_back`, or
  `rejected` status.
- Added owner-scoped list/create plus confirmed apply/rollback/discard routes under
  `/api/personalization/proposals`. Manual creation requires explicit initial consent;
  all apply/rollback/discard mutations require `confirm: true`. Detector-created proposals
  start with `consent: false` and require both `consent: true` and `confirm: true` to apply.
  Values are allowlisted; arbitrary model-generated values are rejected.
- Added explicit `GET|POST /api/personalization/corrections`. Only the same canonical
  preference key and canonical corrected value repeated within 30 days trigger a proposal;
  aliases are deduplicated, different values are independent, and imports/undo/restores/
  model writes/memory corrections are excluded. Narrow explicit chat preference corrections
  use the same path without changing existing memory correction behavior.
- Apply/rollback operate only on preference rows; they do not mutate model configuration,
  issue a notification, contact a provider, or claim external delivery. Rollback restores
  captured prior state or removes a preference that did not previously exist.
- Backups validate and restore proposal/rollback metadata and correction patterns with
  fresh local ids and remapped references before mutation. Account deletion preview and
  final cleanup include both owner-scoped tables. Existing immediate/enabled preferences
  remain unchanged.
- Bounds: 100 proposal records and 100 correction-pattern rows per owner; 200-character
  input values and 180-character proposal identifiers. No model-based semantic parsing or
  external preference service is claimed. D2 provides only the bounded follow-up grammar
  documented in `rex/README.md`;
  general NLP and unrestricted ambiguous-intent resolution remain outside this batch.

## D2 — bounded follow-up resolution and ambiguity handling

- `RexService` now carries candidate context only through the latest user/reply pair and
  explicit clarification replies. It resolves current owner-scoped goal, task, and memory
  rows; stale, mixed-type, cross-owner, and multiple candidates produce clarification
  metadata rather than a mutation.
- Added Arabic/Arabizi/English pronoun and object ellipsis forms, first-through-fifth
  ordinal selection, and structured multi-match responses for direct goal/memory commands.
  Unique candidates can use existing local complete/delete/correct operations; reminder
  editing remains an explicit clarification rather than an inferred reschedule.
- Added deterministic negated-command no-ops and correction negation for the documented
  Arabic/Arabizi/English forms. Multiword corrections require punctuation to avoid
  confusing a negated command with a replacement value. Facts containing negation retain
  their original content and case.
- Ambiguity responses expose a reason and at most five candidate summaries. No candidate
  means no first-row fallback. This is not general NLP, unrestricted negation, or a claim
  of complete ambiguous task-title resolution; no external action was added.

## F6 — bounded authentication rate-limit and security evidence

- Added persistent limiter pruning with a 1,000-row cap, additive window/LRU indexes, and
  protection for the attempt just recorded during same-timestamp eviction.
- Added regression coverage for hashed identity isolation, persistence/expiry, bounded
  cleanup, signup/login shared throttling, credential non-storage, and `X-Frame-Options:
  DENY` alongside the existing security headers.
- Evidence: **9 focused security tests**, **231 Rex tests**, and **1618 repository tests**
  passed (**10 skipped, 16 deselected**); static checks passed.
- Limits: local per-process fixed-window limiting only, not distributed production rate
  limiting. LRU eviction under extreme unique-key pressure can forget a window. No real
  proxy identity, credentials, external service, or secret handling was introduced.

## F7 — PWA accessibility and offline acceptance contracts

- Added a broader static shell audit for all form controls, duplicate IDs, button types,
  ARIA references, local assets, and keyboard/reduced-motion styles. Restored visible
  focus outlines for inputs, textareas, and the skip-link main target.
- Expanded the Node service-worker contract to cover `/api`, `/api/*`, non-GET and
  cross-origin bypasses, offline navigation, and offline static assets; bumped the static
  cache to `rex-v1-static-v13`.
- Evidence on 2026-12-18 UTC (Python 3.11.2, Node v22.22.3): **3/3 focused PWA tests**,
  **231/231 Rex tests**, and **1618/1618 repository tests** passed (**10 skipped, 16
  deselected**); static checks passed.
- Limits: static assertions and Node VM evidence only. Real browser, screen-reader,
  declared-device install/offline/push-limit testing remains outside this batch. No push
  subscription, external delivery, or external asset was added.

## Completed batch: disabled channel and voice preparation boundaries (WhatsApp, Telegram, voice)

> **Historical / superseded (2026-12-18):** WhatsApp was removed from the Rex scope by owner decision; the WhatsApp parts of this section are a historical record only and are no longer operative. The Telegram and voice parts, where present, are unaffected by this note.

Implemented and tested together:

1. WhatsApp preparation (`rex/whatsapp.py`): a disabled readiness manifest with explicit activation blockers (owner approval, official verification, zero-spend cost review, durable consent store, privacy/support readiness, synthetic-number end-to-end tests), the official-route label, forbidden unofficial-automation list, and plain-Arabic alternative channels; a five-template Arabic registry covering reminder, approval request, task completion, delivery update, and support reply, each with variables, 24-hour expiry, and opt-out wording; deterministic template validation that rejects missing/extra/overlong variables, control and bidi-override characters, and credential-shaped content instead of rendering it; process-local opt-in/opt-out records with synthetic letter-led contact labels (a phone number cannot be recorded), purpose/surface allowlists, and withdrawal propagation that suppresses that contact's queued messages; an explicit 24-hour conversation-window model; and a deterministic delivery simulator whose five states (accepted, read, failed, blocked, template-rejected) stay separate, with consent and window as hard gates.
2. Telegram preparation: the existing disabled manifest gained explicit activation blockers (owner approval, official bot registration with test-bot evidence, identity/group isolation before production live).
3. Voice preparation: the existing `ar-SY` readiness manifest gained future capabilities (speech-to-text, transcript correction, text fallback, TTS only after approval) and activation blockers (owner approval, free-only zero-spend route, measured Syrian dialect evidence before any dialect claim, retention/deletion policy), without adding any audio, credential, or network path.

Acceptance focus: no real sending, no token or credential lookup, no external delivery, no real phone number or message body in code, and honest `prepared` / `simulated` / `live: false` labelling (CAP-B-122, CHAN-A01..A15, CHAN-X07, CHAN-Z03, VOI-B02, LONG-B08).

Evidence: the complete Rex suite passed **245 tests in 38.24s** (237 before this batch plus 8 new); Ruff reported all checks passed; the full repository run reached **1623 passed, 10 skipped, 16 deselected, 0 failed in 121.60s**. This is disabled-preparation and simulation evidence only: no WhatsApp or Telegram message, no audio, no credential, and no external delivery was exercised, and the batch makes no activation, dialect-quality, or delivery claim.

## Completed batch: D2 defect fixes (occurrence-scoped completion, courtesy-phrase guard, honest idempotent wording)

Implemented and tested together as fixes to the reviewed D2 defects, without changing the documented D1 boundary (the correction-pattern detector remains not implemented):

1. Chat task completion is now occurrence-scoped: `_complete_task_followup` resolves the current open occurrence (already-due first, else earliest upcoming) through `store.complete_occurrence`, so a recurring series stays `pending`, advances, and reports `series_preserved: true`; a one-shot task still resolves to `done`. The whole-series `update_task(status="done")` path is no longer reachable from chat follow-ups.
2. Courtesy phrases never ask a question and never mutate: `_correction_attempt` replaces the broad negation-prefix check, and `_negation_value` refuses courtesy tokens («مو مشكلة», «لا بأس», «لا تمام», «لا شكرا», `no problem` and siblings) as correction values, with conversation history on and off. Genuine corrections («لا، English», legacy «لا French», comma/colon forms) still apply; bare correction keywords («لا», «صحح», `wrong`, …) still earn their one clarification question.
3. «لا تنسى» falls through to ordinary chat instead of a negated-forget no-op (`forget` removed from the negation verb set; genuine prohibitions such as «لا تحذف الهدف» remain safe no-ops). Re-completing an already-completed goal or task reports «من مكتمل من قبل» with `already_completed: true` instead of claiming a new action, in both the ellipsis/ordinal path and the direct «انجز هدف …» command.

Acceptance focus: every probe from the defect review is locked by a regression test in `tests/test_rex_d2_fixes.py` (6 tests): recurring/one-shot completion, five courtesy phrases in both history modes, genuine-correction preservation, «لا تنسى» plus prohibition safety, and idempotent goal wording.

Evidence: the complete Rex suite passed **251 tests in 36.02s** (245 before this batch plus 6 new); Ruff reported all checks passed; the full repository run reached **1629 passed, 10 skipped, 16 deselected, 0 failed in 122.58s**. This is deterministic local behaviour evidence only: no live model, channel, or external delivery was exercised.

## Completed batch: WhatsApp consent binding and validation fixes (review defect follow-up)

> **Historical / superseded (2026-12-18):** WhatsApp was removed from the Rex scope by owner decision; the WhatsApp parts of this section are a historical record only and are no longer operative. The Telegram and voice parts, where present, are unaffected by this note.

The independent PR #11 review raised five consent/validation defects plus one minor
note in the disabled WhatsApp preparation surface; all five are fixed with
regression tests, and the minor note is documented.

- **Consent bound to owner and purpose**: `simulate_outbound` now accepts an
  `owner` identity and blocks with `blocked_owner_mismatch` when the consent
  record belongs to a different owner, and with `blocked_purpose_mismatch` when
  the consent purpose does not equal the template's own category. `CONSENT_PURPOSES`
  was realigned from `task_update` (which no template ever produced) to the five
  real template categories. A purpose-less consent dict fails closed.
- **Withdrawal scoped to owner + purpose + contact**: `propagate_withdrawal`
  suppresses only queued messages matching the exact
  (owner, purpose, contact label) triple. A missing contact label on the record
  raises `invalid_contact_label`; queued entries missing owner or purpose raise
  `invalid_queue` instead of guessing whose queue to touch.
- **Conversation window validation**: `conversation_window` rejects boolean,
  non-finite, and negative timestamps, and an `opened_at` further in the future
  than a 300-second clock-skew tolerance, so a future or infinite opening can
  never manufacture an open window. `consent_record` likewise rejects boolean
  and non-finite `now`.
- **Arabic template typo**: all five templates and the opt-out wording used the
  broken verb «ررد»/«ردد»; corrected to «ردّ» (shadda), asserted by test.
- **`bidi_safe` claim matches behavior**: the unsafe-character set now also
  rejects LRM (U+200E), RLM (U+200F), ZWSP (U+200B), BOM (U+FEFF), and the C1
  range (U+0080–U+00A0) — written as explicit `chr()` codepoints, not invisible
  literals — while Arabic shaping joiners (U+200C/U+200D) remain allowed, and
  the `bidi_safe: True` claim now holds for everything accepted.
- **Minor note (documented, not code)**: the API `/simulate` endpoint's
  `opted_in`/`window_opened_at` request fields are simulation inputs that
  self-satisfy the gates by construction; the route docstring now states that
  activation must source consent and the conversation window from durable
  owner-scoped records, never from request fields. Per-surface label
  digit-caps are left for the activation batch that introduces durable records.

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_whatsapp.py`: **11 passed / 0.74s** (7 existing + 4 new regression tests for owner/purpose binding, window timestamp rejection, consent-time rejection, and the bidi claim);
- Rex suite `tests/test_rex_*.py`: **246 passed / 29.54s**;
- full repository `pytest -q`: **1633 passed, 10 skipped, 16 deselected, 0 failed / 118.41s** (1629 at the previous batch + 4 new tests);
- ruff check clean, bandit on `rex/whatsapp.py` clean, `py_compile` clean.

Not done here (honest limits): the D1 correction-pattern detector stays
documented as not implemented; no durable consent store, no label format
enforcement, and no activation of any channel — activation and merge remain
explicitly gated on approval and on the coordinating merge owner.

## Completed batch: deepened disabled Syrian voice preparation (STT/TTS boundaries, transcript correction, text fallback, retention, ar-SY evidence plan)

Extends the disabled `ar-SY` voice surface with explicit per-modality
boundaries and a bounded correction flow. Simulation only: no audio is
generated or processed, no engine or credential is read, and no network call
is made anywhere in this batch.

- **STT readiness boundary** (`GET /api/voice/syrian/stt-readiness`): disabled
  manifest with `audio_input_accepted: false`, `engine: null`,
  `engine_lookup/credential_lookup: false`, blocked capabilities
  (`audio_upload`, `microphone_capture`, `cloud_stt`, `voice_biometrics`,
  `speaker_identification`), and non-actions stating no audio is captured and
  a simulated transcript is never presented as recognised speech.
- **TTS readiness boundary** (`GET /api/voice/syrian/tts-readiness`): disabled
  manifest with `audio_generated: false`, `engine: null`, no credential read,
  and `external_tts`/`voice_cloning`/`audio_delivery` blocked.
- **Transcript correction flow** (`POST /api/voice/syrian/transcript/simulate`
  and `/correct`): owner-bound (like consent records — another owner's
  transcript cannot be corrected), two honest sources only
  (`simulated_stt` stand-in text, `typed_fallback`), bounds at 4000
  characters with control-character/empty/Unicode rejection, before/after
  sha256 audit with a `changed` flag, and `audio_processed: false` on every
  record. The correction endpoint re-derives the transcript inside a single
  request: stateless by design, consistent with no storage.
- **Text fallback**: `text_fallback_status()` is embedded in the STT manifest —
  while STT is disabled, input falls back to the existing bounded typed-text
  preview route (`/api/voice/syrian/text-preview`); `audio_required: false`.
- **Retention policy** (`GET /api/voice/syrian/retention` +
  `TRANSCRIPT_RETENTION_POLICY`): `storage: none`, text lives only inside a
  single request/response, zero durable copies, persistent audit keeps sha256
  hashes only (never raw text), `audio_retained: false`,
  `network_retention: never`; the policy states explicitly that no deletion
  endpoint exists because no durable copy exists — and that LONG-B08's live
  retention/deletion/approval-confirmation review still blocks any hands-free
  or live claim.
- **Measured ar-SY evidence plan** (`syrian_dialect_evidence_plan`, surfaced in
  the readiness manifest): `status: planned_not_run`, `measured: false`, four
  planned stages (corpus assembly → STT WER/CER → TTS human intelligibility →
  report), 200-utterance corpus target with named coverage buckets, metrics
  and thresholds fixed before any run, free-only with no paid fallback, and a
  claim rule that no dialect/pronunciation/quality claim may be made until raw
  counts — including failures — are recorded in this document (VOI-B02).

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_voice.py`: **14 passed / 1.16s** (8 existing + 6 new regression tests covering STT/TTS boundaries, owner-bound correction, zero-copy retention, the unmeasured evidence plan, and the authenticated stateless API flow);
- Rex suite `tests/test_rex_*.py`: **255 passed / 31.80s** (246 at the previous batch + 6 new + 3 from merged PR #12);
- full repository `pytest -q`: **1642 passed, 10 skipped, 16 deselected, 0 failed / 118.52s** (1633 at the previous batch + 9);
- ruff check clean, bandit on `rex/voice.py` clean, `py_compile` clean, `git diff --check` clean.

Not done here (honest limits): no audio capture, generation, or processing of
any kind; no STT/TTS engine is selected, installed, or contacted; the ar-SY
plan is a plan — nothing was measured and no dialect claim is made; no
durable transcript store exists (so no deletion flow is needed or faked); the
D1 correction-pattern detector stays documented as not implemented. Channel
and voice activation remain gated on Ali's explicit approval; Instinct
coordinates merges.

## Completed batch: deepened disabled Google read-only preparation (scope manifests, GET-only catalogs, consent blockers, synthetic fixture evidence, fail-closed scopes)

Extends the disabled Google preparation surface without OAuth, credentials, or
network access of any kind. Every route in this batch is a policy manifest or
local fixture read; nothing contacts Google.

- **Per-service readonly scope manifests**
  (`GET /api/integrations/google/manifests?service=…`): for each of calendar,
  gmail, and drive — the `.readonly` scope, a GET-only operation list, the
  permanent blocked-operation set (`insert`, `create`, `update`, `patch`,
  `delete`, `trash`, `send`, `publish`, `share`, `upload`, `move`,
  `modify_labels`, `empty_trash`), an explicit consent block
  (`required: true`, `granted: false`, `status: not_requested`,
  `write_scopes_requested: false`, revocable-when-granted), shared activation
  blockers (owner approval, free-only zero-spend with no paid fallback,
  least-privilege scope review, synthetic fixture evidence before any
  real-account test, credential/network review before a first live request),
  plus a per-service blocker that any scope expansion needs a new explicitly
  approved batch. Unknown services fail closed (`IntegrationError` → 422).
- **GET-only operation catalogs** (`GET /api/integrations/google/operations`):
  the catalog grew from 3 to 5 reads (`calendar.list`, `calendar.events.list`,
  `gmail.list`, `gmail.labels.list`, `drive.list`), each `method: GET` on an
  allowlisted `.readonly` scope and a `https://www.googleapis.com/` endpoint.
  `validate_readonly_catalog()` enforces exactly those three properties and is
  invoked at import (a broken shipped catalog never loads silently) and at the
  start of every builder; it also accepts a caller-supplied catalog so tests
  can prove POST methods, non-allowlisted scopes, non-Google endpoints, and
  empty catalogs all fail closed. `write_operations_allowed: false`.
- **Fail-closed unknown scopes**: `resolve_readonly_scope()` accepts only the
  three `.readonly` allowlist entries and rejects everything else — including
  the near-miss `.../calendar` (no suffix) and `.../gmail.modify` — and the
  operations endpoint rejects unknown `service=` and `scope=` query values
  with 422. Unknown operations on the original readiness route keep failing
  closed as before.
- **Synthetic fixture evidence** (`GET /api/integrations/google/fixture-evidence`):
  runs the local `rex.integrations` fixture factory for calendar/gmail/drive
  and records per service: `synthetic: true`, `source: synthetic://…`,
  `mode: simulation`, `item_count: 2`, the `synthetic-*` item ids, and a
  deterministic sha256 of the payload — proving what the readonly preparation
  would read, with `real_account_data: false`, `network_used: false`,
  `credential_lookup: false`, and `live: false` on every entry. Two runs at
  the same clock produce byte-identical evidence.
- **Consent/activation blockers** are stated in the manifests and on the
  readiness plan (`consent_required: true`, `consent_granted: false`); no
  consent screen, OAuth client, or credential exists or is looked up.

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_google_readonly.py`: **8 passed / 1.05s** (3 existing + 5 new regression tests covering manifests/consent/blockers, GET-only catalog with fail-closed filters, scope resolution and catalog validation, deterministic fixture evidence, and the authenticated 401/422 API surface);
- Rex suite `tests/test_rex_*.py`: **263 passed / 36.07s** (255 at the previous batch + 5 new + 3 from merged PR #15);
- full repository `pytest -q`: **1650 passed, 10 skipped, 16 deselected, 0 failed / 122.86s** (1642 at the previous batch + 8);
- ruff check clean, bandit on `rex/google_readonly.py` clean, `py_compile` clean, `git diff --check` clean.
- Post-merge with PR #17 (specialist/factory approval proofs, resolved by keeping both additive sides): Rex suite **270 passed / 34.88s**, full repository **1657 passed, 10 skipped, 16 deselected, 0 failed / 119.71s**, ruff/bandit/py_compile/`git diff --check` clean — the exact combined state pushed for PR #18.

Not done here (honest limits): no OAuth flow, no credential or environment
lookup, no network request, no real account linking, and no write/send/delete
capability anywhere in this batch; fixture evidence proves synthetic data
sources only — it is not an accuracy, account, or live-integration claim; the
three `.readonly` scopes are proposals for a future explicitly approved batch,
not a statement that a Google OAuth client or consent screen exists. Instinct
coordinates merges; activation remains gated on Ali's explicit approval.

## Completed batch: specialist evidence and approval-gated synthetic factory proposals

- Specialist review now preserves both helper verdicts and cross-review evidence in service proposal responses. Reviewer exceptions become explicit vetoes while the other helper still runs; inconsistent approval requirements, malformed normalized arguments, and non-JSON numeric proposal values fail closed without execution or approval creation.
- Factory proposals reuse the existing owner-scoped approval store. `POST /api/integrations/factory/proposals` creates a pending, exact-payload proposal; approval is a separate CSRF-protected human action; execution requires the approved status and exact payload, consumes the approval once, and returns only validated synthetic fixture data. Owner isolation, payload tampering, replay, unknown providers/scenarios, unsafe adapter metadata, and the generic approval execution route are covered by regressions.
- Evidence on 2026-12-18 UTC: the complete Rex suite passed **265 tests in 38.11s**; the full repository run passed **1652 tests, 10 skipped, 16 deselected, 30 warnings in 130.08s**. Ruff, Bandit, Python compilation, Node syntax checks, and `git diff --check` passed. Full-run log: `/tmp/specialist-factory-rebased-final.log`.
- Limits: this is deterministic local review and simulated fixture-fetch evidence only. No live provider/model/notification call, external delivery, real account connection, measured specialist quality, deployment, or merge was performed.

## Completed batch: deepened disabled Telegram preparation (command catalog, directed-mention rules, loop/duplicate evidence, consent and activation blockers)

Extends the disabled Telegram surface with prepared manifests and a local
decision simulator. Simulation only: no token lookup, no network, no sending —
every outcome is a decision label with `messages_sent: 0`.

- **Bot command catalog** (`GET /api/channels/telegram/commands`): four
  proposed commands (`/start`, `/stop`, `/help`, `/status`), each
  `prepared_not_wired` with `requires_live_bot: true`, `network_enabled:
  false`, `sending: false`, and planned behavior that explicitly states no
  message is sent; `/start` and `/stop` carry consent effects (record/revoke
  intent for a per-chat consent flow that is not stored). Group addressing
  requires `/command@botname`. Blockers: activation approval, token lookup
  disabled until approval, consent flow proven before any response or send.
- **Directed-mention rules** (`GET /api/channels/telegram/mentions`): groups
  respond only on explicit @bot mention, a direct reply to the bot, or an
  addressed `/command@botname`; ambient group messages, replies to other
  members, unmentioned forwards, self-authored messages (loop guard), and
  already-handled (chat, message) pairs (duplicate guard) are ignored.
  Private chats require per-chat consent. Rules are prepared policy only —
  no live bot enforces them.
- **Duplicate/loop prevention evidence**
  (`POST /api/channels/telegram/simulate-updates`): a strict, bounded
  synthetic update stream (≤50 updates, bounded fields, unknown fields and
  bad types rejected with 422) is run through the prepared rules in order —
  loop guard (self-authored), duplicate guard on the (chat, message) pair,
  per-chat consent, directed-mention gate — returning per-update
  `would_respond`/`ignored` decisions with reasons, counts by reason,
  `duplicate_ignored`, `loop_ignored`, and `messages_sent: 0`. The same
  stream yields byte-identical decisions (deterministic). A decision label is
  explicitly not a send.
- **Consent and activation blockers**: readiness gained a consent policy
  (`required: true`, `granted: false`, `status: not_requested`,
  `scope: per_chat_opt_in_before_any_response_or_send`, `revocable: true`,
  `stored: false` — no consent record exists and the simulation fails closed
  without an explicit consented flag) and three added activation blockers
  (token lookup stays disabled until approval; per-chat consent flow proven
  before any response or send; directed-mention, duplicate, and loop
  prevention evidence recorded before group use), alongside the original
  owner-approval, bot-registration, and CHAN-Z02 isolation blockers. The
  existing blocked capabilities (send/delete/publish/account-link) are
  unchanged, and there is deliberately no send route.

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_telegram.py` + `tests/test_rex_channels.py`: **8 passed / 0.80s** (6 new Telegram regression tests + 2 existing channel tests unchanged);
- Rex suite `tests/test_rex_*.py`: **276 passed / 35.09s** (270 at the previous batch + 6 new);
- full repository `pytest -q`: **1663 passed, 10 skipped, 16 deselected, 0 failed / 122.01s** (1657 at the previous batch + 6);
- ruff check clean, bandit on `rex/telegram.py` clean, `py_compile` clean, `git diff --check` clean.

Not done here (honest limits): no bot token is read (the env name is declared
only), no network request, no message sent, and no command handler is wired to
a real bot — the catalog and rules are prepared policies, and the simulator's
`would_respond` is a local label under those policies, not delivery evidence.
Per-chat consent exists as a fail-closed policy block, not a stored record.
Group-visibility and identity isolation (CHAN-Z02) remain unproven until an
explicitly approved test-bot batch. Instinct coordinates merges; activation
remains gated on Ali's explicit approval.

## Completed batch: durable WhatsApp consent preparation (store design, withdrawal evidence, template lifecycle)

> **Historical / superseded (2026-12-18):** WhatsApp was removed from the Rex scope by owner decision; the WhatsApp parts of this section are a historical record only and are no longer operative. The Telegram and voice parts, where present, are unaffected by this note.

Deepens the disabled WhatsApp surface around durable consent — as a **design**,
**evidence**, and **lifecycle** batch. Simulation only: no table is created, no
row is written, no credential is read, no network is used, and no message is
sent (`messages_sent: 0` everywhere).

- **Owner/purpose-bound consent store design**
  (`GET /api/channels/whatsapp/consent-design`): a future schema with two
  tables — `whatsapp_consent` (current state per exact
  owner/purpose/contact triple; CHECK-allowlisted `purpose` and `surface`;
  `opted_in IN (0,1)`; synthetic contact labels, never phone numbers) and
  `whatsapp_consent_event` (append-only before/after audit) — plus three
  indexes led by `UNIQUE (owner_user_id, purpose, contact_label)` so consent
  for one owner or purpose can never satisfy another. Invariants: owner +
  purpose + contact required on every row, unknown values fail closed,
  withdrawal updates only the exact triple and appends an event, opted-out
  rows are retained as revocation evidence, suppression reads the same triple
  before any send (CHAN-A06). The design is executable: `validate_consent_row`
  rejects rows missing the triple, phone-shaped owners or labels, unknown
  purpose/surface/fields, non-boolean `opted_in`, and non-finite/bool
  timestamps. Migration v7→v8 is `designed_not_applied`; `implemented: false`,
  `durable_records_written: 0`; blockers: owner approval (CHAN-A06), store
  implementation + migration tested in its own batch, evidence re-run against
  the real store, zero-spend review.
- **Withdrawal propagation evidence**
  (`GET /api/channels/whatsapp/withdrawal-evidence`): five deterministic
  scenarios over synthetic consent and queues — (1) scoped triple suppression
  suppresses exactly the two matching entries and keeps the four
  cross-owner/cross-purpose/cross-contact entries with
  `external_delivery: false`; (2) queue entry missing owner → `invalid_queue`;
  (3) missing purpose → `invalid_queue`; (4) record missing contact label →
  `invalid_contact_label`; (5) opted-in record → `invalid_consent`. All five
  `passed` (`all_passed: true`), `fail_closed_incidents: 4`,
  `messages_suppressed: 2`, `messages_remaining: 4`, byte-identical across
  runs at a fixed clock.
- **Template lifecycle**
  (`GET /api/channels/whatsapp/template-lifecycle`,
  `POST .../template-lifecycle/transition`): seven designed states
  (`draft, validated, approval_pending, approved, active, paused, retired`)
  with a transition map; **current states are measured**, not asserted — each
  shipped template is run through local `validate_template` with shipped
  sample variables and lands at `validated` (none approved, none active).
  `active` is unreachable: `transition_template` refuses every `-> active`
  with `activation_blocked` regardless of the approval flag; `approval_pending
  -> approved` requires the explicit simulated approval flag and reports
  `activated: false`; `retired` is terminal; illegal/no-op/unknown-state/
  unknown-template transitions all fail closed. Every result is a simulated
  label with `sending: false`, `messages_sent: 0`.

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_whatsapp_durable.py` + `tests/test_rex_whatsapp.py`: **17 passed / 0.87s** (6 new durable-consent regression tests + 11 existing WhatsApp tests unchanged);
- Rex suite `tests/test_rex_*.py`: **282 passed / 33.62s** (276 at the previous batch + 6 new);
- full repository `pytest -q`: **1669 passed, 10 skipped, 16 deselected, 0 failed / 125.65s** (1663 at the previous batch + 6);
- ruff check clean, bandit on `rex/whatsapp_durable.py` clean, `py_compile` clean, `git diff --check` clean.

Not done here (honest limits): no durable store is implemented or migrated —
this is design plus fail-closed row validation, not a database; evidence runs
against synthetic in-memory queues only and is not a delivery or audit-trail
claim about a real store; lifecycle transitions are labels, never publication
or sending; no credential or network is touched. The durable store
implementation, migration, and re-run of this evidence against it remain
explicit activation blockers (CHAN-A06). Instinct coordinates merges;
activation remains gated on Ali's explicit approval.

## Completed batch: disabled voice evidence (correction audit trail, retention deletion proof, ar-SY harness with synthetic corpus)

Deepens the disabled `ar-SY` voice surface with three evidence artifacts.
No audio, no engines, no credentials, no network — every output is a local
structure or certificate.

- **Transcript correction audit trail**
  (`POST /api/voice/syrian/transcript/audit`, `/audit/validate`): an
  append-only, hash-only trail built by replaying a correction sequence
  through the existing owner-bound correction flow. Entries carry `seq`,
  `before_sha256`/`after_sha256`, `changed`, and allowlisted `source` —
  never raw text (a recursive scan of the whole structure finds zero
  `text`/`corrected_text` keys). Validation is fail-closed: strict field
  allowlists on trail and entries, contiguous 1-based `seq`, sha256-format
  digests, `hashes_only: true` / `raw_text_included: false`, and **chain
  linkage** — entry 1 anchors to the trail's `root_sha256` (the original
  transcript digest) and every later entry must continue the previous
  `after_sha256`, so any tamper breaks the chain and is rejected. Output is
  self-validated before it is returned; identical inputs at a fixed clock
  produce byte-identical trails.
- **Retention deletion proof** (`POST /api/voice/syrian/retention/proof`):
  a certificate over a transcript record (plus its trail when corrections
  exist): recursive raw-text scan before (`>= 1`) and after (`0`, enforced —
  survival raises), `text_purged: true`, `durable_copies_before/after: 0/0`
  (nothing was ever persisted), `hashes_retained` (original transcript digest
  plus every trail `after_sha256`), a deterministic `certificate_sha256` over
  the canonical purged structure, `audio_retained: false`,
  `network_retention: never`, and a statement that no durable copy existed
  before deletion — this is proof about in-process structures, not a claim of
  stored-then-deleted data.
- **ar-SY measurement harness**
  (`GET /api/voice/syrian/ar-sy-harness`): a 30-item **synthetic text
  corpus** across exactly the six coverage buckets declared in the dialect
  evidence plan (`syrian_lexicon_items`, `msa_baseline_items`,
  `code_switch_fr_en`, `numbers_and_dates`, `short_commands`,
  `latin_script_noise` — five items each, unique `syn-*` ids) with measured
  corpus properties: per-bucket counts, `all_plan_buckets_present`, and
  script composition (Arabic-letter ratio over the whole corpus). Engine
  quality metrics — WER, CER, human intelligibility — are declared with
  `status: not_run`, `engine_used: null`, and an explicit `requires:
  approved free-only …` gate; `engine_quality_measured: false`,
  `engines_used: []`, `plan_status: planned_not_run`, and the plan's claim
  rule are surfaced verbatim. No dialect claim is made.

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_voice_evidence.py`: **5 passed / 0.64s** (hash-only chain-linked trail + determinism + bounds, tamper fail-closed validation incl. broken chain/root/seq/digest/raw-text/unknown fields, deletion proof with zero raw text and deterministic certificate, harness corpus/engines-not-run, authenticated API with 401/403/422 and `/speak` still 404/405);
- Rex suite `tests/test_rex_*.py`: **300 passed / 37.83s** (295 at baseline after PR #21 + 5 new);
- full repository `pytest -q`: **1687 passed, 10 skipped, 16 deselected, 0 failed / 129.07s**;
- ruff check clean, bandit on `rex/voice_evidence.py` clean, `py_compile` clean, `git diff --check` clean.

Not done here (honest limits): no audio is generated or processed, no engine
is selected or contacted, and no credential is read — engine metrics stay
`not_run` by design. The synthetic corpus validates the harness plumbing, not
dialect coverage or quality; it is not a recording, transcript, or corpus
claim. The audit trail and deletion proof operate on in-process structures:
they prove chain integrity and absence of raw text/durable copies in what
this code produced, not an audit trail or deletion against a future durable
store. The D1 correction-pattern detector stays documented as not
implemented. Activation remains gated on Ali's explicit approval; Instinct
coordinates merges.

## Completed batch: disabled Google write preparation contracts (approval-gated proposals, scope escalation blockers, synthetic evidence)

Layers write *contracts* onto the read-only Google surface without enabling a
single write. No OAuth, no credentials, no network — and execution is
refused unconditionally.

- **Approval-gated write proposals**
  (`GET /api/integrations/google/write-proposals`,
  `POST .../write-proposals/propose`, `POST .../write-proposals/execute`):
  three proposed write operations (`calendar.insert` POST, `gmail.send`
  POST, `drive.delete` DELETE), each naming the write scope it *would*
  require. A proposal is an owner-bound contract: `status:
  pending_approval`, `approval_required: true`, `execution:
  blocked_in_preparation`, `writes_executed: 0`, and a tamper-evident
  16-hex `proposal_id` derived from (operation, owner, requested_at) —
  `_validate_write_proposal` recomputes it, so any field tamper fails as an
  invalid proposal before the refusal. **Execution always refuses**:
  `execute_write_proposal` validates then raises with "no approval flag
  executes a Google write" for `approved` both false and true (and rejects
  non-boolean flags). Unknown operations, missing owners, and non-finite
  timestamps fail closed at proposal time.
- **Scope escalation blockers**
  (`GET /api/integrations/google/write-scopes`): `requested_write_scopes`
  is permanently `[]`; six write scopes (`calendar`, `calendar.events`,
  `gmail.send`, `gmail.modify`, `drive`, `drive.file`) are listed as
  forbidden alongside the three allowed `.readonly` scopes;
  `escalation_policy` states that expanding the readonly allowlist requires
  a new explicitly approved batch and is blocked in preparation.
  `resolve_write_scope` rejects **every** input — write scopes, readonly
  scopes, empty, `None`, non-strings — with an escalation-blocked error,
  and any supplied `?scope=` query parameter turns the whole route into a
  422.
- **Synthetic evidence** (`GET /api/integrations/google/write-evidence`):
  one proposal per operation, each executed against (attempted) and
  **refused**, with the refusal reason recorded:
  `proposals_created: 3`, `executions_attempted: 3`, `executions_refused: 3`,
  `writes_executed: 0`, `all_refused: true` — plus the synthetic fixture
  targets per service (`synthetic://` source, two `synthetic-*` ids each,
  `real_account_data: false`) a future write would have touched. Runs are
  byte-identical at a fixed clock. `oauth_enabled`, `credential_lookup`,
  `network_enabled`, `external_delivery` all false throughout.

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_google_write.py`: **6 passed / 0.69s** (catalog gates, owner-bound tamper-evident proposals, unconditional execution refusal incl. tampered/forged/wrong-status inputs, fail-closed scope resolution for every input shape, refusal evidence with synthetic targets and determinism, authenticated API with 401/403/422 and existing readiness unchanged);
- Rex suite `tests/test_rex_*.py`: **321 passed / 40.46s** (315 at baseline after PR #23 + 6 new);
- full repository `pytest -q`: **1708 passed, 10 skipped, 16 deselected, 0 failed / 131.85s**;
- ruff check clean, bandit on `rex/google_write.py` clean, `py_compile` clean, `git diff --check` clean.

Not done here (honest limits): no write is executed, no proposal leaves the
process, no OAuth flow or credential is read, and no network request happens
— the refusal paths are the product. Proposals are contracts, not approval
records: nothing here interacts with the real approval store, and
`pending_approval` never advances. Scope blockers are policy enforcement in
code, not a Google-side configuration claim. Synthetic evidence shows local
fixture targets only, not account state. Live Google writes remain a future
explicitly approved batch (CHAN-A12/CHAN-A13). Instinct coordinates merges;
activation remains gated on Ali's explicit approval.

## Completed batch: disabled Telegram durable consent and revocation evidence (owner-bound store design, /stop propagation, duplicate guard hardening)

Simulation only — no bot token, no network, no sending, no database write.
The store exists as DDL and validated row templates; every runtime output is
evidence with counters pinned to zero.

- **Owner-bound opt-in/opt-out store design**
  (`GET /api/channels/telegram/consent/store`): `telegram_consent` DDL with
  `PRIMARY KEY (chat_id, owner_user_id)` — exactly one consent row per owner
  per chat, so duplicate opt-ins cannot accumulate — plus the second-level
  `telegram_processed_updates` dedup table with
  `PRIMARY KEY (update_id, owner_user_id)` and
  `INSERT ... ON CONFLICT DO NOTHING`. Command mapping: `/start`→`opted_in`,
  `/stop`→`opted_out` (both previously documented as "not stored"; this is
  the storage design). `telegram_consent_row` validates chat/owner ids
  (bounded, whitespace-free, control-character-free — one shared
  `_is_valid_id` rule, also enforced by the ledger), allowlisted states
  (`opted_in`, `opted_out`,
  `pending_opt_in`), and finite timestamps — every failure raises
  `TelegramPreparationError` (422 via the route). Everything
  `designed_not_applied`, `durable_records_written: 0`.
- **/stop propagation** (`POST /api/channels/telegram/consent/stop`): a
  six-step chain — command ingest → owner-binding check → consent revocation
  (`opted_in`→`opted_out`, `revoked_at` fixed clock, store
  `designed_not_applied`) → pending-outbound suppression (each synthetic
  message id recorded) → future-send gate (`consent_state must be opted_in
  to send`) → acknowledgement `not_sent_in_preparation`. Owner-bound: a
  `sender_user_id` that differs from `owner_user_id` fails closed with 422
  ("owner-bound revocation"). Counters: `messages_suppressed: n`,
  `future_sends_blocked: true`, `acknowledgement_sent: false`,
  `durable_records_written: 0`, `messages_sent: 0`. Blank/oversized ids,
  >50 pending entries, non-list inputs, and non-finite clocks all raise.
- **Duplicate guard hardening**
  (`POST /api/channels/telegram/consent/duplicate-guard`): feeds consent
  events through the durable-guard design — each unique `update_id` maps to
  exactly one designed consent write, replays are skipped
  (`duplicate_writes_suppressed`, ledger reason
  "update_id already in telegram_processed_updates"), unknown event kinds
  are rejected without processing, and malformed entries (missing, blank,
  whitespace-padded, control-character, or oversized
  ids) are rejected in-ledger with `consent_write: 0` — a padded variant
  like `" synthetic-u1 "` can neither count as a unique event nor poison
  the dedup set, so `processed + skipped_duplicates + rejected_invalid ==
  events_total` always partitions the ledger. Hardening notes state
  the delta vs the per-simulation in-memory set in
  `simulate_update_decisions`: persistence behind primary keys, restart- and
  worker-safe double-processing impossibility, no second consent write for a
  replay, and idempotent duplicate `/stop` (consent stays `opted_out`).
- **Combined evidence** (`GET /api/channels/telegram/consent/evidence`): runs
  the canonical owner-matched `/stop` (two pending messages) and a five-event
  sequence (2 unique processed, 2 replays skipped, 1 unknown kind rejected)
  at a fixed clock; summary carries `stop_propagated: true`,
  `duplicates_skipped: 2`, `duplicate_writes_suppressed: 2`,
  `invalid_rejected: 1`, `consent_rows_written: 0`, `messages_sent: 0`,
  `all_refused_or_simulated: true`. Byte-identical at a fixed clock;
  `token_read`, `network_enabled`, `sending`, `live` all false (the test
  suite sets a fake `TELEGRAM_BOT_TOKEN` and asserts it never appears in any
  response).

Evidence (local Python 3.11 venv, `tests/test_rex_*.py` glob):
- targeted `tests/test_rex_telegram_durable.py`: **7 passed / 0.84s** (store
  design DDL/PKs, row validation incl. padded/control-char ids, /stop chain
  + owner mismatch + bounds, duplicate ledger + hardening claims,
  invalid-identifier ledger regression (blank/padded/control/non-string
  ids rejected in-ledger with the partition invariant), combined evidence
  determinism, authenticated API with 401/403/422, token never echoed,
  existing simulate-updates unchanged, no generic send route);
- Rex suite `tests/test_rex_*.py`: **346 passed / 42.45s** (345 at merge
  baseline after PR #25 + 1 new regression);
- full repository `pytest -q`: **1733 passed, 10 skipped, 16 deselected,
  0 failed / 132.18s**;
- ruff check clean, bandit over `rex/` 0 issues (4 false-positive B105
  `token_read` keys annotated `# nosec B105`, matching the existing
  convention in `channels.py`/`whatsapp.py`), `py_compile` clean,
  `git diff --check` clean.

Not done here (honest limits): no DDL executes and no consent row exists —
the store is design text plus a row validator, so no real revocation is
durable today; `/stop` acknowledgement is deliberately unsent, so a real
user would get no confirmation until activation; the duplicate guard's
`seen` set is an in-process stand-in for the designed primary key (the
hardening claim is about the design, enforced only after the migration is
applied); suppression counts cover the synthetic pending list passed in, not
a real outbound queue. Live Telegram sending, token provisioning, and the
consent flow itself remain a future explicitly approved batch. Instinct
coordinates merges; activation remains gated on Ali's explicit approval.

## Completed batch: local security acceptance evidence (threat model, session/CSRF matrix, encrypted-backup failure drills)

Successor of PR #27, rebased onto current main without runtime changes; this
increment adds documentation and regression tests only. It does not change
authentication, CSRF, storage, provider, OCR, semantic, office, search, or
conversion behavior. The canonical index is
[`docs/SECURITY_ACCEPTANCE.md`](../docs/SECURITY_ACCEPTANCE.md).

- **Threat-model evidence** maps session theft/fixation, CSRF, cross-owner
  access, backup tampering/wrong keys, authenticated-but-invalid backups,
  partial-restore faults, SQLCipher fallback, and authentication abuse to
  executable controls and residual deployment limits.
- **Session/CSRF matrix** (`SC-01`–`SC-08`) covers cookie attributes and hashed
  tokens, HTTPS Secure cookies, anonymous/unknown/expired sessions, logout,
  missing/empty/wrong/cross-origin/valid CSRF cases, owner isolation, fresh
  login tokens, security headers, and disabled cross-origin CORS.
- **Encrypted-backup drills** (`BD-01`–`BD-08`) cover strict envelopes and
  plaintext/key non-disclosure, ciphertext/nonce/field/encoding failures, wrong
  keys, post-decryption validation, confirmation and CSRF gates, portable but
  owner-scoped restore, transaction rollback after an injected local extraction
  fault (injected-fault rollback only, distinct from application recovery
  after a real crash/power loss, which is not tested), and SQLCipher
  wrong/missing-key fail-closed behavior. BD-05 proves the protective
  400/403 responses and that the examined state is unchanged; it does not
  prove decryption call order, and any ordering statement is separate
  code-reading evidence.
- All drills use fixed synthetic identities/data and in-memory or pytest
  temporary stores. No provider writes, OAuth, credential lookup, network
  synchronization, external document/OCR/search/conversion service, or durable
  sync state is used.

Historical original evidence on PR #27: focused **20 passed in 6.88s**;
full repository **1746 passed, 10 skipped, 16 deselected**. Those counts are
historical, predate later merges, and are not claimed for this successor
head; the hosted
CI run on the successor head is the current full-suite proof.

Not done here (honest limits): this is local regression evidence, not a
penetration test, real-browser security audit, production key-management or
disaster-recovery certification, or live integration test. Valid bearer tokens
remain usable until expiry/revocation; login does not globally revoke other
sessions. Legacy open JSON restore remains an existing contract and requires
separate secure handling. SQLCipher remains an optional native dependency, and
its drills skip explicitly when that module is unavailable. Key rotation,
production recovery, CSP/HSTS, and distributed identity/abuse controls remain
outside this batch. Instinct alone coordinates the merge after checks pass.
