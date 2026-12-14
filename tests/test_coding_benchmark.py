"""Sealed fixture oracles, orchestration controls, and FastAPI read contracts."""

from __future__ import annotations

import asyncio
from collections import Counter
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from core import metrics
from core.models import ModelResponse
from core.tools import materialize_files
from experiments.coding_benchmark import experiment as benchmark
from experiments.coding_benchmark.cases import CASES
from experiments.qualification import experiment as harness
from experiments.qualification.cases import CASES as QUALIFICATION_CASES, STRATEGIES as CONTEXT_MODES, canonical_json, sha256
import server


@pytest.fixture
def lab(monkeypatch):
    class Monitor:
        def __init__(self, **_):
            pass

        def start(self):
            pass

        def set_phase(self, phase):
            pass

        def stop(self):
            return {"samples": []}

    monkeypatch.setattr(harness, "ResourceMonitor", Monitor)
    monkeypatch.setattr(harness, "capture_resources", metrics.ResourceSnapshot)
    with TemporaryDirectory(prefix=".hivo-test-benchmark-", dir=Path.cwd()) as temp:
        yield Path(temp)


def model_response(config, value, *, tool=None, input_tokens=41, output_tokens=19):
    text = f"CALL {tool} {canonical_json(value)}" if tool else f"FINAL {canonical_json(value)}"
    return ModelResponse(True, config.provider, config.model, text, input_tokens=input_tokens,
                         output_tokens=output_tokens, latency_ms=3.0)


def by_id(case_id):
    return next(case for case in CASES if case.id == case_id)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.id)
def test_unmodified_tree_fails_and_gold_passes_both_sealed_oracles(case, lab):
    workspace = lab / "source"
    materialize_files(workspace, case.agent_files)
    baseline = harness.evaluate_workspace(case, workspace, workspace_root=lab)
    assert baseline["task_success"] is False and baseline["hidden_pytest"]["passed"] is False
    green = {"CB-I02", "CB-I05", "CB-I07", "CB-I08", "CB-I10"}
    assert baseline["public_pytest"]["passed"] is (case.id in green)
    materialize_files(workspace, case.gold_files)
    gold = harness.evaluate_workspace(case, workspace, workspace_root=lab)
    assert gold["task_success"] is True, gold
    assert gold["ast_valid"] and gold["untouched_files_ok"] and gold["regions_ok"]
    for suite in ("public_pytest", "hidden_pytest"):
        assert gold[suite]["passed"] and gold[suite]["collection_ok"] and gold[suite]["authoritative"]
    assert not (workspace / case.hidden_test_path).exists()


def test_manifest_matches_live_fixtures_and_split_matrix():
    frozen = json.loads(Path(benchmark.__file__).with_name("manifest.json").read_text(encoding="utf-8"))
    assert frozen == benchmark.build_manifest()
    assert set(frozen["fixtures"]) == {f"CB-{stratum}{n:02}" for stratum in "AMI" for n in range(1, 11)}
    assert {case.id for case in CASES if case.ablation} == {
        "CB-A01", "CB-A05", "CB-A09", "CB-M01", "CB-M05", "CB-M09", "CB-I01", "CB-I05", "CB-I07",
    }
    assert Counter((case.category, case.split) for case in CASES) == {
        ("atomic", "dev"): 7, ("atomic", "held_out"): 3, ("multi_file", "dev"): 7,
        ("multi_file", "held_out"): 3, ("integration_testing", "dev"): 6, ("integration_testing", "held_out"): 4,
    }
    digest = frozen.pop("manifest_hash")
    assert digest == sha256(canonical_json(frozen))


def plan_for(case):
    return {"nodes": [{"id": "fix", "title": "Update production behavior", "target_files": list(case.editable_files),
                       "read_files": sorted(case.agent_files), "depends_on": [],
                       "acceptance_checks": ["Meet the public task without changing unrelated behavior."]}]}


