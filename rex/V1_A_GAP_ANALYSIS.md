# Rex V1-A gap analysis and batch plan

This is a working inventory against the uploaded specification, not a claim that the prototype is tier-complete. Live providers, payments, publishing, real account access, and external approvals remain disabled.

## Completed batch: task and reminder lifecycle (schema v6)

Implemented and focused-tested together:

1. Idempotent task creation and explicit task/list/priority metadata.
2. Stable manual ordering, urgency sorting with rationale, and exact overdue filters.
3. Occurrence-scoped complete, reschedule, and cancel operations that preserve recurring series and deduplicate notifications.
4. Before/after task history, undo, and a missed/overdue follow-up view.

Acceptance focus: T-A-017, T-A-018, T-A-019, T-A-020, and T-A-026, plus restart/no-duplicate and tenant-isolation regressions.

Evidence: 66 focused Rex tests passed, including new lifecycle store/API coverage; Ruff, JavaScript syntax checks, and Bandit passed with no findings. The final full repository run reached 1447 passed, 11 skipped, 16 deselected, with three failures outside Rex: linkguard freshness, Python tar restore compatibility, and the unavailable tree-sitter dependency. This is a lifecycle milestone, not a claim that V1-A is complete. Remaining lifecycle gaps include ambiguous-title resolution, L2 confirmation for deleting tasks with history, and conversation-promise tracking.

## Next batch: memory, provenance, and deletion

## Remaining V1-A batches

### B — Memory, provenance, and deletion

- People registry with name variants and confirmed merges; goals, promises, and preferences with explicit consent and category filters.
- Correction supersession history and dependent reminder/brief invalidation or update.
- Derivative-aware deletion preview, verified purge, and deletion across exports/restores.
- Open-format memory/task import preview, identity deduplication, conflict handling, and lossless Arabic round trips.

### C — Safe files and document workflows

- Raw upload limits, content type sniffing, archive-bomb/ active-content rejection, and quarantine behavior.
- PDF, DOCX, and XLSX structural inspection with page/sheet citations; preserve the existing inert TXT/Markdown/CSV/JSON path.
- Verbatim full-text file search with Arabic root variants, tenant scoping, and page/section citations.
- Deterministic extraction/summary with source citations, contradiction flags, editable document creation, and safe conversion boundaries.

### D — Conversation and personalization

- Persistent conversation state, Arabic/Arabizi negation/correction/ellipsis handling, ordinal references, and one-question clarification.
- Consent-based tone/preference proposals and rollback; no silent durable learning.
- Open conversation export/branching without system prompts, cross-user data, or inherited external approvals.
- Live free-model routing remains declared degradation until an authorized provider and quota are available.

### E — Calendar, follow-up, and notification control

- Local day/week/agenda calendar, event creation/editing, conflict/buffer analysis, and invitation drafts without sending.
- Grouped notification center, per-type disable controls, digest timing, frequency caps, and consented channel preferences.
- Complete missed-promise tracking and neutral reschedule/complete/drop actions.

### F — Security, PWA, portability, and acceptance evidence

- Auth/session rate limits, CSRF/CORS tests, account deletion across derived stores, and clean-environment restore drills.
- Keyboard/screen-reader/contrast checks, install/offline/push-limit tests on declared devices.
- Encrypted backup format and deletion/expiry verification where required by the specification.
- End-to-end synthetic acceptance evidence with numerator, denominator, environment, data type, and date.

## Later tiers and external boundaries

- V1-B: invited tester consent/isolation, measured real tasks, defect closure, and officially authorized read-only integrations only.
- V1-C: deployment, monitoring, alerts, rollback, kill switches, domain/legal verification, and public-launch gates.
- No live Google/Telegram/voice/model/search/provider connection, payment, publishing, or real external approval is enabled in this repository batch.
