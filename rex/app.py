"""FastAPI entry point for the isolated Rex V1 local web/PWA build."""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .body_limit import BodyLimitMiddleware
from .calendar import (
    MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
    MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
    CalendarError,
)
from .calendar_preparation import calendar_sync_contract
from .calendar_preparation import calendar_timezone_evidence as build_timezone_evidence
from .channels import channels_catalog, telegram_readiness
from .document_preparation import (
    OCR_PAGE_EVIDENCE_LIMIT,
    SEMANTIC_QUERY_LIMIT,
    SEMANTIC_RESULT_LIMIT,
    DocumentPreparationError,
    document_preparation_catalog,
    ocr_preparation_evidence,
    ocr_readiness_manifest,
    office_conversion_contract,
    plan_office_conversion,
    semantic_search_design,
    simulate_semantic_search,
)
from .documents import (
    DEFAULT_FILE_RETENTION_SECONDS,
    MAX_COMPARISON_CHANGES,
    MAX_FILE_RETENTION_SECONDS,
    DocumentError,
    analyse_document,
    extract_document,
    prepare_document,
    structural_overview,
    summarise_document,
)
from .documents import compare_documents as compare_inert_documents
from .documents import convert_document as convert_inert_document
from .documents import create_document as build_document
from .google_readonly import (
    google_operations_catalog,
    google_readonly_plan,
    google_scope_manifest,
    synthetic_fixture_evidence,
)
from .google_write import (
    execute_write_proposal,
    google_write_evidence,
    google_write_proposal,
    google_write_proposal_catalog,
    google_write_scope_blockers,
)
from .integration_factory import (
    FACTORY_ACTION_PREFIX,
    create_integration,
    factory_action,
    factory_payload,
    factory_proposal_dict,
    integration_factory_catalog,
    run_factory_approval,
)
from .integrations import (
    PROVIDER_LABELS,
    SCENARIOS,
    IntegrationError,
    build_briefing,
    fetch_provider,
)
from .missed_promises import (
    DEFAULT_MISSED_PROMISE_LIST_LIMIT,
    MAX_MISSED_PROMISE_LIST_ITEMS,
    MISSED_PROMISE_SNOOZE_OPTIONS,
    MissedPromiseError,
)
from .notifications import NotificationControlError
from .personal import build_local_brief
from .personalization import PersonalizationError
from .provenance import ProvenanceError
from .scheduling import DEFAULT_TIMEZONE, ScheduleError, parse_clock
from .security import (
    AUTH_ACCOUNT_RATE_LIMIT,
    AUTH_HOST_RATE_LIMIT,
    AUTH_RATE_LIMIT,
    AccountError,
    auth_account_key,
    auth_host_key,
    auth_rate_key,
)
from .model_privacy import DISCLOSURE_AR, DISCLOSURE_VERSION
from .service import RexService, local_label, parse_datetime, parse_reminder
from .specialists import review_local_proposal, specialist_catalog
from .storage_crypto import ENCRYPTED_BACKUP_FORMAT
from .store import (
    APPROVAL_TTL,
    MAX_REPEAT_MINUTES,
    SESSION_TTL,
    SNOOZE_OPTIONS,
    ApprovalError,
    GoalError,
    LongTaskError,
    NotificationError,
    Store,
    StoreError,
    TaskError,
)
from .telegram import (
    TelegramPreparationError,
    simulate_update_decisions,
    telegram_command_catalog,
    telegram_mention_rules,
)
from .telegram_durable import (
    telegram_consent_design,
    telegram_consent_evidence,
    telegram_duplicate_guard,
    telegram_stop_propagation,
)
from .tools import (
    READ_ONLY_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)
from .voice import (
    MAX_SPEECH_TEXT_CHARACTERS,
    MAX_TRANSCRIPT_CHARACTERS,
    TRANSCRIPT_RETENTION_POLICY,
    VoicePreparationError,
    correct_transcript,
    prepare_syrian_speech,
    simulate_transcript,
    speech_to_text_readiness,
    syrian_voice_readiness,
    text_to_speech_readiness,
)
from .voice_evidence import (
    ar_sy_measurement_harness,
    build_correction_audit_trail,
    retention_deletion_proof,
    validate_correction_audit_trail,
)

COOKIE = "rex_session"
STATIC_DIR = Path(__file__).parent / "static"


class AuthIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=8, max_length=128)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class MemoryIn(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=10_000)
    source: str = Field(default="user", min_length=1, max_length=200)
    confidence: float = Field(default=1.0, ge=0, le=1)
    category: str = Field(default="fact", min_length=1, max_length=80)
    person: str | None = Field(default=None, max_length=120)
    source_turn: str | None = Field(default=None, max_length=200)
    origin: str = Field(default="stated", min_length=1, max_length=20)
    consent: bool = True
    confirmed_at: float | None = None
    reason: str | None = Field(default=None, max_length=500)


class MemoryPatch(BaseModel):
    value: str | None = Field(default=None, min_length=1, max_length=10_000)
    source: str | None = Field(default=None, min_length=1, max_length=200)
    confidence: float | None = Field(default=None, ge=0, le=1)
    category: str | None = Field(default=None, min_length=1, max_length=80)
    person: str | None = Field(default=None, max_length=120)
    source_turn: str | None = Field(default=None, max_length=200)
    origin: str | None = Field(default=None, min_length=1, max_length=20)
    consent: bool | None = None
    confirmed_at: float | None = None
    reason: str | None = Field(default=None, max_length=500)


class MemoryDerivativeIn(BaseModel):
    kind: str = Field(min_length=1, max_length=30)
    reference_id: str = Field(min_length=1, max_length=180)
    title: str = Field(min_length=1, max_length=500)


class GoogleWriteProposalIn(BaseModel):
    operation: str = Field(min_length=1, max_length=80)
    model_config = {"extra": "forbid"}


class GoogleWriteExecuteIn(BaseModel):
    proposal: dict[str, Any]
    approved: bool = False
    model_config = {"extra": "forbid"}


class TelegramStopIn(BaseModel):
    chat_id: str = Field(min_length=1, max_length=100)
    owner_user_id: str = Field(min_length=1, max_length=100)
    pending_message_ids: list[str] = Field(default_factory=list, max_length=50)
    model_config = {"extra": "forbid"}


class TelegramDuplicateGuardIn(BaseModel):
    events: list[dict[str, Any]] = Field(min_length=1, max_length=50)
    model_config = {"extra": "forbid"}


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    model_config = {"extra": "forbid"}


class PersonUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    aliases: list[str] | None = Field(default=None, max_length=20)
    model_config = {"extra": "forbid"}


class PersonMergeIn(BaseModel):
    target_id: str = Field(min_length=1, max_length=180)
    source_ids: list[str] = Field(min_length=1, max_length=20)
    confirm: bool = False
    model_config = {"extra": "forbid"}


class PersonalPreferenceIn(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=10_000)
    consent: bool = False
    confirmed_at: float | None = None
    model_config = {"extra": "forbid"}


class PersonalizationProposalIn(BaseModel):
    category: str = Field(default="personalization", min_length=1, max_length=80)
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=200)
    consent: bool = False
    confirmed_at: float | None = None
    model_config = {"extra": "forbid"}


class PersonalizationActionIn(BaseModel):
    confirm: bool = False
    model_config = {"extra": "forbid"}


class PersonalizationApplyIn(BaseModel):
    confirm: bool = False
    consent: bool = False
    model_config = {"extra": "forbid"}


class PersonalizationCorrectionIn(BaseModel):
    category: str = Field(default="personalization", min_length=1, max_length=80)
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=200)
    model_config = {"extra": "forbid"}


class PersonalPromiseIn(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=500)
    consent: bool = False
    confirmed_at: float | None = None
    model_config = {"extra": "forbid"}


class PromiseStatusIn(BaseModel):
    status: str = Field(min_length=1, max_length=30)
    confirm: bool = False
    model_config = {"extra": "forbid"}


class ImportIn(BaseModel):
    content: str = Field(min_length=1, max_length=1_000_000)
    format: str = Field(default="json", pattern="^(json|jsonl)$")
    model_config = {"extra": "forbid"}


class ImportApplyIn(BaseModel):
    batch_id: str = Field(min_length=1, max_length=180)
    confirm: bool = False
    model_config = {"extra": "forbid"}


class CalendarEventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    start_at: str | float
    end_at: str | float
    timezone: str = Field(default=DEFAULT_TIMEZONE, max_length=100)
    location: str = Field(default="", max_length=500)
    description: str = Field(default="", max_length=5000)
    buffer_before_minutes: int = Field(default=0, ge=0, le=1440)
    buffer_after_minutes: int = Field(default=0, ge=0, le=1440)
    confirm_conflicts: bool = False
    model_config = {"extra": "forbid"}


class CalendarEventPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    start_at: str | float | None = None
    end_at: str | float | None = None
    timezone: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    status: str | None = None
    buffer_before_minutes: int | None = Field(default=None, ge=0, le=1440)
    buffer_after_minutes: int | None = Field(default=None, ge=0, le=1440)
    confirm_conflicts: bool = False
    model_config = {"extra": "forbid"}


class CalendarInvitationIn(BaseModel):
    recipient: str = Field(default="", max_length=200)
    message: str = Field(default="", max_length=1000)
    model_config = {"extra": "forbid"}


class CalendarConflictPreviewIn(BaseModel):
    event_id: str | None = Field(default=None, max_length=180)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    start_at: str | float | None = None
    end_at: str | float | None = None
    timezone: str | None = Field(default=None, max_length=100)
    location: str | None = Field(default=None, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    status: str | None = None
    buffer_before_minutes: int | None = Field(default=None, ge=0, le=1440)
    buffer_after_minutes: int | None = Field(default=None, ge=0, le=1440)
    conflict_limit: int = Field(
        default=MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
        ge=1, le=MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
    )
    model_config = {"extra": "forbid"}


class CalendarSyncSimulationIn(BaseModel):
    scenario: str = Field(default="complete", max_length=40)
    timezone: str = Field(default=DEFAULT_TIMEZONE, max_length=100)
    conflict_limit: int = Field(
        default=MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
        ge=1, le=MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
    )
    model_config = {"extra": "forbid"}


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    due_at: str | float
    repeat_minutes: int = Field(default=0, ge=0, le=MAX_REPEAT_MINUTES)
    recurrence: str | None = None
    timezone: str = Field(default=DEFAULT_TIMEZONE, max_length=100)
    list_name: str = Field(default="personal", min_length=1, max_length=80)
    priority: int = Field(default=0, ge=-100, le=100)
    position: int | None = Field(default=None, ge=0)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=200)


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    due_at: str | float | None = None
    status: str | None = None
    repeat_minutes: int | None = Field(default=None, ge=0, le=MAX_REPEAT_MINUTES)
    recurrence: str | None = None
    timezone: str | None = Field(default=None, max_length=100)
    list_name: str | None = Field(default=None, min_length=1, max_length=80)
    priority: int | None = Field(default=None, ge=-100, le=100)
    position: int | None = Field(default=None, ge=0)


