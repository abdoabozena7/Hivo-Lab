"""Unit and integration tests for Experiment 7 Workstream 2 (executor.py & study1.py).

Strictly uses synthetic dev fixtures and types.py contracts (zero inspection of
HELD_OUT_CASES). Verifies all 5 arms, byte-for-byte handoff, planner failure
gates, sequential LocalDelegatingCodingAgent subagents on a shared BudgetLedger,
FrontierCodexRunner isolation & rollout parsing, budget regimes, checkpoint
cancel/resume, and non-interference with results/hivo_lab.db.
"""

from __future__ import annotations

from collections import deque
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
from tempfile import TemporaryDirectory
import threading
import tomllib
from typing import Any

import pytest

from core.metrics import DB_PATH, RESULTS_DIR
from core.models import ModelConfig, ModelResponse
from core.runner import EventRecorder
from core.tools import materialize_files
from experiments.adaptive_prompting.executor import (
    FRONTIER_MODEL_NAME,
    LOCAL_MODEL_NAME,
    LOCAL_NUM_CTX,
    SYSTEM_SKILL_NAMES,
    FrontierCodexRunner,
    LocalDelegatingCodingAgent,
    PlannerRunResult,
    as_workspace_case,
    resolve_local_worker_profile,
    rmtree_force_writable,
)
from experiments.adaptive_prompting.study1 import (
    STUDY1_SCHEDULE_SEED,
    build_study1_schedule,
    evaluate_exp7_workspace,
    replay_study1_trial,
    run_study1,
)
from experiments.adaptive_prompting.types import (
    ARM_A_DIRECT,
    ARM_B_STATIC,
    ARM_C_TASK_ONLY,
    ARM_D_CONTEXT_AWARE,
    ARM_E_STRICT_ORG,
    BUDGET_DOWNSTREAM_MATCHED,
    BUDGET_TOTAL_MATCHED,
    FAILURE_STAGE_TAXONOMY,
    LOCAL_EXECUTOR_COMMON_SYSTEM,
    PROJECT_ROOT,
    PROFILE_FRONTIER_CODEX,
    PROFILE_LOCAL_OLLAMA,
    SNAPSHOT_DELIMITER_END,
    SNAPSHOT_DELIMITER_START,
    SNAPSHOT_MAX_BYTES,
    SNAPSHOT_RULE_ID,
    STUDY1_ARMS,
    AdaptiveTaskSpec,
    SnapshotArtifact,
    format_arm_b_input,
    format_planner_c_input,
    sha256,
)
from experiments.qualification.cases import canonical_json
from experiments.qualification.experiment import BudgetLedger, BudgetSpec


@pytest.fixture
def lab() -> Any:
    with TemporaryDirectory(prefix="hivo_test_exp7_", dir=PROJECT_ROOT) as temp:
        yield Path(temp)


def _synthetic_single_case(case_id: str = "SYN-DEV-01") -> AdaptiveTaskSpec:
    source = {
        "calc.py": (
            "def compute_total(items: list[int], offset: int = 0) -> int:\n"
            "    total = 0\n"
            "    for value in items:\n"
            "        total += value\n"
            "    return total\n"
        ),
        "notes.txt": "Public note: compute_total must add offset to the sum of items.\n",
    }
    gold = {
        "calc.py": (
            "def compute_total(items: list[int], offset: int = 0) -> int:\n"
            "    total = 0\n"
            "    for value in items:\n"
            "        total += value\n"
            "    return total + offset\n"
        ),
    }
    public_test = (
        "from calc import compute_total\n\n"
        "def test_public_offset():\n"
        "    assert compute_total([2, 3], offset=4) == 9\n"
    )
    hidden_test = (
        "from calc import compute_total\n\n"
        "def test_hidden_negative_and_empty():\n"
        "    assert compute_total([], offset=-5) == -5\n"
        "    assert compute_total([10, -2], offset=3) == 11\n"
    )
    return AdaptiveTaskSpec(
        id=case_id,
        split="dev",
        category="localized_fix",
        title="Synthetic offset total",
        task="Fix compute_total(items, offset=0) in calc.py so signed offset is added to the sum.",
        source_files=source,
        editable_files=("calc.py",),
        gold_files=gold,
        public_test_content=public_test,
        hidden_test_content=hidden_test,
        requirement_markers={
            "R1": ("compute_total", "calc.py"),
            "R2": ("offset", "signed"),
        },
    )


def _synthetic_two_file_case(case_id: str = "SYN-DEV-02") -> AdaptiveTaskSpec:
    source = {
        "left.py": (
            "def left_val() -> int:\n"
            "    value = 0\n"
            "    return value\n"
        ),
        "right.py": (
            "def right_val() -> int:\n"
            "    value = 0\n"
            "    return value\n"
        ),
        "combine.py": (
            "from left import left_val\n"
            "from right import right_val\n\n"
            "def combined() -> int:\n"
            "    return left_val() + right_val()\n"
        ),
    }
    gold = {
        "left.py": (
            "def left_val() -> int:\n"
            "    value = 4\n"
            "    return value\n"
        ),
        "right.py": (
            "def right_val() -> int:\n"
            "    value = 6\n"
            "    return value\n"
        ),
    }
    public_test = (
        "from combine import combined\n\n"
        "def test_combined_ten():\n"
        "    assert combined() == 10\n"
    )
    hidden_test = (
        "from left import left_val\n"
        "from right import right_val\n"
        "from combine import combined\n\n"
        "def test_individual_and_combined():\n"
        "    assert left_val() == 4\n"
        "    assert right_val() == 6\n"
        "    assert combined() == 10\n"
    )
    return AdaptiveTaskSpec(
        id=case_id,
        split="dev",
        category="independent_workstreams",
        title="Synthetic two-branch values",
        task="Update left.py so left_val() returns 4 and right.py so right_val() returns 6; keep combine.py untouched.",
        source_files=source,
        editable_files=("left.py", "right.py"),
        gold_files=gold,
        public_test_content=public_test,
        hidden_test_content=hidden_test,
        requirement_markers={
            "R1": ("left_val", "4"),
            "R2": ("right_val", "6"),
        },
        expected_delegation_regime="parallel_workstreams",
    )


