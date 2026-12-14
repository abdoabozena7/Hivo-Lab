"""Planning qualification, harness isolation, and matched Experiment 6 runs."""

from __future__ import annotations

from dataclasses import asdict, replace
from graphlib import CycleError, TopologicalSorter
import json
from pathlib import Path
import random
import re
import shutil
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any, Callable
import uuid

from core.metrics import (
    DB_PATH, RESULTS_DIR, CaseResult, capture_resources, export_run_json, get_run,
    load_case_checkpoints, make_run_record, save_case_checkpoint, save_run,
)
from core.models import DEFAULT_OLLAMA_URL
from core.observability import ResourceMonitor, classify_failure, compute_workspace_diff, seal_workspace_inventory
from core.runner import EventCallback, EventRecorder, RunCancelled
from core.tools import materialize_files
from experiments.coding_benchmark.cases import CASES as HISTORICAL_CASES
from experiments.coding_benchmark.experiment import _delegated_agent, _imports, coding_budget
from experiments.qualification.cases import CAPABILITY_BY_ID, WorkspaceCase, build_fixture_manifest, canonical_json, sha256, test_nodes
from experiments.qualification.experiment import (
    EVALUATOR_RESERVE_SECONDS, MIN_RUN_FREE_DISK_BYTES, SCHEDULE_SEED, BudgetLedger, BudgetSpec, ModelFunction,
    ModelProfile, TokenCounter, _installed_models, _protocol_pins, _validate_suite_inputs, evaluate_workspace,
    frozen_manifest, inspect_workspace, load_runtime_report, public_task_packet, resolve_model_profile, run_workspace_case,
)

from .cases import (
    CODING_ORG_CASES, PLANNING_CASES, PLANNING_EXECUTION_BUDGET, PLANNING_WORKER, PlanningCase,
    evaluate_planning_proposal, get_cases, get_planning_cases,
)
from .engine import (
    DESIGNER_TOKEN_CAP, OPTIONAL_CALL_SECONDS, PLANNING_CALL_TIMEOUT_SECONDS, PLANNING_TIMEOUT_HEADROOM_SECONDS,
    RESTRUCTURE_MIN_SECONDS, RESTRUCTURE_MIN_TOKENS, WORKER_TOKEN_CAP, OrganizationExecutor, PinnedTransport,
    execute_organization, new_trace,
)
from .schema import ARTIFACT_TYPES, ORGANIZATION_JSON_SCHEMA, ORGANIZATION_TOOLS, ROLES, validate_organization

EXPERIMENT_ID = "organization_design"
PLANNING_EXPERIMENT_ID = "planning_qualification"
STRATEGIES = ["single_agent_v2", "fixed_hivo_v2", "dynamic_org_low", "dynamic_org_high", "adaptive_org"]
HISTORICAL_STRATEGIES = ["historical_single_v1", "historical_fixed_hivo_v1"]
MIXED_STRATEGY = "mixed_org_20b_planner_7b_worker"
MIXED_ALIAS = "mixed_org_high_7b"
ADDITIONAL_STRATEGIES = [*HISTORICAL_STRATEGIES, MIXED_STRATEGY]
PLANNING_STRATEGIES = ["matched_budget_low", "matched_budget_high", "extended_budget_low", "extended_budget_high"]
ISOLATION_STRATEGIES = [HISTORICAL_STRATEGIES[0], STRATEGIES[0], HISTORICAL_STRATEGIES[1], STRATEGIES[1]]
ISOLATION_CASE_IDS = ("CB-A05", "CB-A07", "CB-M01", "CB-M07", "CB-I01", "CB-I05")
MIXED_CASE_IDS = ("OD-H01", "OD-H03", "OD-H05", "OD-H07", "OD-H09", "OD-H11")
SEEDS = (42, 43, 44)
PLANNING_SEEDS = SEEDS[:2]
DESIGNER_MODEL = "gpt-oss:20b"
MIXED_WORKER = "qwen2.5-coder:7b"
GPT_CONTEXT = 8192
_MIXED = {MIXED_STRATEGY, MIXED_ALIAS}
_PLANNING_BUDGETS = {"matched": (2048, 1024, 120), "extended": (4096, 2048, 240)}
_CAPABILITY_PINS = {
    DESIGNER_MODEL: {
        "run_id": "1d06ee350cb1", "digest": "f38aa0c53da5f8c49d08c43a99df24ff53167fe68e24664a7777288e7656fdfe",
        "passed": ("Q01", "Q02", "Q03", "Q04", "Q05", "Q06", "Q07", "Q10"),
    },
    MIXED_WORKER: {
        "run_id": "7ae1f0373825", "digest": "dae161e27b0e90dd1856c8bb3209201fd6736d8eb66298e75ed87571486f4364",
        "passed": ("Q03", "Q04", "Q05", "Q06", "Q07"),
    },
}

_ORG_TEMPLATE = (
    'Propose one executable organization as JSON. Choose the simplest sufficient pattern.\n'
    'Top-level keys ONLY: "org_id","selected_pattern","secondary_patterns","rationale","task_characteristics",'
    '"uncertainties","assumptions","nodes","handoff_artifacts","conditional_rules","recovery_rules",'
    '"budget_allocation","stopping_conditions","final_acceptance_policy".\n'
    'Node keys ONLY: "id","role","title","responsibility","model_profile_id","read_scope","write_scope",'
    '"allowed_tools","expected_artifact_type","acceptance_checks","depends_on","inputs","max_requests",'
    '"max_tokens_budget","candidate_group","logical_parallel_group","condition".\n'
    f'"role": one of {canonical_json(ROLES)} (default "worker"). '
    f'"expected_artifact_type": one of {canonical_json(ARTIFACT_TYPES)}.\n'
    f'"allowed_tools": subset of {canonical_json(ORGANIZATION_TOOLS)}; omit for scope defaults or use [] for no tools. '
    'Any node running "test_public.py" must include it in "read_scope" and "run_tests" in "allowed_tools".\n'
    '"model_profile_id": "worker". Put requirement IDs (R1, R2, etc.) in "responsibility". '
    '"read_scope","write_scope","depends_on","inputs": list[str]. Use "write_scope", NEVER "explicit_write_scope". '
    '"acceptance_checks": list[str] of non-empty strings.\n'
    'Only listed paths are editable. Max 6 nodes, 1–16 requests per node. Reserve realistic integers in '
    '"max_tokens_budget" per node and "execution_tokens" inside "budget_allocation", within the downstream envelope.\n'
    'For 1-node "direct" plans use "handoff_artifacts":[]. Handoffs link one producer to at least one downstream '
    'ID in "consumer_node_ids". For "code_patch", list "changed_paths","diffs" only in "required_fields".\n'
    'Omit "final_acceptance_policy" for the host default object; never set it to a string.\n'
    'Skeletons (adapt to the task):\n'
    '{"org_id":"d","selected_pattern":"direct","rationale":"One edit","handoff_artifacts":[],'
    '"budget_allocation":{"execution_tokens":8000},"nodes":[\n'
    '{"id":"a","responsibility":"R1: Fix a.py","model_profile_id":"worker","write_scope":["a.py"],'
    '"read_scope":["a.py","test_public.py"],"allowed_tools":["list_files","read_file","edit_file","run_tests","submit_final"],'
    '"max_tokens_budget":4000,"acceptance_checks":["test_public.py","ast_valid"]}]}\n'
    '{"org_id":"r","selected_pattern":"impl_and_review","rationale":"Check the patch","nodes":['
    '{"id":"a","responsibility":"R1: Fix a.py","model_profile_id":"worker","write_scope":["a.py"],"acceptance_checks":["ast_valid"]},\n'
    '{"id":"b","role":"reviewer","responsibility":"R2: Review a.py","model_profile_id":"worker","read_scope":["a.py","test_public.py"],'
    '"depends_on":["a"],"inputs":["patch"],"acceptance_checks":["test_public.py"]}],'
    '"handoff_artifacts":[{"artifact_id":"patch","producer_node_id":"a","consumer_node_ids":["b"],'
    '"artifact_type":"code_patch","required_fields":["changed_paths","diffs"]}]}'
)
_EXECUTION_PATTERNS = (
    'Patterns: direct=one worker; sequential_pipeline=ordered handoffs; independent_branches=disjoint writes '
    'in a "logical_parallel_group" feeding an integrator; hypothesis_investigation=hypothesis_matrix '
    '(hypotheses,evidence) before edits; competing_solutions=two isolated "candidate_group" patches feeding '
    'a selector checking test_public.py,ast_valid,diff_minimalism; impl_and_review=edit then review; '
    'prototype_and_qualification=interface_contract before expansion; bounded_adaptive_repair=one '
    'observed-failure redesign if offered. Hybrids use "secondary_patterns".\n'
    '"conditional_rules": "rule_id","source_node_id","trigger" (on_pass,on_fail,on_review_issue,'
    'on_hypothesis_confirmed),"activate_node_ids" or "skip_node_ids". '
    '"recovery_rules": "rule_id","trigger" (node_failed,public_test_failed,review_rejected,handoff_invalid),'
    '"action":"restructure_once","max_attempts":1 for redesign.'
)
_FIXED_TEMPLATE = (
    'The host has already fixed the capability-aware stage IDs, dependencies, and writable paths. '
    'Do not change the topology. Return {"stages":[{"id":"existing stage ID",'
    '"responsibility":"specific scoped implementation instruction","acceptance_checks":["a concrete public check"]}]}. '
    'Return exactly one packet per implementation stage.'
)

