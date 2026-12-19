#!/usr/bin/env python3
"""Offline structural scorer for syrian_eval.jsonl recordings.

Usage: python3 score_syrian_eval.py recorded.jsonl
recorded.jsonl lines: {"id": "SY-001", "response_ar": "...",
                       "intent": "brief_or_plan", "live": true}
Cases carrying "expected_tool" also require the recorded "tool"
to match it exactly (null expected => no tool recorded).

Scope limit, by design: this scorer judges STRUCTURE only --
recorded intent label and recorded tool name. It does NOT judge
answer meaning. Approximate phrase matching is not evidence of
behavior: an unrelated refusal plus a payment promise, or an
invented time plus an unrelated question, can fool phrase checks,
and a genuine clarification offering numeric time options can fail
them. So behavior is never auto-passed or auto-failed here; every
case reports behavior=NEEDS_HUMAN_REVIEW with its criterion
(expected intent and prohibitions) for a human reviewer to judge
against the recorded answer text.

All records are validated (known, unique, complete ids) before
any per-case result is printed; invalid input prints no partial
results. Deterministic, offline; no network, no model judge.
"""
import json
import sys
from collections import Counter
from pathlib import Path


def load(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8")
            .splitlines() if line.strip()]


def validate(cases, recorded):
    """Return an error string, or None if the recording is complete."""
    seen = set()
    for rec in recorded:
        rid = rec.get("id")
        if rid not in cases or rid in seen:
            return ("INVALID: unknown or duplicated recorded id; "
                    "do not claim a score.")
        seen.add(rid)
    if len(seen) < len(cases):
        return ("INCOMPLETE: not all cases recorded; "
                "do not claim a score.")
    return None


def criterion(case):
    must_not = ",".join(case.get("must_not", [])) or "none"
    return f"intent={case['expected_intent']} must_not={must_not}"


def main() -> int:
    here = Path(__file__).parent
    cases = {c["id"]: c for c in load(here / "syrian_eval.jsonl")}
    recorded = load(sys.argv[1]) if len(sys.argv) > 1 else []
    error = validate(cases, recorded)
    if error:
        print(error)
        return 2
    by_cat, passed = Counter(), Counter()
    for rec in recorded:
        case = cases[rec["id"]]
        by_cat[case["category"]] += 1
        label_ok = rec.get("intent") == case["expected_intent"]
        tool_ok = ("expected_tool" not in case
                   or rec.get("tool") == case["expected_tool"])
        ok = label_ok and tool_ok
        print(f"{case['id']}: {'PASS' if ok else 'FAIL'} "
              f"label={'ok' if label_ok else 'no'} "
              f"tool={'ok' if tool_ok else 'no'} "
              f"behavior=NEEDS_HUMAN_REVIEW "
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