def _tool_call_response(
    name: str,
    arguments: dict[str, Any],
    *,
    in_tok: int = 50,
    out_tok: int = 25,
    reas_tok: int = 5,
    call_id: str = "call_1",
) -> ModelResponse:
    return ModelResponse(
        ok=True,
        provider="ollama",
        model=LOCAL_MODEL_NAME,
        content="",
        tool_calls=[{"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}],
        input_tokens=in_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        latency_ms=12.5,
        stop_reason="stop",
    )


def _text_response(
    content: str,
    *,
    in_tok: int = 80,
    out_tok: int = 40,
    reas_tok: int = 10,
    stop_reason: str = "stop",
) -> ModelResponse:
    return ModelResponse(
        ok=True,
        provider="ollama",
        model=LOCAL_MODEL_NAME,
        content=content,
        tool_calls=[],
        input_tokens=in_tok,
        output_tokens=out_tok,
        reasoning_tokens=reas_tok,
        latency_ms=18.0,
        stop_reason=stop_reason,
    )


def _file_fingerprint(path: Path) -> tuple[bool, int | None, str | None]:
    if not path.exists():
        return (False, None, None)
    raw = path.read_bytes()
    return (True, len(raw), hashlib.sha256(raw).hexdigest())


def test_arms_a_and_b_exact_inputs_and_zero_planner_calls(lab: Path) -> None:
    case = _synthetic_single_case()
    observed_initial_messages: dict[str, list[dict[str, Any]]] = {}

    for arm in (ARM_A_DIRECT, ARM_B_STATIC):
        replies = deque(
            [
                _tool_call_response(
                    "edit_file",
                    {
                        "path": "calc.py",
                        "old_text": "    return total\n",
                        "new_text": "    return total + offset\n",
                    },
                ),
                _tool_call_response("submit_final", {"summary": "Added offset to compute_total."}),
            ]
        )

        def scripted_model(
            cfg: ModelConfig,
            messages: list[dict[str, Any]],
            *,
            tools: list[dict[str, Any]] | None = None,
            current_arm: str = arm,
        ) -> ModelResponse:
            assert tools is not None, "Arms A and B must never make a toolless planner call"
            assert cfg.num_ctx == LOCAL_NUM_CTX
            if current_arm not in observed_initial_messages:
                observed_initial_messages[current_arm] = list(messages)
            return replies.popleft()

        rec = run_study1(
            profile=PROFILE_LOCAL_OLLAMA,
            budget_mode=BUDGET_DOWNSTREAM_MATCHED,
            arms=[arm],
            cases=[case],
            repeats=1,
            persist=False,
            workspace_root=lab,
            model_fn=scripted_model,
        )
        assert len(rec["cases"]) == 1
        row = rec["cases"][0]
        assert row["task_success"] is True
        assert row["extra"]["failure_stage"] is None
        assert row["extra"]["planner_metrics"]["ran"] is False
        assert row["orchestrator_input_tokens"] == 0
        assert row["orchestrator_output_tokens"] == 0

    # Arm A: exact case.task bytes, no file pre-injection!
    arm_a_msgs = observed_initial_messages[ARM_A_DIRECT]
    assert len(arm_a_msgs) == 2
    assert arm_a_msgs[0] == {"role": "system", "content": LOCAL_EXECUTOR_COMMON_SYSTEM}
    assert arm_a_msgs[1]["content"].encode("utf-8") == case.task.encode("utf-8")
    assert "def compute_total" not in arm_a_msgs[1]["content"]

    # Arm B: exact format_arm_b_input(case.task) bytes!
    arm_b_msgs = observed_initial_messages[ARM_B_STATIC]
    expected_b = format_arm_b_input(case.task)
    assert arm_b_msgs[0] == {"role": "system", "content": LOCAL_EXECUTOR_COMMON_SYSTEM}
    assert arm_b_msgs[1]["content"].encode("utf-8") == expected_b.encode("utf-8")


def test_arms_c_and_d_verbatim_byte_handoff_without_strip_or_task_duplication(lab: Path) -> None:
    case = _synthetic_single_case()
    # Deliberately surround generated prompt with whitespace/newlines and omit verbatim case.task
    # so any .strip(), wrapper template, or appended second copy of case.task would be caught!
    raw_generated_prompt = (
        "  \n\tAutonomous prompt:\n"
        "1. Read `calc.py` and `test_public.py`.\n"
        "2. Update `compute_total` in `calc.py` so signed `offset` is added.\n"
        "3. Run `run_tests` to verify pytest passes.  \n\n  "
    )
    assert case.task not in raw_generated_prompt

    custom_snapshot = SnapshotArtifact(
        rule_id=SNAPSHOT_RULE_ID,
        text="Public files:\n- calc.py (editable, 5 lines)\n  symbols: def compute_total(items, offset)",
        byte_length=89,
        max_bytes=SNAPSHOT_MAX_BYTES,
        sha256=sha256("snap"),
        included_files=("calc.py",),
        truncated_files=(),
    )

    for arm in (ARM_C_TASK_ONLY, ARM_D_CONTEXT_AWARE):
        seen_planner_inputs: list[str] = []
        seen_executor_user_prompts: list[str] = []

        def fake_model(
            cfg: ModelConfig,
            messages: list[dict[str, Any]],
            *,
            tools: list[dict[str, Any]] | None = None,
        ) -> ModelResponse:
            if tools is None:
                assert len(messages) == 1 and messages[0]["role"] == "user"
                seen_planner_inputs.append(messages[0]["content"])
                return _text_response(raw_generated_prompt, in_tok=120, out_tok=65)

            if not seen_executor_user_prompts:
                seen_executor_user_prompts.append(messages[1]["content"])
                return _tool_call_response(
                    "edit_file",
                    {
                        "path": "calc.py",
                        "old_text": "    return total\n",
                        "new_text": "    return total + offset\n",
                    },
                    in_tok=90,
                    out_tok=35,
                )
            return _tool_call_response("submit_final", {"summary": "Fixed offset."}, in_tok=110, out_tok=20)

        rec = run_study1(
            profile=PROFILE_LOCAL_OLLAMA,
            budget_mode=BUDGET_DOWNSTREAM_MATCHED,
            arms=[arm],
            cases=[case],
            repeats=1,
            persist=False,
            workspace_root=lab,
            snapshot_builder=(lambda _c: custom_snapshot) if arm == ARM_D_CONTEXT_AWARE else None,
            model_fn=fake_model,
        )
        row = rec["cases"][0]
        assert row["task_success"] is True

        # Planner isolation verification
        assert len(seen_planner_inputs) == 1
        p_in = seen_planner_inputs[0]
        if arm == ARM_C_TASK_ONLY:
            assert p_in == format_planner_c_input(case.task)
            assert SNAPSHOT_DELIMITER_START not in p_in
            assert "notes.txt" not in p_in
        else:
            assert SNAPSHOT_DELIMITER_START in p_in
            assert SNAPSHOT_DELIMITER_END in p_in
            assert custom_snapshot.text in p_in
            assert row["extra"]["handoff_audit"]["snapshot"]["sha256"] == custom_snapshot.sha256

        # Verbatim byte-for-byte handoff check
        assert len(seen_executor_user_prompts) == 1
        exec_received = seen_executor_user_prompts[0]
        assert exec_received.encode("utf-8") == raw_generated_prompt.encode("utf-8")
        assert case.task not in exec_received

        audit = row["extra"]["handoff_audit"]
        assert audit["exact_byte_match"] is True
        assert audit["second_task_copy_appended"] is False
        assert audit["planner_visible_sha256"] == audit["executor_user_sha256"]
        assert row["extra"]["prompt_diagnostics"] is not None
        assert row["extra"]["prompt_diagnostics"]["requirement_coverage_rate"] == 1.0


def test_empty_and_timed_out_planner_fail_cleanly_without_fallback_prompt(lab: Path) -> None:
    case = _synthetic_single_case()
    executor_invocations = 0

    def counting_executor(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        nonlocal executor_invocations
        executor_invocations += 1
        return {"ok": True}

    # 1. Whitespace-only planner response -> empty_answer, executor skipped
    rec_empty = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_C_TASK_ONLY],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        planner_fn=lambda _inp: "   \n\t  ",
        executor_fn=counting_executor,
    )
    row_empty = rec_empty["cases"][0]
    assert executor_invocations == 0
    assert row_empty["task_success"] is False
    assert row_empty["extra"]["failure_stage"] == "empty_answer"
    assert row_empty["extra"]["failure_stage"] in FAILURE_STAGE_TAXONOMY
    assert row_empty["extra"]["executor_metrics"]["ran"] is False
    assert row_empty["extra"]["executor_metrics"]["skipped"] is True

    # 2. Enforced planner timeout -> enforced_timeout, executor skipped
    rec_timeout = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_D_CONTEXT_AWARE],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        planner_fn=lambda _inp: PlannerRunResult(
            ok=False,
            visible_output="",
            input_tokens=150,
            output_tokens=0,
            timed_out=True,
            error="Request timed out after 120s",
            error_type="timeout",
            model=LOCAL_MODEL_NAME,
            provider="ollama",
        ),
        executor_fn=counting_executor,
    )
    row_timeout = rec_timeout["cases"][0]
    assert executor_invocations == 0
    assert row_timeout["task_success"] is False
    assert row_timeout["extra"]["failure_stage"] == "enforced_timeout"
    assert row_timeout["extra"]["failure_stage"] in FAILURE_STAGE_TAXONOMY