EXPERIMENT_META = {
    "id": EXPERIMENT_ID, "title": "Experiment 6 — Organization Design",
    "question": "Can task-adaptive organization beat both direct and fixed execution on verified software changes?",
    "supports_orchestrator": False,
    "strategies": [
        {"id": key, "label": key.replace("_", " ").title(), "description": description}
        for key, description in zip(STRATEGIES + ADDITIONAL_STRATEGIES, [
            "One direct worker using the corrected v2 harness.",
            "Fixed capability-aware stages, source-injected planning, and public-evidence review.",
            "Low-effort organization designer with the same low-effort workers.",
            "High-effort organization designer with the same low-effort workers.",
            "High-effort designer and at most one observed-failure redesign.",
            "Historical direct harness, scoped to the six-task isolation panel.",
            "Historical fixed Hivo harness, scoped to the six-task isolation panel.",
            "GPT-OSS designer and Qwen 7B workers; sequential swaps are included in wall time.",
        ])
    ],
}
PLANNING_EXPERIMENT_META = {
    "id": PLANNING_EXPERIMENT_ID, "title": "Experiment 6 — Planning Qualification",
    "question": "Can one public proposal select an appropriate, admitted organization within the same planning budget?",
    "supports_orchestrator": False,
    "strategies": [{"id": key, "label": key.replace("_", " ").title(),
                    "description": "One public plan, scored without worker feedback."} for key in PLANNING_STRATEGIES],
}


def organization_budget(mode: str = "equal_budget") -> BudgetSpec:
    if mode == "equal_budget":
        return BudgetSpec(14000, 300 + EVALUATOR_RESERVE_SECONDS, 24, 24, WORKER_TOKEN_CAP)
    if mode == "practical":
        return BudgetSpec(None, 600 + EVALUATOR_RESERVE_SECONDS, 24, 24, WORKER_TOKEN_CAP)
    raise ValueError("budget_mode must be equal_budget or practical")


def planning_budget(strategy: str) -> BudgetSpec:
    if strategy not in PLANNING_STRATEGIES:
        raise ValueError(f"Unknown planning strategy: {strategy!r}")
    tokens, generation, online = _PLANNING_BUDGETS[strategy.split("_", 1)[0]]
    # BudgetLedger subtracts a sealed reserve; planning has no evaluator subprocess.
    return BudgetSpec(tokens, online + EVALUATOR_RESERVE_SECONDS, 1, 0, generation)


def _planning_budget_pin(strategy: str) -> dict[str, Any]:
    budget = planning_budget(strategy)
    return {**budget.to_dict(), "seconds": budget.seconds - EVALUATOR_RESERVE_SECONDS, "verification_reserve_seconds": 0}


def _pins() -> dict[str, Any]:
    here = Path(__file__).parent
    return {
        "harness": "v2", "schedule_seed": SCHEDULE_SEED, "gpt_oss_num_ctx": GPT_CONTEXT,
        "schema_sha256": sha256(canonical_json(ORGANIZATION_JSON_SCHEMA)),
        "source_sha256": {name: sha256((here / name).read_text(encoding="utf-8"))
                          for name in ("cases.py", "engine.py", "experiment.py", "schema.py")},
        "role_template_sha256": sha256(canonical_json([_ORG_TEMPLATE, _EXECUTION_PATTERNS, _FIXED_TEMPLATE])),
        "worker_reasoning_effort": "low_if_supported", "default_temperature": 0.0,
        "legacy_tools": _protocol_pins(),
    }


def build_planning_manifest() -> dict[str, Any]:
    fixtures = {
        case.id: {
            **case.to_metadata(), "workspace_hash": sha256(canonical_json(case.agent_files)),
            "source_hashes": {path: sha256(source) for path, source in case.source_files.items()},
            "public_test_hash": sha256(case.public_test_content),
            "public_collection_hash": sha256(canonical_json(test_nodes("test_public.py", case.public_test_content))),
            "rubric": {
                **{field: getattr(case, field) for field in (
                    "acceptable_patterns", "required_patterns", "direct_is_gold", "min_nodes", "max_nodes",
                    "required_roles", "forbid_roles", "must_cover_files", "stage_floors",
                )},
                "requirement_scopes": {req: asdict(scope) for req, scope in case.requirement_scopes.items()},
            },
            "gold_organization_hash": sha256(canonical_json(case.gold_organization)),
        }
        for case in PLANNING_CASES
    }
    payload = {"experiment": PLANNING_EXPERIMENT_ID, "version": "1.0", "protocol": {
        **_pins(), "seeds": PLANNING_SEEDS, "strategies": PLANNING_STRATEGIES, "execution_budget": PLANNING_EXECUTION_BUDGET,
        "planning_budgets": {key: _planning_budget_pin(key) for key in PLANNING_STRATEGIES},
        "profiles": [DESIGNER_MODEL, "qwen2.5-coder:14b", MIXED_WORKER],
        "held_out_qualification_thresholds": {
            "syntax_valid": 0.9, "executable_valid": 0.8, "semantic_adequacy": 0.7,
            "maximum_unnecessary_coordination": 0.2, "minimum_scorable_coverage": 0.8,
        },
    }, "fixtures": fixtures}
    return json.loads(canonical_json({**payload, "manifest_hash": sha256(canonical_json(payload))}))


