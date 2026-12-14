"""Controlled coding benchmark using one workspace and one case budget across roles."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
import threading
from typing import Any

from core.metrics import DB_PATH, RESULTS_DIR, get_run, list_runs
from core.models import DEFAULT_OLLAMA_URL
from core.observability import compute_workspace_diff
from core.runner import EventCallback
from experiments.qualification.cases import CAPABILITY_BY_ID, WorkspaceCase, build_fixture_manifest, canonical_json, sha256
from experiments.qualification.experiment import (
    AgentSession, BudgetSpec, ModelFunction, ModelProfile, TokenCounter, _installed_models, _protocol_pins,
    _validate_suite_inputs, case_capability, compute_qualification_profile, frozen_manifest, inspect_workspace,
    load_runtime_report, numbered_source, public_task_packet, qualification_case_rows, resolve_model_profile, run_suite,
)
from .cases import CASES, get_cases

EXPERIMENT_ID = "coding_benchmark"
STRATEGIES = ["single_agent", "hivo_orchestrated"]
ABLATION_STRATEGIES = [
    "direct_single", "symmetric_delegation", "asymmetric_delegation", "capability_aware", "capability_aware_verified",
]
SUPPORTED_STRATEGIES = STRATEGIES + ABLATION_STRATEGIES
DIRECT = {"single_agent", "direct_single"}
AWARE = {"hivo_orchestrated", "capability_aware", "capability_aware_verified"}
VERIFIED = {"hivo_orchestrated", "capability_aware_verified"}
SEEDS = (42, 43, 44)
_PLAN_TEMPLATE = (
    'Return FINAL {"nodes":[{"id":"step_1", "title":"...", "target_files":["..."], "read_files":["..."], '
    '"depends_on":[], "acceptance_checks":["..."], "capability_tags":["Q03"]}]}. Plan 1 node for atomic tasks '
    'and 1–3 nodes in dependency order for multi-file/integration tasks. Use ONLY exact workspace file paths '
    'in target_files (editable files only) and read_files (plain path strings). Valid capability_tags are Q01..Q10.'
)
_WORKER_TEMPLATE = (
    "Complete ONLY node {id}: {title}.\nAllowed edits: {targets}. Read scope: {reads}. "
    "Checks: {checks}. Preserve interfaces, existing behavior and unrelated files. "
    "{test_guidance} Report completion with FINAL {{\"success\":true}} or report what is blocked."
)
_VERIFIER_TEMPLATE = (
    'Independently review the task against the patch and public results. Return {"issue":null} or '
    '{"issue":{"evidence":"concrete unmet requirement and public evidence","target_files":["file.py"]}}. '
    "A passing smoke test alone does not show that every stated edge case is implemented."
)
_REPAIR_TEMPLATE = (
    "Perform one scoped repair using this public evidence. Do not change the tests or any other file."
    "\nAllowed edits: {targets}.\nRepair evidence:\n{evidence}"
)

EXPERIMENT_META = {
    "id": EXPERIMENT_ID,
    "title": "Phase 4 — Controlled Coding Benchmark",
    "question": "Does capability-aware orchestration improve verified coding success with the same worker budget?",
    "supports_orchestrator": True,
    "strategies": [
        {"id": key, "label": key.replace("_", " ").title(), "description": description}
        for key, description in zip(SUPPORTED_STRATEGIES, [
            "One model uses the full multiturn public workspace loop.",
            "Same-model planning, scoped context, execution and one verified repair opportunity.",
            "Ablation alias of Single Agent.",
            "Same-model DAG delegation without capability packets or online verification.",
            "Generic DAG delegation with an explicitly different planning model when supplied.",
            "Qualification-aware scoping and context packets without online verification.",
            "Ablation alias of Hivo Orchestrated.",
        ])
    ],
}


def coding_budget(category: str, budget_mode: str = "equal_budget") -> BudgetSpec:
    if budget_mode == "equal_budget":
        return BudgetSpec(12000, 180 if category == "atomic" else 300, 24, 24, 1024)
    if budget_mode == "practical":
        return BudgetSpec(None, 600, 24, 26, 1024)
    raise ValueError("budget_mode must be equal_budget or practical")


def build_manifest() -> dict[str, Any]:
    return build_fixture_manifest(EXPERIMENT_ID, CASES, {
        **_protocol_pins(), "seeds": list(SEEDS), "strategies": SUPPORTED_STRATEGIES,
        "budgets": {mode: {category: coding_budget(category, mode).to_dict()
                           for category in ("atomic", "multi_file", "integration_testing")}
                    for mode in ("equal_budget", "practical")},
        "role_template_hash": sha256(canonical_json([_PLAN_TEMPLATE, _WORKER_TEMPLATE, _VERIFIER_TEMPLATE, _REPAIR_TEMPLATE])),
        "delegation": {"max_nodes": 3, "max_plan_attempts": 2, "max_repair_passes": 1, "context_excerpt_cap": 512},
    })


@dataclass(frozen=True)
class PlanNode:
    id: str
    title: str
    target_files: tuple[str, ...]
    read_files: dict[str, tuple[int, int] | None]
    depends_on: tuple[str, ...]
    acceptance_checks: tuple[str, ...]
    capability_tags: tuple[str, ...]

    def metadata(self) -> dict[str, Any]:
        return {
            "id": self.id, "title": self.title, "target_files": list(self.target_files), "read_files": self.read_files,
            "depends_on": list(self.depends_on), "acceptance_checks": list(self.acceptance_checks),
            "capability_tags": list(self.capability_tags),
        }


def _strings(value: Any, key: str, *, nonempty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, list) or (nonempty and not value) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ) or len(value) != len(set(value)):
        raise ValueError(f"{key} must be an array of distinct nonempty strings")
    return tuple(value)


def _imports(case: WorkspaceCase, path: str) -> set[str]:
    modules = set()
    for node in ast.walk(ast.parse(case.source_files[path])):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".")[0])
    return {f"{module}.py" for module in modules} & set(case.source_files)


def validate_plan(
    case: WorkspaceCase, plan: dict[str, Any], guarded: set[str] | None = None,
) -> list[PlanNode]:
    raw = plan.get("nodes")
    if not isinstance(raw, list) or not 1 <= len(raw) <= (1 if case.category == "atomic" else 3):
        raise ValueError("Use 1 node for atomic tasks and 1–3 nodes otherwise")
    available = case.agent_files
    nodes = {}
    owners = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each plan node must be an object")
        key, title = item.get("id"), item.get("title")
        if not isinstance(key, str) or not key.strip() or key in nodes or not isinstance(title, str) or not title.strip():
            raise ValueError("Each node requires a distinct id and nonempty title")
        targets = _strings(item.get("target_files"), "target_files", nonempty=True)
        if not set(targets) <= set(case.editable_files):
            raise ValueError("A node lists a path outside the editable scope")
        if any(target in owners for target in targets):
            raise ValueError("Assign each target file to only one worker node")
        raw_tags = item.get("capability_tags")
        if isinstance(raw_tags, list) and raw_tags:
            valid_tags = [t for t in raw_tags if isinstance(t, str) and t in CAPABILITY_BY_ID]
            if not valid_tags and all(isinstance(t, str) and t not in CAPABILITY_BY_ID for t in raw_tags):
                raise ValueError("A node has an unknown capability tag")
            tags = tuple(dict.fromkeys(valid_tags or [case.capability_id]))
        else:
            tags = (case.capability_id,)
        if guarded is not None and len(targets) > 1 and (set(tags) | {case.capability_id}) & guarded:
            raise ValueError("A guarded capability must have one writable file per node")
        inputs = item.get("read_files")
        if inputs is None:
            inputs = list(targets)
        if not isinstance(inputs, list):
            raise ValueError("read_files must be an array of paths or path/range objects")
        reads = {}
        for entry in inputs:
            path = entry.get("path") if isinstance(entry, dict) else entry
            if not isinstance(path, str) or path not in available:
                raise ValueError("read_files contains an unknown or repeated path")
            if path in reads:
                continue
            span = None
            if isinstance(entry, dict):
                start, end = entry.get("start_line"), entry.get("end_line")
                total_lines = max(1, len(available[path].splitlines()))
                if type(start) is not int or type(end) is not int or start < 1 or end < start:
                    raise ValueError("Invalid inclusive read range in plan")
                span = (min(start, total_lines), min(end, total_lines))
            reads[path] = span
        deps = _strings(item.get("depends_on"), "depends_on")
        checks = _strings(item.get("acceptance_checks"), "acceptance_checks", nonempty=True)
        nodes[key] = PlanNode(key, title, targets, reads, deps, checks, tags)
        owners.update(dict.fromkeys(targets, key))

    graph = TopologicalSorter()
    dependencies = {}
    for key, node in nodes.items():
        deps = set(node.depends_on)
        if not deps <= nodes.keys():
            raise ValueError("A node depends on an unknown node")
        for path in node.target_files:
            deps.update(owners[source] for source in _imports(case, path) if source in owners and owners[source] != key)
        dependencies[key] = tuple(sorted(deps))
        graph.add(key, *dependencies[key])
    try:
        graph.prepare()
    except CycleError as error:
        raise ValueError("The plan contains a dependency cycle") from error
    order = []
    while graph.is_active():
        ready = sorted(graph.get_ready())
        for key in ready:
            n = nodes[key]
            order.append(PlanNode(n.id, n.title, n.target_files, n.read_files, dependencies[key],
                                  n.acceptance_checks, n.capability_tags))
        graph.done(*ready)
    return order


def _qualification_evidence(profile: ModelProfile, num_ctx: int, db_path: Path) -> list[dict[str, Any]]:
    records = []
    for summary in list_runs(experiment="qualification", limit=100, db_path=db_path):
        if summary.get("model") != profile.model:
            continue
        run = get_run(summary["run_id"], db_path)
        if not run:
            continue
        config = run.get("config") or {}
        if (config.get("provider"), config.get("base_url"), config.get("num_ctx")) != (profile.provider, profile.base_url, num_ctx):
            continue
        if profile.artifact_digest and (config.get("model_profile") or {}).get("artifact_digest") != profile.artifact_digest:
            continue
        if profile.reasoning_effort and (config.get("model_profile") or {}).get("reasoning_effort") not in (None, profile.reasoning_effort):
            continue
        records.extend(qualification_case_rows(run))
    return records


def capability_observations(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Pass counts from Phase 3 dev only; no oracle, prompts or held-out results are used."""
    result = {}
    for cap in CAPABILITY_BY_ID:
        observations = [row["task_success"] for row in rows if row.get("split") == "dev"
                        and row.get("strategy") == "normal_context" and case_capability(row) == cap
                        and row.get("task_success") is not None][:4]
        passed = sum(value is True for value in observations)
        result[cap] = {"observed": len(observations), "passed": passed,
                       "guarded": len(observations) == 0 or (passed / len(observations)) < 0.75}
    return result


