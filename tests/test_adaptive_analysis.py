"""Unit and integration tests for Experiment 7 evaluation, evidence packager, and CLI."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from typing import Any
import uuid

import pytest

from core.metrics import CaseResult, ResourceSnapshot, make_run_record, save_run
from experiments.adaptive_prompting.analysis import (
    BOOTSTRAP_RESAMPLES,
    BOOTSTRAP_SEED,
    STUDY1_CONTRAST_SPECS,
    SanitizationViolationError,
    analyze_study1_runs,
    analyze_study2_runs,
    build_sanitized_evidence_package,
    classify_workflow_verdict,
    compute_paired_contrast,
    extract_case_walkthroughs,
    verify_package_checksums,
)
from experiments.adaptive_prompting.cli import build_parser, main, run_preflight
from experiments.adaptive_prompting.types import (
    ARM_A_DIRECT,
    ARM_B_STATIC,
    ARM_C_TASK_ONLY,
    ARM_D_CONTEXT_AWARE,
    ARM_E_STRICT_ORG,
    BUDGET_DOWNSTREAM_MATCHED,
    BUDGET_TOTAL_MATCHED,
    EXP7_RESULTS_DIR,
    FAILURE_STAGE_TAXONOMY,
    PROFILE_FRONTIER_CODEX,
    PROFILE_LOCAL_OLLAMA,
    PROJECT_ROOT,
    STUDY1_EXPERIMENT_ID,
    STUDY2_EXPERIMENT_ID,
    TASK_CATEGORIES,
    format_planner_c_input,
    verify_verbatim_handoff,
)


@pytest.fixture
def workspace_dir() -> Path:
    """Create an isolated scratch directory strictly inside PROJECT_ROOT (never /tmp)."""
    base = EXP7_RESULTS_DIR / "raw" / "_pytest_scratch"
    target = base / f"case_{uuid.uuid4().hex[:10]}"
    target.mkdir(parents=True, exist_ok=True)
    try:
        yield target
    finally:
        shutil.rmtree(target, ignore_errors=True)
        try:
            if base.exists() and not any(base.iterdir()):
                base.rmdir()
        except OSError:
            pass


def _make_trial(
    *,
    case_id: str,
    arm: str,
    trial: int = 1,
    seed: int | None = 42,
    split: str = "held_out",
    category: str = "localized_fix",
    profile: str = PROFILE_LOCAL_OLLAMA,
    budget_mode: str = BUDGET_DOWNSTREAM_MATCHED,
    seed_control: bool = True,
    task_success: bool | None = True,
    failure_stage: str | None = None,
    missing_reason: str | None = None,
    attempted: bool | None = None,
    planner_time_s: float | None = None,
    worker_time_s: float = 10.0,
    planner_tokens: int | None = None,
    worker_tokens: int = 1000,
    cost_usd: float | None = None,
    subagents_spawned: int = 0,
    handoffs: int = 0,
    revisions: int = 0,
    automated_repairs: int = 0,
    help_requests: int = 0,
    human_interventions: int = 0,
    task: str = "Fix bug in module.py while preserving existing API.",
    generated_prompt: str | None = None,
    executor_input: str | None = None,
    lost_requirements_count: int = 0,
    invented_constraints_count: int = 0,
    missing_verification_steps: bool = False,
    final_diff: str = "--- a/module.py\n+++ b/module.py\n@@ -1 +1 @@\n-return 0\n+return 1\n",
    extra_fields: dict[str, Any] | None = None,
) -> CaseResult:
    is_adaptive = arm in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE}
    if planner_time_s is None:
        planner_time_s = 2.5 if is_adaptive else 0.0
    if planner_tokens is None:
        planner_tokens = 300 if is_adaptive else 0

    planner_input = format_planner_c_input(task) if is_adaptive else None
    gen_prompt = generated_prompt if generated_prompt is not None else (f"Inspect module.py, {task} Run pytest." if is_adaptive else None)
    delivered = executor_input if executor_input is not None else (gen_prompt if is_adaptive else task)

    handoff_audit = None
    prompt_diag = None
    if is_adaptive and gen_prompt is not None and delivered is not None:
        audit_check = verify_verbatim_handoff(gen_prompt, delivered, original_task=task)
        handoff_audit = {
            "arm": arm,
            "planner_input": planner_input,
            "planner_visible_output": gen_prompt,
            "executor_user_input": delivered,
            **audit_check,
        }
        prompt_diag = {
            "lost_requirements_count": lost_requirements_count,
            "invented_constraints_count": invented_constraints_count,
            "has_verification_steps": not missing_verification_steps,
            "missing_verification_steps": missing_verification_steps,
        }

    extra: dict[str, Any] = {
        "execution_profile": profile,
        "budget_mode": budget_mode,
        "category": category,
        "seed": seed,
        "seed_control": seed_control,
        "task": task,
        "planner_time_s": planner_time_s,
        "worker_time_s": worker_time_s,
        "total_wall_time_s": planner_time_s + worker_time_s,
        "planner_tokens": planner_tokens,
        "worker_tokens": worker_tokens,
        "executor_user_input": delivered,
        "handoff_audit": handoff_audit,
        "prompt_diagnostics": prompt_diag,
        "final_diff": final_diff,
    }
    if failure_stage is not None:
        extra["failure_stage"] = failure_stage
    if attempted is not None:
        extra["attempted"] = attempted
    if extra_fields:
        extra.update(extra_fields)

    return CaseResult(
        case_id=case_id,
        split=split,
        strategy=arm,
        trial=trial,
        task_success=task_success,
        failure_category=failure_stage,
        input_tokens=worker_tokens // 2,
        output_tokens=worker_tokens - (worker_tokens // 2),
        orchestrator_input_tokens=(planner_tokens // 2) if planner_tokens else 0,
        orchestrator_output_tokens=(planner_tokens - (planner_tokens // 2)) if planner_tokens else 0,
        orchestrator_latency_ms=planner_time_s * 1000.0,
        duration_ms=(planner_time_s + worker_time_s) * 1000.0,
        retries=automated_repairs,
        cost_usd=cost_usd,
        validation={"public_passed": bool(task_success), "hidden_passed": bool(task_success)},
        orchestration_metrics={
            "subagents_spawned": subagents_spawned,
            "handoffs": handoffs,
            "revisions": revisions,
            "automated_repairs": automated_repairs,
            "help_requests": help_requests,
            "human_interventions": human_interventions,
        },
        extra=extra,
        missing_reason=missing_reason,
    )


def test_study1_priority_contrasts_arm_metrics_and_failed_attempt_costs() -> None:
    cases = [
        ("AP-H01", "localized_fix"),
        ("AP-H02", "localized_fix"),
        ("AP-H04", "multi_file_contract"),
        ("AP-H05", "multi_file_contract"),
        ("AP-H07", "independent_workstreams"),
        ("AP-H08", "independent_workstreams"),
        ("AP-H10", "debugging_regression"),
        ("AP-H11", "debugging_regression"),
    ]
    rows: list[CaseResult] = []
    # Design outcomes across 8 tasks x 2 seeds = 16 pairs:
    # Arm A passes AP-H01 (2/16 = 12.5%)
    # Arm B passes AP-H01, AP-H04 (4/16 = 25.0%)
    # Arm C passes all 8 tasks (16/16 = 100.0%)
    # Arm D passes 6 of 8 tasks (12/16 = 75.0%)
    # Arm E passes 4 of 8 tasks (8/16 = 50.0%)
    pass_matrix = {
        ARM_A_DIRECT: {"AP-H01"},
        ARM_B_STATIC: {"AP-H01", "AP-H04"},
        ARM_C_TASK_ONLY: {c for c, _ in cases},
        ARM_D_CONTEXT_AWARE: {"AP-H01", "AP-H02", "AP-H04", "AP-H05", "AP-H07", "AP-H08"},
        ARM_E_STRICT_ORG: {"AP-H01", "AP-H02", "AP-H07", "AP-H08"},
    }

    for trial_no, seed in ((1, 42), (2, 43)):
        for case_id, cat in cases:
            for arm in pass_matrix:
                ok = case_id in pass_matrix[arm]
                rows.append(
                    _make_trial(
                        case_id=case_id,
                        arm=arm,
                        trial=trial_no,
                        seed=seed,
                        category=cat,
                        task_success=ok,
                        failure_stage=None if ok else ("invalid_plan" if arm == ARM_E_STRICT_ORG else "failed_verification"),
                        planner_time_s=3.0 if arm in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE, ARM_E_STRICT_ORG} else 0.0,
                        worker_time_s=12.0,
                        planner_tokens=400 if arm in {ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE, ARM_E_STRICT_ORG} else 0,
                        worker_tokens=1600,
                        cost_usd=0.05,
                        subagents_spawned=2 if arm == ARM_C_TASK_ONLY and cat == "independent_workstreams" else 0,
                        handoffs=2 if arm == ARM_C_TASK_ONLY and cat == "independent_workstreams" else 0,
                        revisions=1 if not ok else 0,
                        automated_repairs=1 if not ok else 0,
                        lost_requirements_count=1 if (arm == ARM_D_CONTEXT_AWARE and not ok) else 0,
                        invented_constraints_count=2 if (arm == ARM_D_CONTEXT_AWARE and not ok) else 0,
                        missing_verification_steps=(arm == ARM_D_CONTEXT_AWARE and not ok),
                    )
                )

    run = make_run_record(
        experiment=STUDY1_EXPERIMENT_ID,
        config={
            "execution_profile": PROFILE_LOCAL_OLLAMA,
            "split": "held_out",
            "budget_mode": BUDGET_DOWNSTREAM_MATCHED,
            "seed_control": True,
        },
        case_results=rows,
        resources_before=ResourceSnapshot(),
        resources_after=ResourceSnapshot(),
        run_id="study1_unit",
    )

    result = analyze_study1_runs([run])
    assert result["bootstrap_seed"] == BOOTSTRAP_SEED
    assert result["bootstrap_resamples"] == BOOTSTRAP_RESAMPLES
    assert len(result["strata"]) == 1

    stratum = result["groups"][PROFILE_LOCAL_OLLAMA]["held_out"][BUDGET_DOWNSTREAM_MATCHED]
    assert stratum["pair_key"] == "(case_id, seed)"

    # Priority order check
    expected_order = ["C vs A", "C vs B", "D vs C", "D vs B", "B vs A", "C vs E", "D vs E", "A vs E", "B vs E"]
    assert list(stratum["contrasts"].keys()) == expected_order
    assert stratum["contrast_order"] == expected_order

    # Verify Arm B includes failed attempts in time, tokens, cost, repairs, and failure breakdown!
    arm_b = stratum["arms"][ARM_B_STATIC]
    assert arm_b["planned"] == 16
    assert arm_b["attempted"] == 16
    assert arm_b["evaluable"] == 16
    assert arm_b["passed"] == 4
    assert arm_b["failed"] == 12
    assert arm_b["unavailable"] == 0
    assert arm_b["unrun"] == 0
    assert arm_b["planned_yield_rate"] == 0.25
    assert arm_b["evaluable_pass_rate"] == 0.25
    assert arm_b["failure_breakdown"]["failed_verification"] == 12
    assert set(arm_b["failure_breakdown"].keys()) == set(FAILURE_STAGE_TAXONOMY)
    # 16 attempts * 12s = 192s (failed attempts included, not just the 4 passed!)
    assert arm_b["total_wall_time_s"] == 192.0
    assert arm_b["worker_tokens"] == 16 * 1600
    assert arm_b["total_tokens"] == 16 * 1600
    assert arm_b["cost_usd"] == pytest.approx(0.80)
    assert arm_b["total_automated_repairs"] == 12
    assert arm_b["exact_handoff_match_rate"] is None

    # Verify Arm C & D prompt diagnostics and delegation metrics
    arm_c = stratum["arms"][ARM_C_TASK_ONLY]
    assert arm_c["exact_handoff_match_rate"] == 1.0
    assert arm_c["delegation_rate"] == 0.25  # 4 of 16 trials spawned subagents
    assert arm_c["mean_subagents_spawned"] == 0.5
    assert arm_c["total_handoffs"] == 8

    arm_d = stratum["arms"][ARM_D_CONTEXT_AWARE]
    assert arm_d["mean_lost_requirements"] == 0.25
    assert arm_d["mean_invented_constraints"] == 0.5
    assert arm_d["missing_verification_rate"] == 0.25

    # Verify primary contrasts: C vs A (+87.5 pp), C vs B (+75.0 pp), D vs C (-25.0 pp), C vs E (+50.0 pp)
    c_vs_a = stratum["contrasts"]["C vs A"]
    assert c_vs_a["planned_pairs"] == 16
    assert c_vs_a["matched_pairs"] == 16
    assert c_vs_a["wins"] == 14
    assert c_vs_a["losses"] == 0
    assert c_vs_a["both_pass"] == 2
    assert c_vs_a["both_fail"] == 0
    assert c_vs_a["delta_pp"] == 87.5
    assert c_vs_a["planned_bounds_pp"] == [87.5, 87.5]
    assert c_vs_a["bootstrap_ci_95_pp"][0] > 0.0
    assert c_vs_a["granularity_note"] is not None  # n_tasks=8 <= 12

    c_vs_b = stratum["contrasts"]["C vs B"]
    assert c_vs_b["delta_pp"] == 75.0
    assert c_vs_b["wins"] == 12
    assert c_vs_b["losses"] == 0
    assert c_vs_b["bootstrap_ci_95_pp"][0] > 0.0

    d_vs_c = stratum["contrasts"]["D vs C"]
    assert d_vs_c["delta_pp"] == -25.0
    assert d_vs_c["losses"] == 4

    c_vs_e = stratum["contrasts"]["C vs E"]
    assert c_vs_e["delta_pp"] == 50.0
    assert stratum["arms"][ARM_E_STRICT_ORG]["failure_breakdown"]["invalid_plan"] == 8

    # Category breakdown check
    assert set(TASK_CATEGORIES).issubset(stratum["by_category"].keys())
    assert stratum["by_category"]["debugging_regression"]["contrasts"]["C vs B"]["delta_pp"] == 100.0

    # Verdict: C > A and C > B reliably on correctness, while C has +3s planner time so no speed improvement
    assert stratum["verdict"]["correctness_verdict"] == "tailoring_supported"
    assert stratum["verdict"]["completion_speed_verdict"] == "no_speed_improvement"
    assert stratum["verdict"]["supervision_autonomy_verdict"] == "autonomous_floor_tied"

    # Also verify small-sample granularity behavior: with 4 tasks {0, 0, +1, +1}, (0.5)^4 = 6.25% > 2.5%,
    # so the 2.5th percentile touches 0.0 pp and classify_workflow_verdict refuses to overclaim reliability!
    small_contrast = compute_paired_contrast(
        {("T1", 1): {"task_success": True}, ("T2", 1): {"task_success": True}, ("T3", 1): {"task_success": False}, ("T4", 1): {"task_success": False}},
        {("T1", 1): {"task_success": True}, ("T2", 1): {"task_success": True}, ("T3", 1): {"task_success": True}, ("T4", 1): {"task_success": True}},
    )
    assert small_contrast["delta_pp"] == 50.0
    assert small_contrast["bootstrap_ci_95_pp"] == [0.0, 100.0]
    assert classify_workflow_verdict(c_vs_a, small_contrast)["correctness_verdict"] == "inconclusive_mixed"


def test_within_task_averaging_before_bootstrap_and_no_best_repeat_selection() -> None:
    # Task 1 (AP-H01) has 3 repeats: [F->P (+1), F->P (+1), P->P (0)] -> task mean = +2/3
    # Task 2 (AP-H02) has 1 repeat:  [P->F (-1)]                      -> task mean = -1
    # Within-task-first average across tasks = ((2/3) + (-1)) / 2 = -1/6 = -16.67 pp.
    # Naive pooled-pair average would wrongly give (+1 + +1 + 0 - 1) / 4 = +25.00 pp!
    rows = [
        _make_trial(case_id="AP-H01", arm=ARM_A_DIRECT, trial=1, seed=42, task_success=False),
        _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, trial=1, seed=42, task_success=True),
        _make_trial(case_id="AP-H01", arm=ARM_A_DIRECT, trial=2, seed=43, task_success=False),
        _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, trial=2, seed=43, task_success=True),
        _make_trial(case_id="AP-H01", arm=ARM_A_DIRECT, trial=3, seed=44, task_success=True),
        _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, trial=3, seed=44, task_success=True),
        _make_trial(case_id="AP-H02", arm=ARM_A_DIRECT, trial=1, seed=42, task_success=True),
        _make_trial(case_id="AP-H02", arm=ARM_C_TASK_ONLY, trial=1, seed=42, task_success=False),
        # Duplicate rerun of AP-H02@42 that succeeded later must NOT overwrite the first recorded failure!
        _make_trial(case_id="AP-H02", arm=ARM_C_TASK_ONLY, trial=1, seed=42, task_success=True),
    ]
    res = analyze_study1_runs(rows)
    stratum = res["strata"][0]
    c_vs_a = stratum["contrasts"]["C vs A"]
    assert c_vs_a["matched_pairs"] == 4
    assert c_vs_a["n_tasks"] == 2
    assert c_vs_a["delta_pp"] == -16.67
    # With 2 tasks having means +2/3 and -1, bootstrap resamples can only be -100.0, -16.67, or +66.67 pp.
    assert c_vs_a["bootstrap_ci_95_pp"] == [-100.0, 66.67]


def test_missingness_bounds_and_unrun_schedule_accounting() -> None:
    # 2 tasks: AP-H01 matched F -> P (+1); AP-H02 has Arm A = False, Arm C = None (unavailable)
    # Plus AP-H03 declared in planned_cells but unrun for both arms!
    rows = [
        _make_trial(case_id="AP-H01", arm=ARM_A_DIRECT, trial=1, seed=None, seed_control=False, profile=PROFILE_FRONTIER_CODEX, task_success=False),
        _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, trial=1, seed=None, seed_control=False, profile=PROFILE_FRONTIER_CODEX, task_success=True),
        _make_trial(case_id="AP-H02", arm=ARM_A_DIRECT, trial=1, seed=None, seed_control=False, profile=PROFILE_FRONTIER_CODEX, task_success=False),
        _make_trial(
            case_id="AP-H02",
            arm=ARM_C_TASK_ONLY,
            trial=1,
            seed=None,
            seed_control=False,
            profile=PROFILE_FRONTIER_CODEX,
            task_success=None,
            missing_reason="infrastructure_unavailable",
        ),
    ]
    run = {
        "run_id": "partial_frontier",
        "experiment": STUDY1_EXPERIMENT_ID,
        "config": {
            "execution_profile": PROFILE_FRONTIER_CODEX,
            "split": "held_out",
            "budget_mode": BUDGET_DOWNSTREAM_MATCHED,
            "seed_control": False,
            "planned_cells": [
                {"case_id": "AP-H01", "arm": ARM_A_DIRECT, "trial": 1},
                {"case_id": "AP-H01", "arm": ARM_C_TASK_ONLY, "trial": 1},
                {"case_id": "AP-H02", "arm": ARM_A_DIRECT, "trial": 1},
                {"case_id": "AP-H02", "arm": ARM_C_TASK_ONLY, "trial": 1},
                {"case_id": "AP-H03", "arm": ARM_A_DIRECT, "trial": 1},
                {"case_id": "AP-H03", "arm": ARM_C_TASK_ONLY, "trial": 1},
            ],
        },
        "cases": [r.to_dict() for r in rows],
    }

    res = analyze_study1_runs([run])
    stratum = res["groups"][PROFILE_FRONTIER_CODEX]["held_out"][BUDGET_DOWNSTREAM_MATCHED]
    assert stratum["pair_key"] == "(case_id, trial)"

    arm_c = stratum["arms"][ARM_C_TASK_ONLY]
    assert arm_c["planned"] == 3
    assert arm_c["attempted"] == 2
    assert arm_c["evaluable"] == 1
    assert arm_c["passed"] == 1
    assert arm_c["failed"] == 0
    assert arm_c["unavailable"] == 1
    assert arm_c["unrun"] == 1
    assert arm_c["planned_yield_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert arm_c["evaluable_pass_rate"] == 1.0
    assert arm_c["failure_breakdown"]["infrastructure_unavailable"] == 1

    c_vs_a = stratum["contrasts"]["C vs A"]
    assert c_vs_a["planned_pairs"] == 3
    assert c_vs_a["matched_pairs"] == 1
    assert c_vs_a["matched_coverage"] == pytest.approx(1 / 3, abs=1e-4)
    assert c_vs_a["delta_pp"] == 100.0
    # Bounds across 3 tasks:
    # AP-H01 (old=F, new=T): lower = +1, upper = +1
    # AP-H02 (old=F, new=None): lower = 0 - 0 = 0, upper = 1 - 0 = +1
    # AP-H03 (old=None, new=None): lower = 0 - 1 = -1, upper = 1 - 0 = +1
    # Mean lower = (+1 + 0 - 1)/3 = 0.0 pp; Mean upper = (+1 + 1 + 1)/3 = 100.0 pp!
    assert c_vs_a["planned_bounds_pp"] == [0.0, 100.0]


def test_strict_non_pooling_and_budget_mode_comparisons() -> None:
    rows = [
        # Local dev downstream_matched
        _make_trial(case_id="AP-D01", split="dev", profile=PROFILE_LOCAL_OLLAMA, budget_mode=BUDGET_DOWNSTREAM_MATCHED, arm=ARM_C_TASK_ONLY, task_success=True),
        # Local held_out downstream_matched vs total_matched
        _make_trial(case_id="AP-H01", split="held_out", profile=PROFILE_LOCAL_OLLAMA, budget_mode=BUDGET_DOWNSTREAM_MATCHED, arm=ARM_C_TASK_ONLY, task_success=True),
        _make_trial(case_id="AP-H01", split="held_out", profile=PROFILE_LOCAL_OLLAMA, budget_mode=BUDGET_TOTAL_MATCHED, arm=ARM_C_TASK_ONLY, task_success=False),
        _make_trial(case_id="AP-H01", split="held_out", profile=PROFILE_LOCAL_OLLAMA, budget_mode=BUDGET_DOWNSTREAM_MATCHED, arm=ARM_D_CONTEXT_AWARE, task_success=True),
        _make_trial(case_id="AP-H01", split="held_out", profile=PROFILE_LOCAL_OLLAMA, budget_mode=BUDGET_TOTAL_MATCHED, arm=ARM_D_CONTEXT_AWARE, task_success=True),
        # Frontier held_out downstream_matched vs unsupported total_matched
        _make_trial(
            case_id="AP-H01",
            split="held_out",
            profile=PROFILE_FRONTIER_CODEX,
            budget_mode=BUDGET_DOWNSTREAM_MATCHED,
            arm=ARM_C_TASK_ONLY,
            seed=None,
            seed_control=False,
            task_success=True,
        ),
        _make_trial(
            case_id="AP-H01",
            split="held_out",
            profile=PROFILE_FRONTIER_CODEX,
            budget_mode=BUDGET_TOTAL_MATCHED,
            arm=ARM_C_TASK_ONLY,
            seed=None,
            seed_control=False,
            task_success=None,
            missing_reason="provider_token_cap_unsupported",
        ),
    ]
    res = analyze_study1_runs(rows)
    # 5 strictly separate (profile, split, budget_mode) strata — never pooled!
    expected_strata = {
        f"{PROFILE_LOCAL_OLLAMA}|dev|{BUDGET_DOWNSTREAM_MATCHED}",
        f"{PROFILE_LOCAL_OLLAMA}|held_out|{BUDGET_DOWNSTREAM_MATCHED}",
        f"{PROFILE_LOCAL_OLLAMA}|held_out|{BUDGET_TOTAL_MATCHED}",
        f"{PROFILE_FRONTIER_CODEX}|held_out|{BUDGET_DOWNSTREAM_MATCHED}",
        f"{PROFILE_FRONTIER_CODEX}|held_out|{BUDGET_TOTAL_MATCHED}",
    }
    assert set(res["by_stratum"].keys()) == expected_strata

    local_cmp = res["budget_mode_comparisons"][f"{PROFILE_LOCAL_OLLAMA}|held_out"]["arms"]
    assert local_cmp[ARM_C_TASK_ONLY]["status"] == "available"
    assert local_cmp[ARM_C_TASK_ONLY]["delta_pp"] == -100.0
    assert local_cmp[ARM_D_CONTEXT_AWARE]["status"] == "available"
    assert local_cmp[ARM_D_CONTEXT_AWARE]["delta_pp"] == 0.0

    frontier_cmp = res["budget_mode_comparisons"][f"{PROFILE_FRONTIER_CODEX}|held_out"]["arms"]
    assert frontier_cmp[ARM_C_TASK_ONLY]["status"] == "unavailable"
    assert frontier_cmp[ARM_C_TASK_ONLY]["reason"] == "provider_token_cap_unsupported"


def test_classify_workflow_verdict_all_branches() -> None:
    # 1. C > A reliably AND C > B reliably -> tailoring_supported (with faster speed & reduced supervision)
    v_tailor = classify_workflow_verdict(
        {
            "matched_pairs": 12,
            "n_tasks": 12,
            "delta_pp": 33.33,
            "bootstrap_ci_95_pp": [16.67, 50.0],
            "wall_time_delta_s": -8.5,
            "wall_time_ci_95_s": [-14.0, -3.0],
            "supervision_delta": -0.5,
            "supervision_ci_95": [-0.8, -0.2],
        },
        {
            "matched_pairs": 12,
            "n_tasks": 12,
            "delta_pp": 25.0,
            "bootstrap_ci_95_pp": [8.33, 41.67],
            "wall_time_delta_s": -5.0,
            "wall_time_ci_95_s": [-9.0, -1.0],
            "supervision_delta": -0.25,
            "supervision_ci_95": [-0.5, -0.05],
        },
    )
    assert v_tailor["correctness_verdict"] == "tailoring_supported"
    assert v_tailor["completion_speed_verdict"] == "tailoring_faster"
    assert v_tailor["supervision_autonomy_verdict"] == "reduced_supervision_supported"
    assert v_tailor["dimensions_agree"] is True

    # 2a. C > A reliably AND C == B (tied) -> generic_instructions_supported
    v_generic_tie = classify_workflow_verdict(
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": 25.0, "bootstrap_ci_95_pp": [8.33, 41.67]},
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": 0.0, "bootstrap_ci_95_pp": [-8.33, 8.33]},
    )
    assert v_generic_tie["correctness_verdict"] == "generic_instructions_supported"

    # 2b. C > A reliably AND C < B -> generic_instructions_supported
    v_generic_trail = classify_workflow_verdict(
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": 25.0, "bootstrap_ci_95_pp": [8.33, 41.67]},
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": -8.33, "bootstrap_ci_95_pp": [-25.0, 8.33]},
    )
    assert v_generic_trail["correctness_verdict"] == "generic_instructions_supported"

    # 3. C <= A AND C <= B -> no_improvement
    v_none = classify_workflow_verdict(
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": 0.0, "bootstrap_ci_95_pp": [-16.67, 16.67]},
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": -8.33, "bootstrap_ci_95_pp": [-25.0, 8.33]},
    )
    assert v_none["correctness_verdict"] == "no_improvement"

    # 4. C > A reliably, C > B point estimate (+8.33 pp) but CI spans zero -> inconclusive_mixed
    v_mixed = classify_workflow_verdict(
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": 25.0, "bootstrap_ci_95_pp": [8.33, 41.67]},
        {"matched_pairs": 12, "n_tasks": 12, "delta_pp": 8.33, "bootstrap_ci_95_pp": [-8.33, 25.0]},
    )
    assert v_mixed["correctness_verdict"] == "inconclusive_mixed"


def test_extract_case_walkthroughs_with_and_without_transitions() -> None:
    rows = [
        _make_trial(case_id="AP-H01", arm=ARM_B_STATIC, task_success=False, failure_stage="failed_verification"),
        _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, task_success=True, subagents_spawned=2, handoffs=2),
        _make_trial(case_id="AP-H02", arm=ARM_A_DIRECT, task_success=True),
        _make_trial(case_id="AP-H02", arm=ARM_C_TASK_ONLY, task_success=False, failure_stage="failed_integration"),
    ]
    wt = extract_case_walkthroughs(rows)
    assert len(wt["improvements"]) == 1
    assert len(wt["regressions"]) == 1
    imp = wt["improvements"][0]
    for required_key in (
        "case_id",
        "original_task",
        "generated_prompt",
        "handoff_audit",
        "actual_delegation",
        "decisive_evidence",
        "final_diff",
        "independent_verdict",
    ):
        assert required_key in imp
    assert imp["case_id"] == "AP-H01"
    assert imp["transition"] == "F -> P"
    assert imp["actual_delegation"]["arm_c"]["subagents_spawned"] == 2
    assert wt["regressions"][0]["case_id"] == "AP-H02"
    assert wt["regressions"][0]["transition"] == "P -> F"

    # No improvements or regressions when all arms pass
    empty_wt = extract_case_walkthroughs(
        [
            _make_trial(case_id="AP-H01", arm=ARM_A_DIRECT, task_success=True),
            _make_trial(case_id="AP-H01", arm=ARM_B_STATIC, task_success=True),
            _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, task_success=True),
        ]
    )
    assert empty_wt["improvements"] == []
    assert empty_wt["regressions"] == []
    assert "No paired" in empty_wt["note"]


def test_study2_matrix_aggregation_and_blinded_review_merge() -> None:
    study2_cells = [
        {
            "cell_id": "s2_c1",
            "blinded_id": "anon_001",
            "cohort": "factorial_sweep",
            "reasoning_effort": "high",
            "max_tokens": 1536,
            "format_kind": "strict_json",
            "timeout_seconds": 150,
            "visible_output": "",
            "time_to_first_visible_answer_ms": None,
            "completion_ms": 149500.0,
            "input_tokens": 900,
            "output_tokens": 1536,
            "stop_reason": "length",
            "cap_silently_clipped": False,
            "json_syntax_valid": False,
            "json_admitted": False,
            "rubric_score": 0,
            "semantically_useful": False,
            "execution_could_begin": False,
        },
        {
            "cell_id": "s2_c2",
            "blinded_id": "anon_002",
            "cohort": "factorial_sweep",
            "reasoning_effort": "high",
            "max_tokens": 1536,
            "format_kind": "strict_json",
            "timeout_seconds": 150.0,  # Float 150.0 must group with int 150!
            "visible_output": "",
            "time_to_first_visible_answer_ms": None,
            "completion_ms": 150000.0,
            "input_tokens": 920,
            "output_tokens": 1100,
            "stop_reason": "timeout",
            "effective_max_tokens": 1024,  # Silently clipped below 1536!
            "json_syntax_valid": False,
            "json_admitted": False,
            "rubric_score": 0,
            "semantically_useful": False,
            "execution_could_begin": False,
        },
        {
            "cell_id": "s2_c3",
            "blinded_id": "anon_003",
            "cohort": "factorial_sweep",
            "reasoning_effort": "high",
            "max_tokens": 8192,
            "format_kind": "natural_language",
            "timeout_seconds": 600,
            "visible_output": "Inspect files, delegate independent modules, run pytest.",
            "time_to_first_visible_answer_ms": 42000.0,
            "completion_ms": 88000.0,
            "input_tokens": 850,
            "output_tokens": 3100,
            "stop_reason": "stop",
            "cap_silently_clipped": False,
            "json_syntax_valid": None,
            "json_admitted": None,
            "rubric_score": 6,
            "semantically_useful": True,
            "execution_could_begin": True,
        },
    ]

    # Without blinded reviews merged
    pre = analyze_study2_runs(study2_cells)
    assert len(pre["cells"]) == 2
    g_1536 = pre["by_key"]["factorial_sweep|high|1536|strict_json|150"]
    assert g_1536["n"] == 2
    assert g_1536["visible_answer_rate"] == 0.0
    assert g_1536["median_ttfa_visible_ms"] is None
    assert g_1536["median_completion_ms"] == 149750.0
    assert g_1536["mean_input_tokens"] == 910.0
    assert g_1536["mean_output_tokens"] == 1318.0
    assert g_1536["stop_reason_counts"] == {"length": 1, "timeout": 1}
    assert g_1536["cap_silently_clipped_count"] == 1
    assert g_1536["json_syntax_valid_rate"] == 0.0
    assert g_1536["json_admitted_rate"] == 0.0
    assert g_1536["mean_rubric_score"] == 0.0
    assert g_1536["deterministic_useful_rate"] == 0.0
    assert g_1536["execution_could_begin_rate"] == 0.0
    assert g_1536["blinded_reviewer_useful_rate"] is None

    # Merge blinded reviews via blinded_id / cell_id
    merged = analyze_study2_runs(
        study2_cells,
        blinded_reviews=[
            {"blinded_id": "anon_001", "useful": False},
            {"cell_id": "s2_c2", "useful": False},
            {"blinded_id": "anon_003", "useful": True},
        ],
    )
    assert merged["blinded_review_coverage"] == 1.0
    assert merged["by_key"]["factorial_sweep|high|1536|strict_json|150"]["blinded_reviewer_useful_rate"] == 0.0
    g_8192 = merged["by_key"]["factorial_sweep|high|8192|natural_language|600"]
    assert g_8192["visible_answer_rate"] == 1.0
    assert g_8192["median_ttfa_visible_ms"] == 42000.0
    assert g_8192["json_syntax_valid_rate"] is None
    assert g_8192["json_admitted_rate"] is None
    assert g_8192["mean_rubric_score"] == 6.0
    assert g_8192["deterministic_useful_rate"] == 1.0
    assert g_8192["execution_could_begin_rate"] == 1.0
    assert g_8192["blinded_reviewer_useful_rate"] == 1.0


def test_sanitized_evidence_package_scrubs_secrets_oracles_thinking_and_verifies_checksums(workspace_dir: Path) -> None:
    secret_openai = "sk-proj-SecretOpenAIKeyValue987654321"
    secret_ghp = "ghp_SecretGitHubClassicToken123456"
    secret_ghu = "ghu_SecretGitHubUserToken987654321"
    secret_bearer = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.secretpayload"
    secret_google = "AIzaSySecretGoogleKeyValue1234567890"
    secret_pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEpAIBAAKCAQEAsecretkeymaterial\n-----END RSA PRIVATE KEY-----"
    hidden_oracle = "def test_sealed_private_oracle_edge_case(): assert compute(-999) == 4242"
    private_cot = "PRIVATE_CHAIN_OF_THOUGHT_DO_NOT_STORE_9911"

    dirty_trial = _make_trial(
        case_id="AP-H01",
        arm=ARM_C_TASK_ONLY,
        trial=1,
        seed=42,
        task_success=True,
        generated_prompt=(
            f"Use token {secret_openai} or {secret_ghp} or {secret_ghu} and header {secret_bearer} "
            f"or {secret_google}. Never peek at {hidden_oracle}."
        ),
        final_diff=f"--- a/a.py\n+++ b/a.py\n+# {secret_pem}\n+# {hidden_oracle}\n",
        extra_fields={
            "api_key": "raw-api-key-value",
            "hidden_test_content": hidden_oracle,
        },
    )
    dirty_s1_run = {
        "run_id": "runS1",
        "experiment": STUDY1_EXPERIMENT_ID,
        "created_at": "2026-12-14T12:00:00+00:00",
        "status": "completed",
        "config": {
            "execution_profile": PROFILE_LOCAL_OLLAMA,
            "split": "held_out",
            "budget_mode": BUDGET_DOWNSTREAM_MATCHED,
            "seed_control": True,
        },
        "cases": [dirty_trial.to_dict()],
    }
    dirty_s2_run = {
        "run_id": "runS2",
        "experiment": STUDY2_EXPERIMENT_ID,
        "created_at": "2026-12-14T12:05:00+00:00",
        "status": "completed",
        "config": {"model": "gpt-oss:20b"},
        "cells": [
            {
                "cell_id": "cell_dirty",
                "case_id": "AP-D01",
                "cohort": "step1_control",
                "reasoning_effort": "high",
                "max_tokens": 4096,
                "format_kind": "natural_language",
                "timeout_seconds": 600,
                "visible_output": f"Clean plan except accidental {secret_openai}",
                "thinking_content": private_cot,
                "thinking": private_cot,
                "input_tokens": 500,
                "output_tokens": 1200,
                "stop_reason": "stop",
                "rubric_score": 5,
                "semantically_useful": True,
                "execution_could_begin": True,
            }
        ],
    }

    pkg_dir = workspace_dir / "package"

    # Strict mode must raise SanitizationViolationError on dirty raw inputs
    with pytest.raises(SanitizationViolationError):
        build_sanitized_evidence_package(
            pkg_dir,
            records=[dirty_s1_run, dirty_s2_run],
            forbidden_strings=[hidden_oracle],
            raise_on_violation=True,
        )

    # Default mode scrubs every leak, flags sanitization_violations, and seals SHA256SUMS.txt
    pkg = build_sanitized_evidence_package(
        pkg_dir,
        records=[dirty_s1_run, dirty_s2_run],
        forbidden_strings=[hidden_oracle],
        raise_on_violation=False,
    )
    assert len(pkg["sanitization_violations"]) >= 5
    assert pkg["checksum_verification"]["ok"] is True

    # Check all required files exist
    expected_files = [
        pkg_dir / "run_index.json",
        pkg_dir / "trials.jsonl",
        pkg_dir / "study2_cells.jsonl",
        pkg_dir / "summary.csv",
        pkg_dir / "analysis_summary.json",
        pkg_dir / "SHA256SUMS.txt",
        pkg_dir / "prompts" / "runS1__AP-H01__arm_c_task_only__t42.txt",
        pkg_dir / "traces" / "runS1__AP-H01__arm_c_task_only__t42.json",
        pkg_dir / "diffs" / "runS1__AP-H01__arm_c_task_only__t42.diff",
    ]
    for path in expected_files:
        assert path.is_file(), f"Missing expected package artifact: {path}"

    # Scan every single file in pkg_dir to prove zero secret/oracle/thinking leaks!
    forbidden_fragments = [
        secret_openai,
        secret_ghp,
        secret_ghu,
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
        secret_google,
        "MIIEpAIBAAKCAQEAsecretkeymaterial",
        "raw-api-key-value",
        hidden_oracle,
        private_cot,
    ]
    for file_path in pkg_dir.rglob("*"):
        if file_path.is_file():
            content = file_path.read_text(encoding="utf-8")
            for frag in forbidden_fragments:
                assert frag not in content, f"Leak {frag!r} survived in {file_path}"

    # Verify study2_cells.jsonl has thinking_content == None
    s2_rows = [json.loads(line) for line in (pkg_dir / "study2_cells.jsonl").read_text(encoding="utf-8").splitlines() if line]
    assert len(s2_rows) == 1
    assert s2_rows[0]["thinking_content"] is None
    assert "thinking" not in s2_rows[0]

    # Verify trials.jsonl and summary.csv structure
    trial_rows = [json.loads(line) for line in (pkg_dir / "trials.jsonl").read_text(encoding="utf-8").splitlines() if line]
    assert len(trial_rows) == 1
    assert trial_rows[0]["case_id"] == "AP-H01"
    with (pkg_dir / "summary.csv").open("r", encoding="utf-8") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert any(r["arm"] == ARM_C_TASK_ONLY and r["passed"] == "1" for r in csv_rows)

    # Tamper detection 1: modify summary.csv
    summary_path = pkg_dir / "summary.csv"
    original_csv = summary_path.read_text(encoding="utf-8")
    summary_path.write_text(original_csv + "# tampered\n", encoding="utf-8")
    tampered_check = verify_package_checksums(pkg_dir)
    assert tampered_check["ok"] is False
    assert tampered_check["valid"] is False
    assert "summary.csv" in tampered_check["mismatched"]

    # Restore summary.csv -> valid again
    summary_path.write_text(original_csv, encoding="utf-8", newline="\n")
    assert verify_package_checksums(pkg_dir)["ok"] is True

    # Tamper detection 2: inject unexpected file
    extra_file = pkg_dir / "untracked.txt"
    extra_file.write_text("rogue", encoding="utf-8")
    rogue_check = verify_package_checksums(pkg_dir)
    assert rogue_check["ok"] is False
    assert "untracked.txt" in rogue_check["unexpected"]
    extra_file.unlink()
    assert verify_package_checksums(pkg_dir)["ok"] is True


def test_package_prompt_file_never_labels_undelivered_task_as_executor_input(workspace_dir: Path) -> None:
    task = "Fix bug in module.py while preserving existing API."
    delivered_trial = _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, task=task)
    planner_timeout_trial = _make_trial(
        case_id="AP-H09",
        arm=ARM_C_TASK_ONLY,
        task=task,
        task_success=False,
        failure_stage="enforced_timeout",
        extra_fields={
            "executor_user_input": None,
            "handoff_audit": {"arm": ARM_C_TASK_ONLY, "planner_input": format_planner_c_input(task), "planner_visible_output": None, "executor_user_input": None},
        },
    )
    run = {
        "run_id": "runT",
        "experiment": STUDY1_EXPERIMENT_ID,
        "created_at": "2026-12-15T06:00:00+00:00",
        "status": "completed",
        "config": {"execution_profile": PROFILE_LOCAL_OLLAMA, "split": "held_out", "budget_mode": BUDGET_DOWNSTREAM_MATCHED, "seed_control": True},
        "cases": [delivered_trial.to_dict(), planner_timeout_trial.to_dict()],
    }
    pkg_dir = workspace_dir / "package_delivery_labels"
    build_sanitized_evidence_package(pkg_dir, records=[run], raise_on_violation=False)

    delivered_text = (pkg_dir / "prompts" / "runT__AP-H01__arm_c_task_only__t42.txt").read_text(encoding="utf-8")
    assert f"=== DELIVERED EXECUTOR INPUT ===\nInspect module.py, {task}" in delivered_text

    timeout_text = (pkg_dir / "prompts" / "runT__AP-H09__arm_c_task_only__t42.txt").read_text(encoding="utf-8")
    assert "=== DELIVERED EXECUTOR INPUT ===\n(none delivered: enforced_timeout)" in timeout_text
    assert f"=== DELIVERED EXECUTOR INPUT ===\n{task}" not in timeout_text
    assert f"=== ORIGINAL TASK (NOT DELIVERED) ===\n{task}" in timeout_text


def test_cli_argument_parsing_preflight_manifest_replay_and_package(
    workspace_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = build_parser()

    # Subcommand parser checks
    args_s1 = parser.parse_args(
        [
            "study1",
            "--profile",
            PROFILE_FRONTIER_CODEX,
            "--split",
            "held_out",
            "--arms",
            "arm_a_direct,arm_c_task_only",
            "--cases",
            "AP-H01,AP-H02",
            "--repeats",
            "2",
            "--budget-mode",
            BUDGET_DOWNSTREAM_MATCHED,
            "--run-id",
            "r_test_01",
        ]
    )
    assert args_s1.command == "study1"
    assert args_s1.profile == PROFILE_FRONTIER_CODEX
    assert args_s1.repeats == 2

    args_s2 = parser.parse_args(
        [
            "study2",
            "--cohorts",
            "step1_control,factorial_sweep",
            "--cases",
            "AP-D01",
            "--efforts",
            "low,high",
            "--caps",
            "1536,8192",
            "--run-id",
            "s2_01",
            "--export-blinded",
        ]
    )
    assert args_s2.command == "study2"
    assert args_s2.export_blinded is True

    args_pilot = parser.parse_args(["pilot", "--profile", PROFILE_LOCAL_OLLAMA])
    assert args_pilot.command == "pilot"

    args_resume = parser.parse_args(["resume", "--run-id", "interrupted_123"])
    assert args_resume.run_id == "interrupted_123"

    args_replay = parser.parse_args(
        ["replay", "--case-id", "AP-H01", "--arm", ARM_C_TASK_ONLY, "--profile", PROFILE_LOCAL_OLLAMA, "--seed", "42", "--run-id", "arch_1"]
    )
    assert args_replay.case_id == "AP-H01"
    assert args_replay.seed == 42

    # Preflight command (mocking external network/GPU probes for fast offline determinism)
    monkeypatch.setattr(
        "experiments.adaptive_prompting.cli.list_ollama_models",
        lambda _url: [{"name": "gpt-oss:20b", "digest": "f38aa0c53da5"}],
    )
    monkeypatch.setattr("experiments.adaptive_prompting.cli.query_ollama_ps", lambda _url: [])
    preflight_out = workspace_dir / "preflight.json"
    rc_pre = main(["preflight", "--out", str(preflight_out)])
    assert rc_pre == 0
    capsys.readouterr()
    pre_data = json.loads(preflight_out.read_text(encoding="utf-8"))
    assert pre_data["ollama"]["gpt_oss_20b_installed"] is True
    assert pre_data["profiles_ready"][PROFILE_LOCAL_OLLAMA] is True
    assert "git" in pre_data and "python" in pre_data and "codex_cli" in pre_data

    # Freeze-manifest write + verify + tamper detection in scratch path
    manifest_path = workspace_dir / "manifest.json"
    assert main(["freeze-manifest", "--manifest-path", str(manifest_path)]) == 0
    capsys.readouterr()
    assert manifest_path.is_file()
    assert main(["freeze-manifest", "--manifest-path", str(manifest_path), "--verify"]) == 0
    capsys.readouterr()

    tampered_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    tampered_manifest["manifest_hash"] = "0" * 64
    manifest_path.write_text(json.dumps(tampered_manifest), encoding="utf-8")
    assert main(["freeze-manifest", "--manifest-path", str(manifest_path), "--verify"]) == 1
    capsys.readouterr()

    # Seed an isolated Experiment 7 SQLite DB and test `package` + `replay` + `resume`
    db_path = workspace_dir / "exp7_cli.db"
    archived_run = make_run_record(
        experiment=STUDY1_EXPERIMENT_ID,
        config={
            "execution_profile": PROFILE_LOCAL_OLLAMA,
            "split": "held_out",
            "budget_mode": BUDGET_DOWNSTREAM_MATCHED,
            "seed_control": True,
        },
        case_results=[
            _make_trial(case_id="AP-H01", arm=ARM_A_DIRECT, trial=1, seed=42, task_success=False),
            _make_trial(case_id="AP-H01", arm=ARM_C_TASK_ONLY, trial=1, seed=42, task_success=True),
        ],
        resources_before=ResourceSnapshot(),
        resources_after=ResourceSnapshot(),
        run_id="arch_run_01",
    )
    save_run(archived_run, db_path=db_path)

    out_pkg = workspace_dir / "cli_pkg"
    rc_pkg = main(["package", "--db-path", str(db_path), "--out-dir", str(out_pkg)])
    pkg_stdout = json.loads(capsys.readouterr().out)
    assert rc_pkg == 0
    assert pkg_stdout["ok"] is True
    assert pkg_stdout["study1_trials_count"] == 2
    assert (out_pkg / "SHA256SUMS.txt").is_file()

    # Replay subcommand against archived run with stubbed study1 module verifying persist=False
    seen_replay_kwargs: dict[str, Any] = {}

    def fake_replay_trial(**kwargs: Any) -> dict[str, Any]:
        seen_replay_kwargs.update(kwargs)
        assert kwargs["persist"] is False
        assert Path(kwargs["workspace_root"]).is_relative_to(PROJECT_ROOT)
        return {"case_id": kwargs["case_id"], "arm": kwargs["arm"], "task_success": True}

    fake_study1 = SimpleNamespace(replay_study1_trial=fake_replay_trial)
    monkeypatch.setitem(sys.modules, "experiments.adaptive_prompting.study1", fake_study1)
    rc_rep = main(
        [
            "replay",
            "--case-id",
            "AP-H01",
            "--arm",
            ARM_C_TASK_ONLY,
            "--profile",
            PROFILE_LOCAL_OLLAMA,
            "--seed",
            "42",
            "--run-id",
            "arch_run_01",
            "--db-path",
            str(db_path),
        ]
    )
    rep_stdout = json.loads(capsys.readouterr().out)
    assert rc_rep == 0
    assert rep_stdout["persist"] is False
    assert rep_stdout["verdict_match"] is True
    assert not Path(seen_replay_kwargs["workspace_root"]).exists()  # Ephemeral workspace cleaned up!

    # Resume missing run returns exit code 1
    rc_missing = main(["resume", "--run-id", "does_not_exist", "--db-path", str(db_path)])
    capsys.readouterr()
    assert rc_missing == 1


def test_cli_study2_forwards_caps_deadline_calibration_and_temperature(
    workspace_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import experiments.adaptive_prompting.study2 as study2_mod

    calls: list[dict[str, Any]] = []

    def fake_engine(model: str, **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"run_id": kwargs.get("run_id"), "model": model}

    monkeypatch.setattr(study2_mod, "run_study2_reasoning", fake_engine)
    db_arg = ["--db-path", str(workspace_dir / "exp7_s2_cli.db")]

    assert main(["study2", "--caps", "4096", "--timeouts", "150", "1500", "--temperature", "1.0", *db_arg]) == 0
    assert main(["study2", "--run-calibration", *db_arg]) == 0
    assert main(["study2", *db_arg]) == 0
    capsys.readouterr()

    explicit, calibrated, default = calls
    assert list(explicit["max_tokens_grid"]) == [4096]
    assert explicit["generous_timeout_seconds"] == 1500.0
    assert explicit["temperature"] == 1.0
    assert not explicit.get("run_calibration", False)

    assert calibrated["run_calibration"] is True
    assert calibrated["generous_timeout_seconds"] is None
    assert list(calibrated["max_tokens_grid"]) == [1536, 4096, 8192]

    assert default["generous_timeout_seconds"] == 600.0
    assert not default.get("run_calibration", False)
    assert "temperature" not in default


def test_module_entrypoint_help_runs_without_sibling_modules() -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "experiments.adaptive_prompting", "--help"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        timeout=15.0,
        shell=False,
    )
    assert proc.returncode == 0
    for cmd in ("preflight", "freeze-manifest", "pilot", "study1", "study2", "resume", "replay", "package"):
        assert cmd in proc.stdout


def test_end_to_end_integration_with_study1_and_study2_engines(workspace_dir: Path) -> None:
    from experiments.adaptive_prompting.study1 import run_study1
    from experiments.adaptive_prompting.study2 import (
        COHORT_FACTORIAL_SWEEP,
        RUBRIC_CRITERIA,
        merge_blinded_review_scores,
        prepare_blinded_review_packet,
        run_study2,
    )
    from experiments.adaptive_prompting.types import AdaptiveTaskSpec

    synthetic_case = AdaptiveTaskSpec(
        id="AP-H01",
        split="held_out",
        category="localized_fix",
        title="Add increment helper",
        task="Update calc.py so add_one(x) returns x + 1 while preserving zero().",
        source_files={"calc.py": "def zero():\n    return 0\n\ndef add_one(x):\n    return x\n"},
        editable_files=("calc.py",),
        gold_files={"calc.py": "def zero():\n    return 0\n\ndef add_one(x):\n    return x + 1\n"},
        public_test_content="from calc import add_one, zero\n\ndef test_pub():\n    assert zero() == 0\n    assert add_one(2) == 3\n",
        hidden_test_content="from calc import add_one\n\ndef test_sealed_negatives():\n    assert add_one(-5) == -4\n",
        requirement_markers={"R1": ("add_one",), "R2": ("zero",)},
    )

    def fake_planner(planner_input: str, *, arm: str, **_kw: Any) -> dict[str, Any]:
        assert "add_one" in planner_input
        return {
            "ok": True,
            "visible_output": f"[{arm}] Edit calc.py so add_one(x) returns x + 1, keep zero(), and run pytest.",
            "input_tokens": 120,
            "output_tokens": 40,
            "latency_ms": 250.0,
        }

    def fake_executor(case: Any, workspace: Path, executor_user_input: str, *, arm: str, **_kw: Any) -> dict[str, Any]:
        if arm == ARM_C_TASK_ONLY:
            assert executor_user_input.startswith(f"[{ARM_C_TASK_ONLY}]")
            (workspace / "calc.py").write_text(case.gold_files["calc.py"], encoding="utf-8")
            return {
                "ok": True,
                "input_tokens": 300,
                "output_tokens": 80,
                "wall_duration_ms": 900.0,
                "autonomy": {
                    "subagents_spawned": 1,
                    "handoffs_count": 1,
                    "revisions_count": 1,
                    "automated_repairs_count": 1,
                },
            }
        # Arm A leaves bug unfixed so C vs A has an authentic sealed-evaluator F -> P win!
        return {"ok": True, "input_tokens": 200, "output_tokens": 50, "wall_duration_ms": 600.0}

    db_path = workspace_dir / "e2e_exp7.db"
    runs_dir = workspace_dir / "runs"
    s1_record = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_A_DIRECT, ARM_C_TASK_ONLY],
        cases=[synthetic_case],
        repeats=1,
        db_path=db_path,
        out_dir=runs_dir,
        workspace_root=workspace_dir,
        planner_fn=fake_planner,
        executor_fn=fake_executor,
        model_fn=lambda *_a, **_kw: None,  # type: ignore[arg-type,return-value]
    )

    def fake_stream(_payload: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {"message": {"thinking": "private_reasoning_must_not_persist", "content": ""}, "done": False},
            {
                "message": {
                    "content": (
                        "Inspect files first, preserve all requirements, delegate independent modules if needed, "
                        "coordinate dependencies, integrate edits, run pytest verification, and repair any failures."
                    )
                },
                "done": False,
            },
            {
                "message": {"content": ""},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 210,
                "eval_count": 95,
            },
        ]

    s2_record = run_study2(
        cohorts=[COHORT_FACTORIAL_SWEEP],
        cases=["OD-D01"],
        efforts=["high"],
        caps=[4096],
        formats=["natural_language"],
        generous_timeout_seconds=600.0,
        verify_exp6_db_path=None,
        db_path=db_path,
        out_dir=runs_dir,
        stream_fn=fake_stream,
    )
    blind_pkt, key_map = prepare_blinded_review_packet(s2_record)
    reviewer_scores = [
        {
            "blind_id": item["blind_id"],
            **dict.fromkeys(RUBRIC_CRITERIA, True),
            "overall_useful": True,
            "notes": "Clear verification and recovery steps.",
        }
        for item in blind_pkt["items"]
    ]
    merged_s2 = merge_blinded_review_scores(s2_record, key_map, reviewer_scores)
    save_run(merged_s2, db_path=db_path)

    pkg_dir = workspace_dir / "e2e_package"
    pkg = build_sanitized_evidence_package(
        pkg_dir,
        db_path=db_path,
        forbidden_strings=[synthetic_case.hidden_test_content],
        raise_on_violation=True,
    )
    assert pkg["checksum_verification"]["ok"] is True
    assert pkg["study1_trials_count"] == 2
    assert pkg["study2_cells_count"] == 1

    s1_stratum = pkg["study1_analysis"]["groups"][PROFILE_LOCAL_OLLAMA]["held_out"][BUDGET_DOWNSTREAM_MATCHED]
    assert s1_stratum["contrasts"]["C vs A"]["wins"] == 1
    assert s1_stratum["arms"][ARM_C_TASK_ONLY]["exact_handoff_match_rate"] == 1.0
    assert s1_stratum["arms"][ARM_C_TASK_ONLY]["total_handoffs"] == 1
    assert s1_stratum["arms"][ARM_C_TASK_ONLY]["total_revisions"] == 1
    assert s1_stratum["arms"][ARM_C_TASK_ONLY]["total_automated_repairs"] == 1
    assert len(pkg["study1_analysis"]["walkthroughs"]["improvements"]) == 1
    assert "calc.py" in pkg["study1_analysis"]["walkthroughs"]["improvements"][0]["final_diff"]

    s2_cell = pkg["study2_analysis"]["by_key"]["factorial_sweep|high|4096|natural_language|600"]
    assert s2_cell["visible_answer_rate"] == 1.0
    assert s2_cell["blinded_reviewer_useful_rate"] == 1.0
    assert s1_record["run_id"] in (pkg_dir / "run_index.json").read_text(encoding="utf-8")