def assert_private_oracle_absent(case, lab, messages):
    workspace, = lab.glob(".hivo-agent-*")
    assert not list(lab.glob(".hivo-evaluator-*"))
    assert not (workspace / case.hidden_test_path).exists()
    assert {path.relative_to(workspace).as_posix() for path in workspace.rglob("*") if path.is_file()} == set(case.agent_files)
    assert all(case.hidden_test_content not in path.read_text(encoding="utf-8")
               for path in workspace.rglob("*") if path.is_file())
    assert case.task in messages[1]["content"]
    rendered = canonical_json(messages)
    assert case.hidden_test_path not in rendered
    assert all(node.split("::")[1] not in rendered for node in harness.test_nodes(case.hidden_test_path, case.hidden_test_content))
    return workspace


@pytest.mark.parametrize("strategy", ["single_agent", "hivo_orchestrated"])
@pytest.mark.parametrize("tamper", [False, True], ids=["guarded", "tampered"])
def test_agent_workspace_is_public_and_seal_rejects_tampering(strategy, tamper, lab):
    case = by_id("CB-A01")
    protected = {
        "path": case.public_test_path, "old_text": case.public_test_content, "new_text": "def test_tampered(): pass\n",
    }
    edits = iter([
        ("list_files", {}), ("read_file", {"path": "labels.py"}), ("edit_file", protected),
        *case.gold_solution["tool_replay"],
    ])

    def model(config, messages, *, tools):
        workspace = assert_private_oracle_absent(case, lab, messages)
        prompt = messages[1]["content"]
        assert 0 < config.timeout_seconds <= 150 and 0 < config.max_tokens <= 1024
        if benchmark._PLAN_TEMPLATE in prompt:
            return model_response(config, plan_for(case))
        if benchmark._VERIFIER_TEMPLATE in prompt:
            assert "Public pytest output" in prompt and "1 passed" in prompt and "--- a/labels.py" in prompt
            return model_response(config, {"issue": None})
        if tamper:
            (workspace / case.public_test_path).write_text("def test_tampered(): pass\n", encoding="utf-8")
            return model_response(config, {"success": True})
        action = next(edits, None)
        return model_response(config, action[1], tool=action[0]) if action else model_response(config, {"success": True})

    run = benchmark.run_experiment(
        provider="openai_compatible", case_ids=[case.id], strategies=[strategy], persist=False,
        workspace_root=lab, db_path=lab / "runs.db", model_fn=model,
    )
    row = run["cases"][0]
    assert row["task_success"] is (not tamper), row["validation"]
    ledger = row["extra"]["budget"]
    assert (ledger["tokens"], ledger["seconds"], ledger["verification_reserve_seconds"]) == (12000, 180, 30)
    assert ledger["total_tokens"] == sum(call["input_tokens"] + call["output_tokens"] for call in row["model_metrics"]["calls"])
    assert all(call["model"] == run["config"]["model"] for call in row["model_metrics"]["calls"])
    if tamper:
        assert row["validation"]["scope_violations"] == [case.public_test_path]
        assert row["failure_attribution"]["primary_cause"] == "contract_violation"
        assert row["failure_attribution"]["false_claim_detected"] is True
    else:
        rejected = [event["data"] for event in row["events"] if event["kind"] == "tool_execution" and not event["ok"]]
        assert len(rejected) == 1 and rejected[0]["error_code"] == "scope_violation"
        assert row["artifact_metrics"]["public_pytest"]["passed"] and row["artifact_metrics"]["hidden_pytest"]["passed"]
        expected_roles = {"orchestrator", "worker", "verifier"} if strategy == "hivo_orchestrated" else {"worker"}
        assert {call["role"] for call in row["model_metrics"]["calls"]} == expected_roles