def build_manifest() -> dict[str, Any]:
    return build_fixture_manifest(EXPERIMENT_ID, CODING_ORG_CASES, {
        **_pins(), "seeds": SEEDS, "strategies": STRATEGIES, "additional_strategies": ADDITIONAL_STRATEGIES,
        "equal_budget": organization_budget().to_dict(), "practical": organization_budget("practical").to_dict(),
        "online_seconds": {"equal_budget": 300, "practical": 600},
        "sealed_seconds": EVALUATOR_RESERVE_SECONDS, "capability_pins": _CAPABILITY_PINS,
        "mixed_case_ids": MIXED_CASE_IDS, "mixed_models": {"designer": DESIGNER_MODEL, "worker": MIXED_WORKER},
        "isolation": {
            "case_ids": ISOLATION_CASE_IDS, "strategies": ISOLATION_STRATEGIES, "seeds": PLANNING_SEEDS,
            "budgets": {kind: coding_budget(kind).to_dict() for kind in ("atomic", "multi_file", "integration_testing")},
            "historical_fixture_hash": sha256(canonical_json({c.id: {
                "public": c.agent_files, "gold": c.gold_files, "sealed": c.hidden_test_content, "regions": c.edit_regions,
                "task": c.task, "editable": c.editable_files,
            } for c in HISTORICAL_CASES if c.id in ISOLATION_CASE_IDS})),
        },
        "designer_generation_max": DESIGNER_TOKEN_CAP, "optional_call_seconds": OPTIONAL_CALL_SECONDS,
        "planning_call_timeout_seconds": PLANNING_CALL_TIMEOUT_SECONDS,
        "planning_timeout_headroom_seconds": PLANNING_TIMEOUT_HEADROOM_SECONDS,
        "max_restructurings": 1, "restructure_floor": {"tokens": RESTRUCTURE_MIN_TOKENS, "seconds": RESTRUCTURE_MIN_SECONDS},
    })


def _contexts(models: list[str], num_ctx: int) -> dict[str, int]:
    return {model: GPT_CONTEXT if model == DESIGNER_MODEL else num_ctx for model in models}


def _profiles(
    models: list[str], provider: str, base_url: str, contexts: dict[str, int], *,
    extra_options: dict[str, Any] | None, model_fn: ModelFunction | None, primary_model: str,
) -> dict[str, ModelProfile]:
    preflight = {}
    if provider == "ollama" and model_fn is None:
        installed, error = _installed_models(base_url)
        preflight = {"installed_models": installed, "probe_error": error, "runtime_report": load_runtime_report()}
    profiles = {}
    for model in dict.fromkeys(models):
        explicit = extra_options if model == primary_model else None
        if model_fn is not None and provider == "ollama":
            # A scripted transport must never probe tags, residency, registry, or hardware placement.
            explicit = {**({"num_gpu": 10} if model == DESIGNER_MODEL else {}), "use_mmap": True, **(explicit or {})}
        profile = resolve_model_profile(
            model, provider, base_url, check_installation=model_fn is None, extra_options=explicit,
            num_ctx=contexts[model], min_max_tokens=WORKER_TOKEN_CAP if model == DESIGNER_MODEL else 0, **preflight,
        )
        options = {key: value for key, value in profile.extra_options.items()
                   if key not in {"num_ctx", "num_predict", "temperature", "seed"}}
        if provider == "ollama":
            options.setdefault("use_mmap", True)
            options.setdefault("num_gpu", 10 if model == DESIGNER_MODEL else 99)
        effort = "low" if model == DESIGNER_MODEL and provider == "ollama" or profile.reasoning_effort is not None else None
        profiles[model] = replace(profile, extra_options=options, reasoning_effort=effort)
    return profiles


def _counts(profile: ModelProfile) -> dict[str, dict[str, Any]]:
    pin = _CAPABILITY_PINS.get(profile.model)
    has_pin = pin is not None and (not profile.artifact_digest or pin["digest"] == profile.artifact_digest)
    return {cap: {"observed": int(has_pin), "passed": int(has_pin and cap in pin["passed"]),
                  "guarded": not has_pin or cap not in pin["passed"]} for cap in CAPABILITY_BY_ID}


def _disk_block(root: Path, base_url: str, model_fn: ModelFunction | None) -> dict[str, Any] | None:
    if model_fn is not None or base_url.rstrip("/") not in {DEFAULT_OLLAMA_URL, "http://localhost:11434"}:
        return None
    free = shutil.disk_usage(root).free
    return {"free_bytes": free, "floor_bytes": MIN_RUN_FREE_DISK_BYTES} if free < MIN_RUN_FREE_DISK_BYTES else None


def _stage(
    key: str, title: str, role: str, task: str, scope: list[str], reads: list[str], *, requests: int,
    tests: bool = True, artifact: str = "code_patch", **fields: Any,
) -> dict[str, Any]:
    return {
        "id": key, "title": title, "role": role, "model_profile_id": PLANNING_WORKER, "responsibility": task,
        "acceptance_checks": ["ast_valid", "scope_clean", *(["test_public.py"] if tests else [])],
        "read_scope": reads, "write_scope": scope, "expected_artifact_type": artifact, "max_requests": requests,
        "allowed_tools": (["list_files", "read_file", "edit_file", "submit_final", *(["run_tests"] if tests else [])]
                          if scope else []), **fields,
    }


def _direct(case: WorkspaceCase) -> dict[str, Any]:
    return {"org_id": "single-v2", "selected_pattern": "direct", "rationale": "One worker receives the whole public task.",
            "nodes": [_stage("work", "Complete the task", "worker", "Implement all stated requirements.",
                             list(case.editable_files), sorted(case.agent_files), requests=16)]}


