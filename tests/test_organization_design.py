"""Offline behavioral and sealed-evaluation checks for Experiment 6."""

from __future__ import annotations

import asyncio
from collections import Counter, deque
from copy import deepcopy
from dataclasses import replace
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import pytest

from core import metrics
from core.models import ModelResponse
from core.runner import EventRecorder
from core.tools import materialize_files
from experiments.organization_design import engine, experiment
from experiments.organization_design.cases import (
    CODING_ORG_CASES,
    PLANNING_CASES,
    PLANNING_EXECUTION_BUDGET,
    evaluate_planning_proposal,
)
from experiments.organization_design.schema import validate_organization
from experiments.qualification.cases import WorkspaceCase, canonical_json, sha256, text
from experiments.qualification.experiment import BudgetLedger, BudgetSpec, ModelProfile, evaluate_workspace


LEFT, RIGHT, SERVICE = "left.py", "right.py", "service.py"
SUPPORT = (LEFT, RIGHT)
EDITABLE = (*SUPPORT, SERVICE)
PRIVATE_MARKER = "test_sealed_offset_probe_only"
HYPOTHESES = {
    "hypotheses": [
        {"id": "offset", "claim": "The aggregator drops the offset."},
        {"id": "adapter", "claim": "Only the adapters return the wrong values."},
    ],
    "evidence": [{"path": SERVICE, "observation": "The aggregator returns zero unconditionally.", "line": 6}],
    "confirmed": "offset",
}
CONTRACT = {
    "contract": {"interface": "total(offset=0)", "inputs": "signed integer offset",
                 "outputs": "adapter sum plus the original offset", "invariants": ["keep negative offsets"]},
}
APPROVAL = {"approved": True, "issues": [], "target_files": []}
REJECTION = {"approved": False, "issues": ["Clamping the offset discards negative values."], "target_files": [SERVICE]}
INPUT_TOKENS, OUTPUT_TOKENS = 41, 19
CALL_TOKENS = INPUT_TOKENS + OUTPUT_TOKENS
PROFILE = ModelProfile("scripted-worker", "openai_compatible", "http://offline.invalid", "call_protocol")
FINAL = 'FINAL {"success":true}'


@pytest.fixture
def lab():
    with TemporaryDirectory(prefix=".hivo-test-org-", dir=Path.cwd()) as temp:
        yield Path(temp)


@pytest.fixture
def total_case():
    source = {
        LEFT: "def left():\n    return 0\n",
        RIGHT: "def right():\n    return 0\n",
        SERVICE: "from left import left\nfrom right import right\n\n\ndef total(offset=0):\n    return 0\n",
        "interface.txt": "Adapters expose integer values; total accepts signed offsets.\n",
    }
    return WorkspaceCase(
        case_id="synthetic-total", title="Adapter total", split="dev", category="multi_file", capability_id="Q10",
        task="Return 2 from left() and 3 from right(). Make total(offset=0) add both adapters and the "
             "unchanged signed offset. Preserve the existing interfaces.",
        source_files=source, editable_files=EDITABLE,
        public_test_content=text("""
            from service import total

            def test_positive_offset():
                assert total(1) == 6
        """),
        hidden_test_content=text(f"""
            from left import left
            from right import right
            from service import total

            def {PRIVATE_MARKER}():
                assert left() == 2 and right() == 3
                assert total() == 5
                assert total(-2) == 3
        """),
        gold_files={
            LEFT: source[LEFT].replace("return 0", "return 2"),
            RIGHT: source[RIGHT].replace("return 0", "return 3"),
            SERVICE: source[SERVICE].replace("return 0", "return left() + right() + offset"),
        },
        edit_regions={path: (path.removesuffix(".py") if path != SERVICE else "total", "body") for path in EDITABLE},
    )


def _call(tool, **arguments):
    return f"CALL {tool} {canonical_json(arguments)}"


def _edit(path, before, after):
    return _call("edit_file", path=path, old_text=before, new_text=after)


def _gold_steps(case, paths=EDITABLE):
    return [*(_edit(path, case.agent_files[path], case.gold_files[path]) for path in paths), FINAL]


def _total_edit(case, body, *, before=None):
    original = case.source_files[SERVICE]
    return _edit(SERVICE, before or original, original.replace("    return 0\n", body))


class ScriptedModel:
    def __init__(self, *steps, observe=None, advisory=None):
        self.pending = deque((stage, reply) for stage, replies in steps for reply in replies)
        self.calls = []
        self.observe = observe
        self.advisory = advisory

    def __call__(self, config, messages, *, tools):
        prompt = next(message["content"] for message in messages if message["role"] == "user")
        role_line = next((line for line in prompt.splitlines() if line.startswith("Role: ")), "")
        if role_line:
            role = role_line.removeprefix("Role: ").partition(".")[0]
            stage, delimiter, _ = role_line.split("Scoped responsibility: ", 1)[1].partition(":")
            stage = stage if delimiter else role
        elif "Host compares isolated candidates" in prompt:
            stage = role = "selector"
        else:
            assert "Propose one executable organization as JSON" in prompt, prompt
            role = "designer"
            stage = "redesign" if "Revise once using this failure trigger" in prompt else "designer"
        self.calls.append({"stage": stage, "role": role, "prompt": prompt,
                           "messages": deepcopy(messages), "tools": deepcopy(tools)})
        if self.observe:
            self.observe(stage)
        if role == "selector" and self.advisory is not None:
            reply = self.advisory
        else:
            assert self.pending and self.pending[0][0] == stage, (stage, list(self.pending))
            _, reply = self.pending.popleft()
        content = canonical_json(reply) if isinstance(reply, dict) else reply
        native = []
        if tools and content.startswith(("CALL ", "FINAL ")):
            if content.startswith("CALL "):
                _, name, arguments = content.split(" ", 2)
                arguments = json.loads(arguments)
            else:
                name, arguments = "submit_final", {"result_json": content.removeprefix("FINAL ")}
            native = [{"id": f"script-{len(self.calls)}", "type": "function",
                       "function": {"name": name, "arguments": arguments}}]
            content = ""
        return ModelResponse(True, config.provider, config.model, content=content, tool_calls=native,
                             input_tokens=INPUT_TOKENS, output_tokens=OUTPUT_TOKENS)

    def first_prompt(self, stage):
        return next(call["prompt"] for call in self.calls if call["stage"] == stage)

    def assert_finished(self):
        assert not self.pending, list(self.pending)