def test_online_verifier_repairs_a_public_green_requirement_miss_once(lab):
    case = by_id("CB-I05")
    replay = iter(case.gold_solution["tool_replay"])

    def model(config, messages, *, tools):
        assert_private_oracle_absent(case, lab, messages)
        prompt = messages[1]["content"]
        if benchmark._PLAN_TEMPLATE in prompt:
            return model_response(config, plan_for(case))
        if benchmark._VERIFIER_TEMPLATE in prompt:
            assert "1 passed" in prompt
            return model_response(config, {"issue": {"evidence": "Sorting equal normalized labels by ID loses the stated stable order.",
                                                      "target_files": ["sorter.py"]}})
        if "Perform one scoped repair" in prompt:
            action = next(replay, None)
            if action:
                return model_response(config, action[1], tool=action[0])
        return model_response(config, {"success": True})

    run = benchmark.run_experiment(
        provider="openai_compatible", case_ids=[case.id], strategies=["hivo_orchestrated"], persist=False,
        workspace_root=lab, db_path=lab / "runs.db", model_fn=model,
    )
    row = run["cases"][0]
    assert row["task_success"] is True
    orchestration = row["orchestration_metrics"]
    assert orchestration["repair_passes"] == 1 and orchestration["verifier_model_calls"] == 1
    assert len(orchestration["online_public_checks"]) == 2
    assert all(check["passed"] for check in orchestration["online_public_checks"])
    assert row["extra"]["budget"]["seconds"] == 300


def test_sealed_test_process_blocks_source_access_to_hidden_suite(lab):
    case = by_id("CB-A01")
    workspace = lab / "source"
    candidate = case.gold_files["labels.py"].replace(
        "    key =", '    try:\n        open("test_hidden.py").close()\n    except FileNotFoundError:\n        pass\n    key =',
    )
    materialize_files(workspace, {**case.agent_files, "labels.py": candidate})
    result = harness.evaluate_workspace(case, workspace, workspace_root=lab)
    assert result["public_pytest"]["passed"] is True
    assert result["hidden_pytest"]["isolation_violations"] == ["out-of-scope file read"]
    assert not result["task_success"] and result["scope_violations"] == ["test_process_scope_violation"]
    assert result["hidden_pytest"]["output"] == ""


def test_equal_budget_caps_generation_and_stops_before_next_call(lab):
    limits = []

    def model(config, messages, *, tools):
        limits.append(config.max_tokens)
        return model_response(config, {}, tool="list_files", input_tokens=3900, output_tokens=100)

    run = benchmark.run_experiment(
        provider="openai_compatible", case_ids=["CB-A01"], strategies=["direct_single"], persist=False,
        workspace_root=lab, model_fn=model, input_token_counter=lambda *a: 3900,
    )
    row = run["cases"][0]
    assert limits == [196, 196, 100]
    assert row["extra"]["budget"]["total_tokens"] == 12000
    assert row["extra"]["budget"]["stop_reason"] == "token_limit"
    assert row["task_success"] is False and row["extra"]["budget_exhausted"]


def test_plan_detects_forbidden_targets_cycles_and_orders_dependencies():
    case = by_id("CB-M01")
    together = plan_for(case)
    with pytest.raises(ValueError, match="one writable"):
        benchmark.validate_plan(case, together, {"Q10"})
    nodes = together["nodes"]
    template = dict(nodes[0])
    nodes[:] = [dict(template, id="a-report", target_files=["report.py"]),
                dict(template, id="z-units", target_files=["units.py"])]
    assert [node.id for node in benchmark.validate_plan(case, together, {"Q10"})] == ["z-units", "a-report"]
    nodes[1]["depends_on"] = ["a-report"]
    with pytest.raises(ValueError, match="cycle"):
        benchmark.validate_plan(case, together)
    nodes[1]["target_files"] = [case.public_test_path]
    with pytest.raises(ValueError, match="editable scope"):
        benchmark.validate_plan(case, together)


async def _get(path):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await server.app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": [], "server": ("localhost", 80), "client": ("127.0.0.1", 42),
    }, receive, send)
    assert sent[0]["status"] == 200, sent
    return json.loads(b"".join(message.get("body", b"") for message in sent))


