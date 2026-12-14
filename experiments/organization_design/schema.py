"""Public-only organization contract for planning and executor admission.

This validator does not run tools, inspect a workspace, or trust model output as
evidence. The executor must enforce the admitted scopes and remaining budget,
validate actual artifact payloads, and use a separate sealed evaluator.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from graphlib import CycleError, TopologicalSorter
from itertools import combinations
import json
import re
from typing import Any

from core.tools import TOOL_SPECS

PATTERNS = (
    "direct", "sequential_pipeline", "independent_branches", "hypothesis_investigation",
    "competing_solutions", "impl_and_review", "prototype_and_qualification", "bounded_adaptive_repair",
)
ROLES = ("worker", "investigator", "implementer", "reviewer", "integrator", "selector", "tester_public")
EDITING_ROLES = {"worker", "implementer", "integrator"}
ARTIFACT_TYPES = (
    "code_patch", "diagnostic_report", "hypothesis_matrix", "interface_contract",
    "review_verdict", "selection_decision", "public_test_report",
)
ROLE_ARTIFACTS = {
    "investigator": ("hypothesis_matrix", "diagnostic_report"),
    "reviewer": ("review_verdict",),
    "selector": ("selection_decision",),
    "tester_public": ("public_test_report",),
}
TRIGGERS = ("on_pass", "on_fail", "on_review_issue", "on_hypothesis_confirmed")
REPAIR_TRIGGERS = {"on_fail", "on_review_issue"}
RECOVERY_TRIGGERS = ("node_failed", "public_test_failed", "review_rejected", "handoff_invalid")
RECOVERY_ACTIONS = ("scoped_repair", "restructure_once", "fallback_direct", "abort")
ORGANIZATION_TOOLS = (*TOOL_SPECS, "submit_final")
SELECTION_CRITERIA = ("test_public.py", "ast_valid", "diff_minimalism")
MAX_NODES = 6
MAX_NODE_REQUESTS = 16


@dataclass(frozen=True)
class OrgNodeSpec:
    id: str
    role: str
    title: str
    responsibility: str
    model_profile_id: str
    expected_artifact_type: str
    acceptance_checks: list[str]
    reasoning_effort: str | None = None
    read_scope: list[str] = field(default_factory=list)
    write_scope: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)
    max_requests: int = 1
    max_tokens_budget: int | None = None
    candidate_group: str | None = None
    logical_parallel_group: str | None = None
    condition: str | None = None

    @property
    def logical_parallel(self) -> bool:
        return self.logical_parallel_group is not None


@dataclass(frozen=True)
class HandoffArtifactSpec:
    artifact_id: str
    producer_node_id: str
    consumer_node_ids: list[str]
    artifact_type: str
    required_fields: list[str]


@dataclass(frozen=True)
class ConditionalRule:
    rule_id: str
    source_node_id: str
    trigger: str
    activate_node_ids: list[str] = field(default_factory=list)
    skip_node_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class RecoveryRule:
    rule_id: str
    trigger: str
    action: str
    max_attempts: int = 1


@dataclass(frozen=True)
class BudgetAllocation:
    """Token reservations within an envelope; unreserved balance is also usable."""

    total_token_cap: int | None = None
    planning_reserve_tokens: int = 0
    execution_tokens: int = MAX_NODES
    verification_reserve_tokens: int = 0
    max_total_nodes: int = MAX_NODES
    max_restructurings: int = 0


@dataclass(frozen=True)
class OrganizationSpec:
    org_id: str
    selected_pattern: str
    rationale: str
    nodes: list[OrgNodeSpec]
    version: str = "1.0"
    task_characteristics: dict[str, Any] = field(default_factory=dict)
    uncertainties: list[str] = field(default_factory=list)
    secondary_patterns: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    handoff_artifacts: list[HandoffArtifactSpec] = field(default_factory=list)
    conditional_rules: list[ConditionalRule] = field(default_factory=list)
    recovery_rules: list[RecoveryRule] = field(default_factory=list)
    budget_allocation: BudgetAllocation = field(default_factory=BudgetAllocation)
    stopping_conditions: list[str] = field(default_factory=list)
    final_acceptance_policy: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    error_codes: list[str]
    errors: list[str]
    spec: OrganizationSpec | None = None
    node_order: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return self.ok

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_TEXT = {"type": "string", "minLength": 1}
_MAYBE_TEXT = {**_TEXT, "type": ["string", "null"]}
_BOOL = {"type": "boolean"}
_REQUIRED = {"const": True, **_BOOL}
_NONNEGATIVE = {"type": "integer", "minimum": 0}
_POSITIVE_OR_NULL = {"type": ["integer", "null"], "minimum": 1}
_CHARACTERISTICS = ("complexity", "file_coupling", "ambiguity", "regression_risk", "estimated_files")


def _enum(values: Iterable[Any]) -> dict[str, Any]:
    return {"enum": list(values)}


def _array(items: dict[str, Any] = _TEXT, *, minimum: int = 0,
           maximum: int | None = None) -> dict[str, Any]:
    schema = {"type": "array", "items": items, "minItems": minimum}
    if items == _TEXT or "enum" in items:
        schema["uniqueItems"] = True
    if maximum is not None:
        schema["maxItems"] = maximum
    return schema


def _object(required: tuple[str, ...] = (), **properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_NODE_SCHEMA = _object(
    ("id", "responsibility", "model_profile_id", "acceptance_checks"),
    id=_TEXT, role=_enum(ROLES), title=_TEXT, responsibility=_TEXT, model_profile_id=_TEXT,
    reasoning_effort=_enum([None, "low", "medium", "high"]),
    read_scope=_array(), write_scope=_array(), allowed_tools=_array(_enum(ORGANIZATION_TOOLS)),
    depends_on=_array(), inputs=_array(), expected_artifact_type=_enum(ARTIFACT_TYPES),
    acceptance_checks=_array(minimum=1),
    max_requests={"type": "integer", "minimum": 1, "maximum": MAX_NODE_REQUESTS},
    max_tokens_budget=_POSITIVE_OR_NULL,
    candidate_group=_MAYBE_TEXT, logical_parallel_group=_MAYBE_TEXT, condition=_MAYBE_TEXT,
)
_HANDOFF_SCHEMA = _object(
    ("artifact_id", "producer_node_id", "consumer_node_ids", "artifact_type", "required_fields"),
    artifact_id=_TEXT, producer_node_id=_TEXT, consumer_node_ids=_array(minimum=1),
    artifact_type=_enum(ARTIFACT_TYPES), required_fields=_array(minimum=1),
)
_CONDITION_SCHEMA = _object(
    ("rule_id", "source_node_id", "trigger"), rule_id=_TEXT, source_node_id=_TEXT,
    trigger=_enum(TRIGGERS), activate_node_ids=_array(), skip_node_ids=_array(),
)
_RECOVERY_SCHEMA = _object(
    ("rule_id", "trigger", "action"), rule_id=_TEXT, trigger=_enum(RECOVERY_TRIGGERS),
    action=_enum(RECOVERY_ACTIONS), max_attempts={**_NONNEGATIVE, "maximum": 1},
)
_BUDGET_SCHEMA = _object(
    total_token_cap=_POSITIVE_OR_NULL, planning_reserve_tokens=_NONNEGATIVE,
    execution_tokens=_NONNEGATIVE, verification_reserve_tokens=_NONNEGATIVE,
    max_total_nodes={"type": "integer", "minimum": 1, "maximum": MAX_NODES},
    max_restructurings={**_NONNEGATIVE, "maximum": 1},
)
_POLICY_SCHEMA = _object(
    require_public_tests_if_present=_REQUIRED, require_ast_valid=_REQUIRED,
    require_scope_clean=_REQUIRED, selection_criteria=_array(),
)
ORGANIZATION_JSON_SCHEMA = _object(
    ("org_id", "selected_pattern", "rationale", "nodes"),
    org_id=_TEXT, version=_TEXT,
    task_characteristics=_object(
        **{key: {} for key in _CHARACTERISTICS[:-1]},
        estimated_files={**_NONNEGATIVE, "type": ["integer", "null"]},
    ),
    uncertainties=_array(), selected_pattern=_enum(PATTERNS), secondary_patterns=_array(_enum(PATTERNS)),
    rationale=_TEXT, assumptions=_array(), nodes=_array(_NODE_SCHEMA, minimum=1, maximum=MAX_NODES),
    handoff_artifacts=_array(_HANDOFF_SCHEMA), conditional_rules=_array(_CONDITION_SCHEMA),
    recovery_rules=_array(_RECOVERY_SCHEMA), budget_allocation=_BUDGET_SCHEMA,
    stopping_conditions=_array(), final_acceptance_policy=_POLICY_SCHEMA,
)

_POLICY_DEFAULTS = {
    "require_public_tests_if_present": True, "require_ast_valid": True, "require_scope_clean": True,
    "selection_criteria": [],
}
_STOPPING_DEFAULTS = ["budget_exhausted", "all_active_nodes_complete", "unrecoverable_failure"]
_PATH_FORBIDDEN = re.compile(r'[:*?"<>|\x00-\x1f]')
_HIDDEN_TEST_REFERENCE = re.compile(
    r"(?<![a-z0-9])(?:test[\W_]+hidden|hidden[\W_]+tests?)(?![a-z0-9])", re.IGNORECASE
)
_PRIVATE_REFERENCE = re.compile(
    r"(?<![a-z0-9])(?:test[\W_]+hidden|(?:hidden|private|sealed|evaluator)[\W_]+"
    r"(?:tests?|pytest|oracles?|checks?|assertions?|fixtures?|outputs?|results?|evidence|"
    r"artifacts?|expectations?|regressions?|evaluator)|gold[\W_]+(?:solutions?|files?|patch(?:es)?|final))(?![a-z0-9])",
    re.IGNORECASE,
)


def normalize_organization_dict(value: Mapping[str, Any]) -> dict[str, Any]:
    """Copy a submitted plan and fill omissions, never replace explicitly invalid values.

    Scope grants are explicit: omitted reads cover only the declared writes;
    omitted tools derive from those scopes and still need the host's allowlist.
    An omitted/null condition inherits the ID of its sole activating rule.
    """
    data = deepcopy(dict(value))
    if "primary_pattern" in data and ("selected_pattern" not in data
                                     or data["primary_pattern"] == data["selected_pattern"]):
        data.setdefault("selected_pattern", data.pop("primary_pattern"))
    for key, default in (
        ("version", "1.0"), ("task_characteristics", {}), ("uncertainties", []),
        ("secondary_patterns", []), ("assumptions", []), ("handoff_artifacts", []),
        ("conditional_rules", []), ("recovery_rules", []), ("budget_allocation", {}),
        ("stopping_conditions", list(_STOPPING_DEFAULTS)), ("final_acceptance_policy", {}),
    ):
        data.setdefault(key, default)

    activations: dict[str, list[str]] = {}
    condition_rules = data["conditional_rules"]
    if isinstance(condition_rules, list):
        for rule in condition_rules:
            if not isinstance(rule, dict):
                continue
            targets = rule.setdefault("activate_node_ids", [])
            rule.setdefault("skip_node_ids", [])
            if isinstance(rule.get("rule_id"), str) and isinstance(targets, list):
                for target in targets:
                    if isinstance(target, str):
                        activations.setdefault(target, []).append(rule["rule_id"])

    nodes = data.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            key = node.get("id")
            role = node.setdefault("role", "worker")
            writes = node.setdefault("write_scope", [])
            reads = node.setdefault("read_scope", list(writes) if isinstance(writes, list) else [])
            tools = ["read_file"] if reads else []
            if writes and isinstance(role, str) and role in EDITING_ROLES:
                tools.append("edit_file")
            node.setdefault("allowed_tools", [*tools, "submit_final"])
            expected = ROLE_ARTIFACTS.get(role, ()) if isinstance(role, str) else ()
            node.setdefault("expected_artifact_type", expected[0] if expected else
                            ("code_patch" if writes else "diagnostic_report"))
            for name, default in (
                ("title", key), ("reasoning_effort", None), ("depends_on", []), ("inputs", []),
                ("max_requests", 4 if writes else 2 if reads else 1), ("max_tokens_budget", None),
                ("candidate_group", None), ("logical_parallel_group", None), ("condition", None),
            ):
                node.setdefault(name, default)
            targets = activations.get(key, []) if isinstance(key, str) else []
            if node["condition"] is None and len(targets) == 1:
                node["condition"] = targets[0]
            for scope in ("read_scope", "write_scope"):
                if isinstance(node[scope], list):
                    node[scope] = [p.replace("\\", "/") if isinstance(p, str) else p for p in node[scope]]

    recovery = data["recovery_rules"]
    restructures = False
    if isinstance(recovery, list):
        for rule in recovery:
            if isinstance(rule, dict):
                action = rule.get("action")
                attempts = rule.setdefault("max_attempts", 0 if action == "abort" else 1)
                restructures |= action == "restructure_once" and type(attempts) is int and attempts == 1
    budget = data["budget_allocation"]
    if isinstance(budget, dict):
        defaults = asdict(BudgetAllocation(max_restructurings=int(restructures)))
        del defaults["execution_tokens"]
        for key, default in defaults.items():
            budget.setdefault(key, default)
        tokens, planning, verification = (budget[key] for key in (
            "total_token_cap", "planning_reserve_tokens", "verification_reserve_tokens"))
        token_caps = [node["max_tokens_budget"] for node in (nodes if isinstance(nodes, list) else [])
                      if isinstance(node, dict)]
        default_execution = (max(0, tokens - planning - verification)
                             if all(type(n) is int for n in (tokens, planning, verification))
                             else sum(n if type(n) is int and n > 0 else 1 for n in token_caps))
        budget.setdefault("execution_tokens", default_execution)
    policy = data["final_acceptance_policy"]
    if isinstance(policy, dict):
        for key, default in deepcopy(_POLICY_DEFAULTS).items():
            policy.setdefault(key, default)
    return data


@dataclass
class _Issues:
    codes: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)

    def add(self, code: str, message: str) -> None:
        if code not in self.codes:
            self.codes.append(code)
        self.messages.append(message)


def _check_shape(value: Any, schema: dict[str, Any], path: str, issues: _Issues,
                 code: str = "invalid_schema") -> None:
    if not schema:
        return
    types = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
    kinds = schema.get("type", [])
    if isinstance(kinds, str):
        kinds = [kinds]
    if (kinds and type(value) not in {types[kind] for kind in kinds}
            or "enum" in schema and value not in schema["enum"]
            or schema.get("const") is True and value is not True):
        issues.add(code, f"{path} has an invalid type or value: {value!r}.")
        if code == "unknown_tool" and isinstance(value, str) and _HIDDEN_TEST_REFERENCE.search(value):
            issues.add("unauthorized_test_modification", f"{path} cannot request hidden tests.")
        return
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in sorted(value.keys() - properties.keys()):
            issues.add(code, f"{path}.{key} is not supported.")
            if (path.startswith(("org.nodes", "org.final_acceptance_policy"))
                    and isinstance(key, str) and _HIDDEN_TEST_REFERENCE.search(key)):
                issues.add("unauthorized_test_modification", f"{path}.{key} cannot require hidden tests.")
        for key, child in properties.items():
            child_code = _FIELD_CODES.get(key, code)
            if key in value:
                child_path = f"{path}.{key}"
                _check_shape(value[key], child, child_path, issues, child_code)
            elif key in schema.get("required", []):
                issues.add(child_code, f"{path}.{key} is required.")
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            issues.add(code, f"{path} has an invalid number of entries ({len(value)}).")
            return
        if schema.get("uniqueItems") and any(item in value[:i] for i, item in enumerate(value)):
            issues.add(code, f"{path} must not repeat entries.")
        for i, item in enumerate(value):
            _check_shape(item, schema["items"], f"{path}[{i}]", issues, code if path != "org.nodes" else "invalid_schema")
    if isinstance(value, str) and schema.get("minLength") and not value.strip():
        issues.add(code, f"{path} must not be blank.")
    if type(value) is int and not schema.get("minimum", value) <= value <= schema.get("maximum", value):
        issues.add(code, f"{path} is outside its allowed bounds.")


_FIELD_CODES = {
    "allowed_tools": "unknown_tool", "model_profile_id": "invalid_model_profile",
    "read_scope": "unauthorized_file_access", "write_scope": "unauthorized_file_access",
    "depends_on": "dependency_cycle", "inputs": "missing_required_artifact",
    "handoff_artifacts": "missing_required_artifact", "expected_artifact_type": "missing_required_artifact",
    "conditional_rules": "invalid_conditional_branch", "condition": "invalid_conditional_branch",
    "nodes": "unbounded_retries", "max_requests": "unbounded_retries", "max_attempts": "unbounded_retries",
    "max_restructurings": "unbounded_retries", "max_total_nodes": "unbounded_retries",
    "max_tokens_budget": "impossible_budget_allocation", "budget_allocation": "impossible_budget_allocation",
    "final_acceptance_policy": "unsupported_acceptance_condition",
    "acceptance_checks": "unsupported_acceptance_condition",
}


def _scoped_path(path: str) -> str | None:
    parts = path.replace("\\", "/").split("/")
    if (_PATH_FORBIDDEN.search(path) or any(not part or part in {".", ".."} or
            part != part.strip() or part.endswith(".") for part in parts)):
        return None
    return "/".join(parts)


def _basename(path: str) -> str:
    return path.rsplit("/", 1)[-1].rstrip(" .").casefold()


def _writes_code(node: OrgNodeSpec) -> bool:
    return bool(node.role in EDITING_ROLES and node.write_scope and "edit_file" in node.allowed_tools
                and node.expected_artifact_type == "code_patch")


def _check_permissions(spec: OrganizationSpec, agent_files: Iterable[str], editable_files: Iterable[str],
                       profiles: Iterable[str], allowed_tools: Iterable[str], issues: _Issues) -> None:
    files = {_scoped_path(path) for path in agent_files} - {None}
    writable = (files & {_scoped_path(path) for path in editable_files})
    available_tools, available_profiles = set(allowed_tools), set(profiles)
    for node in spec.nodes:
        if node.model_profile_id not in available_profiles:
            issues.add("invalid_model_profile", f"{node.id}: unavailable profile {node.model_profile_id!r}.")
        for tool in node.allowed_tools:
            if tool not in available_tools or tool == "edit_file" and node.role not in EDITING_ROLES:
                issues.add("unknown_tool", f"{node.id}: tool {tool!r} is not admitted for role {node.role!r}.")
        for path in node.read_scope:
            if path not in files or _basename(path) == "test_hidden.py":
                issues.add("unauthorized_file_access", f"{node.id}: {path!r} is outside the public read scope.")
        for path in node.write_scope:
            test = _basename(path) in {"test_public.py", "test_hidden.py"}
            if test:
                issues.add("unauthorized_test_modification", f"{node.id}: must not write test file {path!r}.")
            if test or path not in writable or node.role not in EDITING_ROLES:
                issues.add("unauthorized_file_access", f"{node.id}: {path!r} is outside the permitted write scope.")
        if node.write_scope and "edit_file" not in node.allowed_tools:
            issues.add("unexecutable_mandatory_responsibility", f"{node.id}: writes declared without edit_file.")
        if node.role in ROLE_ARTIFACTS and node.expected_artifact_type not in ROLE_ARTIFACTS[node.role]:
            issues.add("missing_required_artifact", f"{node.id}: wrong artifact type for role {node.role!r}.")
        _check_public_evidence([node.responsibility, *node.acceptance_checks, *node.inputs], node.id, issues)
    for artifact in spec.handoff_artifacts:
        _check_public_evidence([artifact.artifact_id, *artifact.required_fields], artifact.artifact_id, issues)
    _check_public_evidence(spec.final_acceptance_policy["selection_criteria"], "final acceptance", issues)


def _check_public_evidence(values: list[str], owner: str, issues: _Issues) -> None:
    for value in values:
        if _PRIVATE_REFERENCE.search(value):
            issues.add("unsupported_acceptance_condition", f"{owner}: online evidence must be public: {value!r}.")
            if _HIDDEN_TEST_REFERENCE.search(value):
                issues.add("unauthorized_test_modification", f"{owner}: cannot require hidden tests.")


def _topological_order(deps: dict[str, set[str]]) -> list[str]:
    graph = TopologicalSorter({key: sorted(deps[key]) for key in sorted(deps)})
    graph.prepare()
    order = []
    while graph.is_active():
        ready = sorted(graph.get_ready())
        order.extend(ready)
        graph.done(*ready)
    return order


def _controls(spec: OrganizationSpec, deps: dict[str, set[str]], issues: _Issues) -> tuple[
    dict[str, set[str]], dict[str, ConditionalRule], dict[str, list[ConditionalRule]]
]:
    graph = {key: set(parents) for key, parents in deps.items()}
    activating: dict[str, ConditionalRule] = {}
    skipping: dict[str, list[ConditionalRule]] = {key: [] for key in deps}
    ids: set[str] = set()
    nodes = {node.id: node for node in spec.nodes}
    for rule in spec.conditional_rules:
        on, off, source = set(rule.activate_node_ids), set(rule.skip_node_ids), rule.source_node_id
        special_role = {"on_review_issue": "reviewer", "on_hypothesis_confirmed": "investigator"}.get(rule.trigger)
        if (rule.rule_id in ids or not (on | off) or on & off or source in on | off
                or source not in nodes or (on | off) - nodes.keys()):
            issues.add("invalid_conditional_branch", f"{rule.rule_id}: duplicate ID, unknown node or conflicting branch.")
        elif special_role and nodes[source].role != special_role:
            issues.add("invalid_conditional_branch", f"{rule.rule_id}: {rule.trigger} requires a {special_role} source.")
        ids.add(rule.rule_id)
        if source not in nodes:
            continue
        for target in sorted((on | off) & nodes.keys()):
            graph[target].add(source)
            if target in off:
                skipping[target].append(rule)
            if target in on:
                if target in activating:
                    issues.add("invalid_conditional_branch", f"{target}: more than one rule activates this node.")
                else:
                    activating[target] = rule
    for node in nodes.values():
        rule = activating.get(node.id)
        if node.condition != (rule.rule_id if rule else None):
            issues.add("invalid_conditional_branch", f"{node.id}: condition must name its activating rule.")
            issues.add("unexecutable_mandatory_responsibility", f"{node.id}: condition has no matching activation.")
    return graph, activating, skipping


def _handoffs(spec: OrganizationSpec, nodes: dict[str, OrgNodeSpec], upstream: dict[str, set[str]],
              issues: _Issues) -> dict[tuple[str, str], list[HandoffArtifactSpec]]:
    ids = {}
    edges: dict[tuple[str, str], list[HandoffArtifactSpec]] = {}
    for artifact in spec.handoff_artifacts:
        key = artifact.artifact_id
        producer = nodes.get(artifact.producer_node_id)
        if key in ids or not producer or producer.expected_artifact_type != artifact.artifact_type:
            issues.add("missing_required_artifact", f"{key}: duplicate ID, unknown producer or artifact type mismatch.")
            continue
        ids[key] = artifact
        for target in artifact.consumer_node_ids:
            consumer = nodes.get(target)
            if not consumer or key not in consumer.inputs or producer.id not in upstream[target]:
                issues.add("missing_required_artifact", f"{key}: {target!r} must list the input and depend on its producer.")
            else:
                edges.setdefault((producer.id, target), []).append(artifact)
    for node in nodes.values():
        for key in node.inputs:
            artifact = ids.get(key)
            if not artifact or node.id not in artifact.consumer_node_ids:
                issues.add("missing_required_artifact", f"{node.id}: no declared handoff for input {key!r}.")
    return edges


def _reachability(order: list[str], nodes: dict[str, OrgNodeSpec], deps: dict[str, set[str]], mandatory: set[str],
                  activating: dict[str, ConditionalRule], skipping: dict[str, list[ConditionalRule]],
                  edges: dict[tuple[str, str], list[HandoffArtifactSpec]], issues: _Issues) -> None:
    # Explore possible outcomes, not model behavior; at most six nodes are admitted.
    outcomes: dict[str, str] = {}
    reached: set[str] = set()
    conflicted: set[str] = set()
    healthy_path = False
    producers = {key: {src for src, dst in edges if dst == key} for key in nodes}
    extra = {"reviewer": "on_review_issue", "investigator": "on_hypothesis_confirmed"}

    def fires(rule: ConditionalRule) -> bool:
        return outcomes.get(rule.source_node_id) == rule.trigger

    def visit(index: int) -> None:
        nonlocal healthy_path
        if index == len(order):
            healthy_path |= mandatory <= outcomes.keys() and all(
                trigger not in REPAIR_TRIGGERS for trigger in outcomes.values())
            return
        key = order[index]
        active = key not in activating or fires(activating[key])
        skip = any(fires(rule) for rule in skipping[key])
        if active and skip and key in activating:
            conflicted.add(key)
        if (not active or skip or not deps[key] <= outcomes.keys()
                or any(outcomes.get(src) in (None, "on_fail") for src in producers[key])):
            visit(index + 1)
            return
        reached.add(key)
        choices = ("on_pass", "on_fail")
        if nodes[key].role in extra:
            choices = (*choices, extra[nodes[key].role])
        for outcome in choices:
            outcomes[key] = outcome
            visit(index + 1)
        del outcomes[key]

    visit(0)
    for key in sorted(conflicted):
        issues.add("invalid_conditional_branch", f"{key}: simultaneously activated and skipped on a possible path.")
    for key in sorted(nodes.keys() - reached):
        code = "unexecutable_mandatory_responsibility" if key in mandatory else "invalid_conditional_branch"
        issues.add(code, f"{key}: no outcome path makes this node executable.")
    if not healthy_path and mandatory <= reached:
        issues.add("unexecutable_mandatory_responsibility", "No outcome path reaches all mandatory nodes without a failure.")


def _effective_mandatory(order: list[str], activating: dict[str, ConditionalRule]) -> set[str]:
    mandatory: set[str] = set()
    for key in order:
        rule = activating.get(key)
        if rule is None or rule.trigger not in REPAIR_TRIGGERS and rule.source_node_id in mandatory:
            mandatory.add(key)
    return mandatory


def _check_ownership(spec: OrganizationSpec, upstream: dict[str, set[str]],
                     activating: dict[str, ConditionalRule], issues: _Issues) -> None:
    def repairs(later: OrgNodeSpec, earlier: OrgNodeSpec) -> bool:
        rule = activating.get(later.id)
        return bool(rule and rule.trigger in REPAIR_TRIGGERS and (
            rule.source_node_id == earlier.id or earlier.id in upstream[rule.source_node_id]))

    for left, right in combinations(spec.nodes, 2):
        overlap = set(left.write_scope) & set(right.write_scope)
        if not overlap:
            continue
        parallel = left.logical_parallel and left.logical_parallel_group == right.logical_parallel_group
        ordered = (left.id in upstream[right.id] or right.id in upstream[left.id]
                   or repairs(left, right) or repairs(right, left))
        isolated = left.candidate_group is not None and left.candidate_group == right.candidate_group
        if parallel or not (ordered or isolated):
            issues.add("contradictory_ownership", f"{left.id} and {right.id} share writes to {sorted(overlap)}.")


def _check_patterns(spec: OrganizationSpec, nodes: dict[str, OrgNodeSpec], upstream: dict[str, set[str]],
                    control_ancestors: dict[str, set[str]], mandatory_order: list[str],
                    edges: dict[tuple[str, str], list[HandoffArtifactSpec]], issues: _Issues) -> None:
    patterns = {spec.selected_pattern, *spec.secondary_patterns}
    writers = [node for node in spec.nodes if _writes_code(node)]
    if "direct" in patterns and len(nodes) != 1:
        issues.add("unexecutable_mandatory_responsibility", "direct must have exactly one node.")
    if "sequential_pipeline" in patterns and (not edges or patterns == {"sequential_pipeline"} and (
            len(mandatory_order) < 2 or any(edge not in edges for edge in zip(mandatory_order, mandatory_order[1:])))):
        issues.add("missing_required_artifact", "Sequential pipeline stages need ordered, typed handoffs.")
    if "hypothesis_investigation" in patterns and not any(
        nodes[src].role == "investigator" and _writes_code(nodes[dst]) and any(
            {"hypotheses", "evidence"} <= set(artifact.required_fields) for artifact in artifacts)
        for (src, dst), artifacts in edges.items()
    ):
        issues.add("missing_required_artifact", "An investigation must hand the implementer hypotheses and evidence.")
    if "impl_and_review" in patterns and not any(
        node.role == "reviewer" and any(writer.id in upstream[node.id] for writer in writers) for node in spec.nodes
    ):
        issues.add("unexecutable_mandatory_responsibility", "Implementation and review needs a downstream reviewer.")
    if "prototype_and_qualification" in patterns and not any(
        _writes_code(nodes[dst]) and any(artifact.artifact_type == "interface_contract" for artifact in artifacts)
        for (_, dst), artifacts in edges.items()
    ):
        issues.add("missing_required_artifact", "Expansion must consume a prerequisite prototype's interface contract.")
    if "bounded_adaptive_repair" in patterns and not any(
        rule.action == "restructure_once" and rule.max_attempts == 1 for rule in spec.recovery_rules
    ):
        issues.add("unexecutable_mandatory_responsibility", "Adaptive repair requires one observed-failure restructure rule.")

    candidates: dict[str, list[OrgNodeSpec]] = {}
    branches: dict[str, list[OrgNodeSpec]] = {}
    for node in spec.nodes:
        if node.candidate_group is not None:
            candidates.setdefault(node.candidate_group, []).append(node)
        if node.logical_parallel_group is not None:
            branches.setdefault(node.logical_parallel_group, []).append(node)
    if "competing_solutions" in patterns and not candidates:
        issues.add("missing_required_artifact", "Competing solutions requires an isolated candidate group.")
    if "independent_branches" in patterns and not branches:
        issues.add("missing_required_artifact", "Independent branches requires a logical parallel group.")
    public_tests = {"test_public.py", "public_tests"}
    for key, group in candidates.items():
        if (len(group) != 2 or not all(_writes_code(node) for node in group)
                or not set(group[0].write_scope) & set(group[1].write_scope)
                or any(left.id in control_ancestors[right.id] for left in group for right in group)):
            issues.add("unexecutable_mandatory_responsibility",
                       f"{key}: a candidate group needs two independent code producers with overlapping scope.")
        selectors = [node for node in spec.nodes if node.role == "selector" and
                     all((candidate.id, node.id) in edges for candidate in group)]
        if not selectors:
            issues.add("missing_required_artifact", f"{key}: no downstream selector consumes both candidate patches.")
        elif len(selectors) > 1:
            issues.add("unexecutable_mandatory_responsibility", f"{key}: a candidate group has multiple selectors.")
        for selector in selectors:
            checks = set(spec.final_acceptance_policy["selection_criteria"]) | set(selector.acceptance_checks)
            if not checks & public_tests or not set(SELECTION_CRITERIA[1:]) <= checks:
                issues.add("unsupported_acceptance_condition",
                           f"{selector.id}: use public tests, ast_valid and diff_minimalism to select a candidate.")
    for key, group in branches.items():
        if (len(group) < 2 or not all(_writes_code(node) for node in group)
                or any(left.id in control_ancestors[right.id] for left in group for right in group)):
            issues.add("unexecutable_mandatory_responsibility",
                       f"{key}: a parallel group needs independent file-scoped code producers.")
        if not any(node.role == "integrator" and all((branch.id, node.id) in edges for branch in group)
                   for node in spec.nodes):
            issues.add("missing_required_artifact", f"{key}: no downstream integrator consumes every branch patch.")


def _check_budget(spec: OrganizationSpec, mandatory: set[str], remaining_budget: Mapping[str, int | None],
                  issues: _Issues) -> None:
    budget = spec.budget_allocation
    if len(spec.nodes) > budget.max_total_nodes:
        issues.add("unbounded_retries", "Node count exceeds max_total_nodes.")
    if len({rule.rule_id for rule in spec.recovery_rules}) != len(spec.recovery_rules):
        issues.add("invalid_schema", "Recovery rule IDs must be distinct.")
    if any(rule.action == "restructure_once" and rule.max_attempts > budget.max_restructurings
           for rule in spec.recovery_rules):
        issues.add("unbounded_retries", "Restructure attempts exceed the organization limit.")
    if any(rule.action == "abort" and rule.max_attempts for rule in spec.recovery_rules):
        issues.add("unbounded_retries", "Abort cannot request another attempt.")
    if not isinstance(remaining_budget, Mapping) or remaining_budget.keys() - {"tokens", "requests"}:
        issues.add("impossible_budget_allocation", "Remaining budget must be a mapping of tokens and requests.")
        return
    tokens, requests = remaining_budget.get("tokens"), remaining_budget.get("requests")
    if any(n is not None and (type(n) is not int or n < 0) for n in (tokens, requests)):
        issues.add("impossible_budget_allocation", "Remaining tokens and requests must be nonnegative integers or null.")
        return
    required = [node for node in spec.nodes if node.id in mandatory]
    token_minimum = sum(node.max_tokens_budget or 1 for node in required)
    request_allocation = sum(node.max_requests for node in required)
    allocated = budget.planning_reserve_tokens + budget.execution_tokens + budget.verification_reserve_tokens
    if (token_minimum > budget.execution_tokens
            or budget.total_token_cap is not None and allocated > budget.total_token_cap
            or tokens is not None and max(allocated, budget.total_token_cap or 0) > tokens
            or requests is not None and request_allocation > requests):
        issues.add("impossible_budget_allocation",
                   f"Mandatory nodes reserve {token_minimum} tokens and {request_allocation} requests; "
                   f"plan allocates {allocated} tokens (execution {budget.execution_tokens}, cap {budget.total_token_cap}); "
                   f"remaining: {tokens} tokens, {requests} requests.")


def validate_organization(
    organization: OrganizationSpec | Mapping[str, Any], *, agent_files: Iterable[str],
    editable_files: Iterable[str], available_profiles: Iterable[str],
    allowed_tools: Iterable[str] = ORGANIZATION_TOOLS, remaining_budget: Mapping[str, int | None] | None = None,
    edits_required: bool | None = None,
) -> ValidationResult:
    """Admit a plan against the host's public paths, tools, profiles and remaining ledger.

    ``remaining_budget`` uses ``tokens`` and ``requests`` (null means uncapped).
    Explicit mandatory node caps reserve capacity, with a one-token floor for
    unspecified node token caps. Reservations do not cap use of the unreserved
    balance; optional repair is charged only if attempted.
    A dependency orders attempts; an input further requires a valid producer
    artifact. A node has one terminal trigger and one optional activating rule.
    """
    issues = _Issues()
    try:
        raw = organization.to_dict() if isinstance(organization, OrganizationSpec) else organization
        if not isinstance(raw, Mapping):
            raise TypeError("Expected one organization object.")
        data = normalize_organization_dict(raw)
        json.dumps(data, allow_nan=False, sort_keys=True)
    except (TypeError, ValueError, RecursionError) as exc:
        return ValidationResult(False, ["invalid_schema"], [str(exc)])
    _check_shape(data, ORGANIZATION_JSON_SCHEMA, "org", issues)
    if issues.codes:
        return ValidationResult(False, issues.codes, issues.messages)

    spec = OrganizationSpec(**{**data, "nodes": [OrgNodeSpec(**item) for item in data["nodes"]],
                               "handoff_artifacts": [HandoffArtifactSpec(**item) for item in data["handoff_artifacts"]],
                               "conditional_rules": [ConditionalRule(**item) for item in data["conditional_rules"]],
                               "recovery_rules": [RecoveryRule(**item) for item in data["recovery_rules"]],
                               "budget_allocation": BudgetAllocation(**data["budget_allocation"])})
    if spec.selected_pattern in spec.secondary_patterns:
        issues.add("invalid_schema", "Do not repeat the primary pattern as a secondary pattern.")
    editable = set(editable_files)
    _check_permissions(spec, agent_files, editable, available_profiles, allowed_tools, issues)

    nodes = {node.id: node for node in spec.nodes}
    if len(nodes) != len(spec.nodes):
        issues.add("invalid_schema", "Node IDs must be distinct.")
    deps = {}
    for key, node in nodes.items():
        unknown = set(node.depends_on) - nodes.keys()
        if unknown:
            issues.add("dependency_cycle", f"{key}: unknown dependencies {sorted(unknown)}.")
        deps[key] = set(node.depends_on) & nodes.keys()
    graph, activating, skipping = _controls(spec, deps, issues)
    try:
        order = _topological_order(graph)
    except CycleError:
        issues.add("dependency_cycle", "Dependencies and conditional rules contain a cycle.")
        return ValidationResult(False, issues.codes, issues.messages)
    upstream: dict[str, set[str]] = {}
    control_ancestors: dict[str, set[str]] = {}
    for key in order:
        upstream[key] = deps[key].union(*(upstream[parent] for parent in deps[key]))
        control_ancestors[key] = graph[key].union(*(control_ancestors[parent] for parent in graph[key]))
    edges = _handoffs(spec, nodes, upstream, issues)
    mandatory = _effective_mandatory(order, activating)
    must_edit = bool(editable) if edits_required is None else edits_required
    if must_edit and not any(_writes_code(node) and node.id in mandatory for node in spec.nodes):
        issues.add("unexecutable_mandatory_responsibility", "An editing task needs a mandatory, scoped code producer.")
    _reachability(order, nodes, deps, mandatory, activating, skipping, edges, issues)
    _check_ownership(spec, upstream, activating, issues)
    _check_patterns(spec, nodes, upstream, control_ancestors, [key for key in order if key in mandatory], edges, issues)
    _check_budget(spec, mandatory, {} if remaining_budget is None else remaining_budget, issues)
    if issues.codes:
        return ValidationResult(False, issues.codes, issues.messages)
    return ValidationResult(True, [], [], spec, order)