class OccurrenceRescheduleIn(BaseModel):
    due_at: str | float


class GoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    description: str = Field(default="", max_length=5000)
    target_at: str | float | None = None


class GoalPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    target_at: str | float | None = None
    status: str | None = None
    progress: int | None = Field(default=None, ge=0, le=100)


class LongTaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    steps: list[str]


class LongTaskToolIn(BaseModel):
    step_index: int = Field(ge=0)
    tool: str = Field(min_length=1, max_length=60)
    arguments: dict[str, Any]


class ToolExecuteIn(BaseModel):
    tool: str = Field(min_length=1, max_length=60)
    arguments: dict[str, Any]
    approval_id: str | None = Field(default=None, min_length=1, max_length=180)


class SpecialistReviewIn(BaseModel):
    tool: str = Field(min_length=1, max_length=60)
    arguments: dict[str, Any]
    model_config = {"extra": "forbid"}


class FactoryProposalIn(BaseModel):
    provider: str = Field(min_length=1, max_length=60)
    scenario: str = Field(default="complete", min_length=1, max_length=60)
    model_config = {"extra": "forbid"}


class SnoozeIn(BaseModel):
    minutes: int


class NotificationPreferencesIn(BaseModel):
    timezone: str = Field(default=DEFAULT_TIMEZONE, max_length=100)
    quiet_enabled: bool = False
    quiet_start: str | None = None
    quiet_end: str | None = None


class NotificationTypePreferenceIn(BaseModel):
    kind: str = Field(min_length=1, max_length=30)
    enabled: bool
    channel: str = Field(default="in_app", max_length=30)
    channel_consent: bool = True
    digest_after_minutes: int = Field(default=0, ge=0, le=10080)
    frequency_cap: int = Field(default=0, ge=0, le=1000)
    window_minutes: int = Field(default=60, ge=1, le=10080)
    model_config = {"extra": "forbid"}


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=4_000)


class ConversationPreferencesIn(BaseModel):
    enabled: bool
    max_turns: int = Field(default=20, ge=1, le=100)
    clear: bool = False


class ModelPrivacyIn(BaseModel):
    opt_in: bool
    # Version of the disclosure the user actually saw; opting in against
    # a stale disclosure is refused, never silently upgraded.
    disclosure_version: int = Field(ge=0)
    sensitive_mode: Literal["block", "redact", "ask"] = "block"
    allow_fallback_resend: bool = True


class ApprovalIn(BaseModel):
    action: str = Field(min_length=1, max_length=120)
    payload: dict[str, Any]


class ApprovalExecuteIn(BaseModel):
    payload: dict[str, Any]


class FileIn(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    # Base64 for a 5 MiB binary is about 7 MiB; raw size is checked after decoding.
    content: str = Field(max_length=7_100_000)
    mime: str = Field(default="text/plain", max_length=100)
    content_encoding: str = Field(default="utf8", pattern="^(utf8|base64)$")


class DocumentCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=7_100_000)
    mime: str | None = Field(default=None, max_length=100)
    format: str | None = Field(default=None, max_length=30)
    content_encoding: str = Field(default="utf8", pattern="^(utf8|base64)$")
    retain_extracted_text: bool = False
    retention_seconds: int | None = Field(
        default=DEFAULT_FILE_RETENTION_SECONDS, ge=1, le=MAX_FILE_RETENTION_SECONDS
    )
    confirm: bool = False
    model_config = {"extra": "forbid"}


class DocumentConvertIn(BaseModel):
    file_id: str = Field(min_length=1, max_length=180)
    target_format: str = Field(min_length=1, max_length=30)
    output_name: str | None = Field(default=None, max_length=180)
    retain_extracted_text: bool = False
    retention_seconds: int | None = Field(
        default=DEFAULT_FILE_RETENTION_SECONDS, ge=1, le=MAX_FILE_RETENTION_SECONDS
    )
    confirm: bool = False
    model_config = {"extra": "forbid"}


class DocumentCompareIn(BaseModel):
    left_file_id: str = Field(min_length=1, max_length=180)
    right_file_id: str = Field(min_length=1, max_length=180)
    limit: int = Field(default=100, ge=1, le=MAX_COMPARISON_CHANGES)
    model_config = {"extra": "forbid"}


class DocumentSemanticSimulationIn(BaseModel):
    query: str = Field(min_length=1, max_length=SEMANTIC_QUERY_LIMIT)
    limit: int = Field(default=SEMANTIC_RESULT_LIMIT, ge=1, le=SEMANTIC_RESULT_LIMIT)
    model_config = {"extra": "forbid"}


class DocumentOfficeConversionPlanIn(BaseModel):
    source_format: str = Field(min_length=1, max_length=30)
    target_format: str = Field(min_length=1, max_length=30)
    model_config = {"extra": "forbid"}


class FileRetentionIn(BaseModel):
    retain_extracted_text: bool
    retention_seconds: int | None = Field(
        default=DEFAULT_FILE_RETENTION_SECONDS, ge=1, le=MAX_FILE_RETENTION_SECONDS
    )
    confirm: bool = False
    model_config = {"extra": "forbid"}


class RestoreIn(BaseModel):
    data: dict[str, Any]
    confirm: bool = False


class BriefingIn(BaseModel):
    scenario: str = Field(default="complete", max_length=30)


class SyrianSpeechPreviewIn(BaseModel):
    text: str = Field(max_length=MAX_SPEECH_TEXT_CHARACTERS)
    model_config = {"extra": "forbid"}


class SyrianTranscriptIn(BaseModel):
    text: str = Field(max_length=MAX_TRANSCRIPT_CHARACTERS)
    source: str = "simulated_stt"
    model_config = {"extra": "forbid"}


class SyrianTranscriptCorrectIn(BaseModel):
    text: str = Field(max_length=MAX_TRANSCRIPT_CHARACTERS)
    corrected_text: str = Field(max_length=MAX_TRANSCRIPT_CHARACTERS)
    model_config = {"extra": "forbid"}


class SyrianTranscriptAuditIn(BaseModel):
    text: str = Field(max_length=MAX_TRANSCRIPT_CHARACTERS)
    corrections: list[str] = Field(default_factory=list, max_length=10)
    model_config = {"extra": "forbid"}


class SyrianAuditTrailIn(BaseModel):
    trail: dict[str, Any]
    model_config = {"extra": "forbid"}


class TelegramSimulatedUpdate(BaseModel):
    update_id: int
    chat_id: str = Field(max_length=100)
    message_id: str = Field(max_length=100)
    chat_type: Literal["group", "private"]
    sender_id: str = Field(max_length=100)
    text: str = Field(max_length=500)
    consented: bool
    mentions_bot: bool = False
    reply_to_bot: bool = False
    command_addressed_to_bot: bool = False
    model_config = {"extra": "forbid"}


class TelegramSimulationIn(BaseModel):
    updates: list[TelegramSimulatedUpdate] = Field(max_length=50)
    bot_user_id: str = Field(default="synthetic-bot", max_length=100)
    model_config = {"extra": "forbid"}


class BriefScheduleIn(BaseModel):
    enabled: bool
    interval_minutes: int = Field(default=1440, ge=1, le=MAX_REPEAT_MINUTES)
    next_at: str | float | None = None


def _save_inert_document(
    store: Store, user_id: str, name: str, mime: str, prepared: dict[str, Any],
    now: float, retain_extracted_text: bool, retention_seconds: int | None,
    confirm_retention: bool = False,
) -> dict[str, Any]:
    """Persist only validated inert content and bounded retention metadata."""
    return store.add_file(
        user_id, name, mime, prepared["content"], now,
        content_encoding=prepared["content_encoding"], format_name=prepared["format"],
        size_bytes=prepared["size_bytes"], sha256=prepared["sha256"],
        safety_status=prepared["safety_status"], overview=structural_overview(prepared),
        retention={
            "retain_extracted_text": retain_extracted_text,
            "retention_seconds": retention_seconds,
        },
        confirm_retention=confirm_retention,
    )


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    csrf: str


def _json_error(status_code: int, detail: str, code: str | None = None) -> JSONResponse:
    content: dict[str, Any] = {"detail": detail}
    if code:
        content["code"] = code
    return JSONResponse(status_code=status_code, content=content)