def _bounded(value: str, limit: int) -> str:
    raw = value.encode("utf-8")
    if len(raw) <= limit:
        return value
    return raw[:limit].decode("utf-8", errors="ignore") + "\n[excerpt limited]"


def _worker_packet(session: AgentSession, node: PlanNode, aware: bool, *, is_last_node: bool = True) -> tuple[str, set[str]]:
    case = session.case
    reads = set(node.read_files) | set(node.target_files) | {case.public_test_path}
    test_guidance = (
        "Run test_public.py after editing to check public behavior."
        if is_last_node
        else "Other files will be updated by later nodes, so do NOT loop on test_public.py; edit your target file(s) accurately and emit FINAL."
    )
    checklist = _WORKER_TEMPLATE.format(
        id=node.id, title=node.title, targets=", ".join(node.target_files),
        reads=", ".join(sorted(reads)), checks="; ".join(node.acceptance_checks),
        test_guidance=test_guidance,
    )
    prompt = public_task_packet(case) + "\n\n" + checklist
    if not aware:
        return prompt, set(case.agent_files)
    parts = []
    left = 512
    for path in dict.fromkeys([*node.read_files, *node.target_files]):
        original = (session.workspace / path).read_text(encoding="utf-8")
        first, last = node.read_files.get(path) or (1, len(original.splitlines()))
        last = min(last, len(original.splitlines()))
        while last >= first:
            excerpt = numbered_source(path, original, first, last)
            size = len(excerpt.encode("utf-8")) + 2
            if size <= left:
                parts.append(excerpt)
                left -= size
                break
            last -= 1
    diff = compute_workspace_diff(case.agent_files, session.workspace)
    upstream = _bounded("\n".join(diff["diffs"].values()), 560)
    if parts:
        prompt += "\nHost context:\n" + "\n\n".join(parts)
    if upstream:
        prompt += "\nUpstream changes:\n" + upstream
    return prompt, reads


