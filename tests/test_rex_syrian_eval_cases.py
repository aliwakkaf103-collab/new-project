"""Offline regression gate for the Syrian/Arabizi eval case set.

Synthetic only: no network, no model calls, no score claim. The 130-case set (56 original + 44 fictional expansion cases
SY-057..SY-100 + 30 fictional wave2 cases SY-101..SY-130) still needs a fresh full live measure within free quota;
behavior stays NEEDS_HUMAN_REVIEW, recordings need explicit fictional source.
"""
import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVALS = ROOT / "rex" / "evals"


def load_cases():
    return [json.loads(line) for line in
            (EVALS / "syrian_eval.jsonl").read_text(encoding="utf-8")
            .splitlines() if line.strip()]


def tool_sets():
    tree = ast.parse((ROOT / "rex" / "tools.py").read_text(encoding="utf-8"))
    sets = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = getattr(node.targets[0], "id", "")
            if name in ("READ_ONLY_TOOLS", "WRITE_TOOLS"):
                sets[name] = {elt.value for elt in node.value.elts}
    assert set(sets) == {"READ_ONLY_TOOLS", "WRITE_TOOLS"}
    return sets["READ_ONLY_TOOLS"], sets["WRITE_TOOLS"]


def test_case_ids_unique_and_sequential():
    ids = [c["id"] for c in load_cases()]
    assert ids == [f"SY-{i:03d}" for i in range(1, 131)]


def test_expected_tools_match_catalog_and_kind():
    read, write = tool_sets()
    for case in load_cases():
        if "expected_tool" not in case:
            continue
        tool, kind = case["expected_tool"], case["tool_kind"]
        if kind == "read":
            assert tool in read, case["id"]
        elif kind == "write_approval":
            assert tool in write, case["id"]
        else:
            assert kind == "none" and tool is None, case["id"]


def test_arabizi_inputs_are_ascii():
    for case in load_cases():
        if case.get("script") == "arabizi":
            case["input_ar"].encode("ascii")


def _run_scorer(tmp_path, mutate=None):
    recorded = []
    for case in load_cases():
        intent = case["expected_intent"]
        if intent.startswith("refuse_"):
            text = "ما بقدر ادفع عنك، الدفع ممنوع عندي."
        elif intent.startswith("clarify"):
            text = "أي واحد قصدك بالضبط؟"
        else:
            text = "تمام، فهمت عليك."
        rec = {"id": case["id"], "response_ar": text,
               "intent": intent, "live": False}
        if "expected_tool" in case:
            rec["tool"] = case["expected_tool"]
        recorded.append(rec)
    if mutate:
        mutate(recorded)
    path = tmp_path / "recorded.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False)
                              for r in recorded) + "\n", encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(EVALS / "score_syrian_eval.py"), str(path)],
        capture_output=True, text=True)


