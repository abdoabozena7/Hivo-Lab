"""Gate 5b unit and real-model tests for Experiment 3 (Reliable Code Editing)."""

from __future__ import annotations

from experiments.code_editing.cases import CASES, get_cases
from experiments.code_editing.experiment import run_experiment
from experiments.code_editing.mechanisms import (
    STRATEGIES,
    apply_hashline_ops,
    apply_search_replace,
    apply_unified_diff,
    compute_line_hash,
)


def test_edit_mechanisms_and_failure_modes() -> None:
    src = "def a():\n    return total\n\ndef b(fee):\n    return total\n"

    # Search-and-replace rejects ambiguous duplicate line
    amb = apply_search_replace("f.py", src, "return total", "return total + fee")
    assert amb.ok is False and amb.failure_category == "ambiguous_match"

    # Hashline targets exact line 5 unambiguously
    h5 = compute_line_hash("    return total")
    hl_ok = apply_hashline_ops(
        "f.py",
        src,
        [{"op": "replace", "start_ref": f"5:{h5}", "end_ref": f"5:{h5}", "new_lines": ["    return total + fee"]}],
    )
    assert hl_ok.ok is True
    assert hl_ok.new_content is not None
    assert hl_ok.new_content.splitlines()[1] == "    return total"
    assert hl_ok.new_content.splitlines()[4] == "    return total + fee"

    # Hashline rejects stale/wrong hash deterministically
    hl_bad = apply_hashline_ops(
        "f.py",
        src,
        [{"op": "replace", "start_ref": "5:ffff", "end_ref": "5:ffff", "new_lines": ["    return 0"]}],
    )
    assert hl_bad.ok is False and hl_bad.failure_category == "hash_mismatch"

    # Unified diff applies cleanly and rejects bad context
    diff = "@@ -4,2 +4,2 @@\n def b(fee):\n-    return total\n+    return total + fee\n"
    ud_ok = apply_unified_diff("f.py", src, diff)
    assert ud_ok.ok is True
    assert ud_ok.new_content == hl_ok.new_content

    ud_bad = apply_unified_diff("f.py", src, "@@ -4,2 +4,2 @@\n def nope():\n-    x = 1\n+    x = 2\n")
    assert ud_bad.ok is False and ud_bad.failure_category == "context_mismatch"


def test_case_splits_and_real_model_smoke() -> None:
    assert len(CASES) == 8
    assert len(get_cases(split="dev")) == 5
    assert len(get_cases(split="held_out")) == 3

    record = run_experiment(
        model="qwen2.5-coder:1.5b",
        strategies=STRATEGIES,
        case_ids=["ed_01_single_line_bug", "ed_02_repeated_anchor"],
        max_retries=1,
        trials=1,
        persist=False,
    )
    assert record["status"] == "completed"
    assert len(record["cases"]) == 6
    for c in record["cases"]:
        checks = c["validation"]["checks"]
        assert set(checks.keys()) == {
            "intended_file_modified",
            "correct_lines_modified",
            "unrelated_content_untouched",
            "syntax_valid",
            "behavior_tests_pass",
        }
