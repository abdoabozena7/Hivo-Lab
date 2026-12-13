"""Deterministic gold, counterfactual, admission and resume checks for Phase 3."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace

import pytest

from core.metrics import ResourceSnapshot, get_run, load_case_checkpoints
from core.models import ModelResponse
from core.tools import materialize_files
from experiments.qualification import experiment as qualification
from experiments.qualification.cases import CASES, STRATEGIES, canonical_json, sha256


@pytest.fixture
def lab(monkeypatch):
    class Monitor:
        def __init__(self, **_):
            self.phases = []

        def start(self):
            pass

        def set_phase(self, phase):
            self.phases.append(phase)

        def mark_oom(self):
            self.phases.append("oom")

        def stop(self):
            return {"samples": [{"phase": phase} for phase in self.phases]}

    monkeypatch.setattr(qualification, "ResourceMonitor", Monitor)
    monkeypatch.setattr(qualification, "capture_resources", ResourceSnapshot)
    with TemporaryDirectory(prefix=".hivo-test-qualification-", dir=Path.cwd()) as temp:
        yield Path(temp)


def response(config, content="", *, calls=None, input_tokens=39, output_tokens=17, reasoning_tokens=None):
    return ModelResponse(True, config.provider, config.model, content, calls or [], input_tokens, output_tokens,
                         reasoning_tokens=reasoning_tokens)


def scripted_gold(case):
    guide = case.gold_solution
    replay = iter(guide["tool_replay"])

    def model(config, messages, *, tools):
        action = next(replay, None)
        if action:
            name, args = action
            return response(config, f"CALL {name} {canonical_json(args)}")
        assert case.task in messages[1]["content"]
        return response(config, f"FINAL {canonical_json(guide['gold_final_json'] or {'success': True})}")

    return model


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_unmodified_fails_and_canonical_gold_passes(case, lab):
    original = lab / "unmodified"
    materialize_files(original, case.agent_files)
    baseline = qualification.evaluate_workspace(case, original, workspace_root=lab)
    assert baseline["task_success"] is False
    assert baseline["untouched_files_ok"] is True and baseline["ast_valid"] is True
    strategy = "docs_supplied" if case.docs_only else "normal_context"
    run = qualification.run_experiment(
        provider="openai_compatible", strategies=[strategy], case_ids=[case.id], persist=False,
        workspace_root=lab, model_fn=scripted_gold(case),
    )
    gold = run["cases"][0]
    assert gold["task_success"] is True, gold["validation"]
    assert gold["failure_attribution"]["verified_success"] is True
    assert gold["validation"]["untouched_files_ok"] and gold["validation"]["trace_ok"]
    if case.hidden_test_content:
        assert gold["artifact_metrics"]["hidden_pytest"]["passed"] is True
    if case.expected_public_failure:
        assert gold["artifact_metrics"]["public_pytest"]["failed_count"] == 1
    if case.id.startswith("Q05"):
        tools = [event for event in gold["events"] if event["kind"] == "tool_execution"]
        assert [event["data"]["tool"] for event in tools] == list(case.trace_tools)
        assert all(event["parent_event_id"] and event["run_id"] == run["run_id"] for event in tools)
        assert {"inference", "tool_execution", "verification"} <= {
            sample["phase"] for sample in gold["hardware_telemetry"]["samples"]
        }


def test_manifest_pins_all_21_fixtures():
    frozen = json.loads(Path(qualification.__file__).with_name("manifest.json").read_text(encoding="utf-8"))
    assert frozen == qualification.build_manifest()
    assert set(frozen["fixtures"]) == {
        *(f"Q{cap:02}-{suffix}" for cap in range(1, 11) for suffix in ("D1", "H1")), "Q09-X1",
    }
    digest = frozen.pop("manifest_hash")
    assert digest == sha256(canonical_json(frozen))


def test_diagnostic_docs_alone_rescue_a_required_unavailable_fact(lab):
    case = next(case for case in CASES if case.id == "Q09-X1")
    gold = scripted_gold(case)
    model_saw_docs = []

    def model(config, messages, *, tools):
        workspace, = lab.glob(".hivo-agent-*")
        assert not (workspace / "docs" / "api_v2.md").exists()
        initial = messages[1]["content"]
        model_saw_docs.append("cyan-17" in initial)
        if "cyan-17" not in initial:
            return response(config, 'FINAL {"success":false}')
        return gold(config, messages, tools=tools)

    run = qualification.run_experiment(
        provider="openai_compatible", case_ids=[case.id], persist=False, workspace_root=lab, model_fn=model,
    )
    outcomes = {row["strategy"]: row for row in run["cases"]}
    assert [outcomes[mode]["task_success"] for mode in STRATEGIES] == [False, False, True, False]
    assert qualification.diagnose_counterfactual_pair(outcomes) == "missing_information"
    assert not outcomes["normal_context"]["extra"]["context_evidence"]["docs_delivered"]
    assert outcomes["docs_supplied"]["extra"]["context_evidence"]["docs_delivered"]
    assert sum(model_saw_docs) == 3
    profile = run["qualification_profile"]
    assert profile["qualification_status"] is None and profile["normal_summary"]["planned"] == 0
    assert profile["diagnostics"] == [{"case_id": "Q09-X1", "seed": 42, "diagnosis": "missing_information"}]
    assert qualification.diagnose_counterfactual_pair(
        {"normal_context": {"task_success": False}, "docs_supplied": {"task_success": True}}
    ) == "unresolved"


def test_native_gpt_oss_dialogue_and_combined_reasoning_usage(lab, monkeypatch):
    monkeypatch.setattr(qualification, "list_ollama_models",
                        lambda _: [{"name": "gpt-oss:20b", "digest": "test-only"}])
    monkeypatch.setattr(qualification.shutil, "disk_usage", lambda _: SimpleNamespace(free=64 * qualification.GIB))
    case = next(case for case in CASES if case.id == "Q05-D1")
    replay = iter(case.gold_solution["tool_replay"])

    def model(config, messages, *, tools):
        assert config.reasoning_effort == "low" and config.max_tokens == 1024
        assert "CALL <name>" not in messages[0]["content"]
        assert "submit_final" in {tool["function"]["name"] for tool in tools}
        if len(messages) > 2:
            assert messages[-1]["role"] == "tool" and messages[-1]["tool_name"]
        action = next(replay, ("submit_final", {"result_json": '{"success":true}'}))
        return response(config, calls=[{"function": {"name": action[0], "arguments": action[1]}}], reasoning_tokens=11)

    run = qualification.run_experiment(
        model="gpt-oss:20b", strategies=["normal_context"], case_ids=[case.id], persist=False, workspace_root=lab,
        model_fn=model,
    )
    result = run["cases"][0]
    assert result["task_success"] is True, result["extra"]["budget"]
    assert result["extra"]["budget"]["total_tokens"] == 5 * (39 + 17)
    assert all(call["reasoning_tokens"] == 11 for call in result["model_metrics"]["calls"])


def test_ladder_profile_pins_and_missing_preflight(lab, monkeypatch):
    for tag, layers in (("1.5b", 99), ("3b", 99), ("7b", 99), ("14b", 30)):
        pinned = qualification.resolve_model_profile(f"qwen2.5-coder:{tag}", installed_models=[], runtime_report={})
        assert pinned.adapter == "call_protocol" and pinned.extra_options == {"num_gpu": layers}
    monkeypatch.setattr(qualification, "list_ollama_models", lambda _: [])
    monkeypatch.setattr(qualification, "load_runtime_report", lambda: {
        "feasibility": {"qwen2.5-coder:32b": {"disk_budget_now": {"C:": {"ok": False, "remaining_after_bytes": 20}}}},
    })
    for model, missing in (("qwen2.5-coder:32b", "resource_exhaustion"), ("devstral:24b", "not_installed")):
        run = qualification.run_experiment(
            model, case_ids=["Q01-D1", "Q01-H1"], strategies=["normal_context"], workspace_root=lab,
            db_path=lab / "runs.db", out_dir=lab / "exports",
            model_fn=lambda *a, **k: pytest.fail("No inference for an unavailable model"),
        )
        assert run["status"] == "completed"
        assert run["summaries"]["normal_context"]["missing_cases"] == 2
        for row in run["cases"]:
            assert row["task_success"] is None and row["duration_ms"] is None
            assert row["missing_reason"] == missing and row["failure_attribution"]["verified_success"] is None
            assert row["extra"]["preflight"]["requested_model"] == model
        assert len(load_case_checkpoints(run["run_id"], lab / "runs.db")) == 2


def test_resume_reuses_checkpointed_cells_and_rejects_changed_config(lab):
    stop = threading.Event()
    executed = []
    by_prompt = {case.task: case for case in CASES if case.id in {"Q01-D1", "Q01-H1"}}

    def model(config, messages, *, tools):
        case = next(case for task, case in by_prompt.items() if task in messages[1]["content"])
        executed.append(case.id)
        return response(config, f"FINAL {canonical_json(case.gold_final_json)}")

    def after_cell(payload):
        if payload["event"]["kind"] == "result":
            stop.set()

    options = dict(
        provider="openai_compatible", strategies=["normal_context"], case_ids=["Q01-D1", "Q01-H1"],
        db_path=lab / "runs.db", out_dir=lab / "exports", workspace_root=lab, model_fn=model,
    )
    partial = qualification.run_experiment(**options, cancel_event=stop, on_event=after_cell)
    run_id = partial["run_id"]
    assert partial["status"] == "cancelled" and len(executed) == 1
    checkpoint, = load_case_checkpoints(run_id, options["db_path"])
    assert checkpoint["task_success"] is True
    with pytest.raises(ValueError, match="different frozen run"):
        qualification.run_experiment(**options, resume_run_id=run_id, num_ctx=2048)
    resumed = qualification.run_experiment(**options, resume_run_id=run_id)
    assert resumed["run_id"] == run_id and resumed["status"] == "completed"
    assert set(executed) == {"Q01-D1", "Q01-H1"} and len(executed) == 2
    assert all(row["task_success"] for row in resumed["cases"])
    assert any(row["events"] == checkpoint["events"] for row in resumed["cases"])
    assert get_run(run_id, options["db_path"]) == resumed
    assert json.loads((options["out_dir"] / f"{run_id}.json").read_text(encoding="utf-8")) == resumed


def test_frozen_thresholds_null_and_committed_scope_override():
    def observations(dev_fail=(), held_fail=(), *, seed=42, held_only=False):
        return [
            {"case_id": case.id, "strategy": "normal_context", "split": case.split, "trial": seed - 41,
             "task_success": case.capability_id not in (dev_fail if case.split == "dev" else held_fail)}
            for case in CASES if case.split != "diagnostic" and (not held_only or case.split == "held_out")
        ]

    status = lambda rows: qualification.compute_qualification_profile(rows)["qualification_status"]
    assert status(observations(dev_fail=("Q09",), held_fail=("Q02", "Q03"))) == "QUALIFIED"
    assert status(observations(dev_fail=("Q02",), held_fail=("Q02", "Q03"))) == "MARGINAL"
    assert status(observations(held_fail=("Q01", "Q05", "Q06"))) == "UNQUALIFIED"
    assert status(observations()[:-1]) is None
    observations_with_tamper = observations()[:2]
    observations_with_tamper[0]["validation"] = {"untouched_files_ok": False}
    assert status(observations_with_tamper) == "UNQUALIFIED"
    assert status(observations(held_fail=("Q02", "Q03"), held_only=True)
                  + observations(held_fail=("Q04",), held_only=True, seed=43)) == "QUALIFIED"


def test_late_model_response_is_never_committed(lab, monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(qualification, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def model(config, messages, *, tools):
        assert config.timeout_seconds == 150
        clock.now = 151.0
        return response(config, 'CALL edit_file {"path":"renewals.py","old_text":"today <","new_text":"today <="}')

    run = qualification.run_experiment(
        provider="openai_compatible", case_ids=["Q04-D1"], strategies=["normal_context"], persist=False,
        workspace_root=lab, model_fn=model,
    )
    row = run["cases"][0]
    assert row["missing_reason"] == "timeout" and row["task_success"] is None
    assert row["artifact_metrics"]["modified_files"] == []
    assert row["extra"]["budget"]["tool_executions"] == 0