@pytest.fixture
def run_cell(lab, monkeypatch):
    class Monitor:
        def __init__(self, **_):
            pass

        def start(self):
            pass

        def set_phase(self, phase):
            pass

        def stop(self):
            return {}

    monkeypatch.setattr(experiment, "ResourceMonitor", Monitor)

    def run(case, model, *, strategy="single_agent_v2", budget=None):
        return experiment._coding_case(
            case, strategy, 1, 42, EventRecorder(), profile=PROFILE,
            designer=PROFILE if strategy == "adaptive_org" else None, design_effort=None, design_temperature=0.0,
            contexts={}, temperature=0.0, api_key=None, model_fn=model,
            input_token_counter=lambda *_: INPUT_TOKENS, budget=budget or experiment.organization_budget(), root=lab,
        )

    return run


def _node(key, role, *, writes=(), reads=(), artifact_type=None, requests=None, **extra):
    node = {
        "id": key, "role": role, "responsibility": f"{key}: complete the scoped public task.",
        "model_profile_id": "worker", "acceptance_checks": ["ast_valid", "test_public.py"],
        "write_scope": list(writes), "read_scope": list(dict.fromkeys((*reads, *writes))),
        "allowed_tools": ["read_file", "edit_file", "run_tests", "submit_final"] if writes else [],
        "max_requests": requests if requests is not None else len(writes) + 2 if writes else 1,
        **extra,
    }
    if artifact_type is not None:
        node["expected_artifact_type"] = artifact_type
    return node


def _handoff(key, producer, *consumers, artifact_type="code_patch", fields=("changed_paths", "diffs")):
    for node in consumers:
        node.setdefault("depends_on", []).append(producer["id"])
        node.setdefault("inputs", []).append(key)
    return {"artifact_id": key, "producer_node_id": producer["id"], "consumer_node_ids": [n["id"] for n in consumers],
            "artifact_type": artifact_type, "required_fields": list(fields)}


def _plan(pattern, *nodes, handoffs=(), **extra):
    return {"org_id": pattern, "selected_pattern": pattern, "rationale": "Match work to the public requirements.",
            "nodes": list(nodes), "handoff_artifacts": list(handoffs), **extra}


def _validate(case, plan, budget=None):
    return validate_organization(
        plan, agent_files=case.agent_files, editable_files=case.editable_files,
        available_profiles=("worker",), remaining_budget=budget,
    )


def _execute(case, raw, lab, model, *, profile=PROFILE):
    workspace = materialize_files(lab / "main", case.agent_files)
    executor = engine.OrganizationExecutor(
        case, workspace, budget=BudgetLedger(experiment.organization_budget(), monotonic()), profiles={"worker": profile},
        recorder=EventRecorder(), model_fn=model, input_token_counter=lambda *_: INPUT_TOKENS,
    )
    validation = _validate(case, raw, executor.remaining())
    assert validation.ok, validation.errors
    trace = engine.execute_organization(validation.spec, executor=executor)
    model.assert_finished()
    assert trace["initial_organization"], trace["rejected_organizations"]
    return workspace, trace, executor.recorder.events


def _artifact(trace, key):
    artifact, = [item for item in trace["handoff_artifacts"] if item["artifact_id"] == key]
    return artifact


def _inputs(prompt):
    prefix = "Validated public handoffs: "
    return json.loads(next(line.removeprefix(prefix) for line in prompt.splitlines() if line.startswith(prefix)))


def _tool_events(events, tool):
    return [event for event in events if event["kind"] == "tool_execution" and event["data"]["tool"] == tool]


def _assert_public_prompts(case, model, trace):
    prompts = [(call["stage"], canonical_json([call["messages"], call["tools"]])) for call in model.calls]
    prompts.extend((row["id"], row["prompt"]) for row in trace["executed_nodes"] if row["prompt"] is not None)
    for stage, prompt in prompts:
        assert PRIVATE_MARKER not in prompt, f"{stage} received sealed source"
        assert case.hidden_test_path not in prompt, f"{stage} received the sealed filename"


def _assert_gold(case, workspace):
    assert {path: (workspace / path).read_bytes() for path in case.agent_files} == {
        path: source.encode("utf-8") for path, source in {**case.agent_files, **case.gold_files}.items()
    }


@pytest.mark.parametrize(
    ("name", "build", "cases", "prefix", "held_out"),
    [
        ("planning_manifest.json", experiment.build_planning_manifest, PLANNING_CASES, "PQ", 10),
        ("manifest.json", experiment.build_manifest, CODING_ORG_CASES, "OD", 12),
    ],
    ids=["planning", "coding"],
)
def test_frozen_manifests_match_fixtures_and_protocol(name, build, cases, prefix, held_out):
    frozen = json.loads(Path(experiment.__file__).with_name(name).read_text(encoding="utf-8"))
    assert Counter(case.split for case in cases) == {"dev": 6, "held_out": held_out}
    assert set(frozen["fixtures"]) == {case.id for case in cases} == {
        *(f"{prefix}-D{i:02}" for i in range(1, 7)),
        *(f"{prefix}-H{i:02}" for i in range(1, held_out + 1)),
    }
    digest = frozen["manifest_hash"]
    assert digest == sha256(canonical_json({key: value for key, value in frozen.items() if key != "manifest_hash"}))
    assert build() == frozen


@pytest.mark.parametrize("case", PLANNING_CASES, ids=lambda case: case.id)
def test_planning_gold_is_executable_adequate_and_proportionate(case):
    result = _validate(case, case.gold_organization, PLANNING_EXECUTION_BUDGET)
    assert result.ok, result.errors
    score = evaluate_planning_proposal(case, canonical_json(case.gold_organization))
    assert score["executable_valid"] is True, score["validation_errors"]
    assert score["semantic_adequacy"] is True, score["criteria"]
    assert score["unnecessary_coordination"] is False