def _fixed_graph(case: WorkspaceCase, counts: dict[str, dict[str, Any]]) -> dict[str, Any]:
    reads = sorted(case.agent_files)
    targets = list(case.editable_files)
    graph = TopologicalSorter({path: sorted(_imports(case, path) & set(targets)) for path in sorted(targets)})
    try:
        order = list(graph.static_order())
    except CycleError:
        order = sorted(targets)
    guarded = counts[case.capability_id]["guarded"]
    split = guarded or any(_imports(case, path) & set(targets) for path in order)
    scopes = [[path] for path in order] if split else [order]
    nodes, handoffs = [], []
    for i, writes in enumerate(scopes, start=1):
        node = _stage(
            f"implement_{i}", f"Implement stage {i}", "implementer",
            "Implement the part of the task owned by " + ", ".join(writes) + ". Preserve public interfaces.",
            writes, reads, requests=12 if len(scopes) == 1 else 6 if len(scopes) == 2 else 4,
            tests=i == len(scopes),
        )
        if nodes:
            previous = nodes[-1]["id"]
            node.update(depends_on=[previous], inputs=[f"{previous}_patch"])
            handoffs.append({"artifact_id": f"{previous}_patch", "producer_node_id": previous,
                             "consumer_node_ids": [node["id"]], "artifact_type": "code_patch",
                             "required_fields": ["changed_paths", "diffs"]})
        nodes.append(node)
    final = nodes[-1]["id"]
    nodes.append(_stage("review", "Review the stated contract", "reviewer",
                        "Independently verify the task and identify concrete remaining public issues.", [], reads,
                        requests=2, artifact="review_verdict", depends_on=[final],
                        inputs=[f"implement_{i}_patch" for i in range(1, len(scopes) + 1)]))
    for handoff in handoffs:
        handoff["consumer_node_ids"].append("review")
    handoffs.append({"artifact_id": f"{final}_patch", "producer_node_id": final, "consumer_node_ids": ["review"],
                     "artifact_type": "code_patch", "required_fields": ["changed_paths", "diffs"]})
    nodes.append(_stage("repair", "Correct one reported issue", "implementer",
                        "Correct only the evidenced issue and retest.", targets, reads, requests=4,
                        depends_on=["review"], inputs=["verdict"], condition="reported_issue"))
    handoffs.append({"artifact_id": "verdict", "producer_node_id": "review", "consumer_node_ids": ["repair"],
                     "artifact_type": "review_verdict", "required_fields": ["approved", "issues", "target_files"]})
    return {
        "org_id": "fixed-hivo-v2", "selected_pattern": "impl_and_review",
        "secondary_patterns": ["sequential_pipeline"] if len(scopes) > 1 else [],
        "rationale": "Fixed Phase 3 capability guards and import order; review followed by at most one scoped repair.",
        "nodes": nodes, "handoff_artifacts": handoffs, "conditional_rules": [{
            "rule_id": "reported_issue", "source_node_id": "review", "trigger": "on_review_issue",
            "activate_node_ids": ["repair"],
        }],
    }


def _fixed_plan(executor: OrganizationExecutor, counts: dict[str, dict[str, Any]], profile: ModelProfile) -> dict[str, Any]:
    case = executor.case
    organization = _fixed_graph(case, counts)
    stages = {node["id"]: node for node in organization["nodes"] if node["id"].startswith("implement_")}
    layout = [{key: value for key, value in stage.items() if key in {"id", "write_scope", "depends_on"}}
              for stage in stages.values()]
    prompt = (f"Task: {case.task}\n{_FIXED_TEMPLATE}\nStages: {canonical_json(layout)}\n"
              f"Phase 3 development capability evidence ({case.capability_id}): {canonical_json(counts[case.capability_id])}.")
    reply, error = executor.request_final(prompt, role="planner", profile=profile, effort=profile.reasoning_effort,
                                          cap=WORKER_TOKEN_CAP)
    if executor.missing_reason:
        return organization
    try:
        packets = reply["stages"] if reply else None
        if not isinstance(packets, list) or len(packets) != len(stages):
            raise ValueError("Planner must return one packet for every fixed stage.")
        validated = {}
        for packet in packets:
            key = packet.get("id") if isinstance(packet, dict) else None
            if not isinstance(key, str) or key not in stages or key in validated:
                raise ValueError("Planner changed or repeated a fixed stage ID.")
            responsibility, checks = packet.get("responsibility"), packet.get("acceptance_checks")
            if (set(packet) != {"id", "responsibility", "acceptance_checks"}
                    or not isinstance(responsibility, str) or not responsibility.strip() or not isinstance(checks, list)
                    or not checks or any(not isinstance(check, str) or not check.strip() for check in checks)):
                raise ValueError("Malformed fixed-stage packet.")
            validated[key] = (responsibility, checks)
        # Validate injected text against the same public-only schema before mutating the fixed fallback.
        extended = {**organization, "nodes": [
            {**node, "responsibility": validated[node["id"]][0],
             "acceptance_checks": list(dict.fromkeys([*node["acceptance_checks"], *validated[node["id"]][1]]))}
            if node["id"] in validated else node for node in organization["nodes"]
        ]}
        check = validate_organization(
            extended, agent_files=case.agent_files, editable_files=case.editable_files,
            available_profiles=executor.profiles, remaining_budget=executor.remaining(),
        )
        if check.ok:
            return extended
        executor.reject(extended, check.error_codes, check.errors, stage="fixed_planner")
    except (TypeError, ValueError) as exc:
        executor.reject(reply, [error or "invalid_fixed_stage_packet"], [str(exc)], stage="fixed_planner")
    executor.trace["planning_fallback"] = "fixed_host_packets"
    return organization


def _design_prompt(executor: OrganizationExecutor, *, adaptive: bool, planning: bool = False) -> str:
    case = executor.case
    if planning:
        requirements = f"\nRequirement IDs (assign them to each responsible node): {canonical_json(case.requirement_ids)}"
        budget = PLANNING_EXECUTION_BUDGET
    else:
        requirements = ""
        budget = executor.remaining()
    return (f"Task: {case.task}{requirements}\nExact editable paths: {', '.join(case.editable_files)}.\n"
            f"Downstream envelope: {canonical_json(budget)}.\n{_ORG_TEMPLATE}\n{_EXECUTION_PATTERNS}\n"
            f"Observed-failure redesign offered: {'yes' if adaptive else 'no'}.")