def create_app(
    data_dir: str | Path | None = None,
    *,
    store: Store | None = None,
    clock=time.time,
    storage_key: str | bytes | None = None,
):
    """Build an isolated app; tests can inject a store and a deterministic clock."""
    if store is None:
        selected = str(data_dir or os.environ.get("REX_DATA_DIR", "data/rex"))
        if selected != ":memory:" and Path(selected).suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
            selected = str(Path(selected) / "rex.db")
        if storage_key is None:
            storage_key = os.environ.get("REX_STORAGE_KEY")
        store = Store(selected, storage_key=storage_key)
    service = RexService(store, clock)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        # A single local worker owns the database.  On restart, running work is
        # explicitly interrupted and must be resumed; step effects remain claimed.
        store.recover_interrupted(clock())
        yield

    app = FastAPI(title="Rex V1", version="0.1.0", lifespan=lifespan)
    app.add_middleware(BodyLimitMiddleware)
    if store.storage_encrypted:
        try:
            import sqlcipher3
        except ImportError:
            pass
        else:
            @app.exception_handler(sqlcipher3.IntegrityError)
            async def sqlcipher_integrity_error(_request: Request, _exc: Exception) -> JSONResponse:
                return _json_error(409, "record already exists")

            @app.exception_handler(sqlcipher3.Error)
            async def sqlcipher_error(_request: Request, _exc: Exception) -> JSONResponse:
                return _json_error(400, "database operation failed")
    app.state.store = store
    app.state.service = service
    app.state.clock = clock
    router = APIRouter()

    def current_user(request: Request) -> AuthContext:
        session = store.session(request.cookies.get(COOKIE), clock())
        if session is None or store.user(session["user_id"]) is None:
            raise HTTPException(status_code=401, detail="sign in required")
        return AuthContext(user_id=session["user_id"], csrf=session["csrf"])

    def write_user(request: Request) -> AuthContext:
        context = current_user(request)
        supplied = request.headers.get("X-Rex-CSRF", "")
        if not supplied or not hmac.compare_digest(supplied, context.csrf):
            raise HTTPException(status_code=403, detail="invalid CSRF token")
        return context

    def authentication_key(request: Request, name: str) -> str:
        host = request.client.host if request.client is not None else None
        return auth_rate_key(host, name)

    def get_factory_approval(user_id: str, approval_id: str) -> dict[str, Any]:
        approval = store.get_approval(user_id, approval_id)
        if approval is None or not approval["action"].startswith(FACTORY_ACTION_PREFIX):
            raise HTTPException(status_code=404, detail="factory proposal not found")
        payload = approval["payload"]
        if not isinstance(payload, dict) or set(payload) != {"provider", "scenario"}:
            raise HTTPException(status_code=422, detail="invalid factory proposal")
        try:
            expected_action = factory_action(payload.get("provider"))
            expected_payload = factory_payload(
                payload.get("provider"), payload.get("scenario")
            )
        except IntegrationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if approval["action"] != expected_action or payload != expected_payload:
            raise HTTPException(status_code=422, detail="invalid factory proposal")
        return approval

    def factory_response(approval: dict[str, Any]) -> dict[str, Any]:
        return {
            "proposal": factory_proposal_dict(approval),
            "approval": approval,
            "mode": "simulation", "live": False, "external_action": False,
        }

    def factory_executor(now: float):
        def run(action: str, payload: dict[str, Any]) -> dict[str, Any]:
            return run_factory_approval(action, payload, now)
        return run

    def reserve_authentication(
        request: Request, name: str
    ) -> tuple[list[tuple[str, int]], dict[str, float]]:
        host = request.client.host if request.client is not None else None
        keys = [
            (authentication_key(request, name), AUTH_RATE_LIMIT),
            (auth_account_key(name), AUTH_ACCOUNT_RATE_LIMIT),
            (auth_host_key(host), AUTH_HOST_RATE_LIMIT),
        ]
        retry_after, windows = store.reserve_auth_attempt_windowed(keys, clock())
        if retry_after is not None:
            raise HTTPException(
                status_code=429,
                detail="too many authentication attempts; try again later",
                headers={"Retry-After": str(retry_after)},
            )
        return keys, windows

    def settle_authentication_success(
        keys: list[tuple[str, int]], windows: dict[str, float]
    ) -> None:
        # Refund the reserved attempt on every cap, and fully reset the
        # pair (host+account) window as before; account/host caps keep
        # counting earlier failures against distributed guessing. F3:
        # refund/reset are bound to the reservation windows, so a success
        # settling after a window roll cannot erase fresh failures.
        store.refund_auth_attempt(keys, windows)
        store.reset_auth_rate_limit(keys[0][0], windows.get(keys[0][0]))

    def cookie_secure(request: Request) -> bool:
        if os.environ.get("REX_TRUSTED_PROXY") == "1":
            forwarded = request.headers.get("x-forwarded-proto", "")
            return forwarded.split(",")[0].strip() == "https" or (
                request.url.scheme == "https"
            )
        if request.url.scheme == "https":
            return True
        return os.environ.get("REX_ALLOW_LOCAL_HTTP") != "1"

    def clear_session_cookie(request: Request, response: JSONResponse) -> None:
        response.delete_cookie(
            COOKIE, path="/", httponly=True,
            secure=cookie_secure(request), samesite="lax",
        )

    def session_response(request: Request, auth: dict[str, str], payload: dict[str, Any]) -> JSONResponse:
        response = JSONResponse(payload)
        secure = cookie_secure(request)
        response.set_cookie(
            COOKIE,
            auth["token"],
            max_age=SESSION_TTL,
            httponly=True,
            secure=secure,
            samesite="lax",
            path="/",
        )
        return response

    def auth_payload(auth: dict[str, str]) -> dict[str, Any]:
        return {
            "user": {"id": auth["id"], "name": auth["name"]},
            "csrf": auth["csrf"],
            "mode": "local_mock",
            "live": False,
            "backup_encrypted": store.storage_key is not None,
        }

    @app.exception_handler(ApprovalError)
    async def approval_error(_request: Request, exc: ApprovalError) -> JSONResponse:
        return _json_error(409, str(exc), exc.code)

    @app.exception_handler(ToolError)
    async def tool_error(_request: Request, exc: ToolError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else 400
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(LongTaskError)
    async def long_task_error(_request: Request, exc: LongTaskError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else 409
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(NotificationError)
    async def notification_error(_request: Request, exc: NotificationError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else 409
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(MissedPromiseError)
    async def missed_promise_error(_request: Request, exc: MissedPromiseError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else (
            409 if exc.code == "invalid_state" else 400
        )
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(TaskError)
    async def task_error(_request: Request, exc: TaskError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else 409
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(GoalError)
    async def goal_error(_request: Request, exc: GoalError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else 400
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(StoreError)
    async def store_error(_request: Request, exc: StoreError) -> JSONResponse:
        return _json_error(400, str(exc))

    @app.exception_handler(ProvenanceError)
    async def provenance_error(_request: Request, exc: ProvenanceError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else (
            409 if exc.code in {"consent_required", "confirmation_required", "duplicate_identity", "identity_conflict", "import_already_applied"} else 400
        )
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(PersonalizationError)
    async def personalization_error(_request: Request, exc: PersonalizationError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else (
            409 if exc.code in {"consent_required", "confirmation_required", "invalid_state"} else 400
        )
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(CalendarError)
    async def calendar_error(_request: Request, exc: CalendarError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else (
            409 if exc.code in {"conflict", "confirmation_required"} else (
                422 if exc.code in {
                    "invalid_calendar_sync", "invalid_timezone_evidence",
                    "invalid_calendar_conflict_limit",
                } else 400
            )
        )
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(NotificationControlError)
    async def notification_control_error(_request: Request, exc: NotificationControlError) -> JSONResponse:
        return _json_error(400, str(exc), exc.code)

    @app.exception_handler(AccountError)
    async def account_error(_request: Request, exc: AccountError) -> JSONResponse:
        status = 404 if exc.code == "not_found" else (
            409 if exc.code in {"confirmation_required", "incomplete_deletion"} else 400
        )
        return _json_error(status, str(exc), exc.code)

    @app.exception_handler(IntegrationError)
    async def integration_error(_request: Request, exc: IntegrationError) -> JSONResponse:
        return _json_error(422, str(exc), "invalid_integration_request")

    @app.exception_handler(DocumentError)
    async def document_error(_request: Request, exc: DocumentError) -> JSONResponse:
        return _json_error(415, str(exc), exc.code)

    @app.exception_handler(DocumentPreparationError)
    async def document_preparation_error(
        _request: Request, exc: DocumentPreparationError,
    ) -> JSONResponse:
        return _json_error(422, str(exc), exc.code)

    @app.exception_handler(sqlite3.IntegrityError)
    async def integrity_error(_request: Request, _exc: sqlite3.IntegrityError) -> JSONResponse:
        return _json_error(409, "record already exists")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "product": "Rex V1",
            "tier": "V1-A-local-foundation",
            "mode": "local_mock",
            "live": False,
            "egress": "disabled",
            "storage": "sqlcipher" if store.storage_encrypted else "sqlite",
            "storage_encrypted": store.storage_encrypted,
            "backup_encrypted": store.storage_key is not None,
        }

    @router.post("/api/auth/signup")
    def signup(payload: AuthIn, request: Request) -> JSONResponse:
        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="account could not be created")
        keys, windows = reserve_authentication(request, name)
        now = clock()
        try:
            auth = store.create_user(name, payload.password, now)
        except sqlite3.IntegrityError:
            raise HTTPException(
                status_code=400, detail="account could not be created"
            ) from None
        settle_authentication_success(keys, windows)
        return session_response(request, auth, auth_payload(auth))

    @router.post("/api/auth/login")
    def login(payload: AuthIn, request: Request) -> JSONResponse:
        name = payload.name.strip()
        keys, windows = reserve_authentication(request, name)
        now = clock()
        auth = store.login(name, payload.password, now)
        if auth is None:
            raise HTTPException(status_code=401, detail="invalid name or password")
        settle_authentication_success(keys, windows)
        return session_response(request, auth, auth_payload(auth))

    @router.post("/api/auth/logout")
    def logout(request: Request, _context: AuthContext = Depends(write_user)) -> JSONResponse:
        store.drop_session(request.cookies.get(COOKIE))
        response = JSONResponse({"ok": True})
        clear_session_cookie(request, response)
        return response

    @router.post("/api/auth/revoke-all")
    def revoke_all(
        request: Request, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        revoked = store.revoke_other_sessions(
            context.user_id, request.cookies.get(COOKIE)
        )
        return {"ok": True, "revoked": revoked}

    @router.post("/api/auth/change-password")
    def change_password(
        payload: ChangePasswordIn, request: Request,
        context: AuthContext = Depends(write_user),
    ) -> JSONResponse:
        if payload.new_password == payload.current_password:
            raise HTTPException(status_code=400, detail="password unchanged")
        user = store.user(context.user_id)
        keys, windows = reserve_authentication(request, user["name"])
        auth = store.change_password(
            context.user_id, payload.current_password, payload.new_password,
            request.cookies.get(COOKIE), clock(),
        )
        if auth is None:
            raise HTTPException(status_code=401, detail="invalid name or password")
        settle_authentication_success(keys, windows)
        return session_response(request, auth, auth_payload(auth))

    @router.get("/api/me")
    def me(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        user = store.user(context.user_id)
        return {
            "user": user,
            "csrf": context.csrf,
            "mode": "local_mock",
            "live": False,
            "backup_encrypted": store.storage_key is not None,
        }

    @router.get("/api/account/deletion-preview")
    def account_deletion_preview(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return store.preview_account_deletion(context.user_id)

    @router.delete("/api/account")
    def delete_account(
        request: Request, confirm: bool = False,
        context: AuthContext = Depends(write_user),
    ) -> JSONResponse:
        user = store.user(context.user_id)
        result = store.delete_user(context.user_id, clock(), confirm=confirm)
        store.reset_auth_rate_limit(authentication_key(request, user["name"]))
        response = JSONResponse({
            **result, "mode": "local_mock", "live": False, "external_action": False,
        })
        clear_session_cookie(request, response)
        return response

    @router.get("/api/memories")
    def memories(
        query: str | None = None,
        category: str | None = None,
        person: str | None = None,
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return {
            "items": store.list_memories(
                context.user_id, query=query, category=category, person=person
            )
        }

    @router.post("/api/memories", status_code=201)
    def save_memory(payload: MemoryIn, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        metadata = payload.model_dump(
            exclude={"key", "value", "source", "confidence"}, exclude_unset=True
        )
        row = store.save_memory(
            context.user_id,
            payload.key.strip(),
            payload.value,
            payload.source.strip(),
            payload.confidence,
            clock(),
            **metadata,
        )
        return {"item": row, "mode": "local_mock", "live": False}

    @router.get("/api/memories/{key}/history")
    def memory_history(key: str, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": store.list_memory_history(context.user_id, key)}

    @router.post("/api/memories/history/{history_id}/undo")
    def undo_memory(
        history_id: int, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return store.undo_memory(context.user_id, history_id, clock())

    @router.get("/api/memories/{key}/derivatives")
    def memory_derivatives(key: str, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": store.memory_derivatives(context.user_id, key, include_inactive=True)}

    @router.post("/api/memories/{key}/derivatives", status_code=201)
    def link_memory_derivative(
        key: str, payload: MemoryDerivativeIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        row = store.link_memory_derivative(
            context.user_id, key, payload.kind, payload.reference_id, payload.title, clock()
        )
        return {"item": row, "mode": "local_mock", "live": False}

    @router.get("/api/memories/{key}/deletion-preview")
    def memory_deletion_preview(key: str, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return store.preview_memory_deletion(context.user_id, key)

    @router.patch("/api/memories/{key}")
    def correct_memory(
        key: str, payload: MemoryPatch, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        current = next(
            (row for row in store.list_memories(context.user_id) if row["memory_key"] == key), None
        )
        if current is None:
            raise HTTPException(status_code=404, detail="memory not found")
        row = store.patch_memory(
            context.user_id, key, payload.model_dump(exclude_unset=True), clock()
        )
        return {"item": row, "mode": "local_mock", "live": False}

    @router.delete("/api/memories/{key}")
    def delete_memory(
        key: str, confirm: bool = False, expected_version: str | None = None, context: AuthContext = Depends(write_user)
    ) -> Any:
        try:
            deleted = store.delete_memory(context.user_id, key, clock(), confirm=confirm, _expected_version=expected_version)
        except StoreError as exc:
            if "confirmation" not in str(exc):
                raise
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "code": "confirmation_required",
                    "preview": store.preview_memory_deletion(context.user_id, key),
                },
            )
        if not deleted:
            raise HTTPException(status_code=404, detail="memory not found")
        return {"ok": True, "deleted": True, "forgotten": True, "erasure": False, "mode": "local_mock", "live": False}

    @router.get("/api/people")
    def people(
        query: str | None = None, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {"items": store.list_people(context.user_id, query=query)}

    @router.post("/api/people", status_code=201)
    def create_person(
        payload: PersonIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "item": store.create_person(
                context.user_id, payload.name, payload.aliases, clock()
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.post("/api/people/merge")
    def merge_people(
        payload: PersonMergeIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            **store.merge_people(
                context.user_id, payload.target_id, payload.source_ids,
                clock(), confirm=payload.confirm,
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.patch("/api/people/{person_id}")
    def update_person(
        person_id: str, payload: PersonUpdateIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return {
            "item": store.update_person(
                context.user_id, person_id, name=payload.name,
                aliases=payload.aliases, now=clock()),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.delete("/api/people/{person_id}")
    def delete_person(
        person_id: str, confirm: bool = False,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return {
            **store.delete_person(
                context.user_id, person_id, clock(), confirm=confirm),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.get("/api/personalization/corrections")
    def personalization_corrections(
        context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {
            "items": store.list_personalization_correction_patterns(context.user_id),
            "live": False, "external_action": False,
        }

    @router.post("/api/personalization/corrections")
    def record_personalization_correction(
        payload: PersonalizationCorrectionIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        result = store.record_personalization_correction(
            context.user_id, payload.category, payload.key, payload.value, clock()
        )
        return {
            "pattern": result["pattern"],
            "proposal": result["proposal"],
            "proposal_created": result["proposal_created"],
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.get("/api/personalization/proposals")
    def personalization_proposals(
        status: str | None = None, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {
            "items": store.list_personalization_proposals(context.user_id, status),
            "live": False, "external_action": False,
        }

    @router.post("/api/personalization/proposals", status_code=201)
    def create_personalization_proposal(
        payload: PersonalizationProposalIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "proposal": store.create_personalization_proposal(
                context.user_id, payload.category, payload.key, payload.value,
                payload.consent, payload.confirmed_at, clock(),
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.post("/api/personalization/proposals/{proposal_id}/apply")
    def apply_personalization_proposal(
        proposal_id: str, payload: PersonalizationApplyIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        if not payload.confirm:
            raise HTTPException(status_code=409, detail="explicit proposal confirmation is required")
        return {
            **store.apply_personalization_proposal(
                context.user_id, proposal_id, clock(), confirm=payload.confirm,
                consent=payload.consent,
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.post("/api/personalization/proposals/{proposal_id}/rollback")
    def rollback_personalization_proposal(
        proposal_id: str, payload: PersonalizationActionIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        if not payload.confirm:
            raise HTTPException(status_code=409, detail="explicit rollback confirmation is required")
        return {
            **store.rollback_personalization_proposal(
                context.user_id, proposal_id, clock(), confirm=payload.confirm
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.post("/api/personalization/proposals/{proposal_id}/discard")
    def discard_personalization_proposal(
        proposal_id: str, payload: PersonalizationActionIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        if not payload.confirm:
            raise HTTPException(status_code=409, detail="explicit discard confirmation is required")
        return {
            "proposal": store.discard_personalization_proposal(
                context.user_id, proposal_id, clock(), confirm=payload.confirm
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.get("/api/preferences")
    def personal_preferences(
        category: str | None = None, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {"items": store.list_personal_preferences(context.user_id, category)}

    @router.post("/api/preferences", status_code=201)
    def save_personal_preference(
        payload: PersonalPreferenceIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "item": store.set_personal_preference(
                context.user_id, payload.category, payload.key, payload.value,
                payload.consent, payload.confirmed_at, clock(),
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.delete("/api/preferences/{category}/{key}")
    def delete_personal_preference(
        category: str, key: str, confirm: bool = False,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        deleted = store.delete_personal_preference(
            context.user_id, category, key, clock(), confirm=confirm
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="preference not found")
        return {"ok": True, "mode": "local_mock", "live": False}

    @router.get("/api/promises")
    def personal_promises(
        category: str | None = None, status: str | None = None,
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return {
            "items": store.list_promises(context.user_id, category, status),
            "external_action": False,
        }

    @router.post("/api/promises", status_code=201)
    def create_personal_promise(
        payload: PersonalPromiseIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "item": store.create_promise(
                context.user_id, payload.category, payload.title,
                payload.consent, payload.confirmed_at, clock(),
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.patch("/api/promises/{promise_id}")
    def update_personal_promise(
        promise_id: str, payload: PromiseStatusIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return {
            "item": store.set_promise_status(
                context.user_id, promise_id, payload.status, clock(), confirm=payload.confirm
            ),
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.get("/api/missed-promises")
    def missed_promises(
        limit: int = Query(
            default=DEFAULT_MISSED_PROMISE_LIST_LIMIT,
            ge=1, le=MAX_MISSED_PROMISE_LIST_ITEMS,
        ),
        offset: int = Query(default=0, ge=0),
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        now = clock()
        page = store.missed_promise_page(
            context.user_id, now, limit=limit, offset=offset
        )
        pending = store.missed_promise_page(
            context.user_id, now, limit=1, visible_only=True
        )
        return {
            "items": page["items"],
            "total": page["total"],
            "limit": page["limit"],
            "offset": page["offset"],
            "has_more": page["has_more"],
            "counts": {
                "total": page["total"], "pending": pending["total"],
                "returned": len(page["items"]),
            },
            "options": list(MISSED_PROMISE_SNOOZE_OPTIONS),
            "mode": "local_mock", "live": False,
            "external_action": False, "external_delivery": False,
        }

    @router.post("/api/missed-promises/{promise_id}/acknowledge")
    @router.post("/api/promises/{promise_id}/acknowledge")
    def acknowledge_missed_promise(
        promise_id: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "item": store.acknowledge_missed_promise(
                context.user_id, promise_id, clock()
            ),
            "mode": "local_mock", "live": False,
            "external_action": False, "external_delivery": False,
        }

    @router.post("/api/missed-promises/{promise_id}/snooze")
    @router.post("/api/promises/{promise_id}/snooze")
    def snooze_missed_promise(
        promise_id: str, payload: SnoozeIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return {
            "item": store.snooze_missed_promise(
                context.user_id, promise_id, payload.minutes, clock()
            ),
            "options": list(MISSED_PROMISE_SNOOZE_OPTIONS),
            "mode": "local_mock", "live": False,
            "external_action": False, "external_delivery": False,
        }

    @router.post("/api/import/preview")
    def preview_import(
        payload: ImportIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return store.preview_import(
            context.user_id, payload.content, payload.format, clock()
        )

    @router.post("/api/import/apply")
    def apply_import(
        payload: ImportApplyIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return store.apply_import(
            context.user_id, payload.batch_id, clock(), confirm=payload.confirm
        )

    @router.get("/api/calendar/sync/contracts")
    def calendar_sync_contracts(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Disabled local sync contract; no provider or account is connected."""
        return calendar_sync_contract()

    @router.get("/api/calendar/timezone/evidence")
    def calendar_timezone_evidence(
        timezone: str = Query(default=DEFAULT_TIMEZONE, max_length=100),
        year: int = Query(default=2026, ge=2000, le=2100),
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return build_timezone_evidence(timezone, year)

    @router.get("/api/calendar/conflicts")
    def calendar_conflicts(
        limit: int = Query(
            default=MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
            ge=1, le=MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
        ),
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return {
            **store.calendar_conflict_report(context.user_id, limit=limit),
            "live": False, "external_action": False,
        }

    @router.post("/api/calendar/conflicts/preview")
    def preview_calendar_conflicts(
        payload: CalendarConflictPreviewIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        values = payload.model_dump(exclude_unset=True)
        values.pop("conflict_limit", None)
        event_id = values.pop("event_id", None)
        return store.preview_calendar_event(
            context.user_id, values, event_id, limit=payload.conflict_limit
        )

    @router.post("/api/calendar/sync/simulate")
    def simulate_calendar_sync(
        payload: CalendarSyncSimulationIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Synthetic-fixture dry run only; no event or remote state is changed."""
        return store.simulate_calendar_sync(
            context.user_id, scenario=payload.scenario, now=clock(),
            timezone_name=payload.timezone, conflict_limit=payload.conflict_limit,
        )

    @router.get("/api/calendar/events")
    def calendar_events(
        date: str | None = None, view: str = "agenda",
        timezone: str = DEFAULT_TIMEZONE,
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return {
            **store.list_calendar_events(
                context.user_id, date=date, view=view, timezone_name=timezone, now=clock()
            ),
            "live": False, "external_action": False,
        }

    @router.post("/api/calendar/events", status_code=201)
    def create_calendar_event(
        payload: CalendarEventIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            **store.create_calendar_event(
                context.user_id, payload.title, payload.start_at, payload.end_at,
                timezone_name=payload.timezone, location=payload.location,
                description=payload.description,
                buffer_before_minutes=payload.buffer_before_minutes,
                buffer_after_minutes=payload.buffer_after_minutes,
                now=clock(), confirm_conflicts=payload.confirm_conflicts,
            ),
            "live": False, "external_action": False,
        }

    @router.get("/api/calendar/events/{event_id}")
    def get_calendar_event(
        event_id: str, context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        item = store.get_calendar_event(context.user_id, event_id)
        if item is None:
            raise HTTPException(status_code=404, detail="event not found")
        return {"item": item, "live": False, "external_action": False}

    @router.post("/api/calendar/events/{event_id}/cancel")
    def cancel_calendar_event(
        event_id: str, context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        result = store.update_calendar_event(
            context.user_id, event_id, {"status": "cancelled"}, clock()
        )
        return {
            **result, "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.patch("/api/calendar/events/{event_id}")
    def update_calendar_event(
        event_id: str, payload: CalendarEventPatch,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        changes = payload.model_dump(exclude_unset=True)
        confirm = changes.pop("confirm_conflicts", False)
        return {
            **store.update_calendar_event(
                context.user_id, event_id, changes, clock(), confirm_conflicts=confirm
            ),
            "live": False, "external_action": False,
        }

    @router.delete("/api/calendar/events/{event_id}")
    def delete_calendar_event(
        event_id: str, confirm: bool = False,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        deleted = store.delete_calendar_event(
            context.user_id, event_id, clock(), confirm=confirm
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="event not found")
        return {"ok": True, "deleted": True, "external_action": False}

    @router.post("/api/calendar/events/{event_id}/invitation-draft")
    def calendar_invitation_draft(
        event_id: str, payload: CalendarInvitationIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return store.invitation_draft(
            context.user_id, event_id, payload.recipient, payload.message, clock()
        )

    @router.get("/api/tasks")
    def tasks(
        list_name: str | None = None,
        sort: str = "due",
        overdue: bool = False,
        include_cancelled: bool = True,
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return {
            "items": store.list_tasks(
                context.user_id,
                list_name=list_name,
                sort=sort,
                overdue=overdue,
                include_cancelled=include_cancelled,
                now=clock(),
            ),
            "sort": sort,
            "live": False,
        }

    @router.post("/api/tasks", status_code=201)
    def create_task(
        payload: TaskIn, response: Response, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        due = parse_datetime(payload.due_at, clock())
        row = store.create_task(
            context.user_id,
            payload.title.strip(),
            due,
            payload.repeat_minutes,
            now=clock(),
            recurrence=payload.recurrence,
            timezone_name=payload.timezone,
            list_name=payload.list_name.strip(),
            priority=payload.priority,
            position=payload.position,
            idempotency_key=payload.idempotency_key,
        )
        if row.get("idempotent_replay"):
            response.status_code = 200
        return {
            "item": row,
            "due_local": local_label(due, row["timezone"]),
            "idempotent_replay": row.get("idempotent_replay", False),
        }

    @router.patch("/api/tasks/{task_id}")
    def update_task(
        task_id: str, payload: TaskPatch, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        if payload.status is not None and payload.status not in {"pending", "done", "cancelled"}:
            raise HTTPException(status_code=422, detail="invalid task status")
        due = parse_datetime(payload.due_at, clock()) if payload.due_at is not None else None
        row = store.update_task(
            context.user_id,
            task_id,
            title=payload.title.strip() if payload.title is not None else None,
            due_at=due,
            status=payload.status,
            repeat_minutes=payload.repeat_minutes,
            recurrence=payload.recurrence,
            timezone_name=payload.timezone,
            list_name=payload.list_name.strip() if payload.list_name is not None else None,
            priority=payload.priority,
            position=payload.position,
            now=clock(),
        )
        if row is None:
            raise HTTPException(status_code=404, detail="task not found")
        return {"item": row}

    @router.delete("/api/tasks/{task_id}")
    def delete_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        if not store.delete_task(context.user_id, task_id, clock()):
            raise HTTPException(status_code=404, detail="task not found")
        return {"ok": True, "deleted": True}

    @router.get("/api/tasks/{task_id}/occurrences")
    def task_occurrences(
        task_id: str, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {
            "items": store.list_task_occurrences(context.user_id, task_id),
            "live": False,
        }

    @router.post("/api/tasks/{task_id}/occurrences/{occurrence_key}/complete")
    def complete_task_occurrence(
        task_id: str, occurrence_key: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return store.complete_occurrence(context.user_id, task_id, occurrence_key, clock())

    @router.post("/api/tasks/{task_id}/occurrences/{occurrence_key}/reschedule")
    def reschedule_task_occurrence(
        task_id: str,
        occurrence_key: str,
        payload: OccurrenceRescheduleIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        due = parse_datetime(payload.due_at, clock())
        return store.reschedule_occurrence(
            context.user_id, task_id, occurrence_key, due, clock()
        )

    @router.post("/api/tasks/{task_id}/occurrences/{occurrence_key}/cancel")
    def cancel_task_occurrence(
        task_id: str, occurrence_key: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return store.cancel_occurrence(context.user_id, task_id, occurrence_key, clock())

    @router.post("/api/tasks/{task_id}/undo")
    def undo_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return store.undo_task(context.user_id, task_id, clock())

    @router.get("/api/follow-up")
    def follow_up(
        days: int = 7, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return store.follow_up(context.user_id, days, clock())

    @router.post("/api/reminders/parse")
    def reminder_parse(payload: ChatIn, _context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        parsed = parse_reminder(payload.text, clock())
        return {"reminder": parsed, "mode": "local_mock"}

    @router.post("/api/reminders/claim")
    def reminder_claim(context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        result = store.deliver_due(context.user_id, clock())
        return {
            "items": result["claimed"],
            "notifications": result["notifications"],
            "delivery": "local_only",
            "channel": "in_app",
            "external_delivery": False,
            "deferred": result["deferred"],
            "quiet_hours": result["quiet_hours"],
            "remaining_due": result.get("remaining_due", len(result["deferred"])),
            "live": False,
        }

    @router.get("/api/notifications")
    def notifications(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        items = store.list_notifications(context.user_id)
        return {
            "items": items,
            "unread_count": sum(row["status"] == "unread" for row in items),
            "groups": store.group_notifications(context.user_id),
            "channel": "in_app",
            "quiet": store.notification_quiet_status(context.user_id, clock()),
            "live": False,
        }

    @router.get("/api/notification-type-preferences")
    def notification_type_preferences(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {
            "items": store.get_notification_type_preferences(context.user_id),
            "live": False, "external_action": False,
        }

    @router.post("/api/notification-type-preferences")
    def update_notification_type_preference(
        payload: NotificationTypePreferenceIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return {
            "item": store.update_notification_type_preference(
                context.user_id, payload.kind, payload.enabled, payload.channel,
                payload.channel_consent, payload.digest_after_minutes,
                payload.frequency_cap, payload.window_minutes, clock(),
            ),
            "live": False, "external_action": False,
        }

    @router.get("/api/notification-preferences")
    def get_notification_preferences(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {
            "item": store.get_notification_preferences(context.user_id),
            "types": store.get_notification_type_preferences(context.user_id),
            "quiet": store.notification_quiet_status(context.user_id, clock()),
            "live": False,
        }

    @router.post("/api/notification-preferences")
    def update_notification_preferences(
        payload: NotificationPreferencesIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        try:
            start = parse_clock(payload.quiet_start) if payload.quiet_start else None
            end = parse_clock(payload.quiet_end) if payload.quiet_end else None
        except ScheduleError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        row = store.update_notification_preferences(
            context.user_id,
            payload.timezone,
            payload.quiet_enabled,
            start,
            end,
            clock(),
        )
        return {
            "item": row,
            "types": store.get_notification_type_preferences(context.user_id),
            "quiet": store.notification_quiet_status(context.user_id, clock()),
            "live": False,
        }

    @router.post("/api/notifications/{notification_id}/snooze")
    def snooze_notification(
        notification_id: str,
        payload: SnoozeIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return {
            "item": store.snooze_notification(
                context.user_id, notification_id, payload.minutes, clock()
            ),
            "options": list(SNOOZE_OPTIONS),
        }

    @router.post("/api/notifications/{notification_id}/read")
    def read_notification(
        notification_id: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {"item": store.mark_notification_read(context.user_id, notification_id, clock())}

    @router.get("/api/conversation")
    def conversation(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        preferences = store.get_conversation_preferences(context.user_id)
        return {
            "enabled": preferences["enabled"], "max_turns": preferences["max_turns"],
            "items": store.list_conversation(context.user_id), "live": False,
        }

    @router.patch("/api/conversation/preferences")
    def conversation_preferences(
        payload: ConversationPreferencesIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "item": store.set_conversation_preferences(
                context.user_id, payload.enabled, payload.max_turns, clock(), clear=payload.clear
            ),
            "live": False,
        }

    @router.delete("/api/conversation")
    def clear_conversation(context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"ok": True, "cleared": store.clear_conversation(context.user_id, clock())}

    @router.get("/api/conversation/export")
    def export_conversation(
        include_context: bool = Query(default=False),
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        items = store.list_conversation(context.user_id, 1000, clock())
        if not include_context:
            items = [{**item, "context": {}} for item in items]
        store.record_event(
            context.user_id, "conversation.exported",
            {"count": len(items), "include_context": include_context}, clock(),
        )
        return {
            "format": "rex-conversation-v1",
            "warning": "يحتوي هذا الملف محادثة حرفية؛ احفظه كما تحفظ كلمة السر.",
            "items": items,
            "data_only": True, "live": False,
        }

    @router.get("/api/model-privacy")
    def model_privacy(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        # Disclosure text comes from rex.model_privacy only: one source
        # of truth, so the UI can never promise more than the gate does.
        return {
            "item": store.get_model_privacy_prefs(context.user_id),
            "disclosure_ar": DISCLOSURE_AR,
            "disclosure_version": DISCLOSURE_VERSION,
            "provider": "Groq",
            "what_leaves_ar": [
                "رسالتك الحالية بس، لتوليد الرد",
            ],
            "never_leaves_ar": [
                "الذاكرة", "الملفات", "تاريخ المحادثة",
                "بيانات الأشخاص", "المفاتيح وكلمات السر",
            ],
            "live": False,
        }

    @router.patch("/api/model-privacy")
    def update_model_privacy(
        payload: ModelPrivacyIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        if payload.opt_in and payload.disclosure_version != DISCLOSURE_VERSION:
            raise HTTPException(
                status_code=409, detail="disclosure_update_required")
        store.set_model_privacy_prefs(
            context.user_id, opt_in=payload.opt_in,
            disclosure_version=payload.disclosure_version,
            sensitive_mode=payload.sensitive_mode,
            allow_fallback_resend=payload.allow_fallback_resend,
            now=clock())
        return {"item": store.get_model_privacy_prefs(context.user_id),
                "disclosure_version": DISCLOSURE_VERSION, "live": False}

    @router.post("/api/chat")
    def chat(payload: ChatIn, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return service.chat(context.user_id, payload.text)

    @router.get("/api/search")
    def search(
        q: str = Query(..., min_length=1, max_length=200),
        file_id: str | None = Query(default=None, max_length=180),
        context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        if not q.strip():
            raise HTTPException(status_code=422, detail="query is required")
        if file_id is not None and store.get_file(context.user_id, file_id) is None:
            raise HTTPException(status_code=404, detail="file not found")
        results = service.search(context.user_id, q, file_id=file_id)
        store.record_event(
            context.user_id,
            "file.search",
            {"query_sha256": hashlib.sha256(q.encode("utf-8")).hexdigest(), "file_id": file_id},
            clock(),
        )
        return {
            "results": results,
            "permission_scope": "owner_only",
            "mode": "local_mock",
            "live": False,
            "web_search": False,
        }

    @router.get("/api/goals")
    def goals(
        status: str | None = None, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {"items": store.list_goals(context.user_id, status), "live": False}

    @router.post("/api/goals", status_code=201)
    def create_goal(payload: GoalIn, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        now = clock()
        target_at = (
            parse_datetime(payload.target_at, now)
            if isinstance(payload.target_at, str) else payload.target_at
        )
        return {
            "item": store.create_goal(
                context.user_id, payload.title.strip(), payload.description, target_at, now
            ),
            "live": False,
        }

    @router.get("/api/goals/{goal_id}")
    def get_goal(goal_id: str, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        row = store.get_goal(context.user_id, goal_id)
        if row is None:
            raise HTTPException(status_code=404, detail="goal not found")
        return {"item": row}

    @router.patch("/api/goals/{goal_id}")
    def patch_goal(
        goal_id: str, payload: GoalPatch, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        now = clock()
        changes = payload.model_dump(exclude_unset=True)
        if isinstance(changes.get("target_at"), str):
            changes["target_at"] = parse_datetime(changes["target_at"], now)
        return {
            "item": store.update_goal(context.user_id, goal_id, changes, now),
            "live": False,
        }

    @router.post("/api/goals/{goal_id}/complete")
    def complete_goal(goal_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"item": store.complete_goal(context.user_id, goal_id, clock()), "live": False}

    @router.delete("/api/goals/{goal_id}")
    def delete_goal(goal_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        if not store.delete_goal(context.user_id, goal_id, clock()):
            raise HTTPException(status_code=404, detail="goal not found")
        return {"ok": True, "deleted": True}

    @router.get("/api/tools")
    def tools(_context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": tool_catalog(), "live": False, "external_action": False}

    @router.get("/api/specialists")
    def specialists(_context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {
            "items": specialist_catalog(),
            "live": False,
            "external_action": False,
        }

    @router.post("/api/specialists/review")
    def review_specialists(
        payload: SpecialistReviewIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        return review_local_proposal(payload.tool, payload.arguments, clock())

    @router.post("/api/tools/execute")
    def execute_tool(
        payload: ToolExecuteIn, context: AuthContext = Depends(write_user)
    ) -> Response:
        now = clock()
        tool, arguments = normalize_tool_call(payload.tool, payload.arguments, now)
        approval_payload = {"tool": tool, "arguments": arguments}
        if tool in READ_ONLY_TOOLS:
            result = execute_local_tool(
                store, context.user_id, tool, arguments, now,
                audience="owner")
            store.record_event(context.user_id, "tool.executed", {"tool": tool}, now)
            return JSONResponse(result)
        if payload.approval_id is None:
            action = f"local_tool:{tool}"
            approval = store.create_approval(
                context.user_id, action, approval_payload, now,
                preview=store.build_approval_preview(action, approval_payload))
            return JSONResponse(
                status_code=202,
                content={
                    "approval_required": True,
                    "approval": approval,
                    "live": False,
                    "external_action": False,
                },
            )

        def run_tool(action: str, approved_payload: dict[str, Any]) -> dict[str, Any]:
            del action
            return execute_local_tool(
                store, context.user_id, tool, approved_payload["arguments"], now,
                manage_transaction=False,
            )

        result = store.execute_approval(
            context.user_id, payload.approval_id, approval_payload, now, executor=run_tool
        )
        store.record_event(context.user_id, "tool.executed", {"tool": tool}, now)
        return JSONResponse(result)

    @router.get("/api/long-tasks/{task_id}/tools")
    def long_task_tools(
        task_id: str, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        return {"items": store.list_long_task_tools(context.user_id, task_id), "live": False}

    @router.post("/api/long-tasks/{task_id}/tools", status_code=201)
    def attach_long_task_tool(
        task_id: str, payload: LongTaskToolIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {
            "item": store.attach_long_task_tool(
                context.user_id, task_id, payload.step_index, payload.tool,
                payload.arguments, clock(),
            ),
            "live": False,
        }

    @router.get("/api/long-tasks")
    def long_tasks(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": store.list_long_tasks(context.user_id), "live": False}

    @router.post("/api/long-tasks", status_code=201)
    def create_long_task(
        payload: LongTaskIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        steps = [step.strip() for step in payload.steps]
        if not 1 <= len(steps) <= 20 or any(not step or len(step) > 200 for step in steps):
            raise HTTPException(status_code=422, detail="steps must contain 1 to 20 non-empty text items")
        return {"item": store.create_long_task(context.user_id, payload.title.strip(), steps, clock())}

    @router.get("/api/long-tasks/{task_id}")
    def get_long_task(task_id: str, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        row = store.get_long_task(context.user_id, task_id)
        if row is None:
            raise HTTPException(status_code=404, detail="long task not found")
        return {"item": row}

    @router.post("/api/long-tasks/{task_id}/start")
    def start_long_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"item": store.start_long_task(context.user_id, task_id, clock())}

    @router.post("/api/long-tasks/{task_id}/resume")
    def resume_long_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"item": store.start_long_task(context.user_id, task_id, clock())}

    @router.post("/api/long-tasks/{task_id}/pause")
    def pause_long_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"item": store.pause_long_task(context.user_id, task_id, clock())}

    @router.post("/api/long-tasks/{task_id}/cancel")
    def cancel_long_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"item": store.cancel_long_task(context.user_id, task_id, clock())}

    @router.post("/api/long-tasks/{task_id}/advance")
    def advance_long_task(task_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return store.advance_long_task(context.user_id, task_id, clock())

    @router.get("/api/channels")
    def channels(_context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {
            "items": channels_catalog(),
            "live": False,
            "external_delivery": False,
        }

    @router.get("/api/channels/telegram/readiness")
    def telegram_channel_readiness(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return telegram_readiness()

    @router.get("/api/channels/telegram/commands")
    def telegram_commands(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Prepared bot command catalog; nothing is wired, looked up, or sent."""
        return telegram_command_catalog()

    @router.get("/api/channels/telegram/mentions")
    def telegram_mentions(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Directed-mention rules; prepared policy only, no live bot."""
        return telegram_mention_rules()

    @router.post("/api/channels/telegram/simulate-updates")
    def telegram_simulate_updates(
        payload: TelegramSimulationIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Local decision labels for a synthetic update stream; sends nothing."""
        try:
            return simulate_update_decisions(
                [update.model_dump() for update in payload.updates],
                bot_user_id=payload.bot_user_id,
            )
        except TelegramPreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/channels/telegram/consent/store")
    def telegram_consent_store(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Owner-bound opt-in/opt-out store design; nothing is applied."""
        return telegram_consent_design()

    @router.post("/api/channels/telegram/consent/stop")
    def telegram_consent_stop(
        payload: TelegramStopIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Simulate /stop revocation propagation; writes nothing, sends nothing."""
        try:
            return telegram_stop_propagation(
                chat_id=payload.chat_id,
                owner_user_id=payload.owner_user_id,
                sender_user_id=context.user_id,
                pending_message_ids=payload.pending_message_ids,
                now=clock(),
            )
        except TelegramPreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/channels/telegram/consent/duplicate-guard")
    def telegram_consent_duplicate_guard(
        payload: TelegramDuplicateGuardIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Run consent events through the durable duplicate-guard design."""
        try:
            return telegram_duplicate_guard(
                owner_user_id=_context.user_id,
                events=payload.events,
            )
        except TelegramPreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/channels/telegram/consent/evidence")
    def telegram_consent_evidence_route(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Consent, /stop propagation, and duplicate-guard evidence."""
        return telegram_consent_evidence(clock())

    @router.get("/api/integrations")
    def integrations(_context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {
            "providers": [{"id": key, "title": value, "mode": "simulation"} for key, value in PROVIDER_LABELS.items()],
            "scenarios": sorted(SCENARIOS),
            "factory": integration_factory_catalog(),
            "live": False,
            "real_account_connections": False,
        }

    @router.get("/api/integrations/google/readiness")
    def google_readiness(
        operation: str | None = Query(default=None, max_length=80),
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return google_readonly_plan(operation)

    @router.get("/api/integrations/google/manifests")
    def google_manifests(
        service: str | None = Query(default=None, max_length=40),
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Per-service readonly scope manifests; unknown service fails closed."""
        return google_scope_manifest(service)

    @router.get("/api/integrations/google/operations")
    def google_operations(
        service: str | None = Query(default=None, max_length=40),
        scope: str | None = Query(default=None, max_length=200),
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """GET-only operation catalog; unknown service or scope fails closed."""
        return google_operations_catalog(service=service, scope=scope)

    @router.get("/api/integrations/google/fixture-evidence")
    def google_fixture_evidence(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Synthetic fixture evidence: local fixtures are the only data source."""
        return synthetic_fixture_evidence(clock())

    @router.get("/api/integrations/google/write-proposals")
    def google_write_proposals(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Approval-gated write proposal contracts; execution blocked."""
        return google_write_proposal_catalog()

    @router.post("/api/integrations/google/write-proposals/propose")
    def google_write_propose(
        payload: GoogleWriteProposalIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Create one pending, owner-bound write proposal (a contract only)."""
        return google_write_proposal(
            payload.operation,
            owner_user_id=context.user_id,
            now=clock(),
        )

    @router.post("/api/integrations/google/write-proposals/execute")
    def google_write_execute(
        payload: GoogleWriteExecuteIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Always refuses: no approval flag executes a Google write."""
        return execute_write_proposal(payload.proposal, approved=payload.approved)

    @router.get("/api/integrations/google/write-scopes")
    def google_write_scopes(
        scope: str | None = Query(default=None, max_length=200),
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Scope escalation blockers; any supplied scope fails closed."""
        return google_write_scope_blockers(scope)

    @router.get("/api/integrations/google/write-evidence")
    def google_write_evidence_route(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Refusal evidence for every proposal over synthetic fixtures."""
        return google_write_evidence(clock())

    @router.post("/api/integrations/factory/proposals", status_code=201)
    def create_factory_proposal(
        payload: FactoryProposalIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        approval_payload = factory_payload(payload.provider, payload.scenario)
        approval = store.create_approval(
            context.user_id, factory_action(payload.provider), approval_payload, clock()
        )
        return factory_response(approval)

    @router.post("/api/integrations/factory/proposals/{proposal_id}/approve")
    def approve_factory_proposal(
        proposal_id: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        get_factory_approval(context.user_id, proposal_id)
        approval = store.approve(context.user_id, proposal_id, clock())
        return factory_response(approval)

    @router.post("/api/integrations/factory/proposals/{proposal_id}/execute")
    def execute_factory_proposal(
        proposal_id: str, payload: ApprovalExecuteIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        get_factory_approval(context.user_id, proposal_id)
        now = clock()
        result = store.execute_approval(
            context.user_id, proposal_id, payload.payload, now,
            executor=factory_executor(now),
        )
        approval = store.get_approval(context.user_id, proposal_id) or {"payload": payload.payload, "status": result["status"], "id": proposal_id}
        return {
            **result,
            "proposal": factory_proposal_dict(approval),
            "approval": approval,
            "mode": "simulation", "live": False,
        }

    @router.get("/api/integrations/factory/{provider}")
    def factory_simulated_provider(
        provider: str,
        scenario: str = "complete",
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return create_integration(provider, scenario).fetch(clock())

    @router.get("/api/integrations/{provider}")
    def simulated_provider(
        provider: str,
        scenario: str = "complete",
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return fetch_provider(provider, scenario, clock())

    @router.post("/api/briefing")
    def briefing(
        payload: BriefingIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        result = build_briefing(store, context.user_id, payload.scenario, clock())
        store.record_event(
            context.user_id,
            "briefing.generated",
            {"scenario": payload.scenario, "sections": len(result["sections"])},
            clock(),
        )
        return result

    @router.post("/api/briefs/proactive")
    @router.post("/api/briefing/local")
    def proactive_brief(context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        result = build_local_brief(store, context.user_id, clock())
        store.record_event(
            context.user_id,
            "brief.generated",
            {"sections": len(result["sections"]), "proactive": len(result["proactive"])},
            clock(),
        )
        return result

    @router.get("/api/briefs/proactive")
    def current_proactive_brief(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return build_local_brief(store, context.user_id, clock())

    @router.get("/api/voice/syrian/readiness")
    def voice_syrian_readiness(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return syrian_voice_readiness()

    @router.post("/api/voice/syrian/text-preview")
    def voice_syrian_text_preview(
        payload: SyrianSpeechPreviewIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        try:
            return prepare_syrian_speech(payload.text)
        except VoicePreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/voice/syrian/transcript/audit")
    def voice_syrian_transcript_audit(
        payload: SyrianTranscriptAuditIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Build a hash-only correction audit trail; stores and sends nothing."""
        try:
            return build_correction_audit_trail(
                payload.text, payload.corrections,
                owner_user_id=context.user_id, now=clock(),
            )
        except VoicePreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/voice/syrian/transcript/audit/validate")
    def voice_syrian_transcript_audit_validate(
        payload: SyrianAuditTrailIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Fail-closed validation of a supplied trail (chain, hashes, no raw text)."""
        try:
            trail = validate_correction_audit_trail(payload.trail)
        except VoicePreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {
            "mode": "audit_trail_validation",
            "valid": True,
            "entries": len(trail["entries"]),
            "chain_valid": True,
            "hashes_only": True,
            "live": False,
        }

    @router.post("/api/voice/syrian/retention/proof")
    def voice_syrian_retention_proof(
        payload: SyrianTranscriptAuditIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Certificate that retention leaves zero raw text and zero copies."""
        try:
            transcript = simulate_transcript(
                payload.text, owner_user_id=context.user_id,
            )
            trail = (
                build_correction_audit_trail(
                    payload.text, payload.corrections,
                    owner_user_id=context.user_id, now=clock(),
                )
                if payload.corrections
                else None
            )
            return retention_deletion_proof(transcript, trail)
        except VoicePreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/voice/syrian/ar-sy-harness")
    def voice_syrian_ar_sy_harness(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Synthetic-corpus harness; engine metrics stay not_run."""
        return ar_sy_measurement_harness(clock())

    @router.get("/api/voice/syrian/stt-readiness")
    def voice_syrian_stt_readiness(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Disabled STT boundary: no audio path, text fallback stated."""
        return speech_to_text_readiness()

    @router.get("/api/voice/syrian/tts-readiness")
    def voice_syrian_tts_readiness(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Disabled TTS boundary: no audio generated, no engine read."""
        return text_to_speech_readiness()

    @router.get("/api/voice/syrian/retention")
    def voice_syrian_retention(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        """Transcript retention policy: nothing durable exists to retain."""
        return {
            "policy": dict(TRANSCRIPT_RETENTION_POLICY),
            "audio_retained": False,
            "live": False,
        }

    @router.post("/api/voice/syrian/transcript/simulate")
    def voice_syrian_transcript_simulate(
        payload: SyrianTranscriptIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Owner-bound simulated transcript intake; no audio is processed."""
        try:
            return simulate_transcript(
                payload.text, owner_user_id=context.user_id, source=payload.source,
            )
        except VoicePreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/voice/syrian/transcript/correct")
    def voice_syrian_transcript_correct(
        payload: SyrianTranscriptCorrectIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Owner-bound correction of a simulated transcript; stateless.

        The transcript is re-derived from the supplied text inside this single
        request (nothing is stored between calls), then corrected — consistent
        with the no-storage retention policy.
        """
        try:
            transcript = simulate_transcript(
                payload.text, owner_user_id=context.user_id,
            )
            return correct_transcript(
                transcript, payload.corrected_text, owner_user_id=context.user_id,
            )
        except VoicePreparationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/briefs/schedule")
    def brief_schedule(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {
            "item": store.get_brief_schedule(context.user_id),
            "quiet": store.notification_quiet_status(context.user_id, clock()),
            "live": False,
        }

    @router.patch("/api/briefs/schedule")
    def update_brief_schedule(
        payload: BriefScheduleIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        now = clock()
        next_at = (
            parse_datetime(payload.next_at, now)
            if isinstance(payload.next_at, str) else payload.next_at
        )
        return {
            "item": store.set_brief_schedule(
                context.user_id, payload.enabled, payload.interval_minutes, next_at, now
            ),
            "live": False,
        }

    @router.post("/api/briefs/claim")
    def claim_briefs(context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return store.claim_due_briefs(context.user_id, clock())

    @router.get("/api/briefs/outbox")
    def brief_outbox(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": store.list_brief_outbox(context.user_id), "live": False}

    @router.delete("/api/briefs/outbox")
    def clear_brief_outbox(context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {"ok": True, "cleared": store.clear_brief_outbox(context.user_id, clock())}

    @router.get("/api/approvals")
    def approvals(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": store.list_approvals(context.user_id), "ttl_seconds": APPROVAL_TTL}

    @router.post("/api/approvals", status_code=201)
    def create_approval(
        payload: ApprovalIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        action = payload.action.strip()
        if action.startswith("local_tool:"):
            raise HTTPException(status_code=422, detail="local_tool approvals require tool review")
        if action.startswith(FACTORY_ACTION_PREFIX):
            raise HTTPException(
                status_code=422,
                detail="integration_factory approvals require factory review",
            )
        row = store.create_approval(
            context.user_id, action, payload.payload, clock(),
            preview=store.build_approval_preview(action, payload.payload))
        return {"item": row, "ttl_seconds": APPROVAL_TTL}

    @router.post("/api/approvals/{approval_id}/approve")
    def approve_approval(
        approval_id: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {"item": store.approve(context.user_id, approval_id, clock())}

    @router.post("/api/approvals/{approval_id}/reject")
    def reject_approval(
        approval_id: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        return {"item": store.reject_approval(
            context.user_id, approval_id, clock())}

    @router.post("/api/approvals/{approval_id}/execute")
    def execute_approval(
        approval_id: str,
        payload: ApprovalExecuteIn,
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        now = clock()
        approval = store.get_approval(context.user_id, approval_id)
        executor = None
        if approval is not None and approval["action"].startswith("local_tool:"):
            # F2: refuse without invalidating the approved tool card.
            raise HTTPException(
                status_code=422,
                detail="local_tool approvals require the tool execute route",
            )
        if approval is not None and approval["action"].startswith(FACTORY_ACTION_PREFIX):
            # F2: generic execute must pass the same strict factory
            # validation as the factory routes before any executor runs.
            get_factory_approval(context.user_id, approval_id)
            executor = factory_executor(now)
        return store.execute_approval(
            context.user_id, approval_id, payload.payload, now, executor=executor
        )

    @router.get("/api/audit")
    def audit(cursor: int = 0, limit: int = 200, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        items = store.list_audit(context.user_id, cursor=cursor, limit=limit)
        status = store.verify_audit_status(context.user_id)
        return {"items": items, "next_cursor": items[-1]["id"] if items else cursor,
                "status": status, "verified": status == "unanchored"}

    @router.get("/api/export")
    def export(context: AuthContext = Depends(current_user)) -> JSONResponse:
        if store.storage_key is not None:
            return JSONResponse(
                store.export_encrypted_data(context.user_id, clock()),
                headers={
                    "Content-Disposition": 'attachment; filename="rex-v1-backup-encrypted.json"'
                },
            )
        return JSONResponse(
            store.export_data(context.user_id, clock()),
            headers={"Content-Disposition": 'attachment; filename="rex-v1-backup.json"'},
        )

    @router.get("/api/export/encrypted")
    def export_encrypted(context: AuthContext = Depends(current_user)) -> JSONResponse:
        return JSONResponse(
            store.export_encrypted_data(context.user_id, clock()),
            headers={
                "Content-Disposition": 'attachment; filename="rex-v1-backup-encrypted.json"'
            },
        )

    @router.post("/api/restore/preview")
    def restore_preview(
        payload: RestoreIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        # Counts only, zero mutation. A keyed instance never previews (or
        # restores) a plaintext backup: that is the encryption downgrade.
        if payload.data.get("format") == ENCRYPTED_BACKUP_FORMAT:
            preview = store.preview_restore_encrypted_data(context.user_id, payload.data)
            return {"ok": True, "preview": preview, "encrypted": True, "live": False}
        if store.storage_key is not None:
            raise HTTPException(status_code=400, detail="encryption_required")
        preview = store.preview_restore_data(context.user_id, payload.data)
        return {"ok": True, "preview": preview, "encrypted": False, "live": False}

    @router.post("/api/restore")
    def restore(payload: RestoreIn, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        if not payload.confirm:
            raise HTTPException(status_code=400, detail="explicit confirmation is required")
        if payload.data.get("format") == ENCRYPTED_BACKUP_FORMAT:
            counts = store.restore_encrypted_data(context.user_id, payload.data, clock())
        elif store.storage_key is not None:
            raise HTTPException(status_code=400, detail="encryption_required")
        else:
            counts = store.restore_data(context.user_id, payload.data, clock())
        return {"ok": True, "restored": counts, "live": False}

    @router.get("/api/documents/preparation")
    def document_preparation_surface(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return document_preparation_catalog()

    @router.get("/api/documents/ocr/readiness")
    def document_ocr_readiness(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return ocr_readiness_manifest()

    @router.post("/api/files/{file_id}/ocr-preparation")
    def document_ocr_preparation(
        file_id: str,
        page_limit: int = Query(default=OCR_PAGE_EVIDENCE_LIMIT, ge=1, le=OCR_PAGE_EVIDENCE_LIMIT),
        context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Return local structural evidence only; never execute OCR."""
        # Do not pass a clock: this preparation read must not trigger the
        # existing getter's expired-retention cleanup or any other write.
        row = store.get_file(context.user_id, file_id)
        if row is None:
            raise HTTPException(status_code=404, detail="file not found")
        return ocr_preparation_evidence(
            file_id, row["name"], row["mime"], row["content"],
            content_encoding=row.get("content_encoding") or "utf8",
            page_limit=page_limit,
        )

    @router.get("/api/documents/semantic-search/design")
    def document_semantic_search_design(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return semantic_search_design()

    @router.post("/api/documents/semantic-search/simulate")
    def document_semantic_search_simulation(
        payload: DocumentSemanticSimulationIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Simulate only the built-in synthetic fixture; no user fixture input."""
        return simulate_semantic_search(payload.query, limit=payload.limit)

    @router.get("/api/documents/office-conversion/contract")
    def document_office_conversion_contract(
        _context: AuthContext = Depends(current_user),
    ) -> dict[str, Any]:
        return office_conversion_contract()

    @router.post("/api/documents/office-conversion/plan")
    def document_office_conversion_plan(
        payload: DocumentOfficeConversionPlanIn,
        _context: AuthContext = Depends(write_user),
    ) -> dict[str, Any]:
        """Return a format-pair contract without reading or creating a document."""
        return plan_office_conversion(payload.source_format, payload.target_format)

    @router.post("/api/documents/compare")
    def compare_stored_documents(
        payload: DocumentCompareIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        left = store.get_file(context.user_id, payload.left_file_id, clock())
        right = store.get_file(context.user_id, payload.right_file_id, clock())
        if left is None or right is None:
            raise HTTPException(status_code=404, detail="comparison file not found")
        report = compare_inert_documents(
            left["name"], left["mime"], left["content"],
            right["name"], right["mime"], right["content"],
            left_content_encoding=left.get("content_encoding") or "utf8",
            right_content_encoding=right.get("content_encoding") or "utf8",
            limit=payload.limit, left_file_id=left["id"], right_file_id=right["id"],
        )
        store.record_event(
            context.user_id, "document.compared",
            {"left_file_id": left["id"], "right_file_id": right["id"],
             "left_sha256": left["sha256"], "right_sha256": right["sha256"],
             "change_count": report["change_count"], "truncated": report["truncated"]}, clock(),
        )
        return {**report, "external_action": False}

    @router.post("/api/documents/convert", status_code=201)
    def convert_stored_document(
        payload: DocumentConvertIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        if payload.retain_extracted_text and not payload.confirm:
            raise HTTPException(status_code=409, detail="explicit retention confirmation is required")
        source = store.get_file(context.user_id, payload.file_id, clock())
        if source is None:
            raise HTTPException(status_code=404, detail="source file not found")
        converted = convert_inert_document(
            source["name"], source["mime"], source["content"], payload.target_format,
            content_encoding=source.get("content_encoding") or "utf8",
            output_name=payload.output_name,
        )
        row = _save_inert_document(
            store, context.user_id, converted["name"], converted["mime"], converted,
            clock(), payload.retain_extracted_text, payload.retention_seconds,
            payload.confirm,
        )
        store.record_event(
            context.user_id, "document.converted",
            {"source_file_id": source["id"], "file_id": row["id"],
             "source_sha256": source["sha256"], "target_format": row["format"]}, clock(),
        )
        return {
            "item": {key: value for key, value in row.items() if key != "content"},
            "source": {"file_id": source["id"], "sha256": source["sha256"]},
            "conversion": {
                "method": converted["conversion_method"],
                "semantic_preservation": converted["semantic_preservation"],
            },
            "retention": {
                "retain_extracted_text": row["retain_extracted_text"],
                "retention_expires_at": row["retention_expires_at"],
            },
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.post("/api/documents/create", status_code=201)
    def create_inert_document(
        payload: DocumentCreateIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        if payload.retain_extracted_text and not payload.confirm:
            raise HTTPException(status_code=409, detail="explicit retention confirmation is required")
        try:
            prepared = build_document(
                payload.name, payload.content, format_name=payload.format,
                mime=payload.mime, content_encoding=payload.content_encoding,
            )
        except DocumentError as exc:
            store.record_event(
                context.user_id, "file.rejected",
                {"name_sha256": hashlib.sha256(payload.name.encode("utf-8")).hexdigest(),
                 "code": exc.code}, clock(),
            )
            raise
        row = _save_inert_document(
            store, context.user_id, payload.name, prepared["mime"],
            prepared, clock(), payload.retain_extracted_text, payload.retention_seconds,
            payload.confirm,
        )
        store.record_event(
            context.user_id, "document.created",
            {"file_id": row["id"], "format": row["format"],
             "retain_extracted_text": row["retain_extracted_text"]}, clock(),
        )
        return {
            "item": {key: value for key, value in row.items() if key != "content"},
            "overview": row.get("overview") or {},
            "safety": {"status": row["safety_status"], "active_content": False},
            "retention": {
                "retain_extracted_text": row["retain_extracted_text"],
                "retention_expires_at": row["retention_expires_at"],
            },
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.post("/api/files/{file_id}/retention")
    def update_file_retention(
        file_id: str, payload: FileRetentionIn, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        if not payload.confirm:
            raise HTTPException(status_code=409, detail="explicit retention confirmation is required")
        row = store.set_file_retention(
            context.user_id, file_id, payload.retain_extracted_text,
            payload.retention_seconds, clock(), confirm=payload.confirm,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="file not found")
        return {
            "item": {key: value for key, value in row.items() if key != "content"},
            "mode": "local_mock", "live": False, "external_action": False,
        }

    @router.get("/api/files/{file_id}/retained-text")
    def retained_file_text(
        file_id: str, context: AuthContext = Depends(current_user)
    ) -> dict[str, Any]:
        value = store.get_retained_file_text(context.user_id, file_id, clock())
        if value is None:
            raise HTTPException(status_code=404, detail="retained text not found")
        return {**value, "data_only": True, "live": False, "external_action": False}

    @router.post("/api/files/retention/cleanup")
    def cleanup_file_retention(context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        return {
            "cleared": store.purge_expired_retention(context.user_id, clock()),
            "live": False, "external_action": False,
        }

    @router.get("/api/files")
    def files(context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        return {"items": store.list_files(context.user_id, clock())}

    @router.post("/api/files", status_code=201)
    def add_file(payload: FileIn, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        name = payload.name.replace("\\", "/").split("/")[-1].strip()
        if (
            not name or name != payload.name.strip()
            or any(ord(character) < 32 for character in name)
        ):
            raise HTTPException(status_code=422, detail="invalid file name")
        try:
            prepared = prepare_document(
                name, payload.mime, payload.content, content_encoding=payload.content_encoding
            )
        except DocumentError as exc:
            store.record_event(
                context.user_id,
                "file.rejected",
                {
                    "name_sha256": hashlib.sha256(name.encode("utf-8")).hexdigest(),
                    "code": exc.code,
                },
                clock(),
            )
            raise
        store.record_event(
            context.user_id,
            "file.scanned",
            {
                "format": prepared["format"], "size_bytes": prepared["size_bytes"],
                "sha256": prepared["sha256"], "safety_status": prepared["safety_status"],
            },
            clock(),
        )
        overview = structural_overview(prepared)
        row = store.add_file(
            context.user_id,
            name,
            payload.mime,
            prepared["content"],
            clock(),
            content_encoding=prepared["content_encoding"],
            format_name=prepared["format"],
            size_bytes=prepared["size_bytes"],
            sha256=prepared["sha256"],
            safety_status=prepared["safety_status"],
            overview=overview,
        )
        return {
            "item": {key: value for key, value in row.items() if key != "content"},
            "overview": overview,
            "safety": {"status": prepared["safety_status"], "active_content": False},
            "live": False,
        }

    @router.post("/api/files/{file_id}/analyse")
    def analyse_file(
        file_id: str, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        row = store.get_file(context.user_id, file_id, clock())
        if row is None:
            raise HTTPException(status_code=404, detail="file not found")
        result = analyse_document(
            file_id, row["name"], row["mime"], row["content"],
            content_encoding=row.get("content_encoding") or "utf8",
        )
        store.record_event(
            context.user_id,
            "file.analysed",
            {"file_id": file_id, "format": result["format"]},
            clock(),
        )
        return result

    @router.post("/api/files/{file_id}/extract")
    def extract_file(file_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        row = store.get_file(context.user_id, file_id, clock())
        if row is None:
            raise HTTPException(status_code=404, detail="file not found")
        result = extract_document(
            file_id, row["name"], row["mime"], row["content"],
            content_encoding=row.get("content_encoding") or "utf8",
        )
        store.record_event(
            context.user_id, "file.extracted", {"file_id": file_id, "format": result["format"]}, clock()
        )
        return result

    @router.post("/api/files/{file_id}/summarise")
    @router.post("/api/files/{file_id}/summarize")
    def summarise_file(
        file_id: str, max_items: int = 5, context: AuthContext = Depends(write_user)
    ) -> dict[str, Any]:
        row = store.get_file(context.user_id, file_id, clock())
        if row is None:
            raise HTTPException(status_code=404, detail="file not found")
        try:
            result = summarise_document(
                file_id, row["name"], row["mime"], row["content"],
                content_encoding=row.get("content_encoding") or "utf8", max_items=max_items,
            )
        except DocumentError as exc:
            if exc.code == "invalid_summary_length":
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            raise
        store.record_event(
            context.user_id, "file.summarised",
            {"file_id": file_id, "format": result["format"], "summary_length": result["summary_length"] if isinstance(result["summary_length"], int) else len(str(result["summary_length"]))},
            clock(),
        )
        return result

    @router.get("/api/files/{file_id}")
    def get_file(file_id: str, context: AuthContext = Depends(current_user)) -> dict[str, Any]:
        row = store.get_file(context.user_id, file_id, clock())
        if row is None:
            raise HTTPException(status_code=404, detail="file not found")
        # JSON encoding keeps file content inert; it is never rendered as HTML.
        return {"item": row, "data_only": True}

    @router.delete("/api/files/{file_id}")
    def delete_file(file_id: str, context: AuthContext = Depends(write_user)) -> dict[str, Any]:
        if not store.delete_file(context.user_id, file_id, clock()):
            raise HTTPException(status_code=404, detail="file not found")
        return {"ok": True, "deleted": True}

    app.include_router(router)
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="rex-static")
    return app


def get_app():
    return create_app()


__all__ = ["create_app", "get_app"]
