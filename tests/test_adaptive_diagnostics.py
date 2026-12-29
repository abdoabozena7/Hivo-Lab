"""Tests for Experiment 7 Study 2 runtime diagnostics, CoT non-collection, and blinded review."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from typing import Any

import pytest

from core.metrics import DB_PATH, get_run
from core.models import ModelConfig
from experiments.adaptive_prompting.study2 import (
    COHORT_CONTROL_EXP6_REPLAY,
    COHORT_DEADLINE_CONTRAST_1536,
    COHORT_FACTORIAL_SWEEP,
    FORMAT_NATURAL_LANGUAGE,
    FORMAT_STRICT_JSON,
    RUBRIC_CRITERIA,
    build_study2_prompt,
    calibrate_context_and_deadline,
    call_diagnostic_streaming,
    compute_generous_timeout_seconds,
    merge_blinded_review_scores,
    prepare_blinded_review_packet,
    resolve_study2_cases,
    run_study2_reasoning,
    verify_exp6_high_effort_traces,
)
from experiments.adaptive_prompting.types import STUDY2_EXPERIMENT_ID
from experiments.organization_design.cases import CODING_ORG_CASES
from experiments.organization_design.engine import render_sources


@pytest.fixture
def scratch_dir() -> Any:
    """Workspace-local scratch directory (never touches /tmp or OS temp)."""
    with TemporaryDirectory(prefix=".hivo-test-study2-", dir=Path.cwd()) as temp:
        yield Path(temp)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def _make_org_cell(
    *,
    case_id: str,
    strategy: str,
    max_tokens: int,
    timeout_seconds: float,
    num_ctx: int = 8192,
    stop_reason: str | None = None,
    error_code: str | None = None,
    budget_seconds: int = 330,
    budget_tokens: int | None = 14000,
) -> dict[str, Any]:
    req_id = f"req-{case_id}-{strategy}"
    call_row: dict[str, Any] = {
        "ok": stop_reason == "length",
        "provider": "ollama",
        "model": "gpt-oss:20b",
        "content": "",
        "input_tokens": 1200 if stop_reason == "length" else None,
        "output_tokens": max_tokens if stop_reason == "length" else None,
        "stop_reason": stop_reason,
        "error_type": "timeout" if error_code == "planning_timeout" else None,
        "error_code": error_code,
        "role": "orchestrator",
        "organization_role": "designer",
        "request_event_id": req_id,
    }
    return {
        "case_id": case_id,
        "split": "held_out",
        "strategy": strategy,
        "trial": 1,
        "task_success": False,
        "syntax_valid": False,
        "tool_execution_ok": None,
        "events": [
            {
                "event_id": req_id,
                "kind": "model_request",
                "data": {
                    "role": "designer",
                    "config": {
                        "model": "gpt-oss:20b",
                        "max_tokens": max_tokens,
                        "timeout_seconds": timeout_seconds,
                        "num_ctx": num_ctx,
                        "reasoning_effort": "high",
                    },
                },
            },
            {
                "event_id": f"resp-{req_id}",
                "kind": "model_response",
                "data": call_row,
            },
        ],
        "extra": {
            "organization_trace": {"initial_organization": None, "executed_nodes": []},
            "budget": {
                "tokens": budget_tokens,
                "seconds": budget_seconds,
                "verification_reserve_seconds": 30,
            },
        },
        "model_metrics": {"calls": [call_row], "total_model_calls": 1},
    }


def _make_pq_cell(
    *,
    case_id: str,
    strategy: str,
    max_tokens: int,
    timeout_seconds: float,
    num_ctx: int = 8192,
) -> dict[str, Any]:
    req_id = f"pq-{case_id}-{strategy}"
    call_row = {
        "ok": True,
        "provider": "ollama",
        "model": "gpt-oss:20b",
        "content": "",
        "input_tokens": 1150,
        "output_tokens": max_tokens,
        "stop_reason": "length",
        "role": "orchestrator",
        "organization_role": "designer",
        "request_event_id": req_id,
    }
    return {
        "case_id": case_id,
        "split": "held_out" if "H" in case_id else "dev",
        "strategy": strategy,
        "trial": 1,
        "task_success": False,
        "syntax_valid": False,
        "tool_execution_ok": False,
        "events": [
            {
                "event_id": req_id,
                "kind": "model_request",
                "data": {
                    "role": "designer",
                    "config": {
                        "model": "gpt-oss:20b",
                        "max_tokens": max_tokens,
                        "timeout_seconds": timeout_seconds,
                        "num_ctx": num_ctx,
                        "reasoning_effort": "high" if strategy.endswith("_high") else "low",
                    },
                },
            }
        ],
        "model_metrics": {"calls": [call_row], "total_model_calls": 1},
    }


# ---------------------------------------------------------------------------
# 1. Tests for `verify_exp6_high_effort_traces`
# ---------------------------------------------------------------------------


def test_verify_exp6_absent_db_separates_report_from_live(scratch_dir: Path) -> None:
    missing_db = scratch_dir / "nonexistent_hivo_lab.db"
    result = verify_exp6_high_effort_traces(missing_db)

    assert not missing_db.exists()
    assert result["db_present"] is False
    assert result["verified_against_live_db"] is False
    assert result["all_runs_verified"] is False
    assert result["live_db_observations"] is None
    assert result["source_constants"]["designer_token_cap"] == 1536
    assert result["source_constants"]["planning_call_timeout_seconds"] == 150.0
    assert result["source_constants"]["gpt_context"] == 8192
    assert result["report_reference"]["68e98a1ec45c"]["length_stop_count"] == 13
    assert result["report_reference"]["68e98a1ec45c"]["planning_timeout_count"] == 11
    assert result["report_reference"]["27c6b7540b0c"]["length_stop_count"] == 6


def test_verify_exp6_synthetic_sqlite_db_readonly(scratch_dir: Path) -> None:
    synth_db = scratch_dir / "synthetic_exp6.db"
    conn = sqlite3.connect(str(synth_db))
    conn.execute(
        """
        CREATE TABLE runs (
            run_id TEXT PRIMARY KEY,
            experiment TEXT NOT NULL,
            created_at TEXT NOT NULL,
            status TEXT NOT NULL,
            model TEXT,
            strategies_json TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """
    )

    cases_68 = [
        *[
            _make_org_cell(
                case_id=f"OD-H{i:02d}",
                strategy="dynamic_org_high",
                max_tokens=1536,
                timeout_seconds=150.0,
                stop_reason="length" if i <= 5 else None,
                error_code=None if i <= 5 else "planning_timeout",
            )
            for i in range(1, 13)
        ],
        *[
            _make_org_cell(
                case_id=f"OD-H{i:02d}",
                strategy="adaptive_org",
                max_tokens=1536,
                timeout_seconds=150.0,
                stop_reason="length" if i <= 8 else None,
                error_code=None if i <= 8 else "planning_timeout",
            )
            for i in range(1, 13)
        ],
    ]
    cases_27 = [
        _make_org_cell(
            case_id=f"OD-H{i:02d}",
            strategy="dynamic_org_high",
            max_tokens=1536,
            timeout_seconds=150.0,
            stop_reason="length",
            budget_seconds=630,
            budget_tokens=None,
        )
        for i in (1, 3, 5, 7, 9, 11)
    ]
    matched_caps = [158, 170, 185, 190, 200, 210, 220, 230, 240, 250, 260, 270, 280, 290, 300, 315]
    cases_fe = [
        *[
            _make_pq_cell(
                case_id=f"PQ-{i:02d}",
                strategy="matched_budget_high",
                max_tokens=cap,
                timeout_seconds=120.0,
            )
            for i, cap in enumerate(matched_caps, start=1)
        ],
        *[
            _make_pq_cell(
                case_id=f"PQ-{i:02d}",
                strategy="extended_budget_high",
                max_tokens=2048,
                timeout_seconds=240.0,
            )
            for i in range(1, 17)
        ],
    ]

    for rid, exp_name, cases in (
        ("68e98a1ec45c", "organization_design", cases_68),
        ("27c6b7540b0c", "organization_design", cases_27),
        ("fe714ea29dbf", "planning_qualification", cases_fe),
    ):
        conn.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rid,
                exp_name,
                "2026-12-13T00:00:00Z",
                "completed",
                "gpt-oss:20b",
                "[]",
                "{}",
                json.dumps({"run_id": rid, "experiment": exp_name, "cases": cases}),
            ),
        )
    conn.commit()
    conn.close()

    sha_before = _sha256_file(synth_db)
    result = verify_exp6_high_effort_traces(synth_db)
    sha_after = _sha256_file(synth_db)

    assert sha_before == sha_after
    assert result["db_present"] is True
    assert result["read_only_enforced"] is True
    assert result["all_runs_verified"] is True

    live = result["live_db_observations"]
    assert live["68e98a1ec45c"]["length_stop_count"] == 13
    assert live["68e98a1ec45c"]["planning_timeout_count"] == 11
    assert live["68e98a1ec45c"]["admitted_organization_count"] == 0
    assert live["68e98a1ec45c"]["worker_call_count"] == 0
    assert live["27c6b7540b0c"]["length_stop_count"] == 6
    assert live["27c6b7540b0c"]["all_max_tokens_le_designer_cap"] is True
    assert live["27c6b7540b0c"]["all_timeout_eq_planning_timeout"] is True
    assert live["fe714ea29dbf"]["length_stop_count"] == 32
    assert live["fe714ea29dbf"]["matched_high"]["max_tokens_min"] == 158
    assert live["fe714ea29dbf"]["matched_high"]["max_tokens_max"] == 315
    assert live["fe714ea29dbf"]["extended_high"]["requested_max_tokens"] == [2048]


@pytest.mark.skipif(not DB_PATH.is_file(), reason="Archived results/hivo_lab.db not present")
def test_verify_exp6_live_hivo_lab_db_exact_counts_and_non_mutation() -> None:
    sha_before = _sha256_file(DB_PATH)
    result = verify_exp6_high_effort_traces(DB_PATH)
    sha_after = _sha256_file(DB_PATH)

    assert sha_before == sha_after, "verify_exp6_high_effort_traces must never mutate results/hivo_lab.db"
    assert not DB_PATH.with_name(DB_PATH.name + "-wal").exists()
    assert not DB_PATH.with_name(DB_PATH.name + "-shm").exists()

    assert result["db_present"] is True
    assert result["read_only_enforced"] is True
    assert result["all_runs_verified"] is True

    live = result["live_db_observations"]
    r68 = live["68e98a1ec45c"]
    assert r68["total_cells"] == 24
    assert r68["length_stop_count"] == 13
    assert r68["planning_timeout_count"] == 11
    assert r68["by_strategy"]["dynamic_org_high"]["length_stop_count"] == 5
    assert r68["by_strategy"]["dynamic_org_high"]["planning_timeout_count"] == 7
    assert r68["by_strategy"]["adaptive_org"]["length_stop_count"] == 8
    assert r68["by_strategy"]["adaptive_org"]["planning_timeout_count"] == 4
    assert r68["admitted_organization_count"] == 0
    assert r68["worker_call_count"] == 0
    assert r68["requested_max_tokens"] == [1536]
    assert r68["requested_timeout_seconds"] == [150.0]

    r27 = live["27c6b7540b0c"]
    assert r27["total_cells"] == 6
    assert r27["length_stop_count"] == 6
    assert r27["planning_timeout_count"] == 0
    assert r27["whole_task_online_seconds"] == [600]
    assert r27["all_max_tokens_le_designer_cap"] is True
    assert r27["all_timeout_eq_planning_timeout"] is True

    rfe = live["fe714ea29dbf"]
    assert rfe["high_effort_cells"] == 32
    assert rfe["matched_high_cells"] == 16
    assert rfe["extended_high_cells"] == 16
    assert rfe["length_stop_count"] == 32
    assert rfe["matched_high"]["max_tokens_min"] == 158
    assert rfe["matched_high"]["max_tokens_max"] == 315
    assert rfe["extended_high"]["requested_max_tokens"] == [2048]
    assert rfe["requested_num_ctx"] == [8192]


# ---------------------------------------------------------------------------
# 2. Tests for `call_diagnostic_streaming`
# ---------------------------------------------------------------------------


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def __call__(self) -> float:
        return self.now


def test_streaming_thinking_only_never_stores_cot_and_keeps_visible_ttft_none() -> None:
    secret_cot = "SECRET_PRIVATE_REASONING_TRACE_DO_NOT_COLLECT_99412"
    clock = _FakeClock()
    captured_payloads: list[dict[str, Any]] = []

    def fake_stream(url: str, payload: dict[str, Any], headers: dict[str, str], deadline: float):
        captured_payloads.append(payload)

        def _gen():
            clock.advance(0.045)
            yield json.dumps({"model": "gpt-oss:20b", "message": {"role": "assistant", "content": "", "thinking": secret_cot[:20]}, "done": False}).encode("utf-8") + b"\n"
            clock.advance(0.180)
            yield json.dumps({"model": "gpt-oss:20b", "message": {"role": "assistant", "content": "", "thinking": secret_cot[20:]}, "done": False}).encode("utf-8") + b"\n"
            clock.advance(0.025)
            yield json.dumps({
                "model": "gpt-oss:20b",
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": "length",
                "prompt_eval_count": 1240,
                "eval_count": 1536,
                "load_duration": 10_000_000,
                "prompt_eval_duration": 500_000_000,
                "eval_duration": 120_000_000_000,
                "total_duration": 120_510_000_000,
            }).encode("utf-8") + b"\n"

        return 200, _gen()

    cfg = ModelConfig(
        model="gpt-oss:20b",
        provider="ollama",
        max_tokens=1536,
        num_ctx=8192,
        timeout_seconds=150.0,
        reasoning_effort="high",
        extra_options={"num_gpu": 10, "use_mmap": True},
    )
    res = call_diagnostic_streaming(
        cfg,
        [{"role": "user", "content": "Design an organization."}],
        stream_fn=fake_stream,
        clock=clock,
    )

    assert len(captured_payloads) == 1
    assert captured_payloads[0]["think"] == "high"
    assert captured_payloads[0]["stream"] is True

    assert res["ok"] is True
    assert res["stop_reason"] == "length"
    assert res["first_activity_ms"] == pytest.approx(45.0)
    assert res["time_to_first_visible_answer_ms"] is None
    assert res["completion_time_ms"] == pytest.approx(250.0)
    assert res["visible_output_text"] == ""
    assert res["visible_output_chars"] == 0
    assert res["visible_output_bytes"] == 0
    assert res["saw_thinking_activity"] is True
    assert res["thinking_content_collected"] is False
    assert res["reasoning_tokens"] is None
    assert res["output_tokens"] == 1536

    serialized = json.dumps(res)
    assert secret_cot not in serialized
    assert secret_cot[:12] not in serialized


def test_streaming_thinking_then_content_tracks_distinct_visible_ttft_and_wire_options() -> None:
    secret_cot = "INTERNAL_CHAIN_OF_THOUGHT_7721"
    clock = _FakeClock()
    seen_wire: dict[str, Any] = {}

    def fake_stream(url: str, payload: dict[str, Any], headers: dict[str, str], deadline: float):
        seen_wire.update(payload)

        def _gen():
            clock.advance(0.030)
            yield json.dumps({"message": {"role": "assistant", "content": "", "thinking": secret_cot}, "done": False}) + "\n"
            clock.advance(0.220)
            yield json.dumps({"message": {"role": "assistant", "content": '{"org_id":"d",'}, "done": False}) + "\n"
            clock.advance(0.050)
            yield json.dumps({"message": {"role": "assistant", "content": '"selected_pattern":"direct"}'}, "done": False}) + "\n"
            clock.advance(0.010)
            yield json.dumps({
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 2100,
                "eval_count": 412,
                "reasoning_tokens": 380,
                "load_duration": 8_000_000,
                "prompt_eval_duration": 1_000_000_000,
                "eval_duration": 20_000_000_000,
            }) + "\n"

        return _gen()

    cfg = ModelConfig(
        model="gpt-oss:20b",
        provider="ollama",
        max_tokens=8192,
        num_ctx=16384,
        timeout_seconds=600.0,
        temperature=0.0,
        seed=42,
        stream=False,  # caller Forces stream=True on wire
        reasoning_effort="high",
        extra_options={"num_gpu": 10, "use_mmap": True},
    )
    res = call_diagnostic_streaming(
        cfg,
        [{"role": "user", "content": "Plan task"}],
        stream_fn=fake_stream,
        clock=clock,
    )

    assert seen_wire["think"] == "high"
    assert seen_wire["stream"] is True
    assert seen_wire["options"]["num_predict"] == 8192
    assert seen_wire["options"]["num_ctx"] == 16384
    assert res["effective_provider_request"]["think"] == "high"
    assert res["effective_provider_request"]["options"]["num_predict"] == 8192
    assert res["effective_provider_request"]["options"]["num_ctx"] == 16384
    assert res["cap_silently_clipped"] is False

    assert res["first_activity_ms"] == pytest.approx(30.0)
    assert res["time_to_first_visible_answer_ms"] == pytest.approx(250.0)
    assert res["time_to_first_visible_answer_ms"] > res["first_activity_ms"]
    assert res["visible_output_text"] == '{"org_id":"d","selected_pattern":"direct"}'
    assert res["reasoning_tokens"] == 380
    assert res["thinking_content_collected"] is False
    assert secret_cot not in json.dumps(res)


def test_streaming_detects_cap_silently_clipped_when_prompt_plus_cap_exceeds_ctx() -> None:
    def fake_stream(_payload: dict[str, Any]):
        yield {
            "message": {"role": "assistant", "content": "Plan text"},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 2400,
            "eval_count": 50,
        }

    cfg = ModelConfig(
        model="gpt-oss:20b",
        provider="ollama",
        max_tokens=8192,
        num_ctx=8192,
        timeout_seconds=120.0,
        reasoning_effort="high",
    )
    res = call_diagnostic_streaming(cfg, [{"role": "user", "content": "x"}], stream_fn=fake_stream)

    assert res["cap_silently_clipped"] is True
    assert res["effective_provider_request"]["cap_silently_clipped"] is True
    assert any("input_tokens(2400) + requested_max_tokens(8192) > num_ctx(8192)" in r
               for r in res["effective_provider_request"]["clip_reasons"])


def test_streaming_enforces_whole_call_timeout_while_preserving_first_activity() -> None:
    clock = _FakeClock()

    def slow_stream(_payload: dict[str, Any]):
        clock.advance(0.050)
        yield {"message": {"role": "assistant", "content": "", "thinking": "private step 1"}, "done": False}
        clock.advance(2.500)  # exceeds 1.0s timeout
        yield {"message": {"role": "assistant", "content": "late visible"}, "done": True, "done_reason": "stop"}

    cfg = ModelConfig(
        model="gpt-oss:20b",
        provider="ollama",
        max_tokens=1536,
        num_ctx=16384,
        timeout_seconds=1.0,
        reasoning_effort="high",
    )
    res = call_diagnostic_streaming(
        cfg,
        [{"role": "user", "content": "slow"}],
        stream_fn=slow_stream,
        clock=clock,
    )

    assert res["ok"] is False
    assert res["timed_out"] is True
    assert res["error_type"] == "timeout"
    assert res["first_activity_ms"] == pytest.approx(50.0)
    assert res["time_to_first_visible_answer_ms"] is None
    assert res["visible_output_text"] == ""
    assert res["thinking_content_collected"] is False
    assert "private step 1" not in json.dumps(res)


# ---------------------------------------------------------------------------
# 3. Tests for `calibrate_context_and_deadline`
# ---------------------------------------------------------------------------


def test_calibrate_context_and_deadline_confound_and_timeout_bounds() -> None:
    seen_ctxs: list[int] = []

    def fake_stream(payload: dict[str, Any]):
        ctx = payload["options"]["num_ctx"]
        seen_ctxs.append(ctx)
        eval_ns = 8_000_000_000 if ctx == 8192 else 8_500_000_000
        yield {
            "message": {"role": "assistant", "content": "Pytest discovers test_*.py files and asserts expressions."},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 32,
            "eval_count": 100,
            "load_duration": 12_000_000 if ctx == 8192 else 14_500_000_000,
            "prompt_eval_duration": 300_000_000,
            "eval_duration": eval_ns,
        }

    def fake_ps(_url: str):
        latest_ctx = seen_ctxs[-1]
        vram = 5_680_000_000 if latest_ctx == 8192 else 5_920_000_000
        return [{
            "name": "gpt-oss:20b",
            "digest": "f38aa0c53da5",
            "size_bytes": 13_800_000_000,
            "size_vram_bytes": vram,
            "cpu_offload_bytes": 13_800_000_000 - vram,
            "gpu_residency_pct": round(100.0 * vram / 13_800_000_000, 2),
        }]

    cal = calibrate_context_and_deadline(stream_fn=fake_stream, ps_fn=fake_ps)

    assert seen_ctxs == [8192, 16384]
    assert cal["context_fit"]["fits_in_8192"] is False
    assert cal["context_fit"]["fits_in_16384"] is True
    assert cal["confound_check"]["size_vram_delta_bytes"] == 240_000_000
    assert cal["confound_check"]["eval_tps_8192"] == pytest.approx(12.5)
    assert cal["confound_check"]["eval_tps_16384"] == pytest.approx(11.76)
    assert 600.0 <= cal["generous_timeout_seconds"] <= 900.0
    assert compute_generous_timeout_seconds(None) == 600.0
    assert compute_generous_timeout_seconds(30.0) == 600.0
    assert compute_generous_timeout_seconds(16.0) == 737.0
    assert compute_generous_timeout_seconds(10.0) == 900.0


# ---------------------------------------------------------------------------
# 4. Tests for `run_study2_reasoning`, Matched Context & Checkpoint Resume
# ---------------------------------------------------------------------------


def test_study2_rejects_held_out_cases_and_matches_public_source_context() -> None:
    with pytest.raises(ValueError, match="split == 'dev'"):
        resolve_study2_cases(["OD-H01"])

    od_d01 = next(c for c in CODING_ORG_CASES if c.id == "OD-D01")
    strict_prompt, strict_meta = build_study2_prompt(od_d01, FORMAT_STRICT_JSON)
    nl_prompt, nl_meta = build_study2_prompt(od_d01, FORMAT_NATURAL_LANGUAGE)

    expected_sources = render_sources(od_d01.agent_files)
    assert expected_sources in strict_prompt
    assert expected_sources in nl_prompt
    assert strict_meta["sources_sha256"] == nl_meta["sources_sha256"]
    assert nl_meta["diagnostic_matched_context"] is True


def test_run_study2_reasoning_cohorts_timeout_and_checkpoint_resume(scratch_dir: Path) -> None:
    db_path = scratch_dir / "exp7_test.db"
    out_dir = scratch_dir / "runs"
    valid_direct_json = json.dumps({
        "org_id": "d1",
        "selected_pattern": "direct",
        "rationale": "Single worker fixes cooldown_minutes ceiling arithmetic in kiln.py and runs pytest.",
        "handoff_artifacts": [],
        "budget_allocation": {"execution_tokens": 6000},
        "nodes": [{
            "id": "work",
            "role": "worker",
            "title": "Fix kiln cooldown",
            "responsibility": "R1 R2 R3: Round seconds up to whole minutes in kiln.py while keeping zero, exact multiples, and units() unchanged.",
            "model_profile_id": "worker",
            "read_scope": ["kiln.py", "test_public.py"],
            "write_scope": ["kiln.py"],
            "allowed_tools": ["list_files", "read_file", "edit_file", "run_tests", "submit_final"],
            "max_requests": 8,
            "max_tokens_budget": 4000,
            "acceptance_checks": ["test_public.py", "ast_valid"],
        }],
    })
    valid_nl_plan = (
        "Work directly as a single agent on kiln.py. First inspect kiln.py and test_public.py. "
        "Update cooldown_minutes(seconds) so positive partial minutes round up to whole minutes "
        "while 0 stays 0, exact multiples of 60 do not gain a minute, and units() remains unchanged. "
        "Then run pytest on test_public.py and check edge cases; if any test fails, fix the arithmetic."
    )

    call_count = 0

    def interrupted_stream(payload: dict[str, Any]):
        nonlocal call_count
        call_count += 1
        if call_count == 3:
            raise RuntimeError("Simulated process interruption after 2 checkpointed cells")
        yield {
            "message": {"role": "assistant", "content": "", "thinking": "PRIVATE_COT_NEVER_SAVE"},
            "done": False,
        }
        yield {
            "message": {"role": "assistant", "content": valid_direct_json},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 900,
            "eval_count": 220,
        }

    with pytest.raises(RuntimeError, match="Simulated process interruption"):
        run_study2_reasoning(
            case_ids=["OD-D01"],
            cohorts=(COHORT_CONTROL_EXP6_REPLAY, COHORT_DEADLINE_CONTRAST_1536, COHORT_FACTORIAL_SWEEP),
            efforts=("low", "high"),
            max_tokens_grid=(1536, 4096),
            formats=(FORMAT_NATURAL_LANGUAGE, FORMAT_STRICT_JSON),
            generous_timeout_seconds=600.0,
            verify_exp6_db_path=None,
            db_path=db_path,
            out_dir=out_dir,
            run_id="study2_resume_run",
            stream_fn=interrupted_stream,
        )

    assert call_count == 3
    resumed_calls = 0

    def completing_stream(payload: dict[str, Any]):
        nonlocal resumed_calls
        resumed_calls += 1
        think = payload.get("think")
        num_predict = payload["options"]["num_predict"]
        prompt_text = payload["messages"][0]["content"]
        is_json = "Return ONLY one JSON object." in prompt_text

        if think == "high" and num_predict == 1536 and payload["options"]["num_ctx"] == 8192:
            # Replay Exp6 high-effort cap exhaustion with zero visible content
            yield {"message": {"role": "assistant", "content": "", "thinking": "PRIVATE_COT_LOOP"}, "done": False}
            yield {
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": "length",
                "prompt_eval_count": 1100,
                "eval_count": 1536,
            }
            return

        if think == "high" and num_predict == 1536 and is_json and resumed_calls == 3:
            raise TimeoutError("Simulated 150s deadline timeout")

        body = valid_direct_json if is_json else valid_nl_plan
        yield {"message": {"role": "assistant", "content": "", "thinking": "PRIVATE_COT_OK"}, "done": False}
        yield {
            "message": {"role": "assistant", "content": body},
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 950,
            "eval_count": 260,
        }

    record = run_study2_reasoning(
        case_ids=["OD-D01"],
        cohorts=(COHORT_CONTROL_EXP6_REPLAY, COHORT_DEADLINE_CONTRAST_1536, COHORT_FACTORIAL_SWEEP),
        efforts=("low", "high"),
        max_tokens_grid=(1536, 4096),
        formats=(FORMAT_NATURAL_LANGUAGE, FORMAT_STRICT_JSON),
        generous_timeout_seconds=600.0,
        verify_exp6_db_path=None,
        db_path=db_path,
        out_dir=out_dir,
        run_id="study2_resume_run",
        stream_fn=completing_stream,
    )

    # Planned cells:
    # control_exp6_replay: 1 case * 2 efforts * 1 format (strict_json) = 2
    # deadline_contrast_1536: 1 case * 2 efforts * 2 formats = 4
    # factorial_sweep: 1 case * 2 efforts * 2 caps * 2 formats = 8
    # Total = 14 cells; 2 were checkpointed before interruption, so resumed_calls must be 12!
    assert len(record["study2_cells"]) == 14
    assert resumed_calls == 12
    assert sum(1 for c in record["study2_cells"] if c["resumed_from_checkpoint"]) == 2
    assert len(record["deadline_contrast_pairs"]) == 4

    persisted = get_run("study2_resume_run", db_path=db_path)
    assert persisted is not None
    assert persisted["experiment"] == STUDY2_EXPERIMENT_ID
    assert (out_dir / "study2_resume_run.json").is_file()

    # Verify strict CoT non-persistence across returned record, SQLite payload, and JSON export.
    raw_dump = json.dumps(persisted)
    assert "PRIVATE_COT" not in raw_dump


# ---------------------------------------------------------------------------
# 5. Tests for Blinded Reviewer Packet & Merger (Zero Label Leakage)
# ---------------------------------------------------------------------------


def test_blinded_review_packet_zero_leakage_and_score_merge(scratch_dir: Path) -> None:
    def scripted_stream(payload: dict[str, Any]):
        think = payload.get("think")
        prompt_text = payload["messages"][0]["content"]
        is_json = "Return ONLY one JSON object." in prompt_text
        if think == "high" and is_json:
            yield {"message": {"role": "assistant", "content": "", "thinking": "PRIVATE_HIGH_COT"}, "done": False}
            yield {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "length", "prompt_eval_count": 900, "eval_count": 1536}
            return
        if is_json:
            body = json.dumps({
                "org_id": "plan_x",
                "selected_pattern": "direct",
                "rationale": "Edit kiln.py directly in one step and verify public tests.",
                "handoff_artifacts": [],
                "budget_allocation": {"execution_tokens": 5000},
                "nodes": [{
                    "id": "n1",
                    "role": "worker",
                    "title": "Update cooldown_minutes",
                    "responsibility": "R1 R2 R3: Implement ceiling division in kiln.py and preserve units().",
                    "model_profile_id": "worker",
                    "read_scope": ["kiln.py", "test_public.py"],
                    "write_scope": ["kiln.py"],
                    "allowed_tools": ["read_file", "edit_file", "run_tests", "submit_final"],
                    "max_requests": 6,
                    "max_tokens_budget": 3000,
                    "acceptance_checks": ["test_public.py", "ast_valid"],
                }],
            })
        else:
            body = (
                "Use a single agent to inspect kiln.py and test_public.py, then update cooldown_minutes "
                "to round nonnegative seconds up to whole minutes while keeping 0, exact multiples of 60, "
                "and units() intact. Run pytest afterwards and fix any edge-case failure."
            )
        yield {"message": {"role": "assistant", "content": body}, "done": True, "done_reason": "stop", "prompt_eval_count": 850, "eval_count": 190}

    record = run_study2_reasoning(
        case_ids=["OD-D01"],
        cohorts=(COHORT_FACTORIAL_SWEEP,),
        efforts=("low", "high"),
        max_tokens_grid=(1536, 4096),
        formats=(FORMAT_NATURAL_LANGUAGE, FORMAT_STRICT_JSON),
        generous_timeout_seconds=600.0,
        verify_exp6_db_path=None,
        persist=False,
        stream_fn=scripted_stream,
    )

    packet, key_map = prepare_blinded_review_packet(record, seed=20261214)

    # 8 total cells: 2 (`high` + `strict_json` across 2 caps) are empty -> 6 reviewable, 2 empty.
    assert packet["reviewable_count"] == 6
    assert packet["empty_unreviewable_count"] == 2
    assert [item["blind_id"] for item in packet["items"]] == [f"BLIND-{i:03d}" for i in range(1, 7)]

    packet_json = json.dumps(packet)
    forbidden_leak_tokens = (
        "reasoning_effort",
        '"effort"',
        "max_tokens",
        "num_predict",
        "timeout_seconds",
        "control_exp6_replay",
        "deadline_contrast_1536",
        "factorial_sweep",
        "strict_json",
        "natural_language",
        "stop_reason",
        "completion_time_ms",
        "first_activity_ms",
        "time_to_first_visible_answer_ms",
        "json_admitted",
        "json_syntax_valid",
        "model_profile_id",
        "max_tokens_budget",
        "execution_tokens",
        "1536",
        "4096",
        "16384",
        "PRIVATE_HIGH_COT",
    )
    for token in forbidden_leak_tokens:
        assert token not in packet_json, f"Blinded review packet leaked forbidden token: {token!r}"

    # Missing items must fail validation.
    with pytest.raises(ValueError, match="Missing reviewer scores"):
        merge_blinded_review_scores(record, key_map, [])

    reviewer_scores = [
        {
            "blind_id": item["blind_id"],
            **{crit: True for crit in RUBRIC_CRITERIA},
            "overall_useful": True,
            "notes": "Clear actionable plan covering kiln.py requirements and pytest verification.",
        }
        for item in packet["items"]
    ]
    merged = merge_blinded_review_scores(record, key_map, reviewer_scores)

    # Original record is unmutated.
    assert "blinded_review_summary" not in record

    summary = merged["blinded_review_summary"]
    assert summary["reviewed_count"] == 6
    assert summary["empty_unreviewable_count"] == 2
    assert summary["total_cells"] == 8
    assert summary["by_effort"]["low"]["useful_rate_over_total"] == 1.0
    assert summary["by_effort"]["high"]["useful_rate_over_total"] == 0.5
    assert summary["by_format_kind"][FORMAT_NATURAL_LANGUAGE]["useful_rate_over_total"] == 1.0
    assert summary["by_format_kind"][FORMAT_STRICT_JSON]["useful_rate_over_total"] == 0.5
    assert summary["by_effort_cap_format"]["high|cap_1536|strict_json"]["useful_rate_over_total"] == 0.0
    assert summary["by_effort_cap_format"]["high|cap_1536|natural_language"]["useful_rate_over_total"] == 1.0


def test_default_dev_case_matrix_and_sanitized_package_integration(scratch_dir: Path) -> None:
    from experiments.adaptive_prompting.analysis import (
        analyze_study2_runs,
        build_sanitized_evidence_package,
        verify_package_checksums,
    )
    from experiments.adaptive_prompting.study2 import run_study2

    db_path = scratch_dir / "exp7_pkg.db"
    pkg_dir = scratch_dir / "package"
    blinded_out = scratch_dir / "blinded_packet.json"

    def fast_stream(payload: dict[str, Any]):
        yield {"message": {"role": "assistant", "content": "", "thinking": "DO_NOT_PACKAGE_COT"}, "done": False}
        yield {
            "message": {
                "role": "assistant",
                "content": (
                    "Inspect the workspace files first, implement all required changes directly, "
                    "run pytest on test_public.py, and fix any edge-case regressions."
                ),
            },
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 700,
            "eval_count": 120,
        }

    # Default case_ids=None -> OD-D01, OD-D02 on control_exp6_replay + AP-D01, AP-D03 on sweep cohorts.
    record = run_study2(
        efforts=["low"],
        caps=[1536],
        formats=[FORMAT_NATURAL_LANGUAGE, FORMAT_STRICT_JSON],
        timeouts=[150, 600],
        verify_exp6_db_path=None,
        db_path=db_path,
        out_dir=scratch_dir / "runs",
        export_blinded=blinded_out,
        run_id="study2_pkg_check",
        stream_fn=fast_stream,
    )

    replay_cases = {c["case_id"] for c in record["study2_cells"] if c["cohort"] == COHORT_CONTROL_EXP6_REPLAY}
    sweep_cases = {c["case_id"] for c in record["study2_cells"] if c["cohort"] == COHORT_FACTORIAL_SWEEP}
    assert replay_cases == {"OD-D01", "OD-D02"}
    assert sweep_cases == {"AP-D01", "AP-D03"}
    assert blinded_out.is_file()

    matrix_summary = analyze_study2_runs([record])
    assert matrix_summary["thinking_content_leak_count"] == 0
    assert matrix_summary["total_cells"] == len(record["study2_cells"])

    pkg_res = build_sanitized_evidence_package(
        out_dir=pkg_dir,
        db_path=db_path,
        raise_on_violation=True,
    )
    assert pkg_res["sanitization_violations"] == []
    assert pkg_res["study2_cells_count"] == len(record["study2_cells"])
    assert verify_package_checksums(pkg_dir)["ok"] is True
    assert "DO_NOT_PACKAGE_COT" not in (pkg_dir / "study2_cells.jsonl").read_text(encoding="utf-8")

