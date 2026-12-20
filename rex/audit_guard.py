"""Audit payload guard: metadata only, fail closed."""
from __future__ import annotations

import json
import re
from typing import Any

_EVENT=re.compile(r"^[a-z0-9_.]{1,64}$")
_DENY=("password","token","secret","api_key","csrf","authorization","body","value","content","address")
_ALLOW={"redacted","include_context","target_format","source_format","truncated","summary_length","safety_status","code","proactive","size_bytes","scenario","name_sha256","sections","payload_hash","sha256","channel","category","key","consent_required","name_changed","created_memories","created_tasks","skipped","conflicts","memories","memory_history","memory_derivatives","tasks","task_history","approvals","long_tasks","long_task_history","notifications","missed_promise_states","files","goals","goal_history","conversation_turns","brief_outbox","people","personal_preferences","personal_promises","calendar_events","notification_type_preferences","personalization_proposals","personalization_correction_patterns","after_due_at","after_status","before_due_at","before_status","cleared","count","decision","deliver_at","derivative_count","derivative_ids","due_at","enabled","format","history_count","interval_minutes","item","kind","list_name","marked_read","max_turns","minutes","occurrence_key","priority","pruned","quiet","quiet_enabled","quiet_end","quiet_start","reason","recurrence","retain_extracted_text","retention_expires_at","revision","role","segments","series_preserved","start","status","step_index","timezone","tool","total","undone"}
def validate_audit_payload(event:str,data:dict[str,Any])->dict[str,Any]:
    if not _EVENT.match(event):
        raise ValueError("invalid audit event")
    if not isinstance(data,dict):
        raise ValueError("invalid audit data")
    for k,v in data.items():
        if any(d in k for d in _DENY):
            raise ValueError(f"audit key denied: {k}")
        if k not in _ALLOW and not (k.endswith("_id") or k.endswith("_count") or k.endswith("_sha256")):
            raise ValueError(f"audit key not allowed: {k}")
        if v is None:
            continue
        if isinstance(v,bool) or isinstance(v,int):
            continue
        if isinstance(v,float):
            continue
        if isinstance(v,str) and len(v)<=128:
            continue
        if isinstance(v,list) and len(v)<=20 and all(isinstance(x,str) and len(x)<=128 for x in v):
            continue
        raise ValueError(f"audit value not allowed: {k}")
    if len(json.dumps(data,sort_keys=True,ensure_ascii=False).encode())>1024:
        raise ValueError("audit payload too large")
    return data
