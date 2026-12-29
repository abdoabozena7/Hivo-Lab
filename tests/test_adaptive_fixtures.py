"""Verification tests for Experiment 7 fixtures, snapshots, prompt diagnostics, and rubrics."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from core.tools import materialize_files
from experiments.adaptive_prompting.cases import (
    ALL_CASES,
    DEV_CASES,
    HELD_OUT_CASES,
    analyze_generated_prompt,
    build_exp7_fixtures_manifest,
    build_public_snapshot,
    get_adaptive_cases,
    score_plan_rubric,
)
from experiments.adaptive_prompting.types import PROJECT_ROOT, SNAPSHOT_MAX_BYTES, TASK_CATEGORIES
from experiments.qualification.experiment import evaluate_workspace, run_fixture_pytest


def test_fixture_counts_and_balanced_strata() -> None:
    assert len(DEV_CASES) == 3
    assert len(HELD_OUT_CASES) == 12
    assert len(ALL_CASES) == 15
    assert any(c.deliberate_public_fail_recovery for c in DEV_CASES)

    by_cat: dict[str, list[str]] = {cat: [] for cat in TASK_CATEGORIES}
    for case in HELD_OUT_CASES:
        assert case.split == "held_out"
        by_cat[case.category].append(case.id)
    for cat, ids in by_cat.items():
        assert len(ids) == 3, f"Expected 3 held-out tasks in {cat}, got {ids}"

    smoke_only = [c.id for c in HELD_OUT_CASES if c.public_smoke_only]
    assert len(smoke_only) >= 3


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.id)
def test_unmodified_fails_and_gold_passes_sealed_oracle(case) -> None:
    ws_case = case.to_workspace_case()

    with TemporaryDirectory(prefix=".tmp_exp7_unmod_", dir=PROJECT_ROOT) as tmp_unmod:
        unmod_dir = materialize_files(Path(tmp_unmod), case.agent_files)
        if case.public_smoke_only:
            pub = run_fixture_pytest(unmod_dir, ws_case, hidden=False)
            assert pub["passed"] is True, f"{case.id} public_smoke_only should pass public tests initially"
        unmod_verdict = evaluate_workspace(ws_case, unmod_dir, workspace_root=PROJECT_ROOT)
        assert unmod_verdict["task_success"] is False, f"{case.id} unmodified workspace must fail sealed oracle"
        assert unmod_verdict["untouched_files_ok"] is True

    with TemporaryDirectory(prefix=".tmp_exp7_gold_", dir=PROJECT_ROOT) as tmp_gold:
        gold_tree = {**case.agent_files, **case.gold_files}
        gold_dir = materialize_files(Path(tmp_gold), gold_tree)
        gold_verdict = evaluate_workspace(ws_case, gold_dir, workspace_root=PROJECT_ROOT)
        assert gold_verdict["untouched_files_ok"] is True
        assert gold_verdict["ast_valid"] is True
        assert gold_verdict["regions_ok"] is True
        assert gold_verdict["public_pytest"]["passed"] is True
        assert gold_verdict["hidden_pytest"]["passed"] is True
        assert gold_verdict["task_success"] is True, f"{case.id} gold failed: {gold_verdict}"


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda c: c.id)
def test_public_snapshot_determinism_size_and_non_leakage(case) -> None:
    snap1 = build_public_snapshot(case)
    snap2 = build_public_snapshot(case)
    assert snap1 == snap2
    assert snap1.byte_length == len(snap1.text.encode("utf-8"))
    assert snap1.byte_length <= SNAPSHOT_MAX_BYTES
    assert "test_hidden.py" not in snap1.text
    for hidden_line in case.hidden_test_content.splitlines():
        stripped = hidden_line.strip()
        if stripped.startswith("def test_"):
            fn_name = stripped.split("(")[0].removeprefix("def ").strip()
            assert fn_name not in snap1.text

    capped = build_public_snapshot(case, max_bytes=320)
    assert capped.byte_length <= 320


def test_prompt_diagnostics_and_format_independent_rubric() -> None:
    case = get_adaptive_cases(case_ids=["AP-D03"])[0]
    good_nl = (
        "Inspect the repository first. Delegate two parallel subagents: one specialist for ndjson_reader.py "
        "(ignore blank and # comment lines, preserve duration_ms == 0) and one for kv_reader.py (strip quotes "
        "and normalize status case-insensitively). Then integrate in aggregator.py deduplicating event_id by "
        "first seen and computing median_duration_ms and error_count while preserving schema.py. Run pytest "
        "and fix any failing edge cases."
    )
    diag_c = analyze_generated_prompt(case, good_nl, allow_snapshot_identifiers=False)
    assert diag_c.lost_requirements_count == 0
    assert diag_c.requirement_coverage_rate == 1.0
    assert diag_c.invented_constraints_count == 0
    assert diag_c.has_verification_steps is True
    assert diag_c.proposes_delegation is True

    bad_nl = "Edit `imaginary_helper.py` and call `magic_fix()` to speed things up."
    diag_bad = analyze_generated_prompt(case, bad_nl, allow_snapshot_identifiers=False)
    assert diag_bad.lost_requirements_count >= 2
    assert "imaginary_helper.py" in diag_bad.invented_identifiers
    assert diag_bad.missing_verification_steps is True

    nl_score = score_plan_rubric(case, good_nl, format_kind="natural_language")
    assert nl_score.execution_could_begin is True
    assert nl_score.semantically_useful is True
    assert nl_score.rubric_score >= 5
    assert nl_score.json_syntax_valid is None

    single_case = get_adaptive_cases(case_ids=["AP-D01"])[0]
    valid_json = (
        '{"org_id":"d1","selected_pattern":"direct","rationale":"Clamp capacity on idle refill, preserve '
        'last_ts and balance on rejected consume, raise ValueError on cost <= 0, and adapt if tests fail.",'
        '"handoff_artifacts":[],"budget_allocation":{"execution_tokens":6000},"nodes":[{"id":"w1",'
        '"responsibility":"Fix bucket.py capacity clamp, rejected consume state preservation, and ValueError '
        'validation while preserving models.py","model_profile_id":"worker","write_scope":["bucket.py"],'
        '"read_scope":["bucket.py","models.py","test_public.py"],'
        '"allowed_tools":["list_files","read_file","edit_file","run_tests","submit_final"],'
        '"max_tokens_budget":4000,"acceptance_checks":["test_public.py","ast_valid"]}]}'
    )
    json_score = score_plan_rubric(single_case, valid_json, format_kind="strict_json")
    assert json_score.json_syntax_valid is True
    assert json_score.json_admitted is True
    assert json_score.execution_could_begin is True
    assert json_score.semantically_useful is True

    broken_json_score = score_plan_rubric(single_case, '{"org_id": ', format_kind="strict_json")
    assert broken_json_score.json_syntax_valid is False
    assert broken_json_score.json_admitted is False
    assert broken_json_score.execution_could_begin is False


def test_fixtures_manifest_hash_stability() -> None:
    m1 = build_exp7_fixtures_manifest()
    m2 = build_exp7_fixtures_manifest()
    assert m1 == m2
    assert m1["total_cases"] == 15