def _issue_from_verifier(reply: dict[str, Any] | None, case: WorkspaceCase) -> tuple[str, set[str]] | None:
    issue = (reply or {}).get("issue")
    if not isinstance(issue, dict):
        return None
    evidence = issue.get("evidence")
    try:
        targets = set(_strings(issue.get("target_files"), "target_files", nonempty=True))
    except ValueError:
        return None
    if isinstance(evidence, str) and evidence.strip() and targets <= set(case.editable_files):
        return evidence, targets
    return None


def _online_verification(session: AgentSession, parent: str, practical: bool) -> dict[str, Any] | None:
    case = session.case
    checks, overlay = inspect_workspace(case, session.workspace)
    if not checks["untouched_files_ok"]:
        return None
    public = session.public_check(parent)
    if public and public.get("error_code") == "scope_violation":
        return None
    unified = "\n".join(compute_workspace_diff(case.agent_files, session.workspace)["diffs"].values())
    output = (public or {}).get("output") or (public or {}).get("error_code") or "(no public output)"
    verification = session.recorder.emit("verification", "Online public verification packet",
                                         agent_id="verifier", parent_event_id=parent, data={
        "public_ok": (public or {}).get("passed"), "ast_valid": checks["ast_valid"],
        "untouched_files_ok": checks["untouched_files_ok"], "regions_ok": checks["regions_ok"],
    })
    prompt = (f"{public_task_packet(case)}\n\n{_VERIFIER_TEMPLATE}\n"
              f"Public AST and scope checks: {checks['ast_valid']}, {checks['regions_ok']}, {checks['untouched_files_ok']}.\n"
              f"Unified diff:\n{_bounded(unified, 1250)}\nPublic pytest output:\n{_bounded(output, 1000)}")
    reply = session.run_role(prompt, role="verifier", parent=verification["event_id"], final_only=True, request_cap=1)
    issue = _issue_from_verifier(reply, case)
    host_failure = public is not None and public.get("passed") is False or not (checks["ast_valid"] and checks["regions_ok"])
    if not issue and host_failure:
        issue = (f"Public check failed (AST={checks['ast_valid']}, edit region={checks['regions_ok']}).\n{_bounded(output, 1100)}",
                 set(overlay) or set(case.editable_files))
    if not issue or session.missing_reason or session.budget.time_left() <= 0 or session.budget.requests >= session.budget.spec.max_requests:
        return None
    evidence, scope = issue
    repair = session.recorder.emit("subtask", "One targeted public-evidence repair", parent_event_id=verification["event_id"],
                                   agent_id="worker", data={"target_files": sorted(scope), "reason": evidence})
    session.repair_passes += 1
    result = session.run_role(
        f"{public_task_packet(case)}\n\n" + _REPAIR_TEMPLATE.format(targets=", ".join(sorted(scope)), evidence=evidence),
        parent=repair["event_id"], edit_scope=scope, request_cap=4 if practical else None,
    )
    session.public_check(repair["event_id"])
    return result