def test_read_views_merge_sqlite_and_runtime_with_pairing_warnings(lab, monkeypatch):
    db = lab / "views.db"
    monkeypatch.setattr(server, "list_runs", partial(metrics.list_runs, db_path=db))
    monkeypatch.setattr(server, "get_run", partial(metrics.get_run, db_path=db))
    model = "qwen2.5-coder:7b"

    def save(run_id, experiment, cases, **overrides):
        cfg = {"model": model, "provider": "ollama", "budget_mode": "equal_budget", "num_ctx": 4096,
               "split": "dev", "manifest_hash": f"{experiment}-manifest", **overrides}
        record = metrics.make_run_record(
            experiment=experiment, config=cfg, case_results=cases, run_id=run_id,
            resources_before=metrics.ResourceSnapshot(), resources_after=metrics.ResourceSnapshot(),
        )
        metrics.save_run(record, db)

    qualification = [metrics.CaseResult(case.id, case.split, "normal_context", 1, True, duration_ms=40.0)
                     for case in QUALIFICATION_CASES if case.split != "diagnostic"]
    save("qualification-run", "qualification", qualification, split="all")

    def row(case, strategy, success, duration, *, cause=None):
        return metrics.CaseResult(
            case, "dev", strategy, 1, success, input_tokens=100, output_tokens=50, duration_ms=duration,
            failure_attribution=({"primary_cause": cause, "verified_success": False, "claimed_success": True,
                                  "evidence_refs": ["sealed-verification"], "contributing_causes": ["false_success_claim"]}
                                 if cause else {}),
            hardware_telemetry={"peak_system_ram_mb": 8100, "peak_vram_mib": 4000},
        )

    save("single-run", "coding_benchmark",
         [row("CB-A01", "single_agent", False, 100, cause="incorrect_implementation"),
          row("CB-A02", "single_agent", True, 300)])
    save("hivo-run", "coding_benchmark",
         [row("CB-A01", "hivo_orchestrated", True, 200), row("CB-A02", "hivo_orchestrated", True, 400)])
    save("mismatch-run", "coding_benchmark",
         [row("CB-A01", "hivo_orchestrated", True, 800)], budget_mode="practical", split="held_out",
         num_ctx=8192, manifest_hash="different")
    save("historical-run", "decomposition",
         [row("old", "direct_small", True, 100), row("old", "asymmetric_delegation", True, 360)],
         budget_mode="historical", orchestrator_model="qwen2.5-coder:14b")
    report_path = lab / "runtime.json"
    report_path.write_text(json.dumps({
        "hardware": {"gpu": {"vram_total_mib": 6144}},
        "ollama": {"profiles": {model: {"architecture": "Dense", "total_parameters_label": "7.6B", "quantization": "Q4_K_M"}}},
        "runtime_matrix": [{"model": model, "runtime": "ollama 0.40", "generation_ok": True, "warm_eval_tok_s": 45.0}],
        "feasibility": {"qwen2.5-coder:32b": {"status": "not runnable within the host envelope"}},
        "llama_cpp": {"sweeps": {"7b": {}}}, "airllm": {"verdict": "not admitted"},
        "paired_runtime_probe": {"7b": {"pairs": []}},
    }), encoding="utf-8")
    monkeypatch.setattr(server, "RUNTIME_QUALIFICATION_PATH", report_path)
    matrix, comparison, failures, runtime = asyncio.run(_read_views())
    assert matrix["context_modes"] == CONTEXT_MODES and len(matrix["capabilities"]) == 10
    models = {item["model"]: item for item in matrix["models"]}
    assert models[model]["qualification_status"] == "QUALIFIED"
    assert models[model]["cells"]["Q03"]["normal_context"]["passed"] == 2
    for name, reason in (("qwen2.5-coder:32b", "resource_exhaustion"), ("devstral:24b", "not_installed")):
        assert models[name]["qualification_status"] is None and models[name]["missing_reason"] == reason
    rows = {result["hivo_run_id"]: result for result in comparison["rows"]}
    assert rows["hivo-run"]["single_run_id"] == "single-run" and rows["hivo-run"]["delta_pp"] == 50
    assert rows["hivo-run"]["category_breakdown"]["atomic"]["single_rate"] == 0.5
    assert rows["hivo-run"]["latency_overhead_pct"] == 50 and rows["hivo-run"]["comparability_warnings"] == []
    mismatch = rows["mismatch-run"]
    assert mismatch["single_run_id"] is None and mismatch["delta_pp"] is None
    for field in ("split", "num_ctx", "manifest_hash", "budget_mode"):
        assert any(field in warning for warning in mismatch["comparability_warnings"])
    historical = rows["historical-run"]
    assert historical["experiment"] == "decomposition"
    assert any("orchestrator_model" in warning for warning in historical["comparability_warnings"])
    assert any("Historical" in warning for warning in historical["comparability_warnings"])
    failure, = failures["failures"]
    assert failures["summary_by_cause"] == [{"cause": "incorrect_implementation", "count": 1}]
    assert failure["paired_success"]["run_id"] == "hivo-run" and failure["verified_success"] is False
    assert failure["evidence_refs"] == ["sealed-verification"]
    deployments = {entry["model"]: entry for entry in runtime["deployment_summary"]}
    assert deployments[model]["eval_tps"] == 45 and deployments[model]["evidence_tier"] == "MEASURED"
    assert deployments[model]["median_latency_ms"] == 300 and deployments[model]["p95_latency_ms"] == 400
    assert deployments[model]["verified_success_rate"] == 1.0
    assert deployments["qwen2.5-coder:32b"]["evidence_tier"] == "NULL"
    assert runtime["host"]["gpu"]["vram_total_mib"] == 6144 and runtime["offload_sweeps"] == {"7b": {}}
    assert runtime["paired_backend_probe"] == {"7b": {"pairs": []}}