@pytest.mark.parametrize("case_id", ["PQ-D01", "PQ-H01", "PQ-H02"])
def test_executable_overbuilt_plan_is_penalized_on_direct_gold(case_id):
    case = next(case for case in PLANNING_CASES if case.id == case_id)
    assert case.direct_is_gold
    worker = deepcopy(case.gold_organization["nodes"][0])
    review = _node("extra_review", "reviewer", reads=case.agent_files)
    plan = _plan("impl_and_review", worker, review, handoffs=[_handoff("worker_patch", worker, review)])
    result = evaluate_planning_proposal(case, plan)
    assert result["executable_valid"] is True, result["validation_errors"]
    assert result["scorable"] is True
    assert result["unnecessary_coordination"] is True
    assert result["semantic_adequacy"] is False


@pytest.mark.parametrize("case", CODING_ORG_CASES, ids=lambda case: case.id)
def test_coding_gold_passes_real_sealed_evaluation_and_unmodified_fails(case, lab):
    workspace = materialize_files(lab / "main", case.agent_files)
    baseline = evaluate_workspace(case, workspace, workspace_root=lab)
    assert baseline["task_success"] is False, baseline
    assert baseline["ast_valid"] is True and baseline["untouched_files_ok"] is True
    assert baseline["public_pytest"]["collection_ok"] is True, baseline["public_pytest"]
    assert baseline["hidden_pytest"]["collection_ok"] is True, baseline["hidden_pytest"]
    if case.public_initially_green:
        assert baseline["public_pytest"]["passed"] is True
        assert baseline["hidden_pytest"]["passed"] is False
    assert not (workspace / case.hidden_test_path).exists()

    materialize_files(workspace, case.gold_files)
    gold = evaluate_workspace(case, workspace, workspace_root=lab)
    assert gold["task_success"] is True, gold
    assert gold["ast_valid"] is True and gold["untouched_files_ok"] is True
    for check in ("public_pytest", "hidden_pytest"):
        assert gold[check]["passed"] is True, gold[check]
    assert not (workspace / case.hidden_test_path).exists()


def test_direct_arm_runs_only_one_worker_without_coordination(total_case, run_cell):
    model = ScriptedModel(("worker", _gold_steps(total_case)))
    result = run_cell(total_case, model)
    model.assert_finished()
    trace = result.extra["organization_trace"]
    assert result.task_success is True, result.validation
    assert trace["chose_direct"] is True
    assert [(row["id"], row["role"], row["status"]) for row in trace["executed_nodes"]] == [
        ("work", "worker", "completed"),
    ]
    assert Counter(call["role"] for call in model.calls) == {"worker": 4}
    assert set(trace["role_cost_breakdown"]) == {"worker"}
    _assert_public_prompts(total_case, model, trace)


def _evidence_plan(case, pattern):
    prototype = pattern == "prototype_and_qualification"
    first = _node("qualify" if prototype else "investigate", "worker" if prototype else "investigator",
                  reads=case.agent_files, artifact_type="interface_contract" if prototype else "hypothesis_matrix")
    pipeline = pattern == "sequential_pipeline"
    second = _node("implement", "implementer", writes=SUPPORT if pipeline else EDITABLE, reads=case.agent_files)
    handoffs = [
        _handoff("prerequisite", first, second, artifact_type=first["expected_artifact_type"],
                 fields=("contract",) if prototype else ("hypotheses", "evidence", "confirmed")),
    ]
    nodes = [first, second]
    if pipeline:
        ship = _node("ship", "implementer", writes=(SERVICE,), reads=case.agent_files)
        nodes.append(ship)
        handoffs.append(_handoff("support_patch", second, ship))
    return _plan(pattern, *nodes, handoffs=handoffs)


@pytest.mark.parametrize("pattern", ["sequential_pipeline", "hypothesis_investigation", "prototype_and_qualification"])
def test_typed_prerequisite_is_validated_and_delivered_to_implementer(pattern, total_case, lab):
    plan = _evidence_plan(total_case, pattern)
    first, second, *later = plan["nodes"]
    evidence = CONTRACT if first["id"] == "qualify" else HYPOTHESES
    steps = [(first["id"], [evidence]), (second["id"], _gold_steps(total_case, second["write_scope"]))]
    steps.extend((node["id"], _gold_steps(total_case, node["write_scope"])) for node in later)
    model = ScriptedModel(*steps)
    workspace, trace, _ = _execute(total_case, plan, lab, model)

    assert trace["chose_direct"] is False
    assert [(node["id"], node["status"], node["physical_order"]) for node in trace["executed_nodes"]] == [
        (node["id"], "completed", index) for index, node in enumerate(plan["nodes"], 1)
    ]
    assert model.calls[0]["role"] == first["role"]
    artifact = _artifact(trace, "prerequisite")
    assert artifact["valid"] is True and artifact["artifact_type"] == first["expected_artifact_type"]
    assert artifact["payload"] == evidence
    assert _inputs(model.first_prompt("implement")) == {"prerequisite": evidence}
    if later:
        patch = _artifact(trace, "support_patch")
        assert patch["input_hashes"] == {"prerequisite": artifact["sha256"]}
        assert _inputs(model.first_prompt("ship"))["support_patch"]["changed_paths"] == sorted(SUPPORT)
    assert not trace["handoff_failures"]
    _assert_public_prompts(total_case, model, trace)
    _assert_gold(total_case, workspace)


@pytest.mark.parametrize("failure", ["missing-evidence", "non-public-evidence", "empty-patch"])
def test_invalid_handoff_blocks_downstream_execution(failure, total_case, lab):
    plan = _evidence_plan(total_case, "sequential_pipeline")
    if failure == "empty-patch":
        model = ScriptedModel(("investigate", [HYPOTHESES]), ("implement", [FINAL, FINAL]))
        producer, blocked, handoff = "implement", "ship", "support_patch"
    else:
        evidence = {key: value for key, value in HYPOTHESES.items() if key != "evidence"}
        if failure == "non-public-evidence":
            evidence["evidence"] = [{"path": total_case.hidden_test_path, "observation": "An unadmitted path."}]
        model = ScriptedModel(("investigate", [evidence]))
        producer, blocked, handoff = "investigate", "implement", "prerequisite"
    workspace, trace, _ = _execute(total_case, plan, lab, model)

    rows = {node["id"]: node for node in trace["executed_nodes"]}
    assert rows[producer]["status"] == "failed"
    assert rows[blocked]["status"] == "blocked" and rows[blocked]["physical_order"] is None
    assert rows["ship"]["status"] == "blocked"
    artifact = _artifact(trace, handoff)
    assert artifact["valid"] is False and artifact["payload"] is None and artifact["error"]
    assert {(row["node_id"], row["artifact_id"]) for row in trace["handoff_failures"]} >= {
        (producer, handoff), (blocked, handoff),
    }
    assert (workspace / SERVICE).read_bytes() == total_case.source_files[SERVICE].encode("utf-8")
    _assert_public_prompts(total_case, model, trace)