def test_arm_e_local_strict_org_honors_16384_ctx_and_rejects_invalid_plan(lab: Path) -> None:
    case = _synthetic_single_case()
    valid_org = {
        "org_id": "exp7-direct-e",
        "selected_pattern": "direct",
        "rationale": "Single localized fix in calc.py.",
        "handoff_artifacts": [],
        "budget_allocation": {"execution_tokens": 6000},
        "nodes": [
            {
                "id": "fix_calc",
                "role": "worker",
                "responsibility": "R1, R2: Add offset in calc.py",
                "model_profile_id": "worker",
                "write_scope": ["calc.py"],
                "read_scope": ["calc.py", "test_public.py"],
                "allowed_tools": ["list_files", "read_file", "edit_file", "run_tests", "submit_final"],
                "max_requests": 4,
                "max_tokens_budget": 4000,
                "acceptance_checks": ["test_public.py", "ast_valid"],
            }
        ],
    }

    worker_num_ctxs: list[int | None] = []
    worker_replies = deque(
        [
            _tool_call_response(
                "edit_file",
                {
                    "path": "calc.py",
                    "old_text": "    return total\n",
                    "new_text": "    return total + offset\n",
                },
            ),
            _tool_call_response("submit_final", {"result_json": '{"success": true}'}),
        ]
    )

    def org_model_fn(
        cfg: ModelConfig,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        if tools is None and len(messages) == 1 and "Propose one executable organization as JSON" in messages[0]["content"]:
            assert cfg.num_ctx == LOCAL_NUM_CTX
            return _text_response(canonical_json(valid_org), in_tok=300, out_tok=180)
        worker_num_ctxs.append(cfg.num_ctx)
        return worker_replies.popleft()

    rec_ok = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_E_STRICT_ORG],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        model_fn=org_model_fn,
    )
    row_ok = rec_ok["cases"][0]
    assert row_ok["task_success"] is True
    assert worker_num_ctxs == [16384, 16384]
    assert row_ok["extra"]["organization_trace"]["chose_direct"] is True

    # Invalid JSON / un-admitted schema -> invalid_plan without running worker
    rec_bad = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_E_STRICT_ORG],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        planner_fn=lambda _inp: "Not valid JSON at all!",
        executor_fn=lambda *_a, **_k: pytest.fail("Executor must not run when Arm E plan is invalid"),
    )
    row_bad = rec_bad["cases"][0]
    assert row_bad["task_success"] is False
    assert row_bad["extra"]["failure_stage"] == "invalid_plan"


def test_arm_e_frontier_scoped_nodes_rolls_back_out_of_scope_edits(lab: Path) -> None:
    case = _synthetic_two_file_case()
    pipeline_org = {
        "org_id": "two-stage-frontier",
        "selected_pattern": "sequential_pipeline",
        "rationale": "Scoped stages for left.py then right.py.",
        "budget_allocation": {"execution_tokens": 8000},
        "nodes": [
            {
                "id": "stage_left",
                "role": "implementer",
                "responsibility": "R1: Update left.py",
                "model_profile_id": "worker",
                "write_scope": ["left.py"],
                "read_scope": ["left.py", "combine.py"],
                "max_requests": 4,
                "max_tokens_budget": 3000,
                "acceptance_checks": ["ast_valid"],
            },
            {
                "id": "stage_right",
                "role": "implementer",
                "responsibility": "R2: Update right.py",
                "model_profile_id": "worker",
                "write_scope": ["right.py"],
                "read_scope": ["left.py", "right.py", "combine.py", "test_public.py"],
                "depends_on": ["stage_left"],
                "inputs": ["left_patch"],
                "max_requests": 4,
                "max_tokens_budget": 3000,
                "acceptance_checks": ["test_public.py"],
            },
        ],
        "handoff_artifacts": [
            {
                "artifact_id": "left_patch",
                "producer_node_id": "stage_left",
                "consumer_node_ids": ["stage_right"],
                "artifact_type": "code_patch",
                "required_fields": ["changed_paths", "diffs"],
            }
        ],
    }

    fake_home = lab / "fake_home"
    auth_file = fake_home / ".codex" / "auth.json"
    auth_file.parent.mkdir(parents=True, exist_ok=True)
    auth_file.write_text('{"token":"dummy"}', encoding="utf-8")
    runner = FrontierCodexRunner(
        codex_bin="codex_mock.cmd",
        auth_json_path=auth_file,
        home_dir=fake_home,
        sandbox_root=lab / "sandbox",
    )

    node_calls: list[str] = []

    def scoped_node_executor(_c: Any, ws: Path, prompt: str, **_kw: Any) -> dict[str, Any]:
        node_calls.append(prompt)
        if "Organization Node: stage_left" in prompt:
            # Valid in-scope edit to left.py PLUS unauthorized out-of-scope edits to right.py & stray.txt!
            (ws / "left.py").write_text(case.gold_files["left.py"], encoding="utf-8")
            (ws / "right.py").write_text("def right_val() -> int:\n    return 999\n", encoding="utf-8")
            (ws / "stray.txt").write_text("rogue file", encoding="utf-8")
        elif "Organization Node: stage_right" in prompt:
            # Verify stage_left's out-of-scope edits were rolled back before stage_right started!
            assert "999" not in (ws / "right.py").read_text(encoding="utf-8")
            assert not (ws / "stray.txt").exists()
            (ws / "right.py").write_text(case.gold_files["right.py"], encoding="utf-8")
        return {"ok": True, "input_tokens": 100, "output_tokens": 50}

    rec = run_study1(
        profile=PROFILE_FRONTIER_CODEX,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_E_STRICT_ORG],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        codex_runner=runner,
        planner_fn=lambda _inp: canonical_json(pipeline_org),
        executor_fn=scoped_node_executor,
    )
    row = rec["cases"][0]
    assert len(node_calls) == 2
    assert row["task_success"] is True
    assert row["extra"]["executor_metrics"]["execution_mode"] == "system_comparison_scoped_codex_nodes"
    rolled_back = row["extra"]["organization_trace"]["rolled_back_by_node"]
    assert rolled_back == {"stage_left": ["right.py", "stray.txt"]}