def _proposal(
    executor: OrganizationExecutor, profile: ModelProfile, effort: str | None, *, adaptive: bool,
    planning: bool = False, cap: int = DESIGNER_TOKEN_CAP, revision: dict[str, Any] | None = None,
    preserved: dict[str, Any] | None = None, files: dict[str, str] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    prompt = _design_prompt(executor, adaptive=adaptive, planning=planning)
    if revision:
        prompt += ("\nRevise once using this failure trigger and observed public evidence: "
                   + canonical_json({"trigger": revision["trigger"], "evidence": revision["evidence_detail"]})
                   + "\nPrevious organization: " + canonical_json(revision["previous_org"])
                   + "\nPreserved upstream artifacts and producer nodes: " + canonical_json(preserved)
                   + "\nTo consume a preserved artifact, keep its producer's ID, responsibility, scopes, "
                   "and input lineage unchanged and name the same artifact ID. For an already completed producer "
                   "use max_requests:1 and max_tokens_budget:1. Do not copy failed descendants into a healthy path. "
                   "No second redesign is available.")
    return executor.request_final(prompt, role="designer", profile=profile, effort=effort, files=files, cap=cap,
                                  request_limit=1 if planning or revision else 2, optional=bool(revision),
                                  proposal_only=planning, parent=executor.root_event)


def _sum_measured(rows: list[dict[str, Any]], field: str) -> int | float | None:
    values = [row.get(field) for row in rows]
    return sum(values) if values and all(value is not None for value in values) else None


def _model_metrics(executor: OrganizationExecutor) -> dict[str, Any]:
    rows = []
    for call in executor.calls:
        role = call["role"]
        metrics_role = "orchestrator" if role in {"designer", "planner"} else "verifier" if role == "reviewer" else "worker"
        rows.append({**call, "role": metrics_role, "organization_role": role})
    return {"calls": rows, "total_model_calls": len(rows)}


def _base_extra(case: WorkspaceCase | PlanningCase, seed: int) -> dict[str, Any]:
    return {"seed": seed, "title": case.title, "category": case.category, "capability_id": getattr(case, "capability_id", None)}


def _missing(
    case: WorkspaceCase | PlanningCase, strategy: str, trial: int, seed: int, reason: str, evidence: dict[str, Any],
    recorder: EventRecorder, trace: dict[str, Any],
) -> CaseResult:
    root = recorder.emit("input", "Planned case", data={"prompt": case.task, "files": sorted(case.agent_files)})
    event = recorder.emit("result", "Planned case could not run", parent_event_id=root["event_id"], ok=False,
                          outcome="missing", data={"missing_reason": reason, "preflight": evidence})
    return CaseResult(
        case.id, case.split, strategy, trial, None, duration_ms=None, missing_reason=reason,
        extra={**_base_extra(case, seed), "preflight": evidence, "organization_trace": trace,
               **({"planning_evaluation": None, "organization_spec": None, "unnecessary_coordination": None}
                  if isinstance(case, PlanningCase) else {})},
        events=recorder.events, model_metrics={"calls": [], "total_model_calls": 0},
        failure_attribution=classify_failure(verified_success=None, error_type=reason, evidence_refs=[event["event_id"]]).to_dict(),
    )


def _planning_case(
    case: PlanningCase, strategy: str, trial: int, seed: int, recorder: EventRecorder, *, profile: ModelProfile,
    contexts: dict[str, int], api_key: str | None, temperature: float, model_fn: ModelFunction | None,
    input_token_counter: TokenCounter | None,
) -> CaseResult:
    budget = BudgetLedger(planning_budget(strategy), time.monotonic())
    effort = strategy.rsplit("_", 1)[1] if profile.reasoning_effort else None
    executor = OrganizationExecutor(case, None, budget=budget, profiles={PLANNING_WORKER: profile}, recorder=recorder,
                                    arm=strategy, contexts=contexts, seed=seed, temperature=temperature, api_key=api_key,
                                    model_fn=model_fn, input_token_counter=input_token_counter)
    raw, decoding_error = _proposal(executor, profile, effort, adaptive=True, planning=True, cap=budget.spec.per_call_tokens)
    score = evaluate_planning_proposal(case, raw)
    if decoding_error:
        score["decode_error_code"] = decoding_error
    if raw is not None:
        decoded = next((event["data"] for event in reversed(recorder.events) if event["label"] == "Final-only JSON decoded"), {})
        score["decoder_tolerance"] = bool(decoded.get("decoder_tolerance"))
    missing_reason = executor.missing_reason
    scoring = None if missing_reason else score["semantic_adequacy"]
    recorder.emit("result", "Planning rubric evaluated", parent_event_id=executor.root_event, ok=scoring is True,
                  outcome="missing" if missing_reason else None,
                  data={"evaluation": score if missing_reason is None else None, "missing_reason": missing_reason})
    return CaseResult(
        case.id, case.split, strategy, trial, scoring, syntax_valid=None if missing_reason else score["syntax_valid"],
        tool_execution_ok=None if missing_reason else score["executable_valid"], missing_reason=missing_reason,
        duration_ms=round((time.monotonic() - budget.started) * 1000, 2),
        orchestrator_input_tokens=_sum_measured(executor.calls, "input_tokens"),
        orchestrator_output_tokens=_sum_measured(executor.calls, "output_tokens"),
        orchestrator_latency_ms=_sum_measured(executor.calls, "latency_ms"), retries=executor.corrections,
        validation=score["criteria"] if not missing_reason else {}, events=recorder.events,
        extra={**_base_extra(case, seed), "planning_evaluation": score if not missing_reason else None,
               "organization_spec": score["organization_spec"], "unnecessary_coordination": (
                   score["unnecessary_coordination"] if not missing_reason and score["scorable"] else None
               ), "reasoning_effort": effort, "reasoning_effort_note": (
                   "Not applicable: profile has no thinking control." if effort is None else None
               ), "planning_budget": _planning_budget_pin(strategy),
               "budget": {**executor.snapshot(), **_planning_budget_pin(strategy)}, "planning_failure": decoding_error},
        model_metrics=_model_metrics(executor),
    )


def _coding_case(
    case: WorkspaceCase, strategy: str, trial: int, seed: int, recorder: EventRecorder, *,
    profile: ModelProfile, designer: ModelProfile | None, design_effort: str | None, design_temperature: float,
    contexts: dict[str, int], temperature: float, api_key: str | None, model_fn: ModelFunction | None,
    input_token_counter: TokenCounter | None, budget: BudgetSpec, root: Path,
) -> CaseResult:
    ledger = BudgetLedger(budget, time.monotonic())
    monitor = ResourceMonitor(ollama_base_url=profile.base_url if model_fn is None and profile.provider == "ollama" else None)
    monitor.start()
    try:
        with TemporaryDirectory(prefix=".hivo-org-", dir=root) as temp:
            workspace = materialize_files(Path(temp), case.agent_files)
            initial = seal_workspace_inventory(workspace)
            executor = OrganizationExecutor(
                case, workspace, budget=ledger, profiles={PLANNING_WORKER: profile}, recorder=recorder, arm=strategy,
                contexts=contexts, seed=seed, temperature=temperature, api_key=api_key, model_fn=model_fn,
                input_token_counter=input_token_counter, monitor=monitor,
            )
            executor.trace.update(designer_model=designer.model if designer else None, designer_reasoning_effort=design_effort,
                                  designer_temperature=design_temperature if designer else None)
            executor.prepare_residency(mixed=strategy in _MIXED)
            proposal = None
            if not executor.missing_reason:
                if strategy == "single_agent_v2":
                    proposal = _direct(case)
                elif strategy == "fixed_hivo_v2":
                    proposal = _fixed_plan(executor, _counts(profile), profile)
                else:
                    old_temperature = executor.temperature
                    executor.temperature = design_temperature
                    try:
                        proposal, error = _proposal(executor, designer, design_effort, adaptive=strategy == "adaptive_org")
                    finally:
                        executor.temperature = old_temperature
                    if proposal is None and not executor.missing_reason:
                        executor.reject(None, [error or ledger.stop_reason or "no_organization"],
                                        ["No executable organization proposal was decoded."], stage="initial")

            def redesign(revision: dict[str, Any], preserved: dict[str, Any], files: dict[str, str]) -> dict[str, Any] | None:
                old_temperature = executor.temperature
                executor.temperature = design_temperature
                try:
                    candidate, error_code = _proposal(
                        executor, designer, design_effort, adaptive=False, revision=revision, preserved=preserved, files=files,
                    )
                finally:
                    executor.temperature = old_temperature
                if candidate is None and not executor.missing_reason:
                    executor.reject(None, [error_code or ledger.stop_reason or "no_organization"],
                                    ["No executable revised organization was decoded."], stage="restructure")
                return candidate

            if proposal is not None and not executor.missing_reason:
                execute_organization(proposal, executor=executor, allow_restructure=strategy == "adaptive_org",
                                     redesign=redesign if strategy == "adaptive_org" else None)
            recorder.check_cancelled()
            online_end = time.monotonic()
            monitor.set_phase("verification")
            diff = compute_workspace_diff(case.agent_files, workspace)
            score_start = time.monotonic()
            if executor.missing_reason is None:
                checks = evaluate_workspace(
                    case, workspace, final=executor.final_reply, events=recorder.events,
                    deadline=min(ledger.started + budget.seconds, online_end + EVALUATOR_RESERVE_SECONDS), workspace_root=root,
                )
            else:
                checks, _ = inspect_workspace(case, workspace)
                intact = checks["untouched_files_ok"]
                checks.update(task_success=None if intact else False, missing_reason=executor.missing_reason if intact else None,
                              public_pytest={"passed": None}, hidden_pytest={"passed": None})
            final_inventory = checks.pop("final_inventory")
            outcome, missing_reason = checks.pop("task_success"), checks.pop("missing_reason")
            sealed = {key: {k: v for k, v in checks[key].items() if k != "output"}
                      for key in ("public_pytest", "hidden_pytest")}
            checks.update(sealed)
            score_end = time.monotonic()
            verification = recorder.emit(
                "verification", "Independent sealed verification", parent_event_id=executor.root_event, ok=outcome is True,
                outcome="missing" if missing_reason else None, duration_ms=round((score_end - score_start) * 1000, 2),
                data={**checks, "task_success": outcome, "missing_reason": missing_reason,
                      "initial_inventory_hash": initial["inventory_hash"], "final_inventory_hash": final_inventory["inventory_hash"]},
            )
    finally:
        telemetry = monitor.stop()
    trace = executor.trace
    if trace["restructuring_events"]:
        # This is observed recovery, not an estimate of the counterfactual sealed score.
        trace["restructuring_events"][-1]["verified_after_restructure"] = outcome
    attribution = classify_failure(
        verified_success=outcome, claimed_success=executor.claimed_success,
        error_type=missing_reason or executor.last_error,
        evidence={"incorrect_decomposition": trace["initial_organization"] is None and not missing_reason,
                  "contract_violation": not checks["untouched_files_ok"] or not checks["regions_ok"] and checks["ast_valid"],
                  "verification_failure": outcome is False},
        evidence_refs=[verification["event_id"]], oom_detected=telemetry.get("oom_detected"),
    ).to_dict()
    recorder.emit("result", "Case result", parent_event_id=verification["event_id"], ok=outcome is True,
                  outcome="missing" if missing_reason else None,
                  data={"task_success": outcome, "missing_reason": missing_reason, "budget": executor.snapshot(),
                        "organization_trace": trace, "failure_attribution": attribution})
    model_metrics = _model_metrics(executor)
    role_totals: dict[str, Any] = {}
    for role in ("worker", "orchestrator", "verifier"):
        calls = [call for call in model_metrics["calls"] if call["role"] == role]
        role_totals.update({f"{role}_{field}": _sum_measured(calls, field)
                            for field in ("input_tokens", "output_tokens", "latency_ms")})
        role_totals[f"{role}_model_calls"] = len(calls)
    return CaseResult(
        case.id, case.split, strategy, trial, outcome, missing_reason=missing_reason,
        syntax_valid=True if executor.syntax_seen else False if executor.last_error in
        {"tool_syntax_failure", "invalid_json", "planning_truncated", "planning_timeout"} else None,
        tool_execution_ok=any(executor.tool_outcomes) if executor.tool_outcomes else None,
        failure_category=attribution["primary_cause"] if outcome is False else None,
        input_tokens=role_totals["worker_input_tokens"], output_tokens=role_totals["worker_output_tokens"],
        orchestrator_input_tokens=role_totals["orchestrator_input_tokens"], orchestrator_output_tokens=role_totals["orchestrator_output_tokens"],
        orchestrator_latency_ms=role_totals["orchestrator_latency_ms"],
        duration_ms=round((score_end - ledger.started) * 1000, 2), retries=executor.corrections + executor.repair_passes,
        cost_usd=_sum_measured(executor.calls, "cost_usd"), validation=checks, events=recorder.events,
        extra={**_base_extra(case, seed), "organization_trace": trace, "claimed_success": executor.claimed_success,
               "budget": executor.snapshot(), "online_duration_ms": round((online_end - ledger.started) * 1000, 2),
               "committed_scope_violation": not checks["untouched_files_ok"]},
        model_metrics=model_metrics, hardware_telemetry=telemetry, failure_attribution=attribution,
        orchestration_metrics={**role_totals, "online_public_checks": executor.online_checks,
                               "repair_passes": executor.repair_passes, "verification_ms": verification["duration_ms"],
                               "subtask_count": sum(row["physical_order"] is not None for row in trace["executed_nodes"])},
        artifact_metrics={**diff, "initial_inventory": initial, "final_inventory": final_inventory, "pytest": sealed, **sealed},
    )


def _historical_case(
    case: WorkspaceCase, strategy: str, trial: int, seed: int, recorder: EventRecorder, *,
    profile: ModelProfile, contexts: dict[str, int], temperature: float, api_key: str | None,
    model_fn: ModelFunction | None, input_token_counter: TokenCounter | None, root: Path,
) -> CaseResult:
    direct = strategy == HISTORICAL_STRATEGIES[0]
    counts = _counts(profile)

    def historical_agent(session, _strategy):
        if direct:
            return session.run_role(public_task_packet(case))
        return _delegated_agent(session, "hivo_orchestrated", planner=None, capability_counts=counts, practical=False)

    config = profile.config(api_key=api_key, num_ctx=contexts[profile.model], seed=seed, temperature=temperature)
    # Keep historical semantics including the original parser, excerpts, and evaluator.
    # A scripted transport uses a non-networking monitoring URL without changing the model configuration.
    monitoring_profile = replace(profile, provider="offline") if model_fn is not None else profile
    result = run_workspace_case(
        case, strategy, trial, budget=coding_budget(case.category), config=config, profile=monitoring_profile,
        recorder=recorder, model_fn=model_fn if model_fn is not None else PinnedTransport(), execute_agent=historical_agent,
        workspace_root=root, input_token_counter=input_token_counter,
    )
    trace = new_trace(strategy, worker_model=profile.model, designer_model=None if direct else profile.model,
                      designer_effort=None if direct else profile.reasoning_effort)
    calls = result.model_metrics["calls"]
    trace["role_cost_breakdown"] = {
        role: {"calls": len(selected), **{
            key: _sum_measured(selected, column) for key, column in (
                ("input_tokens", "input_tokens"), ("output_tokens", "output_tokens"),
                ("reasoning_tokens", "reasoning_tokens"), ("latency_ms", "latency_ms"), ("load_ms", "load_duration_ms"),
            )
        }}
        for role in sorted({call["role"] for call in calls})
        if (selected := [call for call in calls if call["role"] == role])
    }
    trace["chose_direct"] = direct
    if direct:
        trace["initial_organization"] = trace["final_organization"] = _direct(case)
    result.extra["organization_trace"] = trace
    return result


_Case = WorkspaceCase | PlanningCase
_Cell = tuple[_Case, str, int, int]


def _run_suite(
    experiment: str, *, cases: list[_Case], strategies: list[str], seeds: tuple[int, ...], config: dict[str, Any],
    execute_cell: Callable[[_Case, str, int, int, EventRecorder], CaseResult],
    absent: Callable[[_Case, str, int, int, str, EventRecorder], CaseResult],
    persist: bool, run_id: str | None, resume_run_id: str | None, db_path: Path, out_dir: Path,
    on_event: EventCallback | None, cancel_event: threading.Event | None,
    include: Callable[[_Case, str], bool] | None = None,
) -> dict[str, Any]:
    if resume_run_id and (not persist or run_id and run_id != resume_run_id):
        raise ValueError("Resume requires persistence and the same run ID")
    run_id = resume_run_id or run_id or uuid.uuid4().hex[:12]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", run_id):
        raise ValueError("run_id must be a safe filename component")
    config = {**config, "strategies": strategies, "case_ids": sorted(case.id for case in cases),
              "seeds": list(seeds), "trials": len(seeds)}
    manifest_hash = config["manifest_hash"]
    run_key = sha256(canonical_json({"experiment": experiment, **config}))
    config["run_key"] = run_key
    results: dict[tuple[str, str, int], CaseResult] = {}
    if resume_run_id:
        existing = get_run(run_id, db_path)
        if existing and existing.get("config", {}).get("run_key") != run_key:
            raise ValueError("Cannot resume with a different frozen run configuration")
        for row in load_case_checkpoints(run_id, db_path, expected_manifest_hash=manifest_hash):
            if row["extra"].get("run_key") != run_key:
                raise ValueError("Checkpoint belongs to another configuration")
            results[row["case_id"], row["strategy"], row["trial"]] = CaseResult(**row)
    blocks = [(case, index, seed) for case in cases for index, seed in enumerate(seeds, start=1)]
    random.Random(SCHEDULE_SEED).shuffle(blocks)
    schedule: list[_Cell] = []
    for i, (case, trial, seed) in enumerate(blocks):
        offset = i % len(strategies)
        for strategy in strategies[offset:] + strategies[:offset]:
            if include is None or include(case, strategy):
                schedule.append((case, strategy, trial, seed))
    for strategy in strategies:
        if not any(cell[1] == strategy for cell in schedule):
            raise ValueError(f"No selected fixture belongs to the frozen schedule for {strategy}")
    before = capture_resources()

    def recorder_for(case: _Case, strategy: str, trial: int, *, live: bool = True) -> EventRecorder:
        return EventRecorder(
            context={"run_id": run_id, "experiment": experiment, "model": config["model"], "case_id": case.id,
                     "strategy": strategy, "split": case.split, "trial": trial},
            on_event=on_event if live else None, cancel_event=cancel_event,
        )

    status = "completed"
    try:
        for case, strategy, trial, seed in schedule:
            key = case.id, strategy, trial
            if key in results:
                continue
            recorder = recorder_for(case, strategy, trial)
            recorder.check_cancelled()
            result = execute_cell(case, strategy, trial, seed, recorder)
            result.extra.update(run_key=run_key, manifest_hash=manifest_hash, budget_mode=config["budget_mode"])
            results[key] = result
            if persist:
                cell_key = canonical_json({"run_key": run_key, "case_id": case.id, "strategy": strategy, "seed": seed})
                save_case_checkpoint(run_id, result, db_path, cell_key=cell_key, manifest_hash=manifest_hash)
    except RunCancelled:
        status = "cancelled"
    ordered = []
    for case, strategy, trial, seed in schedule:
        result = results.get((case.id, strategy, trial))
        if result is None:
            result = absent(case, strategy, trial, seed, "cancelled", recorder_for(case, strategy, trial, live=False))
            result.extra.update(run_key=run_key, manifest_hash=manifest_hash, budget_mode=config["budget_mode"])
        ordered.append(result)
    record = make_run_record(
        experiment=experiment, config=config, case_results=ordered, resources_before=before,
        resources_after=capture_resources(), status=status, run_id=run_id,
    )
    if persist:
        save_run(record, db_path)
        export_run_json(record, out_dir)
    return record


def run_planning_qualification(
    model: str = DESIGNER_MODEL, *, provider: str = "ollama", base_url: str = DEFAULT_OLLAMA_URL,
    api_key: str | None = None, strategies: list[str] | None = None, case_ids: list[str] | None = None,
    split: str | None = None, num_ctx: int = 4096, temperature: float = 0.0, reasoning_effort: str | None = None,
    extra_options: dict[str, Any] | None = None, trials: int = 2, persist: bool = True,
    run_id: str | None = None, resume_run_id: str | None = None, db_path: Path = DB_PATH,
    out_dir: Path = RESULTS_DIR / "runs", workspace_root: Path | None = None, model_fn: ModelFunction | None = None,
    input_token_counter: TokenCounter | None = None, on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    del reasoning_effort  # Each planning strategy pins its own effort or explicitly records N/A.
    selected = get_planning_cases(case_ids, split)
    chosen = _validate_suite_inputs(strategies=strategies, defaults=PLANNING_STRATEGIES, supported=PLANNING_STRATEGIES,
                                    trials=trials, seeds=PLANNING_SEEDS, num_ctx=num_ctx, split=split,
                                    case_ids=case_ids, selected=selected)
    manifest = frozen_manifest(Path(__file__).with_name("planning_manifest.json"), build_planning_manifest())
    contexts = _contexts([model], num_ctx)
    profile = _profiles([model], provider, base_url, contexts, extra_options=extra_options, model_fn=model_fn,
                        primary_model=model)[model]
    disk = _disk_block((workspace_root or Path.cwd()).resolve(), base_url, model_fn) if provider == "ollama" else None
    config = {
        "model": model, "provider": provider, "base_url": profile.base_url, "model_profile": profile.identity(),
        "num_ctx": contexts[model], "temperature": temperature, "split": split or "all",
        "budget_mode": "equal_budget", "manifest_hash": manifest["manifest_hash"],
        "planning_budgets": {strategy: _planning_budget_pin(strategy) for strategy in chosen},
    }

    def missing(case, strategy, trial, seed, reason, recorder):
        evidence = {"phase": "preflight", "model": profile.model, **(profile.evidence if reason == profile.missing_reason else {}),
                    **({"disk_budget": disk} if reason == "resource_exhaustion" and disk else {})}
        result = _missing(case, strategy, trial, seed, reason, evidence, recorder, new_trace(strategy, designer_model=model))
        result.extra.update(reasoning_effort=strategy.rsplit("_", 1)[1] if profile.reasoning_effort else None,
                            reasoning_effort_note=None if profile.reasoning_effort else "Not applicable: profile has no thinking control.")
        return result

    def cell(case, strategy, trial, seed, recorder):
        reason = profile.missing_reason or ("resource_exhaustion" if disk else None)
        if reason:
            return missing(case, strategy, trial, seed, reason, recorder)
        result = _planning_case(
            case, strategy, trial, seed, recorder, profile=profile, contexts=contexts, api_key=api_key,
            temperature=temperature, model_fn=model_fn, input_token_counter=input_token_counter,
        )
        result.extra["model_profile"] = profile.identity()
        return result

    return _run_suite(
        PLANNING_EXPERIMENT_ID, cases=selected, strategies=chosen, seeds=PLANNING_SEEDS[:trials], config=config,
        execute_cell=cell, absent=missing, persist=persist, run_id=run_id, resume_run_id=resume_run_id, db_path=db_path,
        out_dir=out_dir, on_event=on_event, cancel_event=cancel_event,
    )


def run_experiment(
    model: str = DESIGNER_MODEL, *, provider: str = "ollama", base_url: str = DEFAULT_OLLAMA_URL,
    api_key: str | None = None, strategies: list[str] | None = None, case_ids: list[str] | None = None,
    split: str | None = None, budget_mode: str = "equal_budget", num_ctx: int = 4096, temperature: float = 0.0,
    reasoning_effort: str | None = None, designer_temperature: float | None = None,
    extra_options: dict[str, Any] | None = None, trials: int | None = None, persist: bool = True,
    run_id: str | None = None, resume_run_id: str | None = None, db_path: Path = DB_PATH,
    out_dir: Path = RESULTS_DIR / "runs", workspace_root: Path | None = None, model_fn: ModelFunction | None = None,
    input_token_counter: TokenCounter | None = None, on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None, harness_isolation: bool = False,
) -> dict[str, Any]:
    organization_budget(budget_mode)
    root = (workspace_root or Path.cwd()).resolve()
    isolation = (harness_isolation or bool(set(strategies or ()) & set(HISTORICAL_STRATEGIES))
                 or bool(case_ids and set(case_ids) <= set(ISOLATION_CASE_IDS)))
    if isolation:
        if budget_mode != "equal_budget" or split not in (None, "all", "dev"):
            raise ValueError("Harness isolation uses the historical equal budget on six dev tasks")
        selected = [case for case in HISTORICAL_CASES if case.id in ISOLATION_CASE_IDS
                    and (case_ids is None or case.id in case_ids)]
        defaults, supported, seeds = ISOLATION_STRATEGIES, ISOLATION_STRATEGIES, PLANNING_SEEDS
    else:
        selected = get_cases(case_ids, split)
        defaults = [STRATEGIES[3]] if budget_mode == "practical" else STRATEGIES
        supported = defaults if budget_mode == "practical" else STRATEGIES + [MIXED_STRATEGY, MIXED_ALIAS]
        seeds = SEEDS
        if strategies and len(set(strategies) & _MIXED) == 2:
            raise ValueError("Select only one name for the mixed-model arm")
        if strategies and set(strategies) <= _MIXED:
            selected = [case for case in selected if case.id in MIXED_CASE_IDS]
    trials = len(seeds) if trials is None else trials
    chosen = _validate_suite_inputs(strategies=strategies, defaults=defaults, supported=supported, trials=trials,
                                    seeds=seeds, num_ctx=num_ctx, split=split, case_ids=case_ids, selected=selected)
    if reasoning_effort not in {None, "low", "medium", "high"}:
        raise ValueError("Adaptive designer effort must be low, medium, or high")
    designer_temperature = temperature if designer_temperature is None else designer_temperature
    if not 0 <= designer_temperature <= 2 or not 0 <= temperature <= 2:
        raise ValueError("Temperature must be within 0–2")
    manifest = frozen_manifest(Path(__file__).with_name("manifest.json"), build_manifest())
    models = [model] + ([DESIGNER_MODEL, MIXED_WORKER] if set(chosen) & _MIXED else [])
    contexts = _contexts(models, num_ctx)
    profiles = _profiles(models, provider, base_url, contexts, extra_options=extra_options, model_fn=model_fn, primary_model=model)
    primary = profiles[model]
    disk = _disk_block(root, base_url, model_fn) if provider == "ollama" else None
    config = {
        "model": model, "provider": provider, "base_url": primary.base_url, "model_profile": primary.identity(),
        "num_ctx": contexts[model], "model_contexts": contexts, "temperature": temperature,
        "designer_temperature": designer_temperature, "adaptive_designer_effort": reasoning_effort or "high",
        "split": "dev" if isolation else split or "all", "budget_mode": budget_mode,
        "manifest_hash": manifest["manifest_hash"], "harness_isolation": isolation,
        "residency": "sequential", "capability_observations": _counts(primary) if "fixed_hivo_v2" in chosen else None,
        "runtime_profiles": {tag: profile.identity() for tag, profile in profiles.items()},
    }

    def arm(strategy: str) -> tuple[ModelProfile, ModelProfile | None, str | None]:
        if strategy in _MIXED:
            worker, designer, effort = profiles[MIXED_WORKER], profiles[DESIGNER_MODEL], "high"
        elif strategy in {"fixed_hivo_v2", HISTORICAL_STRATEGIES[1], "dynamic_org_low"}:
            worker, designer, effort = primary, primary, "low"
        elif strategy in {"dynamic_org_high", "adaptive_org"}:
            worker, designer = primary, primary
            effort = (reasoning_effort or "high") if strategy == "adaptive_org" else "high"
        else:
            worker, designer, effort = primary, None, None
        return worker, designer, (effort if designer and designer.reasoning_effort else None)

    def missing(case, strategy, trial, seed, reason, recorder):
        worker, designer, effort = arm(strategy)
        blocked = next((profile for profile in (worker, designer) if profile and profile.missing_reason == reason), None)
        evidence = {"phase": "preflight", **(blocked.evidence if blocked else {}), "model": (blocked or worker).model,
                    **({"disk_budget": disk} if reason == "resource_exhaustion" and disk else {})}
        trace = new_trace(strategy, worker_model=worker.model, designer_model=designer.model if designer else None,
                          designer_effort=effort)
        return _missing(case, strategy, trial, seed, reason, evidence, recorder, trace)

    def cell(case, strategy, trial, seed, recorder):
        worker, designer, effort = arm(strategy)
        reason = worker.missing_reason or (designer.missing_reason if designer else None) or ("resource_exhaustion" if disk else None)
        if reason:
            return missing(case, strategy, trial, seed, reason, recorder)
        shared = {"profile": worker, "contexts": contexts, "temperature": temperature, "api_key": api_key,
                  "model_fn": model_fn, "input_token_counter": input_token_counter, "root": root}
        if strategy in HISTORICAL_STRATEGIES:
            result = _historical_case(case, strategy, trial, seed, recorder, **shared)
        else:
            budget = coding_budget(case.category) if isolation else organization_budget(budget_mode)
            result = _coding_case(
                case, strategy, trial, seed, recorder, designer=designer, design_effort=effort,
                design_temperature=temperature if strategy == "fixed_hivo_v2" else designer_temperature, budget=budget, **shared,
            )
        result.extra.update(model_profile=worker.identity(), harness_isolation=isolation)
        return result

    return _run_suite(
        EXPERIMENT_ID, cases=selected, strategies=chosen, seeds=seeds[:trials], config=config, execute_cell=cell,
        absent=missing, persist=persist, run_id=run_id, resume_run_id=resume_run_id, db_path=db_path, out_dir=out_dir,
        on_event=on_event, cancel_event=cancel_event, include=lambda case, strategy: strategy not in _MIXED or case.id in MIXED_CASE_IDS,
    )


def run_harness_isolation(model: str = DESIGNER_MODEL, **kwargs: Any) -> dict[str, Any]:
    """Re-run only the historical six-case panel and its corrected counterparts."""
    return run_experiment(model, harness_isolation=True, **kwargs)


run_planning_experiment = run_planning_qualification