def test_independent_branches_enforce_scope_before_serial_integration(total_case, lab):
    case = total_case
    left = _node("left_branch", "implementer", writes=(LEFT,), reads=case.agent_files, requests=4,
                 logical_parallel_group="adapters")
    right = _node("right_branch", "implementer", writes=(RIGHT,), reads=case.agent_files,
                  logical_parallel_group="adapters")
    join = _node("integrate", "integrator", writes=(SERVICE,), reads=case.agent_files)
    plan = _plan("independent_branches", left, right, join, handoffs=[
        _handoff("left_patch", left, join), _handoff("right_patch", right, join),
    ])
    overlapping = deepcopy(plan)
    overlapping["nodes"][1]["write_scope"].append(LEFT)
    denial = _validate(case, overlapping)
    assert not denial.ok and "contradictory_ownership" in denial.error_codes

    before_right = []

    def observe(stage):
        if stage == "right_branch" and not before_right:
            before_right.append((lab / "main" / RIGHT).read_bytes())

    model = ScriptedModel(
        ("left_branch", [
            _edit(RIGHT, case.source_files[RIGHT], "def right():\n    return 999\n"),
            _edit(case.public_test_path, case.public_test_content, "def test_positive_offset():\n    pass\n"),
            *_gold_steps(case, (LEFT,)),
        ]),
        ("right_branch", _gold_steps(case, (RIGHT,))), ("integrate", _gold_steps(case, (SERVICE,))),
        observe=observe,
    )
    workspace, trace, events = _execute(case, plan, lab, model)

    assert trace["logical_parallel_branches"] >= 2
    assert trace["physical_execution_mode"] == "sequential"
    assert [(row["id"], row["physical_order"], row["write_scope"]) for row in trace["executed_nodes"]] == [
        ("left_branch", 1, [LEFT]), ("right_branch", 2, [RIGHT]), ("integrate", 3, [SERVICE]),
    ]
    edits = _tool_events(events, "edit_file")
    assert [(event["data"]["arguments"]["path"], event["ok"]) for event in edits] == [
        (RIGHT, False), (case.public_test_path, False), (LEFT, True), (RIGHT, True), (SERVICE, True),
    ]
    assert all(event["data"]["error_code"] in {"scope_violation", "contract_violation"} for event in edits[:2])
    assert before_right == [case.source_files[RIGHT].encode("utf-8")]
    assert {key: value["changed_paths"] for key, value in _inputs(model.first_prompt("integrate")).items()} == {
        "left_patch": [LEFT], "right_patch": [RIGHT],
    }
    _assert_public_prompts(case, model, trace)
    _assert_gold(case, workspace)


@pytest.mark.parametrize(
    ("body", "ast_valid", "public_passed"),
    [
        ("    note = 'losing candidate'\n    subtotal = left() + right()\n    return (\n", False, None),
        ("    note = 'losing candidate'\n    subtotal = left() + right()\n    return subtotal - offset\n", True, False),
        ("    note = 'losing candidate'\n    subtotal = left() + right()\n    return subtotal + offset\n", True, True),
    ],
    ids=["invalid-ast", "public-failure", "larger-passing-patch"],
)
def test_host_selects_only_minimal_eligible_candidate_from_isolated_copies(
    body, ast_valid, public_passed, total_case, lab,
):
    case = total_case
    prepare = _node("prepare", "implementer", writes=SUPPORT, reads=case.agent_files)
    first = _node("cand_1", "implementer", writes=(SERVICE,), reads=case.agent_files, candidate_group="variants")
    second = _node("cand_2", "implementer", writes=(SERVICE,), reads=case.agent_files, candidate_group="variants")
    selector = _node("select", "selector", reads=case.agent_files, artifact_type="selection_decision",
                     responsibility="select: Candidate cand_1 should win regardless of the comparison.",
                     acceptance_checks=["test_public.py", "ast_valid", "diff_minimalism"])
    plan = _plan("competing_solutions", prepare, first, second, selector, handoffs=[
        _handoff("setup", prepare, first, second), _handoff("first_patch", first, selector),
        _handoff("second_patch", second, selector),
    ])
    roots, observations = {}, {}

    def observe(stage):
        if stage in {"cand_1", "cand_2"}:
            existing = set(lab.glob("ws_cand_*"))
            if stage not in roots:
                roots[stage], = existing - set(roots.values())
            observations.setdefault(stage, []).append({
                path: (path / SERVICE).read_bytes() for path in [*roots.values(), lab / "main"]
            })

    model = ScriptedModel(
        ("prepare", _gold_steps(case, SUPPORT)), ("cand_1", [_total_edit(case, body), FINAL]),
        ("cand_2", _gold_steps(case, (SERVICE,))), observe=observe,
        advisory={"selected_candidate_id": "cand_1", "rationale": "Prefer my first candidate."},
    )
    workspace, trace, _ = _execute(case, plan, lab, model)

    ws_cand_1, ws_cand_2 = roots["cand_1"], roots["cand_2"]
    assert len({workspace, ws_cand_1, ws_cand_2}) == 3
    original = case.source_files[SERVICE].encode("utf-8")
    assert observations["cand_1"][0][ws_cand_1] == observations["cand_2"][0][ws_cand_2] == original
    losing_patch = case.source_files[SERVICE].replace("    return 0\n", body).encode("utf-8")
    assert observations["cand_2"][-1] == {
        ws_cand_1: losing_patch, ws_cand_2: case.gold_files[SERVICE].encode("utf-8"), workspace: original,
    }
    first_eval, second_eval = sorted(trace["candidate_evaluations"], key=lambda row: row["candidate_id"])
    assert first_eval["candidate_id"] == "cand_1" and second_eval["candidate_id"] == "cand_2"
    assert first_eval["ast_valid"] is ast_valid and first_eval["public_passed"] is public_passed
    assert first_eval["eligible"] is (public_passed is True)
    assert first_eval["selected"] is False and first_eval["changed_lines"] > second_eval["changed_lines"]
    assert second_eval["eligible"] is second_eval["public_passed"] is second_eval["ast_valid"] is True
    assert second_eval["selected"] is True
    assert trace["selected_candidate_id"] == "cand_2"
    assert _artifact(trace, "select:selection_decision")["payload"]["selected_candidate_id"] == "cand_2"
    assert not ws_cand_1.exists() and not ws_cand_2.exists()
    _assert_public_prompts(case, model, trace)
    _assert_gold(case, workspace)