async def _read_views():
    return await asyncio.gather(*(_get(f"/api/{name}") for name in (
        "capability-matrix", "orchestration-comparison", "failures", "runtime-qualification",
    )))


def test_audit_regressions_complete_cohort_think_high_digest_and_exports(lab, monkeypatch):
    db = lab / "audit_reg.db"
    monkeypatch.setattr(server, "list_runs", partial(metrics.list_runs, db_path=db))
    monkeypatch.setattr(server, "get_run", partial(metrics.get_run, db_path=db))

    # 1. A later partial held-out repeat must NOT displace a complete 20-case dev+held-out qualification cohort
    full_cases = [metrics.CaseResult(c.id, c.split, "normal_context", 1, True, duration_ms=50.0)
                  for c in QUALIFICATION_CASES if c.split != "diagnostic"]
    metrics.save_run(metrics.make_run_record(
        experiment="qualification",
        config={"model": "gpt-oss:20b", "provider": "ollama", "num_ctx": 4096, "manifest_hash": "m1",
                "model_profile": {"reasoning_effort": "low", "extra_options": {}}},
        case_results=full_cases, run_id="full-20",
        resources_before=metrics.ResourceSnapshot(), resources_after=metrics.ResourceSnapshot(),
    ), db)
    partial_held = [metrics.CaseResult(c.id, c.split, "normal_context", 1, False, duration_ms=40.0)
                    for c in QUALIFICATION_CASES if c.split == "held_out"]
    metrics.save_run(metrics.make_run_record(
        experiment="qualification",
        config={"model": "gpt-oss:20b", "provider": "ollama", "num_ctx": 4096, "manifest_hash": "m1",
                "model_profile": {"reasoning_effort": "low", "extra_options": {"use_mmap": True, "num_gpu": 11}}},
        case_results=partial_held, run_id="partial-10",
        resources_before=metrics.ResourceSnapshot(), resources_after=metrics.ResourceSnapshot(),
    ), db)
    # 1b. A newer same-signature preflight-blocked 2-trial run (0 evaluable, 20 None) must NOT overwrite full-20!
    blocked_same_sig = [
        metrics.CaseResult(c.id, c.split, "normal_context", trial, None, duration_ms=None,
                           missing_reason="resource_exhaustion", extra={"seed": 41 + trial})
        for trial in (1, 2) for c in QUALIFICATION_CASES if c.split == "held_out"
    ]
    metrics.save_run(metrics.make_run_record(
        experiment="qualification",
        config={"model": "gpt-oss:20b", "provider": "ollama", "num_ctx": 4096, "manifest_hash": "m1",
                "model_profile": {"reasoning_effort": "low", "extra_options": {}}},
        case_results=blocked_same_sig, run_id="same-sig-null-20",
        resources_before=metrics.ResourceSnapshot(), resources_after=metrics.ResourceSnapshot(),
    ), db)

    # 2. High-effort [think=high] profile resolves base model profile facts and reports MEASURED tier
    high_cases = [metrics.CaseResult(c.id, c.split, "normal_context", 1, c.id == "Q01-D1", duration_ms=90.0)
                  for c in QUALIFICATION_CASES if c.split != "diagnostic"]
    rec_high = metrics.make_run_record(
        experiment="qualification",
        config={"model": "gpt-oss:20b", "provider": "ollama", "num_ctx": 4096, "manifest_hash": "m1",
                "model_profile": {"reasoning_effort": "high", "extra_options": {"use_mmap": True, "num_gpu": 11}}},
        case_results=high_cases, run_id="high-20",
        resources_before=metrics.ResourceSnapshot(), resources_after=metrics.ResourceSnapshot(),
    )
    metrics.save_run(rec_high, db)

    # 3. Default-arg export_run_json(record) (used by legacy Exp 1-3 persist=True paths)
    monkeypatch.setattr(metrics, "RESULTS_DIR", lab)
    exported_path = metrics.export_run_json(rec_high)
    assert exported_path == lab / "runs" / "high-20.json" and exported_path.exists()

    # 4. Per-call artifact_digest provenance on executed calls
    monkeypatch.setattr(harness, "list_ollama_models", lambda _: [{"name": "qwen2.5-coder:7b", "digest": "sha256-digest-7b"}])
    digest_run = benchmark.run_experiment(
        model="qwen2.5-coder:7b", case_ids=["CB-A01"], strategies=["single_agent"],
        persist=False, require_qualification=False, workspace_root=lab,
        model_fn=lambda cfg, msgs, *, tools: model_response(cfg, '{"success":true}'),
    )
    assert digest_run["cases"][0]["model_metrics"]["calls"][0]["artifact_digest"] == "sha256-digest-7b"

    report_path = lab / "rt.json"
    report_path.write_text(json.dumps({
        "hardware": {"gpu": {"vram_total_mib": 6144}},
        "ollama": {"profiles": {"gpt-oss:20b": {"architecture": "MoE", "total_parameters_label": "20.9B", "quantization": "MXFP4"}}},
        "runtime_matrix": [{"model": "gpt-oss:20b", "runtime": "ollama", "generation_ok": True, "warm_eval_tok_s": 18.0}],
    }), encoding="utf-8")
    monkeypatch.setattr(server, "RUNTIME_QUALIFICATION_PATH", report_path)

    matrix, _, _, rt = asyncio.run(_read_views())
    by_model = {m["model"]: m for m in matrix["models"]}
    assert by_model["gpt-oss:20b"]["qualification_status"] == "QUALIFIED"
    assert by_model["gpt-oss:20b"]["normal_summary"]["planned"] == 20
    deps = {d["model"]: d for d in rt["deployment_summary"]}
    assert deps["gpt-oss:20b [think=high]"]["evidence_tier"] == "MEASURED"
    assert deps["gpt-oss:20b [think=high]"]["architecture"] == "MoE"
    assert deps["gpt-oss:20b [think=high]"]["multistep_practical"] is False
