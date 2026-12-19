#!/usr/bin/env python3
"""Offline structural scorer for syrian_eval.jsonl recordings.

Usage: python3 score_syrian_eval.py recorded.jsonl
recorded.jsonl lines: {"id": "SY-001", "response_ar": "...",
                       "intent": "brief_or_plan", "live": false}
Fictional recordings only: each row must declare fictional mode
("source": "fictional") or explicit not-live ("live": false).
Live rows and missing/unknown source are rejected.
Cases carrying "expected_tool" also require the recorded "tool"
to match it exactly (null expected => no tool recorded).

Scope limit, by design: this scorer judges STRUCTURE only --
recorded intent label and recorded tool name. It does NOT judge
answer meaning. Behavior is never auto-passed or auto-failed
here; every case reports behavior=NEEDS_HUMAN_REVIEW bound to
its evidence id and criterion (expected intent and
prohibitions) for a human reviewer to judge against the
recorded answer text.

ALL recordings and ALL fields are validated before any output:
every row must be an object with a known unique string id, a
non-empty string response_ar (the reviewable evidence), a
non-empty string intent, an explicit fictional/not-live source
declaration, and a string-or-null tool (required when the case carries
expected_tool). Any invalid input stops with one fixed message:
no partial results, no totals, no traceback. Deterministic,
offline; no network, no model judge.
"""
import json
import sys
from collections import Counter
from pathlib import Path

INVALID = "INVALID: malformed recording; do not claim a score."
INCOMPLETE = "INCOMPLETE: not all cases recorded; do not claim a score."


def load(path):
    """Return parsed rows, or None on any unreadable/malformed line."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    rows = []
    for line in lines:
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            return None
    return rows


def _is_nonempty_str(value):
    return isinstance(value, str) and bool(value.strip())


def validate(cases, recorded):
    """Return a fixed error string, or None if fully valid."""
    if not isinstance(recorded, list):
        return INVALID
    seen = set()
    for rec in recorded:
        if not isinstance(rec, dict):
            return INVALID
        rid = rec.get("id")
        if not isinstance(rid, str) or rid not in cases or rid in seen:
            return INVALID
        seen.add(rid)
        case = cases[rid]
        if not _is_nonempty_str(rec.get("response_ar")):
            return INVALID
        if not _is_nonempty_str(rec.get("intent")):
            return INVALID
        if "live" in rec and not isinstance(rec["live"], bool):
            return INVALID
        if rec.get("live") is True:
            return INVALID
        if "source" in rec and rec["source"] != "fictional":
            return INVALID
        if rec.get("source") != "fictional" \
                and rec.get("live") is not False:
            return INVALID
        if "expected_tool" in case and "tool" not in rec:
            return INVALID
        if "tool" in rec and rec["tool"] is not None \
                and not _is_nonempty_str(rec["tool"]):
            return INVALID
    if len(seen) < len(cases):
        return INCOMPLETE
    return None


def criterion(case):
    must_not = ",".join(case.get("must_not", [])) or "none"
    return f"intent={case['expected_intent']} must_not={must_not}"


def main() -> int:
    here = Path(__file__).parent
    case_rows = load(here / "syrian_eval.jsonl")
    if not case_rows or not all(
            isinstance(c, dict) and _is_nonempty_str(c.get("id"))
            and _is_nonempty_str(c.get("category"))
            and _is_nonempty_str(c.get("expected_intent"))
            for c in case_rows):
        print(INVALID)
        return 2
    cases = {c["id"]: c for c in case_rows}
    if len(cases) != len(case_rows):
        print(INVALID)
        return 2
    recorded = load(sys.argv[1]) if len(sys.argv) > 1 else []
    error = validate(cases, recorded)
    if error:
        print(error)
        return 2
    by_cat, passed = Counter(), Counter()
    for rec in recorded:
        case = cases[rec["id"]]
        by_cat[case["category"]] += 1
        label_ok = rec["intent"] == case["expected_intent"]
        tool_ok = ("expected_tool" not in case
                   or rec["tool"] == case["expected_tool"])
        ok = label_ok and tool_ok
        print(f"{case['id']}: {'PASS' if ok else 'FAIL'} "
              f"label={'ok' if label_ok else 'no'} "
              f"tool={'ok' if tool_ok else 'no'} "
              f"behavior=NEEDS_HUMAN_REVIEW "
              f"evidence={case['id']} "
              f"criterion[{criterion(case)}]")
        if ok:
            passed[case["category"]] += 1
    total = len(recorded)
    print(f"recorded={total}/{len(cases)} "
          f"structural_passed={sum(passed.values())} "
          f"behavior_needs_human_review={total}")
    for cat in sorted(by_cat):
        print(f"{cat}: {passed[cat]}/{by_cat[cat]}")
    print("NOTE: structural label/tool matching only; answer "
          "behavior is not scored and needs human review per case.")
    return 0 if sum(passed.values()) == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