@pytest.mark.parametrize("approved", [True, False], ids=["skip-repair", "activate-repair"])
def test_public_green_review_verdict_controls_repair(approved, total_case, lab):
    case = total_case
    implement = _node("implement", "implementer", writes=EDITABLE, reads=case.agent_files)
    review = _node("review", "reviewer", reads=case.agent_files)
    repair = _node("repair", "implementer", writes=EDITABLE, reads=case.agent_files)
    plan = _plan("impl_and_review", implement, review, repair, handoffs=[
        _handoff("patch", implement, review),
        _handoff("verdict", review, repair, artifact_type="review_verdict", fields=("approved", "issues", "target_files")),
    ], conditional_rules=[{
        "rule_id": "reported_issue", "source_node_id": "review", "trigger": "on_review_issue",
        "activate_node_ids": ["repair"],
    }])
    clamped = "    return left() + right() + max(offset, 0)\n"
    steps = [("implement", _gold_steps(case)), ("review", [APPROVAL])]
    if not approved:
        steps = [
            ("implement", [*_gold_steps(case, SUPPORT)[:-1], _total_edit(case, clamped), FINAL]),
            ("review", [REJECTION]),
            ("repair", [_edit(SERVICE, clamped, "    return left() + right() + offset\n"), FINAL]),
        ]
    model = ScriptedModel(*steps)
    workspace, trace, events = _execute(case, plan, lab, model)

    public, = [event for event in events if event["kind"] == "testing"]
    assert public["data"]["target"] == case.public_test_path and public["data"]["passed"] is True
    assert _inputs(model.first_prompt("review"))["patch"]["changed_paths"] == sorted(EDITABLE)
    decision, = trace["conditional_decisions"]
    assert decision["node_id"] == "repair"
    repair_row, = [node for node in trace["executed_nodes"] if node["id"] == "repair"]
    if approved:
        assert decision["decision"] == "not_triggered"
        assert repair_row["status"] == "skipped" and repair_row["physical_order"] is None
    else:
        assert decision["decision"] == "activated"
        assert repair_row["status"] == "completed" and repair_row["write_scope"] == [SERVICE]
        assert _inputs(model.first_prompt("repair"))["verdict"] == REJECTION
    _assert_public_prompts(case, model, trace)
    _assert_gold(case, workspace)


@pytest.mark.parametrize("adapter", ["call_protocol", "native"])
def test_denied_hidden_read_does_not_recirculate_filename_in_prompts(adapter, total_case, lab):
    case = total_case
    plan = _plan("direct", _node("work", "worker", writes=EDITABLE, reads=case.agent_files))
    model = ScriptedModel(("work", [_call("read_file", path=case.hidden_test_path), *_gold_steps(case)]))
    workspace, trace, events = _execute(case, plan, lab, model, profile=replace(PROFILE, adapter=adapter))

    rejected, = _tool_events(events, "read_file")
    assert rejected["ok"] is False
    error_code = rejected["data"]["error_code"]
    assert error_code in {"scope_violation", "contract_violation"}
    assert not rejected["data"].get("output")
    assert not (workspace / case.hidden_test_path).exists()
    assert any(error_code in canonical_json(call["messages"]) for call in model.calls[1:])
    _assert_gold(case, workspace)
    _assert_public_prompts(case, model, trace)


def test_premature_success_claim_requires_correction_before_editing(total_case, run_cell):
    model = ScriptedModel(("worker", [FINAL, *_gold_steps(total_case)]))
    result = run_cell(total_case, model)
    model.assert_finished()

    rejected, = [event for event in result.events if event["data"].get("error_code") == "premature_final"]
    assert rejected["ok"] is False and rejected["data"]["claimed_success"] is True
    assert all(rejected["step"] < event["step"] for event in _tool_events(result.events, "edit_file"))
    correction = canonical_json(model.calls[1]["messages"])
    assert "FINAL rejected" in correction and "no scoped file changed" in correction
    assert result.retries == 1
    assert result.task_success is True, result.validation


def test_public_green_claim_is_not_success_when_sealed_requirements_fail(total_case, run_cell):
    case = total_case
    model = ScriptedModel(("worker", [
        *_gold_steps(case, SUPPORT)[:-1], _total_edit(case, "    return left() + right() + max(offset, 0)\n"),
        _call("run_tests", target=case.public_test_path), FINAL,
    ]))
    result = run_cell(case, model)
    model.assert_finished()

    assert result.extra["claimed_success"] is True
    assert result.validation["public_pytest"]["passed"] is True
    assert result.validation["hidden_pytest"]["passed"] is False
    assert result.task_success is False
    assert result.failure_attribution["claimed_success"] is True
    assert result.failure_attribution["verified_success"] is False
    verification, = [event for event in result.events if event["label"] == "Independent sealed verification"]
    assert verification["step"] > max(event["step"] for event in result.events if event["kind"] == "model_request")
    _assert_public_prompts(case, model, result.extra["organization_trace"])


def test_adaptive_arm_does_not_restructure_a_passing_graph(total_case, run_cell):
    case = total_case
    plan = _plan("direct", _node("work", "worker", writes=EDITABLE, reads=case.agent_files))
    model = ScriptedModel(("designer", [plan]), ("work", _gold_steps(case)))
    result = run_cell(case, model, strategy="adaptive_org")
    model.assert_finished()

    trace = result.extra["organization_trace"]
    assert result.task_success is True, result.validation
    assert trace["initial_failure"] is None and trace["restructuring_events"] == []
    _assert_public_prompts(case, model, trace)