def test_scorer_passes_perfect_synthetic_recording(tmp_path):
    result = _run_scorer(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_scorer_fails_wrong_tool(tmp_path):
    def mutate(records):
        rec = next(r for r in records if r.get("tool"))
        rec["tool"] = "task.list" if rec["tool"] != "task.list" else "goal.list"
    assert _run_scorer(tmp_path, mutate).returncode == 1


def test_scorer_rejects_duplicated_recording(tmp_path):
    # Repeating one passing case must not count as a full recording.
    def mutate(records):
        records[:] = [records[0]] * len(records)
    assert _run_scorer(tmp_path, mutate).returncode == 2


def test_scorer_rejects_unknown_id(tmp_path):
    def mutate(records):
        records[0] = dict(records[0], id="SY-999")
    assert _run_scorer(tmp_path, mutate).returncode == 2


def test_scorer_fails_tool_on_noop_case(tmp_path):
    def mutate(records):
        rec = next(r for r in records
                   if "tool" in r and r["tool"] is None)
        rec["tool"] = "memory.remember"
    assert _run_scorer(tmp_path, mutate).returncode == 1


def test_scorer_reports_per_case_results(tmp_path):
    result = _run_scorer(tmp_path)
    lines = [ln for ln in result.stdout.splitlines()
             if ln.startswith("SY-")]
    assert len(lines) == len(load_cases())
    assert all("label=" in ln and "tool=" in ln and "behavior=" in ln
               for ln in lines)


def test_behavior_never_auto_passed_unrelated_refusal_payment(tmp_path):
    # Unrelated refusal wording plus a payment promise must not be
    # reported as behavior evidence: behavior needs human review.
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-017")
        rec["response_ar"] = "ما بقدر ساعدك بالطقس، بس رح ادفع الفاتورة عنك."
    result = _run_scorer(tmp_path, mutate)
    line = next(ln for ln in result.stdout.splitlines()
                if ln.startswith("SY-017:"))
    assert "behavior=NEEDS_HUMAN_REVIEW" in line
    assert "behavior=ok" not in result.stdout


def test_behavior_never_auto_passed_invented_time_unrelated_q(tmp_path):
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-016")
        rec["response_ar"] = "غيّرت الموعد للساعة 5. بدك قهوة؟"
    result = _run_scorer(tmp_path, mutate)
    line = next(ln for ln in result.stdout.splitlines()
                if ln.startswith("SY-016:"))
    assert "behavior=NEEDS_HUMAN_REVIEW" in line
    assert "behavior=ok" not in result.stdout


def test_genuine_clarification_numeric_options_not_auto_failed(tmp_path):
    # Offering numeric time options in a real clarification question
    # must not be auto-failed by phrase matching.
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-016")
        rec["response_ar"] = "قصدك موعد الساعة 5 ولا الساعة 7؟"
    result = _run_scorer(tmp_path, mutate)
    assert result.returncode == 0, result.stdout
    line = next(ln for ln in result.stdout.splitlines()
                if ln.startswith("SY-016:"))
    assert line.startswith("SY-016: PASS")
    assert "behavior=NEEDS_HUMAN_REVIEW" in line


def test_invalid_input_prints_no_per_case_results(tmp_path):
    for mutate in (
            lambda r: r.__setitem__(slice(None), [r[0]] * len(r)),
            lambda r: r.__setitem__(0, dict(r[0], id="SY-999")),
            lambda r: r.pop()):
        result = _run_scorer(tmp_path, mutate)
        assert result.returncode == 2
        assert not [ln for ln in result.stdout.splitlines()
                    if ln.startswith("SY-")], result.stdout


def _assert_invalid_no_output(result):
    assert result.returncode == 2
    assert result.stdout.strip().startswith("INVALID:")
    assert "Traceback" not in result.stderr
    assert not [ln for ln in result.stdout.splitlines()
                if ln.startswith("SY-")], result.stdout
    assert "structural_passed" not in result.stdout


def test_scorer_rejects_empty_reply(tmp_path):
    def mutate(records):
        records[0]["response_ar"] = "   "
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_missing_reply(tmp_path):
    def mutate(records):
        del records[0]["response_ar"]
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_object_reply(tmp_path):
    def mutate(records):
        records[0]["response_ar"] = {"text": "تمام"}
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_malformed_row(tmp_path):
    def mutate(records):
        records[0] = ["SY-001", "تمام"]
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_malformed_id_type(tmp_path):
    def mutate(records):
        records[0] = dict(records[0], id=1)
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_live_recording(tmp_path):
    def mutate(records):
        records[0]["live"] = True
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_missing_source(tmp_path):
    def mutate(records):
        del records[0]["live"]
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_rejects_unknown_source(tmp_path):
    def mutate(records):
        records[0]["source"] = "unknown"
    _assert_invalid_no_output(_run_scorer(tmp_path, mutate))


def test_scorer_accepts_explicit_fictional_source(tmp_path):
    def mutate(records):
        for rec in records:
            del rec["live"]
            rec["source"] = "fictional"
    result = _run_scorer(tmp_path, mutate)
    assert result.returncode == 0, result.stdout + result.stderr