def _delegated_agent(
    session: AgentSession, strategy: str, *, planner: ModelProfile | None,
    capability_counts: dict[str, dict[str, Any]], practical: bool,
) -> dict[str, Any] | None:
    case = session.case
    aware = strategy in AWARE
    guarded = {cap for cap, row in capability_counts.items() if row["guarded"]} if aware else None
    profile = planner if strategy == "asymmetric_delegation" and planner else session.profile
    config = profile.config(api_key=session.worker.api_key, num_ctx=session.worker.num_ctx or 4096,
                             seed=session.worker.seed, temperature=session.worker.temperature)
    plan_prompt = f"{public_task_packet(case)}\n\n{_PLAN_TEMPLATE}"
    if aware:
        plan_prompt += (" Guarded capabilities require one target file per node; "
                        f"guarded: {', '.join(sorted(guarded)) or 'none'}. "
                        f"Task capability: {case.capability_id}.")
    planning = session.recorder.emit("planning", "Generate a scoped dependency plan", agent_id="orchestrator",
                                    parent_event_id=session.root_event, model_id=profile.model,
                                    data={"capability_observations": capability_counts if aware else None})
    error = None
    nodes = []
    for _ in range(2):
        prompt = plan_prompt if not error else f"{plan_prompt}\nCorrect the rejected plan: {error}."
        plan = session.run_role(prompt, role="orchestrator", config=config, profile=profile,
                                parent=planning["event_id"], final_only=True, request_cap=1)
        if session.missing_reason or session.budget.stop_reason:
            break
        try:
            nodes = validate_plan(case, plan or {}, guarded)
            session.last_error = None
            break
        except ValueError as exc:
            error = str(exc)
            session.recorder.emit("decomposition", "Rejected dependency plan", ok=False, agent_id="orchestrator",
                                  parent_event_id=planning["event_id"], model_id=profile.model,
                                  data={"error": error})
    if not nodes:
        session.planning_failed = error is not None
        return None
    decomposition = session.recorder.emit(
        "decomposition", "Admitted topological plan", parent_event_id=planning["event_id"],
        agent_id="orchestrator", model_id=profile.model, data={"nodes": [node.metadata() for node in nodes]},
    )
    final = None
    for idx, node in enumerate(nodes):
        if session.missing_reason or session.budget.time_left() <= 0 or session.budget.requests >= session.budget.spec.max_requests:
            break
        checks, _ = inspect_workspace(case, session.workspace)
        if not checks["untouched_files_ok"]:
            break
        is_last = idx == len(nodes) - 1
        prompt, read_scope = _worker_packet(session, node, aware, is_last_node=is_last)
        event = session.recorder.emit("subtask", node.title, parent_event_id=decomposition["event_id"], agent_id="worker",
                                      data={**node.metadata(), "context_packet_hash": sha256(prompt)})
        node_cap = 4 if practical else (6 if is_last else 4)
        final = session.run_role(prompt, parent=event["event_id"], edit_scope=set(node.target_files), read_scope=read_scope,
                                 request_cap=node_cap)
    if strategy in VERIFIED and not session.missing_reason:
        repair = _online_verification(session, decomposition["event_id"], practical)
        if repair is not None:
            final = repair
    return final