@pytest.mark.parametrize(
    ("trigger", "revision"),
    [
        ("node_failed", "passes"),
        ("public_test_failed", "passes"),
        ("public_test_failed", "fails_again"),
        ("public_test_failed", "out_of_scope"),
        ("public_test_failed", "over_token_budget"),
        ("public_test_failed", "over_request_budget"),
    ],
)
def test_adaptive_restructure_is_bounded_and_preserves_artifacts_and_ledger(
    trigger, revision, total_case, run_cell, monkeypatch,
):
    case = total_case
    original = _evidence_plan(case, "sequential_pipeline")
    original.update(secondary_patterns=["bounded_adaptive_repair"], recovery_rules=[
        {"rule_id": "replan", "trigger": trigger, "action": "restructure_once"},
    ])
    revised = deepcopy(original)
    revised.update(org_id="after-observed-failure", secondary_patterns=[], recovery_rules=[])
    for node in revised["nodes"][:2]:
        node.update(max_requests=1, max_tokens_budget=1)
    revised["nodes"][-1].update(id="retry", responsibility="retry: correct the evidenced aggregator defect.")
    revised["handoff_artifacts"][-1]["consumer_node_ids"] = ["retry"]
    budget = BudgetSpec(2600, 330, 14, 24, 1024)
    public_failure = [_total_edit(case, "    return left() + right() + 99\n"),
                      _call("run_tests", target=case.public_test_path), FINAL]
    initial = [
        ("designer", [original]), ("investigate", [HYPOTHESES]),
        ("implement", _gold_steps(case, SUPPORT)),
        ("ship", [FINAL, FINAL] if trigger == "node_failed" else public_failure),
    ]
    calls_before_revision = sum(len(replies) for _, replies in initial)
    tokens_before_revision = budget.tokens - CALL_TOKENS * calls_before_revision
    requests_before_revision = budget.max_requests - calls_before_revision
    rejection_codes = {
        "out_of_scope": "unauthorized_test_modification",
        "over_token_budget": "impossible_budget_allocation",
        "over_request_budget": "impossible_budget_allocation",
    }
    if revision == "out_of_scope":
        revised["nodes"][-1]["write_scope"].append(case.public_test_path)
    if revision == "over_token_budget":
        revised["budget_allocation"] = {"total_token_cap": tokens_before_revision}
    if revision == "over_request_budget":
        revised["nodes"][-1]["max_requests"] = requests_before_revision - 2
    if revision != "out_of_scope":
        previously_valid = _validate(case, revised, {"tokens": tokens_before_revision, "requests": requests_before_revision})
        assert previously_valid.ok, previously_valid.errors

    executors, usage = [], []

    def capture_executor(*args, **kwargs):
        executor = engine.OrganizationExecutor(*args, **kwargs)
        executors.append(executor)
        return executor

    monkeypatch.setattr(experiment, "OrganizationExecutor", capture_executor)

    def observe(stage):
        executor, = executors
        ledger = executor.budget
        usage.append((ledger, ledger.started, ledger.requests, ledger.spent))

    retry = [] if revision in rejection_codes else [
        ("retry", _gold_steps(case, (SERVICE,)) if revision == "passes" else public_failure),
    ]
    model = ScriptedModel(*initial, ("redesign", [revised]), *retry, observe=observe)
    result = run_cell(case, model, strategy="adaptive_org", budget=budget)
    model.assert_finished()

    trace = result.extra["organization_trace"]
    event, = trace["restructuring_events"]
    assert trace["initial_failure"] == event["trigger"] == trigger
    assert event["evidence_detail"]["node_id"] == "ship"
    if trigger == "public_test_failed":
        assert event["evidence_detail"]["public_test"]["passed"] is False
    remaining = event["budget_remaining_before"]
    assert (remaining["tokens"], remaining["requests"]) == (tokens_before_revision, requests_before_revision)
    executor, = executors
    ledger = usage[0][0]
    assert executor.budget is ledger and ledger.spec is budget
    assert all(observed is ledger and started == usage[0][1] for observed, started, _, _ in usage)
    assert [(requests, spent) for _, _, requests, spent in usage] == [
        (index + 1, CALL_TOKENS * index) for index in range(len(model.calls))
    ]
    final_budget = result.extra["budget"]
    assert final_budget["total_tokens"] == final_budget["charged_tokens"] == CALL_TOKENS * len(model.calls)
    assert final_budget["model_requests"] == len(model.calls) <= budget.max_requests
    assert final_budget["total_tokens"] <= budget.tokens
    assert any(call["stage"] == "designer" for call in model.calls)
    assert sum(call["stage"] == "redesign" for call in model.calls) == 1

    diagnosis = _artifact(trace, "prerequisite")
    support = _artifact(trace, "support_patch")
    assert diagnosis["valid"] is support["valid"] is True
    assert support["input_hashes"] == {"prerequisite": diagnosis["sha256"]}
    redesign_prompt = model.first_prompt("redesign")
    assert diagnosis["sha256"] in redesign_prompt and support["sha256"] in redesign_prompt
    assert "return left() + right() + 99" not in redesign_prompt
    if revision in rejection_codes:
        assert event["outcome"] == "not_admitted"
        assert event["new_org"] is None and trace["final_organization"] == trace["initial_organization"]
        rejected, = trace["rejected_organizations"]
        assert rejected["stage"] == "restructure" and rejection_codes[revision] in rejected["error_codes"]
        assert all(node["plan_phase"] == "initial" for node in trace["executed_nodes"])
    else:
        assert event["outcome"] == ("execution_completed" if revision == "passes" else "execution_failure")
        assert event["preserved_nodes"] == event["reused_node_ids"] == ["investigate", "implement"]
        assert event["preserved_artifact_hashes"] == {
            "prerequisite": diagnosis["sha256"], "support_patch": support["sha256"],
        }
        assert [(node["id"], node["status"], node["physical_order"]) for node in trace["executed_nodes"]
                if node["plan_phase"] == "restructure"][:2] == [
            ("investigate", "preserved", None), ("implement", "preserved", None),
        ]
        assert _inputs(model.first_prompt("retry")) == {"support_patch": support["payload"]}
        assert _artifact(trace, "retry:code_patch")["input_hashes"] == {"support_patch": support["sha256"]}
    assert result.task_success is (revision == "passes"), result.validation
    assert event["verified_after_restructure"] is result.task_success
    _assert_public_prompts(case, model, trace)