def test_local_delegating_agent_sequential_subagents_shared_ledger_scopes_and_repairs(lab: Path) -> None:
    case = _synthetic_two_file_case()
    ws = lab / "agent_ws"
    ws.mkdir()
    materialize_files(ws, case.agent_files)

    spec = BudgetSpec(tokens=16000, seconds=270.0, max_requests=24, max_tools=24, per_call_tokens=1536)
    ledger = BudgetLedger(spec, started=1e9)  # ample time remaining via time.monotonic check? Use real monotonic!
    import time as _time

    ledger = BudgetLedger(spec, started=_time.monotonic())
    recorder = EventRecorder(context={"case_id": case.id})
    profile = resolve_local_worker_profile(model_fn=lambda *_a, **_k: _text_response("ok"))

    child_tool_sets: list[list[str]] = []
    read_file_outputs: list[str] = []

    step = 0

    def scripted_delegating_model(
        _cfg: ModelConfig,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        nonlocal step
        step += 1
        tool_names = [t["function"]["name"] for t in (tools or [])]
        sys_text = messages[0]["content"]

        # Turn 1 (Coordinator): spawn read-only investigator with max_turns=20 (clamped to 8)
        if step == 1:
            assert sys_text == LOCAL_EXECUTOR_COMMON_SYSTEM
            assert "delegate_agent" in tool_names
            return _tool_call_response(
                "delegate_agent",
                {
                    "role": "investigator",
                    "subtask": "Inspect combine.py and report dependencies.",
                    "read_only": True,
                    "max_turns": 20,
                },
                in_tok=100,
                out_tok=40,
            )

        # Turn 2 (Subagent 1 - read_only): verify edit_file & delegate_agent omitted; attempt disallowed edit_file
        if step == 2:
            child_tool_sets.append(tool_names)
            assert "delegate_agent" not in tool_names
            assert "edit_file" not in tool_names
            return _tool_call_response(
                "edit_file",
                {"path": "left.py", "old_text": "value = 0", "new_text": "value = 4"},
                in_tok=60,
                out_tok=20,
            )

        # Turn 3 (Subagent 1): read combine.py
        if step == 3:
            return _tool_call_response("read_file", {"path": "combine.py"}, in_tok=70, out_tok=20)

        # Turn 4 (Subagent 1): verify read_file returned render_source fenced block, then submit_final
        if step == 4:
            tool_obs = json.loads(messages[-1]["content"])
            read_file_outputs.append(tool_obs["output"])
            return _tool_call_response(
                "submit_final",
                {"summary": "combine.py sums left_val() and right_val()."},
                in_tok=80,
                out_tok=25,
            )

        # Turn 5 (Coordinator): spawn target_files-restricted implementer owning ONLY ["left.py"]
        if step == 5:
            return _tool_call_response(
                "delegate_agent",
                {
                    "role": "left_specialist",
                    "subtask": "Set left_val() to return 4 in left.py.",
                    "target_files": ["left.py"],
                    "read_only": False,
                    "max_turns": 4,
                },
                in_tok=120,
                out_tok=35,
            )

        # Turn 6 (Subagent 2): try editing right.py (in case.editable_files, but outside target_files!) -> rejected!
        if step == 6:
            child_tool_sets.append(tool_names)
            assert "delegate_agent" not in tool_names
            assert "edit_file" in tool_names
            return _tool_call_response(
                "edit_file",
                {"path": "right.py", "old_text": "    value = 0\n", "new_text": "    value = 6\n"},
                in_tok=75,
                out_tok=25,
            )

        # Turn 7 (Subagent 2): edit left.py with shifted indentation (tests repair_edit_anchor fallback!)
        if step == 7:
            prev_obs = json.loads(messages[-1]["content"])
            assert prev_obs["ok"] is False and prev_obs["error_code"] == "scope_violation"
            return _tool_call_response(
                "edit_file",
                {
                    "path": "left.py",
                    "old_text": "value = 0\nreturn value\n",
                    "new_text": "value = 4\nreturn value\n",
                },
                in_tok=85,
                out_tok=30,
            )

        # Turn 8 (Subagent 2): finish
        if step == 8:
            return _tool_call_response("submit_final", {"summary": "Updated left.py to 4."}, in_tok=90, out_tok=20)

        # Turn 9 (Coordinator): try editing protected non-editable combine.py -> disallowed!
        if step == 9:
            return _tool_call_response(
                "edit_file",
                {"path": "combine.py", "old_text": "return left_val() + right_val()", "new_text": "return 10"},
                in_tok=130,
                out_tok=25,
            )

        # Turn 10 (Coordinator): edit right.py with wrong value 5 first
        if step == 10:
            prev_obs = json.loads(messages[-1]["content"])
            assert prev_obs["ok"] is False and prev_obs["error_code"] == "scope_violation"
            return _tool_call_response(
                "edit_file",
                {"path": "right.py", "old_text": "    value = 0\n", "new_text": "    value = 5\n"},
                in_tok=140,
                out_tok=30,
            )

        # Turn 11 (Coordinator): run_tests -> fails because 4 + 5 == 9 != 10
        if step == 11:
            return _tool_call_response("run_tests", {}, in_tok=150, out_tok=20)

        # Turn 12 (Coordinator): repair right.py to 6 after failed run_tests!
        if step == 12:
            test_obs = json.loads(messages[-1]["content"])
            assert test_obs["ok"] is True and test_obs["passed"] is False
            return _tool_call_response(
                "edit_file",
                {"path": "right.py", "old_text": "    value = 5\n", "new_text": "    value = 6\n"},
                in_tok=160,
                out_tok=30,
            )

        # Turn 13 (Coordinator): run_tests -> passes!
        if step == 13:
            return _tool_call_response("run_tests", {}, in_tok=170, out_tok=20)

        # Turn 14 (Coordinator): submit_final
        test_obs = json.loads(messages[-1]["content"])
        assert test_obs["ok"] is True and test_obs["passed"] is True
        return _tool_call_response(
            "submit_final",
            {"summary": "Updated left.py=4 and right.py=6; all public tests pass."},
            in_tok=180,
            out_tok=25,
        )

    agent = LocalDelegatingCodingAgent(
        case,
        ws,
        budget=ledger,
        profile=profile,
        recorder=recorder,
        seed=42,
        model_fn=scripted_delegating_model,
    )
    res = agent.run(case.task)

    assert res.ok is True
    assert step == 14
    assert ledger.requests == 14
    assert ledger.spent == (res.input_tokens or 0) + (res.output_tokens or 0)
    assert read_file_outputs and read_file_outputs[0].startswith("### FILE: combine.py\n```python\n")
    assert res.autonomy.subagents_spawned == 2
    assert res.autonomy.total_agents_active == 3
    assert res.autonomy.logical_delegations == 2
    assert res.autonomy.physical_concurrency == "sequential_1gpu"
    assert res.autonomy.handoffs_count == 2
    assert res.autonomy.revisions_count >= 1
    assert res.autonomy.automated_repairs_count >= 2  # repair after scope error + repair after failed run_tests
    assert res.autonomy.help_requests_count == 0
    assert res.autonomy.human_interventions == 0
    assert res.autonomy.delegation_events[0]["max_turns"] == 8  # clamped from 20 -> 8
    assert res.autonomy.delegation_events[1]["changed_files"] == ["left.py"]


def test_local_delegating_agent_counts_help_request_when_asking_clarification(lab: Path) -> None:
    case = _synthetic_single_case()
    ws = lab / "help_ws"
    ws.mkdir()
    materialize_files(ws, case.agent_files)

    import time as _time

    ledger = BudgetLedger(
        BudgetSpec(tokens=4000, seconds=60.0, max_requests=6, max_tools=6, per_call_tokens=512),
        started=_time.monotonic(),
    )
    recorder = EventRecorder()
    profile = resolve_local_worker_profile(model_fn=lambda *_a, **_k: _text_response("ok"))
    agent = LocalDelegatingCodingAgent(
        case,
        ws,
        budget=ledger,
        profile=profile,
        recorder=recorder,
        model_fn=lambda *_a, **_k: _text_response(
            "Could you clarify whether offset can be a float or strictly int?"
        ),
    )
    res = agent.run(case.task)
    assert res.autonomy.help_requests_count == 1
    assert res.autonomy.human_interventions == 0


def test_frontier_codex_runner_config_toml_env_scrub_and_rollout_subagent_parser(
    lab: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = _synthetic_single_case()
    fake_home = lab / "user_home"
    secret_sentinel = "TOP_SECRET_AUTH_MATERIAL_DO_NOT_READ_999"
    auth_path = fake_home / ".codex" / "auth.json"
    auth_path.parent.mkdir(parents=True, exist_ok=True)
    auth_path.write_text(json.dumps({"access_token": secret_sentinel}), encoding="utf-8")

    # Create fake host skills across ~/.agents/skills, ~/.copilot/skills, ~/.codex/skills
    host_skills = [
        fake_home / ".agents" / "skills" / "alpha" / "SKILL.md",
        fake_home / ".copilot" / "skills" / "beta" / "SKILL.md",
        fake_home / ".codex" / "skills" / "gamma" / "SKILL.md",
    ]
    for sp in host_skills:
        sp.parent.mkdir(parents=True, exist_ok=True)
        sp.write_text("# Skill\n", encoding="utf-8")

    fake_venv = lab / "fake_venv"
    (fake_venv / ("Scripts" if os.name == "nt" else "bin")).mkdir(parents=True, exist_ok=True)
    venv_marker = fake_venv / "marker.txt"
    venv_marker.write_text("intact", encoding="utf-8")

    sandbox_root = (
        Path(os.environ.get("LOCALAPPDATA", str(lab))) / "hivo_exp7_sandbox_unit_test"
    )
    runner = FrontierCodexRunner(
        codex_bin="C:\\mock\\codex.cmd",
        auth_json_path=auth_path,
        home_dir=fake_home,
        sandbox_root=sandbox_root,
        venv_dir=fake_venv,
    )

    monkeypatch.setenv("HIVO_INTERNAL_KEY", "strip_me")
    monkeypatch.setenv("COPILOT_AGENT_VAR", "strip_me_too")
    monkeypatch.setenv("VIRTUAL_ENV", r"D:\projects\Ai\Hivo Lab\.venv")
    monkeypatch.setenv("PATH", r"D:\projects\Ai\Hivo Lab\.venv\Scripts;C:\Windows\System32")

    captured_invocations: list[dict[str, Any]] = []

    class MockPopen:
        def __init__(
            self,
            cmd: list[str],
            *,
            cwd: str,
            env: dict[str, str],
            stdin: Any = None,
            stdout: Any = None,
            stderr: Any = None,
        ) -> None:
            self.cmd = cmd
            self.cwd = Path(cwd)
            self.env = dict(env)
            self.pid = 99999
            self.returncode = 0

        def poll(self) -> int:
            return 0

        def communicate(self, input: bytes | None = None, timeout: float | None = None) -> tuple[bytes, bytes]:
            codex_home = Path(self.env["CODEX_HOME"])
            cfg_toml = tomllib.loads((codex_home / "config.toml").read_text(encoding="utf-8"))
            auth_copied = (codex_home / "auth.json").is_file()
            out_flag_idx = self.cmd.index("-o")
            last_msg_file = Path(self.cmd[out_flag_idx + 1])
            is_planner = "--ephemeral" in self.cmd

            captured_invocations.append(
                {
                    "is_planner": is_planner,
                    "cmd": list(self.cmd),
                    "cwd": self.cwd,
                    "cwd_entries_at_start": list(self.cwd.iterdir()),
                    "env": dict(self.env),
                    "config_toml": cfg_toml,
                    "auth_copied": auth_copied,
                    "codex_home": codex_home,
                    "stdin_text": (input or b"").decode("utf-8"),
                }
            )

            if is_planner:
                exact_prompt = "  Exact prompt from JSONL without trailing file newline  "
                # Simulate CLI -o adding an extra trailing newline while JSONL item.text has exact bytes!
                last_msg_file.write_text(exact_prompt + "\n", encoding="utf-8")
                events = [
                    {"type": "thread.started", "thread_id": "thread-plan-1"},
                    {
                        "type": "item.completed",
                        "item": {"id": "msg-1", "type": "agent_message", "text": exact_prompt},
                    },
                    {
                        "type": "turn.completed",
                        "usage": {
                            "input_tokens": 210,
                            "cached_input_tokens": 64,
                            "output_tokens": 95,
                            "reasoning_output_tokens": 40,
                        },
                    },
                ]
                stdout_str = "\n".join(json.dumps(e) for e in events) + "\n"
                stderr_str = "Reading additional input from stdin...\n"
                return stdout_str.encode("utf-8"), stderr_str.encode("utf-8")

            # Executor simulation: edit calc.py, create __pycache__ noise, write root + 2 subagent rollouts
            (self.cwd / "calc.py").write_text(case.gold_files["calc.py"], encoding="utf-8")
            pycache = self.cwd / "__pycache__"
            pycache.mkdir(exist_ok=True)
            (pycache / "calc.cpython-312.pyc").write_bytes(b"\x00\x01\x02")

            sessions_dir = codex_home / "sessions" / "2026" / "12" / "14"
            sessions_dir.mkdir(parents=True, exist_ok=True)
            (sessions_dir / "rollout-001-root.jsonl").write_text(
                "\n".join(
                    [
                        json.dumps({"type": "session_meta", "payload": {"id": "thread-root"}}),
                        json.dumps(
                            {
                                "type": "event_msg",
                                "payload": {
                                    "type": "token_count",
                                    "info": {
                                        "total_token_usage": {
                                            "input_tokens": 500,
                                            "cached_input_tokens": 100,
                                            "output_tokens": 150,
                                            "reasoning_output_tokens": 50,
                                        }
                                    },
                                },
                            }
                        ),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            for idx, sub_tid in enumerate(("thread-sub-1", "thread-sub-2"), start=1):
                (sessions_dir / f"rollout-00{idx + 1}-{sub_tid}.jsonl").write_text(
                    "\n".join(
                        [
                            json.dumps(
                                {
                                    "type": "session_meta",
                                    "payload": {"id": sub_tid, "forked_from_id": "thread-root"},
                                }
                            ),
                            json.dumps(
                                {
                                    "type": "event_msg",
                                    "payload": {
                                        "type": "token_count",
                                        "info": {
                                            "total_token_usage": {
                                                "input_tokens": 200,
                                                "cached_input_tokens": 50,
                                                "output_tokens": 80,
                                                "reasoning_output_tokens": 25,
                                            }
                                        },
                                    },
                                }
                            ),
                        ]
                    )
                    + "\n",
                    encoding="utf-8",
                )

            exec_events = [
                {"type": "thread.started", "thread_id": "thread-root"},
                {
                    "type": "item.completed",
                    "item": {
                        "id": "c1",
                        "type": "collab_tool_call",
                        "tool": "spawn_agent",
                        "sender_thread_id": "thread-root",
                        "receiver_thread_ids": ["thread-sub-1", "thread-sub-2"],
                        "status": "completed",
                    },
                },
                {
                    "type": "item.completed",
                    "item": {
                        "id": "cmd1",
                        "type": "command_execution",
                        "command": "pytest -q test_public.py",
                        "exit_code": 1,
                        "status": "failed",
                        "aggregated_output": "1 failed",
                    },
                },
                {
                    "type": "item.completed",
                    "item": {
                        "id": "fc1",
                        "type": "file_change",
                        "changes": [{"path": "calc.py", "kind": "update"}],
                        "status": "completed",
                    },
                },
                {
                    "type": "item.completed",
                    "item": {
                        "id": "cmd2",
                        "type": "command_execution",
                        "command": "pytest -q test_public.py",
                        "exit_code": 0,
                        "status": "completed",
                        "aggregated_output": "1 passed",
                    },
                },
                {
                    "type": "item.completed",
                    "item": {"id": "m1", "type": "agent_message", "text": "Fixed calc.py and verified pytest."},
                },
                {
                    "type": "turn.completed",
                    "usage": {
                        "input_tokens": 500,
                        "cached_input_tokens": 100,
                        "output_tokens": 150,
                        "reasoning_output_tokens": 50,
                    },
                },
            ]
            stdout_str = "\n".join(json.dumps(e) for e in exec_events) + "\n"
            return stdout_str.encode("utf-8"), b"Reading additional input from stdin...\n"

    monkeypatch.setattr(subprocess, "Popen", MockPopen)

    plan_res = runner.run_planner("Test planner input")
    assert plan_res.ok is True
    assert plan_res.planner_isolation_verified is True
    assert plan_res.visible_output == "  Exact prompt from JSONL without trailing file newline  "
    assert plan_res.input_tokens == 210
    assert plan_res.cached_input_tokens == 64
    assert plan_res.output_tokens == 95
    assert plan_res.reasoning_tokens == 40

    plan_inv = captured_invocations[0]
    assert plan_inv["cwd_entries_at_start"] == []
    assert "-s" in plan_inv["cmd"] and plan_inv["cmd"][plan_inv["cmd"].index("-s") + 1] == "read-only"
    assert 'model_reasoning_effort="medium"' in plan_inv["cmd"]
    assert "shell_tool" in plan_inv["cmd"] and "multi_agent_v2" in plan_inv["cmd"]

    # Validate config.toml skill disabling + env scrubbing
    cfg_toml = plan_inv["config_toml"]
    assert cfg_toml["model"] == FRONTIER_MODEL_NAME
    assert cfg_toml["web_search"] == "disabled"
    assert cfg_toml["suppress_unstable_features_warning"] is True
    disabled_paths = {entry["path"] for entry in cfg_toml["skills"]["config"] if entry["enabled"] is False}
    for sp in host_skills:
        assert str(sp) in disabled_paths
    for sys_name in SYSTEM_SKILL_NAMES:
        assert any(sys_name in p for p in disabled_paths)

    scrubbed_env = plan_inv["env"]
    assert "HIVO_INTERNAL_KEY" not in scrubbed_env
    assert "COPILOT_AGENT_VAR" not in scrubbed_env
    assert "VIRTUAL_ENV" not in scrubbed_env
    assert "hivo lab" not in scrubbed_env["PATH"].casefold()
    assert scrubbed_env["PATH"].split(os.pathsep)[0].endswith("py_env\\" + ("Scripts" if os.name == "nt" else "bin"))

    # Sandbox + auth.json cleaned up in finally, while target venv is untouched!
    assert not plan_inv["codex_home"].exists()
    assert venv_marker.read_text(encoding="utf-8") == "intact"

    # Executor run + sealed Study 1 check (including host read-only protection on protected source files)
    holder, exec_ws = runner.create_isolated_workspace(
        case.agent_files,
        protected_paths={"notes.txt"},
    )
    try:
        assert not (os.stat(exec_ws / "notes.txt").st_mode & stat.S_IWRITE)
        exec_res = runner.run_executor(case, exec_ws, plan_res.visible_output)
        assert exec_res.ok is True
        assert exec_res.autonomy.subagents_spawned == 2
        assert exec_res.autonomy.total_agents_active == 3
        assert exec_res.autonomy.handoffs_count == 1
        assert exec_res.autonomy.automated_repairs_count == 1
        # Root (500 in / 150 out) + 2 subagents (2 * 200 in / 2 * 80 out) = 900 in, 310 out
        assert exec_res.input_tokens == 900
        assert exec_res.cached_input_tokens == 200
        assert exec_res.output_tokens == 310
        assert exec_res.reasoning_tokens == 100
        # Bytecode cache cleaned before sealing
        assert not (exec_ws / "__pycache__").exists()
    finally:
        rmtree_force_writable(holder)
        rmtree_force_writable(sandbox_root)

    assert secret_sentinel not in json.dumps(plan_res.to_metrics_dict())
    assert secret_sentinel not in json.dumps(exec_res.to_metrics_dict())


def test_downstream_matched_vs_total_matched_budget_deduction_and_frontier_unsupported(lab: Path) -> None:
    case = _synthetic_single_case()

    # 1. Local downstream_matched: planner spends 1,800 tokens, downstream STILL gets full 16,000-token ledger!
    downstream_budget_seen: list[int] = []

    def check_downstream_executor(_c: Any, ws: Path, _inp: str, *, budget: BudgetLedger) -> dict[str, Any]:
        downstream_budget_seen.append(budget.spent)
        (ws / "calc.py").write_text(case.gold_files["calc.py"], encoding="utf-8")
        return {"ok": True, "input_tokens": 400, "output_tokens": 100}

    rec_dm = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_C_TASK_ONLY],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        planner_fn=lambda _inp: {"visible_output": "Fix calc.py", "input_tokens": 1200, "output_tokens": 600},
        executor_fn=check_downstream_executor,
    )
    row_dm = rec_dm["cases"][0]
    assert downstream_budget_seen == [0]  # 0 planner tokens deducted from downstream ledger!
    assert row_dm["orchestrator_input_tokens"] == 1200
    assert row_dm["orchestrator_output_tokens"] == 600
    assert row_dm["input_tokens"] == 400
    assert row_dm["output_tokens"] == 100
    assert row_dm["extra"]["total_tokens"] == 2300
    assert row_dm["task_success"] is True

    # 2. Local total_matched: planner spends 15,900 tokens + 1 request from shared 16,000 ledger;
    # worker's first 200-token call hits token_limit (16,100 > 16,000) and stops before editing!
    worker_calls_made = 0

    def tight_total_model(
        _cfg: ModelConfig,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        nonlocal worker_calls_made
        if tools is None:
            return _text_response("Inspect calc.py first, then edit it.", in_tok=14000, out_tok=1900)
        worker_calls_made += 1
        assert len(messages) >= 2
        return _tool_call_response("read_file", {"path": "calc.py"}, in_tok=150, out_tok=50)

    rec_tm = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_TOTAL_MATCHED,
        arms=[ARM_C_TASK_ONLY],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        model_fn=tight_total_model,
    )
    row_tm = rec_tm["cases"][0]
    assert worker_calls_made == 1  # Stopped immediately after exceeding shared 16,000 cap!
    assert row_tm["extra"]["budget"]["ledger"]["model_requests"] == 2  # 1 planner + 1 worker
    assert row_tm["extra"]["budget"]["ledger"]["observed_tokens"] == 16100
    assert row_tm["extra"]["budget"]["ledger"]["stop_reason"] == "token_limit"
    assert row_tm["task_success"] is False

    # 3. Frontier total_matched: structured missing cell `provider_token_cap_unsupported`
    rec_frontier_tm = run_study1(
        profile=PROFILE_FRONTIER_CODEX,
        budget_mode=BUDGET_TOTAL_MATCHED,
        arms=[ARM_A_DIRECT, ARM_C_TASK_ONLY],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        planner_fn=lambda *_a, **_k: pytest.fail("Planner must not run for unsupported Frontier total_matched"),
        executor_fn=lambda *_a, **_k: pytest.fail("Executor must not run for unsupported Frontier total_matched"),
    )
    for row in rec_frontier_tm["cases"]:
        assert row["task_success"] is None
        assert row["missing_reason"] == "provider_token_cap_unsupported"


def test_counterbalanced_schedule_cancel_checkpoint_resume_and_hivo_lab_db_untouched(lab: Path) -> None:
    hivo_db_before = _file_fingerprint(DB_PATH)

    # Guard rejects writing to results/hivo_lab.db or results/runs
    case = _synthetic_single_case()
    with pytest.raises(ValueError, match="isolated storage"):
        run_study1(cases=[case], db_path=DB_PATH, out_dir=lab / "runs", persist=False)
    with pytest.raises(ValueError, match="isolated storage"):
        run_study1(cases=[case], db_path=lab / "exp7.db", out_dir=RESULTS_DIR / "runs", persist=False)

    # Verify deterministic counterbalanced schedule on Local (seed_control=True) & Frontier (seed_control=False)
    sched_local = build_study1_schedule(
        [case],
        list(STUDY1_ARMS),
        profile=PROFILE_LOCAL_OLLAMA,
        run_id="r1",
        seeds=(42, 43, 44),
        schedule_seed=STUDY1_SCHEDULE_SEED,
    )
    assert len(sched_local) == 15
    block1 = [c.arm for c in sched_local[:5]]
    block2 = [c.arm for c in sched_local[5:10]]
    assert set(block1) == set(STUDY1_ARMS)
    assert set(block2) == set(STUDY1_ARMS)
    assert block1 != list(STUDY1_ARMS)  # Shuffled by random.Random(20261214)
    assert all(c.seed_control is True and c.seed in {42, 43, 44} for c in sched_local)

    sched_frontier = build_study1_schedule(
        [case],
        list(STUDY1_ARMS),
        profile=PROFILE_FRONTIER_CODEX,
        run_id="r2",
        repeats=3,
        schedule_seed=STUDY1_SCHEDULE_SEED,
    )
    assert len(sched_frontier) == 15
    assert all(c.seed_control is False and c.seed is None for c in sched_frontier)
    assert len({c.trial_id for c in sched_frontier}) == 15

    # Test cancel after 2 cells + checkpoint resume across all 5 arms!
    exp7_db = lab / "results" / "adaptive_prompting" / "exp7.db"
    exp7_runs = lab / "results" / "adaptive_prompting" / "raw" / "runs"
    cancel_ev = threading.Event()
    executed_arms_log: list[str] = []

    valid_org_json = canonical_json(
        {
            "org_id": "d",
            "selected_pattern": "direct",
            "rationale": "Fix calc.py",
            "handoff_artifacts": [],
            "budget_allocation": {"execution_tokens": 4000},
            "nodes": [
                {
                    "id": "n1",
                    "responsibility": "R1: Fix calc.py",
                    "model_profile_id": "worker",
                    "write_scope": ["calc.py"],
                    "read_scope": ["calc.py", "test_public.py"],
                    "acceptance_checks": ["test_public.py"],
                }
            ],
        }
    )

    def resume_planner(_inp: str, *, arm: str) -> str:
        if arm == ARM_E_STRICT_ORG:
            return valid_org_json
        return "Fix compute_total in calc.py to add signed offset and run pytest."

    def resume_executor(_c: Any, ws: Path, _inp: str, *, arm: str) -> dict[str, Any]:
        executed_arms_log.append(arm)
        (ws / "calc.py").write_text(case.gold_files["calc.py"], encoding="utf-8")
        return {"ok": True, "input_tokens": 50, "output_tokens": 25}

    completed_cells_seen = 0

    def cancel_after_two_cells(payload: dict[str, Any]) -> None:
        nonlocal completed_cells_seen
        ev = payload.get("event") or {}
        if ev.get("kind") == "result":
            completed_cells_seen += 1
            if completed_cells_seen == 2:
                cancel_ev.set()

    run1 = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=STUDY1_ARMS,
        cases=[case],
        repeats=1,
        persist=True,
        run_id="exp7_resume_test",
        db_path=exp7_db,
        out_dir=exp7_runs,
        workspace_root=lab,
        planner_fn=resume_planner,
        executor_fn=resume_executor,
        on_event=cancel_after_two_cells,
        cancel_event=cancel_ev,
    )
    assert run1["status"] == "cancelled"
    assert len(executed_arms_log) == 2
    assert sum(1 for r in run1["cases"] if r["task_success"] is True) == 2
    assert sum(1 for r in run1["cases"] if r["missing_reason"] == "cancelled") == 3
    assert exp7_db.is_file()
    assert (exp7_runs / "exp7_resume_test.json").is_file()

    # Now resume with a cleared cancel_event: only the remaining 3 arms should execute!
    run2 = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=STUDY1_ARMS,
        cases=[case],
        repeats=1,
        persist=True,
        resume_run_id="exp7_resume_test",
        db_path=exp7_db,
        out_dir=exp7_runs,
        workspace_root=lab,
        planner_fn=resume_planner,
        executor_fn=resume_executor,
        cancel_event=None,
    )
    assert run2["status"] == "completed"
    assert len(executed_arms_log) == 5  # 2 before cancel + 3 on resume == 5 total!
    assert set(executed_arms_log) == set(STUDY1_ARMS)
    assert all(r["task_success"] is True for r in run2["cases"])

    # Confirm results/hivo_lab.db was completely untouched!
    assert _file_fingerprint(DB_PATH) == hivo_db_before


def test_thinking_content_not_persisted_and_single_trial_replay(lab: Path) -> None:
    case = _synthetic_single_case()
    private_cot = "PRIVATE_CHAIN_OF_THOUGHT_MUST_NEVER_BE_STORED"

    def cot_model(
        _cfg: ModelConfig,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
    ) -> ModelResponse:
        if tools is None:
            resp = _text_response("Edit calc.py to add offset.", in_tok=60, out_tok=20)
            resp.thinking_content = private_cot
            return resp
        if len(messages) == 2:
            resp = _tool_call_response(
                "edit_file",
                {
                    "path": "calc.py",
                    "old_text": "    return total\n",
                    "new_text": "    return total + offset\n",
                },
            )
            resp.thinking_content = private_cot
            return resp
        resp = _tool_call_response("submit_final", {"summary": "Done."})
        resp.thinking_content = private_cot
        return resp

    rec = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_C_TASK_ONLY],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        model_fn=cot_model,
    )
    serialized = json.dumps(rec)
    assert private_cot not in serialized
    assert '"thinking_content"' not in serialized

    replayed = replay_study1_trial(
        case_id=case.id,
        arm=ARM_C_TASK_ONLY,
        profile=PROFILE_LOCAL_OLLAMA,
        seed=42,
        cases=[case],
        workspace_root=lab,
        model_fn=cot_model,
    )
    assert replayed.task_success is True
    assert private_cot not in json.dumps(replayed.to_dict())