def run_experiment(
    model: str = "qwen2.5-coder:7b", *, worker_model: str | None = None, orchestrator_model: str | None = None,
    provider: str = "ollama", base_url: str = DEFAULT_OLLAMA_URL, api_key: str | None = None,
    strategies: list[str] | None = None, case_ids: list[str] | None = None, split: str | None = None,
    budget_mode: str = "equal_budget", num_ctx: int = 4096, ablation_only: bool = False, temperature: float = 0.0,
    reasoning_effort: str | None = None, extra_options: dict[str, Any] | None = None,
    trials: int = 1, persist: bool = True, run_id: str | None = None, resume_run_id: str | None = None,
    db_path: Path = DB_PATH, out_dir: Path = RESULTS_DIR / "runs", workspace_root: Path | None = None,
    model_fn: ModelFunction | None = None, input_token_counter: TokenCounter | None = None,
    require_qualification: bool = True, on_event: EventCallback | None = None, cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    coding_budget("atomic", budget_mode)
    model = worker_model or model
    selected = get_cases(case_ids, split, ablation_only)
    chosen = _validate_suite_inputs(
        strategies=strategies, defaults=ABLATION_STRATEGIES if ablation_only else STRATEGIES, supported=SUPPORTED_STRATEGIES,
        trials=trials, seeds=SEEDS, num_ctx=num_ctx, split=split, case_ids=case_ids, selected=selected,
    )
    manifest = frozen_manifest(Path(__file__).with_name("manifest.json"), build_manifest())
    preflight = {}
    if provider == "ollama":
        installed, error = _installed_models(base_url)
        preflight = {"installed_models": installed, "probe_error": error, "runtime_report": load_runtime_report()}
    profile = resolve_model_profile(model, provider, base_url, reasoning_effort=reasoning_effort,
                                    extra_options=extra_options, num_ctx=num_ctx, **preflight)
    planner = (resolve_model_profile(orchestrator_model or "qwen2.5-coder:14b", provider, base_url,
                                     num_ctx=num_ctx, **preflight)
               if "asymmetric_delegation" in chosen else None)
    qualification = _qualification_evidence(profile, num_ctx, db_path) if require_qualification or set(chosen) & AWARE else []
    counts = capability_observations(qualification)
    gate = compute_qualification_profile(qualification)

    def admission(case: WorkspaceCase) -> tuple[str, dict[str, Any]] | None:
        if require_qualification and case.split == "held_out" and gate["qualification_status"] != "QUALIFIED":
            return "qualification_gate", {"qualification_status": gate["qualification_status"],
                                         "normal_summary": gate["normal_summary"], "missing_reasons": gate["missing_reasons"]}
        return None

    def agent(session: AgentSession, strategy: str) -> dict[str, Any] | None:
        if strategy in DIRECT:
            return session.run_role(public_task_packet(session.case))
        return _delegated_agent(session, strategy, planner=planner, capability_counts=counts,
                                practical=budget_mode == "practical")

    return run_suite(
        experiment=EXPERIMENT_ID, selected=selected, strategies=chosen, seeds=SEEDS[:trials],
        manifest_hash=manifest["manifest_hash"], worker=profile, orchestrator=planner,
        orchestrator_strategies={"asymmetric_delegation"}, budget_for=lambda case: coding_budget(case.category, budget_mode),
        execute_agent=agent, cell_admission=admission, config={
            "split": split or "all", "num_ctx": num_ctx, "temperature": temperature, "budget_mode": budget_mode,
            "ablation_only": ablation_only, "qualification_gate_enabled": require_qualification,
            "qualification_status": gate["qualification_status"],
            "capability_observations": counts if set(chosen) & AWARE else None,
        }, api_key=api_key, persist=persist, run_id=run_id, resume_run_id=resume_run_id, db_path=db_path,
        out_dir=out_dir, workspace_root=workspace_root, model_fn=model_fn, input_token_counter=input_token_counter,
        on_event=on_event, cancel_event=cancel_event,
    )