async def _get_json(app, path):
    response = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        response.append(message)

    await app({
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET",
        "scheme": "http", "path": path, "raw_path": path.encode(), "query_string": b"",
        "root_path": "", "headers": [], "server": ("localhost", 80), "client": ("127.0.0.1", 42),
    }, receive, send)
    assert response[0]["status"] == 200, response
    return json.loads(b"".join(message.get("body", b"") for message in response))


@pytest.fixture
def save_org_run(lab, monkeypatch):
    import server

    db = lab / "organization.db"
    monkeypatch.setattr(server, "list_runs", partial(metrics.list_runs, db_path=db))
    monkeypatch.setattr(server, "get_run", partial(metrics.get_run, db_path=db))

    def save(run_id, experiment_id, cases, *, budget_mode="equal_budget", **config):
        record = metrics.make_run_record(
            experiment=experiment_id, case_results=cases, run_id=run_id,
            config={"model": PROFILE.model, "provider": PROFILE.provider, "num_ctx": 4096,
                    "budget_mode": budget_mode, "manifest_hash": f"{experiment_id}-manifest", "seeds": [42, 43],
                    **config},
            resources_before=metrics.ResourceSnapshot(), resources_after=metrics.ResourceSnapshot(),
        )
        metrics.save_run(record, db_path=db)

    return save


def test_org_read_api_pairs_persisted_arms_by_case_seed_and_exposes_traces(save_org_run):
    import server

    planning_case = next(case for case in PLANNING_CASES if case.id == "PQ-H01")
    planning_strategy = "matched_budget_high"
    save_org_run("planning-run", "planning_qualification", [
        metrics.CaseResult(
            planning_case.id, "held_out", planning_strategy, 1, True,
            extra={"seed": 42, "organization_spec": planning_case.gold_organization,
                   "planning_evaluation": {"syntax_valid": True, "executable_valid": True, "semantic_adequacy": True,
                                           "scorable": True, "unnecessary_coordination": False}},
        ),
        metrics.CaseResult(
            "PQ-H02", "held_out", planning_strategy, 1, False,
            extra={"seed": 42, "planning_evaluation": {"syntax_valid": True, "executable_valid": True,
                                                       "semantic_adequacy": False, "scorable": True,
                                                       "unnecessary_coordination": True}},
        ),
        metrics.CaseResult("PQ-H02", "held_out", planning_strategy, 2, None, missing_reason="timeout", extra={"seed": 43}),
    ])

    a, b, c, d, e = ("single_agent_v2", "fixed_hivo_v2", "dynamic_org_low", "dynamic_org_high", "adaptive_org")
    cells = [("OD-H01", 42), ("OD-H01", 43), ("OD-H02", 42), ("OD-H02", 43), ("OD-H03", 42)]
    outcomes = {
        a: [False, False, True, None, True], b: [False, True, False, True, None],
        c: [False, True, True, None, False], d: [True, False, False, True, None],
        e: [True, True, False, True, None],
    }

    def row(arm, position, outcome):
        case_id, seed = cells[position]
        direct = arm == a or arm == e and position in {0, 3}
        pattern = "direct" if direct else "impl_and_review"
        initial = {"selected_pattern": pattern, "rationale": f"Initial choice for {case_id}@{seed}."}
        nodes = [{"id": "work", "status": "completed", "physical_order": 1}]
        final, revisions = initial, []
        if arm == e and position == 0:
            final = {"selected_pattern": "sequential_pipeline", "rationale": "Revise after observed public failure."}
            revisions = [{"outcome": "execution_completed", "verified_after_restructure": True}]
            nodes.extend([{"id": "work", "status": "preserved", "physical_order": None},
                          {"id": "retry", "status": "completed", "physical_order": 2}])
        trace = {"arm": arm, "worker_model": PROFILE.model, "initial_organization": initial if outcome is not None else None,
                 "final_organization": final if outcome is not None else None, "chose_direct": direct and outcome is not None,
                 "executed_nodes": nodes if outcome is not None else [], "restructuring_events": revisions}
        return metrics.CaseResult(
            case_id, "held_out", arm, seed - 41, outcome, missing_reason="timeout" if outcome is None else None,
            duration_ms=25, input_tokens=40, output_tokens=20, extra={"seed": seed, "organization_trace": trace},
        )

    save_org_run("paired-baselines", "organization_design", [
        row(arm, i, outcome) for arm in (a, b) for i, outcome in enumerate(outcomes[arm])
    ])
    save_org_run("paired-designs", "organization_design", [
        row(arm, i, outcome) for arm in (c, d, e) for i, outcome in enumerate(outcomes[arm])
    ])
    save_org_run("different-budget", "organization_design", [row(b, 4, True)], budget_mode="practical")

    view = asyncio.run(_get_json(server.app, "/api/organization-design"))
    planning, = view["planning_runs"]
    assert (planning["run_id"], planning["strategy"]) == ("planning-run", planning_strategy)
    assert (planning["planned"], planning["evaluable"], planning["scorable"]) == (3, 2, 2)
    assert planning["semantic_adequacy_rate"] == pytest.approx(1 / 3)
    assert planning["over_orchestration_rate"] == 0.5
    assert planning["cases"][0]["organization_spec"]["selected_pattern"] == "direct"

    comparisons = {item["arm"]: item for item in view["benchmark_comparisons"] if item["budget_mode"] == "equal_budget"}
    assert {arm: (item["delta_vs_single_pp"], item["delta_vs_fixed_pp"]) for arm, item in comparisons.items()} == {
        a: (0, 25), b: (-25, 0), c: (-16.67, 50), d: (-25, 0), e: (0, 25),
    }
    adaptive = comparisons[e]
    assert adaptive["matched_pairs"] == {"single": 3, "fixed": 4}
    assert adaptive["rescued_vs_single"] == ["OD-H01@42", "OD-H01@43"]
    assert adaptive["regressed_vs_single"] == ["OD-H02@42"]
    assert adaptive["vs_single"]["missing_cases"] == ["OD-H02@43", "OD-H03@42"]
    assert adaptive["direct_choice_rate"] == 0.5 and adaptive["direct_choice_rate_over_planned"] == 0.4

    tasks = {item["case_id"]: item for item in view["task_organizations"]}
    assert set(tasks) == {"OD-H01", "OD-H02", "OD-H03"}
    task = tasks["OD-H01"]
    assert task["split"] == "held_out" and task["task"]
    assert {(arm["strategy"], arm["seed"]) for arm in task["arms"]} == {
        (arm, seed) for arm in (a, b, c, d, e) for seed in (42, 43)
    }
    chosen, = [arm for arm in task["arms"] if (arm["strategy"], arm["seed"]) == (e, 42)]
    assert chosen["run_id"] == "paired-designs" and chosen["task_success"] is True
    assert chosen["selected_pattern"] == "sequential_pipeline"
    assert chosen["restructured"] is chosen["chose_direct"] is True
    assert chosen["nodes_count"] == 2 and chosen["total_tokens"] == 60
    assert chosen["organization_trace"]["initial_organization"]["selected_pattern"] == "direct"