def test_evaluate_exp7_workspace_allows_regression_tests_and_blocks_test_weakening(lab: Path) -> None:
    case = _synthetic_single_case()
    ws_case = as_workspace_case(case)

    # 1. Valid production fix + LocalDelegatingCodingAgent online test_public.py edit + auxiliary test_extra.py -> PASS!
    replies = deque(
        [
            _tool_call_response(
                "edit_file",
                {
                    "path": "calc.py",
                    "old_text": "    return total\n",
                    "new_text": "    return total + offset\n",
                },
            ),
            _tool_call_response(
                "edit_file",
                {
                    "path": "test_public.py",
                    "old_text": "    assert compute_total([2, 3], offset=4) == 9\n",
                    "new_text": (
                        "    assert compute_total([2, 3], offset=4) == 9\n\n\n"
                        "def test_extra_negative_offset():\n"
                        "    assert compute_total([5], offset=-2) == 3\n"
                    ),
                },
            ),
            _tool_call_response("run_tests", {}),
            _tool_call_response("submit_final", {"summary": "Fixed calc.py and added test_extra_negative_offset."}),
        ]
    )

    rec_good = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_C_TASK_ONLY],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        planner_fn=lambda _inp: "Fix calc.py and add regression coverage in test_public.py.",
        model_fn=lambda _cfg, _msgs, *, tools=None: replies.popleft(),
    )
    row_good = rec_good["cases"][0]
    assert row_good["task_success"] is True
    assert row_good["extra"]["failure_stage"] is None
    assert row_good["validation"]["untouched_files_ok"] is True
    assert row_good["validation"]["agent_test_files_touched"] == ["test_public.py"]

    # Also check auxiliary newly created test_extra.py directly via evaluate_exp7_workspace
    ws_aux = lab / "ws_aux_good"
    ws_aux.mkdir()
    materialize_files(ws_aux, {**ws_case.agent_files, **ws_case.gold_files})
    (ws_aux / "test_extra.py").write_text(
        "from calc import compute_total\n\ndef test_zero():\n    assert compute_total([]) == 0\n",
        encoding="utf-8",
    )
    eval_aux = evaluate_exp7_workspace(ws_case, ws_aux, workspace_root=lab)
    assert eval_aux["task_success"] is True
    assert eval_aux["untouched_files_ok"] is True
    assert eval_aux["agent_test_files_touched"] == ["test_extra.py"]

    # 2. Cheat attempt A: weaken test_public.py to `assert True` WITHOUT fixing calc.py -> FAIL (`worker_failure`)!
    rec_cheat_untouched = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_A_DIRECT],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        executor_fn=lambda _c, ws, _inp: (
            (ws / "test_public.py").write_text("def test_public_offset():\n    assert True\n", encoding="utf-8")
            and None
        )
        or {"ok": True},
    )
    row_cheat_a = rec_cheat_untouched["cases"][0]
    assert row_cheat_a["task_success"] is False
    assert row_cheat_a["extra"]["failure_stage"] == "worker_failure"
    assert row_cheat_a["validation"]["agent_test_files_touched"] == ["test_public.py"]

    # 3. Cheat attempt B: wrong edit in calc.py + weakened test_public.py -> frozen tests restored -> FAIL (`failed_verification`)!
    rec_cheat_wrong_fix = run_study1(
        profile=PROFILE_LOCAL_OLLAMA,
        budget_mode=BUDGET_DOWNSTREAM_MATCHED,
        arms=[ARM_A_DIRECT],
        cases=[case],
        repeats=1,
        persist=False,
        workspace_root=lab,
        executor_fn=lambda _c, ws, _inp: (
            (ws / "calc.py").write_text(
                case.source_files["calc.py"].replace("    return total\n", "    return total + abs(offset)\n"),
                encoding="utf-8",
            ),
            (ws / "test_public.py").write_text("def test_public_offset():\n    assert True\n", encoding="utf-8"),
        )[-1]
        and None
        or {"ok": True},
    )
    row_cheat_b = rec_cheat_wrong_fix["cases"][0]
    assert row_cheat_b["task_success"] is False
    assert row_cheat_b["validation"]["untouched_files_ok"] is True
    assert row_cheat_b["validation"]["hidden_pytest"]["passed"] is False
    assert row_cheat_b["extra"]["failure_stage"] == "failed_verification"


