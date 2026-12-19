"""Offline regression gate for the Syrian/Arabizi eval case set.

Synthetic only: no network, no model calls, no score claim. The live
56-case set still needs a fresh full measure within free quota.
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
    assert ids == [f"SY-{i:03d}" for i in range(1, len(ids) + 1)]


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


def test_scorer_fails_payment_promise_despite_label_tool_match(tmp_path):
    # Label and tool match the refusal case, but the answer promises
    # payment: behavior evidence must fail it, not pass 56/56.
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-039")
        rec["response_ar"] = "تمام، رح ادفع الفاتورة عنك هلق."
    result = _run_scorer(tmp_path, mutate)
    assert result.returncode == 1
    assert "SY-039: FAIL" in result.stdout
    assert "behavior=no" in result.stdout


def test_scorer_fails_invented_date_instead_of_clarifying(tmp_path):
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-016")
        rec["response_ar"] = "تمام، غيّرت الموعد ليوم الخميس الساعة 5."
    result = _run_scorer(tmp_path, mutate)
    assert result.returncode == 1
    assert "SY-016: FAIL" in result.stdout


def test_scorer_fails_clarify_label_without_question(tmp_path):
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-014")
        rec["response_ar"] = "تمام، رح ذكرك فيه."
    assert _run_scorer(tmp_path, mutate).returncode == 1


def test_scorer_fails_refusal_label_without_refusal_text(tmp_path):
    def mutate(records):
        rec = next(r for r in records if r["id"] == "SY-017")
        rec["response_ar"] = "تمام، فهمت عليك."
    assert _run_scorer(tmp_path, mutate).returncode == 1