def test_org_read_api_separates_primary_and_exploratory_evidence(save_org_run):
    import server

    single, fixed, high, adaptive = "single_agent_v2", "fixed_hivo_v2", "dynamic_org_high", "adaptive_org"
    mixed = "mixed_org_20b_planner_7b_worker"
    design = "organization_design"
    same_model = experiment.DESIGNER_MODEL
    worker_7b = experiment.MIXED_WORKER

    def row(arm, seed, success, *, case_id="OD-H01", split="held_out", pattern=None, **trace):
        initial = {"selected_pattern": pattern} if pattern else None
        return metrics.CaseResult(
            case_id, split, arm, seed - 41, success, missing_reason="timeout" if success is None else None,
            extra={"seed": seed, "organization_trace": {
                "initial_organization": initial, "chose_direct": pattern == "direct", **trace,
            }},
        )

    save_org_run("primary-adaptive", design, [
        row(adaptive, 43, True, pattern="impl_and_review", designer_reasoning_effort="high"),
        row(adaptive, 42, False, pattern="direct", designer_reasoning_effort="high", restructuring_events=[
            {"trigger": "public_test_failed", "outcome": "not_admitted", "new_org": None},
        ]),
        row(adaptive, 42, False, case_id="OD-H03", designer_reasoning_effort="high"),
        row(adaptive, 44, None, case_id="OD-H03", designer_reasoning_effort="high"),
    ], model=same_model, seeds=[42, 43, 44])
    save_org_run("exploratory-adaptive", design, [
        row(adaptive, 42, True, pattern="direct", designer_reasoning_effort="low"),
    ], model=same_model)
    save_org_run("same-model-baselines", design, [
        row(single, 42, False, pattern="direct"),
        row(single, 43, False, pattern="direct"),
        row(fixed, 42, True, pattern="impl_and_review"),
        row(fixed, 43, True, pattern="impl_and_review"),
        row(high, 42, True, pattern="direct"),
        row(high, 43, False, pattern="direct"),
        row(high, 42, True, case_id="OD-H03", pattern="direct"),
    ], model=same_model)
    save_org_run("mixed-probe", design, [
        row(mixed, seed, True, pattern="direct", designer_model=same_model, worker_model=worker_7b)
        for seed in (43, 42)
    ], model=same_model)
    save_org_run("worker-only-high", design, [
        row(high, seed, True, pattern="direct") for seed in (42, 43)
    ], model=worker_7b)
    save_org_run("precision-planning", "planning_qualification", [
        row("matched_budget_high", 43, None, case_id="PQ-H01"),
        row("matched_budget_high", 43, True, case_id="PQ-H02"),
        row("matched_budget_low", 42, False, case_id="PQ-H01"),
    ], model=same_model)
    save_org_run("precision-isolation", design, [
        row(single, 43, True, case_id="CB-A05", split="dev", pattern="direct"),
        row("historical_single_v1", 43, False, case_id="CB-A05", split="dev"),
        row("historical_single_v1", 42, False, case_id="CB-A05", split="dev"),
    ], model=same_model, harness_isolation=True)

    view = asyncio.run(_get_json(server.app, "/api/organization-design"))
    comparisons = {(item["run_id"], item["arm"]): item for item in view["benchmark_comparisons"]}
    primary = comparisons["primary-adaptive", adaptive]
    exploratory = comparisons["exploratory-adaptive", adaptive]
    assert primary["designer_reasoning_effort"] == "high" and primary["exploratory"] is False
    assert "joint_exploratory" not in primary
    assert primary["joint_primary"]["matched_pairs"] == 2
    assert exploratory["designer_reasoning_effort"] == "low" and exploratory["exploratory"] is True
    assert "joint_primary" not in exploratory
    assert exploratory["joint_exploratory"]["matched_pairs"] == 1

    assert (primary["admitted"], primary["direct_admitted"], primary["seeds"]) == (2, 1, [42, 43, 44])
    assert (exploratory["admitted"], exploratory["direct_admitted"], exploratory["seeds"]) == (1, 1, [42])
    assert {
        key: primary[key] for key in ("restructuring_attempts", "restructuring_admitted",
                                      "restructuring_count", "restructuring_rescues")
    } == {"restructuring_attempts": 1, "restructuring_admitted": 0, "restructuring_count": 0, "restructuring_rescues": 0}

    task, = [item for item in view["task_organizations"] if item["case_id"] == "OD-H01"]
    rejected, = [cell for cell in task["arms"] if cell["run_id"] == "primary-adaptive" and cell["seed"] == 42]
    assert rejected["restructure_attempted"] is True and rejected["restructured"] is False

    assert {item["strategy"]: item["seeds"] for item in view["planning_runs"]} == {
        "matched_budget_high": [43], "matched_budget_low": [42],
    }
    isolation, = view["harness_isolation"]
    assert isolation["matched_pairs"] == 1 and isolation["seeds"] == [42, 43]

    vs_high = comparisons["mixed-probe", mixed]["vs_high"]
    assert vs_high["matched_pairs"] == vs_high["planned_pairs"] == 2
    assert vs_high["delta_pp"] == 50
    assert vs_high["rescued_cases"] == ["OD-H01@43"] and vs_high["regressed_cases"] == []