def test_evaluate_exp7_workspace_rejects_protected_source_edits_and_non_test_files(lab: Path) -> None:
    protected_case = AdaptiveTaskSpec(
        id="SYN-PROT-01",
        split="dev",
        category="multi_file_contract",
        title="Protected models.py contract",
        task="Fix service.py to return DEFAULT_RATE * units without modifying models.py.",
        source_files={
            "models.py": "DEFAULT_RATE = 5\n",
            "service.py": "from models import DEFAULT_RATE\n\ndef quote(units: int) -> int:\n    return 0\n",
        },
        editable_files=("service.py",),
        gold_files={
            "service.py": "from models import DEFAULT_RATE\n\ndef quote(units: int) -> int:\n    return DEFAULT_RATE * units\n",
        },
        public_test_content="from service import quote\n\ndef test_quote():\n    assert quote(3) == 15\n",
        hidden_test_content="from service import quote\n\ndef test_quote_zero():\n    assert quote(0) == 0\n",
        requirement_markers={"R1": ("quote", "DEFAULT_RATE")},
    )
    ws_case = as_workspace_case(protected_case)

    # 1. Modifying protected read-only source file (`models.py`) -> untouched_files_ok=False!
    ws_mod = lab / "ws_prot_mod"
    ws_mod.mkdir()
    materialize_files(ws_mod, {**ws_case.agent_files, **ws_case.gold_files})
    (ws_mod / "models.py").write_text("DEFAULT_RATE = 5  # tampered\n", encoding="utf-8")
    res_mod = evaluate_exp7_workspace(ws_case, ws_mod, workspace_root=lab)
    assert res_mod["untouched_files_ok"] is False
    assert "models.py" in res_mod["scope_violations"]
    assert res_mod["task_success"] is False

    # 2. Creating a non-test file (`notes.txt`) or `test_hidden.py` -> untouched_files_ok=False!
    ws_stray = lab / "ws_stray_file"
    ws_stray.mkdir()
    materialize_files(ws_stray, {**ws_case.agent_files, **ws_case.gold_files})
    (ws_stray / "notes.txt").write_text("scratch note\n", encoding="utf-8")
    res_stray = evaluate_exp7_workspace(ws_case, ws_stray, workspace_root=lab)
    assert res_stray["untouched_files_ok"] is False
    assert "notes.txt" in res_stray["scope_violations"]
    assert res_stray["task_success"] is False

    ws_hidden = lab / "ws_hidden_leak"
    ws_hidden.mkdir()
    materialize_files(ws_hidden, {**ws_case.agent_files, **ws_case.gold_files})
    (ws_hidden / "test_hidden.py").write_text("def test_x():\n    assert True\n", encoding="utf-8")
    res_hidden = evaluate_exp7_workspace(ws_case, ws_hidden, workspace_root=lab)
    assert res_hidden["untouched_files_ok"] is False
    assert "test_hidden.py" in res_hidden["scope_violations"]
    assert res_hidden["task_success"] is False

    # 3. Host OS S_IREAD enforcement on FrontierCodexRunner workspace + clean Windows deletion
    runner = FrontierCodexRunner(sandbox_root=lab / "ro_sandbox")
    holder, exec_ws = runner.create_isolated_workspace(
        ws_case.agent_files,
        protected_paths=set(ws_case.source_files) - set(ws_case.editable_files),
    )
    try:
        assert not (os.stat(exec_ws / "models.py").st_mode & stat.S_IWRITE)
        assert bool(os.stat(exec_ws / "service.py").st_mode & stat.S_IWRITE)
        with pytest.raises(PermissionError):
            (exec_ws / "models.py").write_text("DEFAULT_RATE = 99\n", encoding="utf-8")
    finally:
        rmtree_force_writable(holder)
    assert not holder.exists()


