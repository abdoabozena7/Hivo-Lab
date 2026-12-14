"""Frozen planning rubrics and new public/sealed Experiment 6 fixtures."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
import re
from typing import Any

from experiments.qualification.cases import PUBLIC_TEST_PATH, WorkspaceCase, text
from experiments.qualification.experiment import _json_object

from .schema import EDITING_ROLES, ORGANIZATION_TOOLS, validate_organization

PLANNING_WORKER = "worker"
PLANNING_EXECUTION_BUDGET = {"tokens": 14000, "requests": 24}
PUBLIC_CHECKS = {"test_public.py", "public_tests"}
_TOOL_TEXT = re.compile(r"\b(?:CALL\s+\S+|repo_browser\.\w+|apply_patch|container\.exec)\s*(?:[:({]|$)", re.I)


class FinalOnlyToolCall(ValueError):
    """A tool action cannot be accepted as a final-only result."""


def _final_json(raw: Any) -> dict[str, Any]:
    result = _json_object(raw)
    if "tool_calls" in result or "arguments" in result and any(key in result for key in ("tool", "name", "action")):
        raise FinalOnlyToolCall("The JSON object is a tool action.")
    return result


def decode_final_object(raw: Any) -> tuple[dict[str, Any], bool]:
    """Read one strict JSON object with optional brief prose, FINAL, or a JSON fence."""
    if not isinstance(raw, str):
        return _final_json(raw), False
    content = raw.strip()
    try:
        return _final_json(content), False
    except FinalOnlyToolCall:
        raise
    except ValueError:
        pass
    start = content.find("{")
    if start < 0:
        raise ValueError("Expected one JSON object.")
    prefix = content[:start].strip()
    if _TOOL_TEXT.search(prefix) or re.search(r"(?m)^\s*CALL(?:\s|$)", prefix):
        raise FinalOnlyToolCall("The response uses a workspace action prefix.")
    if len(prefix) > 320 or prefix.startswith(("[", '"')):
        raise ValueError("Expected an object with at most a brief prose prefix.")
    opening_fence = re.search(r"```(?:json)?\s*(?:FINAL\s*)?$", prefix, re.I)
    if "```" in prefix and not opening_fence:
        raise ValueError("Expected one JSON fence.")
    if opening_fence and prefix[:opening_fence.start()].count("```"):
        raise ValueError("Expected one JSON fence.")
    _, length = json.JSONDecoder().raw_decode(content[start:])
    suffix = content[start + length:].strip()
    if suffix != ("```" if opening_fence else ""):
        raise ValueError("Unexpected content after the JSON object.")
    return _final_json(content[start:start + length]), True


@dataclass(frozen=True)
class RequirementScope:
    roles: tuple[str, ...]
    writes: tuple[str, ...] = ()
    reads: tuple[str, ...] = ()
    verification: bool = False
    minimum_matches: int = 1


@dataclass(frozen=True)
class PlanningCase:
    case_id: str
    split: str
    title: str
    archetype: str
    task: str
    source_files: dict[str, str]
    public_test_content: str
    editable_files: tuple[str, ...]
    requirement_ids: dict[str, str]
    acceptable_patterns: tuple[str, ...]
    direct_is_gold: bool
    min_nodes: int
    max_nodes: int
    required_roles: tuple[str, ...]
    forbid_roles: tuple[str, ...]
    must_cover_files: tuple[str, ...]
    gold_organization: dict[str, Any]
    requirement_scopes: dict[str, RequirementScope]
    stage_floors: dict[str, tuple[int, int]]
    required_patterns: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        return self.case_id

    @property
    def category(self) -> str:
        return self.archetype

    @property
    def agent_files(self) -> dict[str, str]:
        return {**self.source_files, PUBLIC_TEST_PATH: self.public_test_content}

    def to_metadata(self) -> dict[str, Any]:
        return {
            "id": self.id, "case_id": self.id, "split": self.split, "title": self.title,
            "category": self.archetype, "archetype": self.archetype, "task": self.task,
            "editable_files": list(self.editable_files), "requirement_ids": self.requirement_ids,
        }


def evaluate_planning_proposal(
    case: PlanningCase, raw_output: Any, *, available_profiles: tuple[str, ...] = (PLANNING_WORKER,),
    allowed_tools: tuple[str, ...] = ORGANIZATION_TOOLS,
    remaining_budget: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    """Score only the observable proposal, without executing it or asking a model judge."""
    budget = PLANNING_EXECUTION_BUDGET if remaining_budget is None else remaining_budget
    checks = dict.fromkeys((
        "pattern_appropriate", "requirements_covered", "scope_coverage_ok", "roles_appropriate",
        "verification_appropriate", "budget_feasible",
    ), False)
    result: dict[str, Any] = {
        "syntax_valid": False, "executable_valid": False, "semantic_adequacy": False,
        "unnecessary_coordination": False, "scorable": False, "criteria": checks,
        "decoder_tolerance": False, "organization_spec": None, "validation_errors": [], "error_codes": [],
    }
    try:
        proposal, tolerated = decode_final_object(raw_output)
    except (ValueError, TypeError, RecursionError) as exc:
        result.update(error_codes=["invalid_json"], validation_errors=[str(exc)])
        return result
    result.update(syntax_valid=True, decoder_tolerance=tolerated)
    raw_nodes = proposal.get("nodes")
    nodes_for_count = [node for node in raw_nodes if isinstance(node, dict)] if isinstance(raw_nodes, list) else []
    roles = [node.get("role", "worker") for node in nodes_for_count]
    distinct_evidence_roles = {"investigator", "reviewer", "selector", "tester_public"}
    gold_roles = Counter(node["role"] for node in case.gold_organization["nodes"])
    duplicate_evidence = any(
        sum(role == key for role in roles) > gold_roles[key] for key in distinct_evidence_roles
    )
    # A recognizable overbuilt graph is scorable for coordination even if admission rejects it.
    result["scorable"] = bool(nodes_for_count) and len(nodes_for_count) == len(raw_nodes) and all(
        isinstance(node.get("id"), str) and node["id"].strip() and isinstance(node.get("role", "worker"), str)
        for node in nodes_for_count
    )
    result["unnecessary_coordination"] = (
        len(nodes_for_count) > case.max_nodes or duplicate_evidence or any(role in case.forbid_roles for role in roles)
        or case.direct_is_gold and (len(nodes_for_count) > 1 or any(role not in EDITING_ROLES
                                                                  for role in roles if isinstance(role, str)))
    )
    validated = validate_organization(
        proposal, agent_files=case.agent_files, editable_files=case.editable_files,
        available_profiles=available_profiles, allowed_tools=allowed_tools, remaining_budget=budget,
    )
    result.update(executable_valid=validated.ok, validation_errors=validated.errors,
                  error_codes=validated.error_codes)
    if not validated.spec:
        return result

    spec = validated.spec
    result.update(organization_spec=spec.to_dict(), node_order=validated.node_order)
    patterns = {spec.selected_pattern, *spec.secondary_patterns}
    checks["pattern_appropriate"] = (spec.selected_pattern in case.acceptable_patterns
                                     and set(case.required_patterns) <= patterns)
    recovery_only = {node for rule in spec.conditional_rules if rule.trigger in {"on_fail", "on_review_issue"}
                     for node in rule.activate_node_ids}
    mandatory = []
    for node_id in validated.node_order:
        node = next(n for n in spec.nodes if n.id == node_id)
        controls = {rule.source_node_id for rule in spec.conditional_rules if node.id in rule.activate_node_ids}
        if node.id in recovery_only or recovery_only.intersection([*node.depends_on, *controls]):
            recovery_only.add(node.id)
        else:
            mandatory.append(node)
    checks["scope_coverage_ok"] = set(case.must_cover_files) <= {
        path for node in mandatory for path in node.write_scope
    }
    checks["roles_appropriate"] = (
        case.min_nodes <= len(spec.nodes) <= case.max_nodes and set(case.required_roles) <= {n.role for n in mandatory}
        and not result["unnecessary_coordination"]
    )
    if case.archetype == "public_green_review" and len(spec.nodes) > case.min_nodes:
        extra_work = len(mandatory) > case.min_nodes or not any(
            rule.trigger == "on_review_issue" and rule.activate_node_ids for rule in spec.conditional_rules
        )
        result["unnecessary_coordination"] |= extra_work
        checks["roles_appropriate"] &= not extra_work
    coverage: dict[str, list[str]] = {}
    verification = True
    for req, scope in case.requirement_scopes.items():
        matched = [
            node for node in mandatory if node.role in scope.roles
            and set(scope.writes) <= set(node.write_scope)
            and set(scope.reads) <= set(node.read_scope)
            and any(re.search(rf"(?<![\w-]){re.escape(req)}(?![\w-])", value)
                    for value in (node.responsibility, *node.acceptance_checks))
        ]
        coverage[req] = [node.id for node in matched]
        if scope.verification:
            verification &= any(PUBLIC_CHECKS.intersection(node.acceptance_checks) and (
                node.role in {"reviewer", "selector", "tester_public"}
                or "run_tests" in node.allowed_tools
            ) for node in matched)
    checks["requirements_covered"] = all(
        len(coverage[req]) >= scope.minimum_matches for req, scope in case.requirement_scopes.items()
    )
    if case.archetype == "failure_contingent_restructuring":
        verification &= any(rule.action == "restructure_once" and rule.trigger == "public_test_failed"
                            and rule.max_attempts == 1 for rule in spec.recovery_rules)
    checks["verification_appropriate"] = verification
    floored = [(node, case.stage_floors.get(node.role, (350, 1))) for node in mandatory]
    needed_tokens = sum(max(node.max_tokens_budget or 0, tokens) for node, (tokens, _) in floored)
    allocation = spec.budget_allocation
    checks["budget_feasible"] = (
        allocation.execution_tokens >= needed_tokens
        and all((node.max_tokens_budget is None or node.max_tokens_budget >= tokens)
                and node.max_requests >= requests for node, (tokens, requests) in floored)
    )
    result.update(semantic_adequacy=all(checks.values()), requirement_coverage=coverage)
    return result


_EDITORS = ("worker", "implementer", "integrator")
_FLOORS = {
    "worker": (650, 2), "implementer": (650, 2), "integrator": (550, 2),
    "investigator": (450, 1), "reviewer": (450, 1), "selector": (150, 1), "tester_public": (150, 1),
}


def _stage(
    key: str, req: str, action: str, *, writes: tuple[str, ...] = (), reads: tuple[str, ...] = (),
    role: str = "worker", kind: str | None = None, verify: bool = False, **kwargs: Any,
) -> dict[str, Any]:
    tools = (["read_file", "edit_file", "submit_final"] if writes else [])
    if verify and role in EDITING_ROLES:
        tools.append("run_tests")
    out = {
        "id": key, "role": role, "model_profile_id": PLANNING_WORKER, "responsibility": action,
        "acceptance_checks": [req, *(["test_public.py"] if verify else [])],
        "write_scope": list(writes), "read_scope": list(dict.fromkeys((*reads, *writes))),
        "allowed_tools": tools, "max_tokens_budget": _FLOORS[role][0], "max_requests": _FLOORS[role][1],
        **kwargs,
    }
    if kind:
        out["expected_artifact_type"] = kind
    return out


def _wire(
    key: str, source: dict[str, Any], *targets: dict[str, Any], kind: str = "code_patch",
    fields: tuple[str, ...] = ("changed_paths",),
) -> dict[str, Any]:
    for target in targets:
        target.setdefault("depends_on", []).append(source["id"])
        target.setdefault("inputs", []).append(key)
    return {"artifact_id": key, "producer_node_id": source["id"], "consumer_node_ids": [n["id"] for n in targets],
            "artifact_type": kind, "required_fields": list(fields)}


def _planning(
    case_id: str, title: str, archetype: str, task: str, sources: dict[str, str], public: str,
    pattern: str, requirements: dict[str, tuple[str, RequirementScope]], nodes: list[dict[str, Any]], *,
    handoffs: tuple[dict[str, Any], ...] = (), alternatives: tuple[str, ...] = (),
    secondary: tuple[str, ...] = (), max_nodes: int | None = None, **plan_fields: Any,
) -> PlanningCase:
    editable = tuple(dict.fromkeys(path for node in nodes for path in node["write_scope"]))
    roles = tuple(dict.fromkeys(node["role"] for node in nodes if node["role"] not in EDITING_ROLES))
    gold = {
        "org_id": case_id, "selected_pattern": pattern, "secondary_patterns": list(secondary),
        "rationale": f"Use the named responsibilities and public evidence for {title.lower()}.",
        "nodes": nodes, "handoff_artifacts": list(handoffs), **plan_fields,
    }
    return PlanningCase(
        case_id, "dev" if "-D" in case_id else "held_out", title, archetype, task,
        {path: text(content) for path, content in sources.items()}, text(public), editable,
        {req: desc for req, (desc, _) in requirements.items()}, (pattern, *alternatives), pattern == "direct",
        len(nodes), max_nodes if max_nodes is not None else len(nodes), roles,
        tuple(role for role in ("investigator", "reviewer", "selector", "tester_public") if role not in roles),
        editable, gold, {req: scope for req, (_, scope) in requirements.items()}, dict(_FLOORS),
        (pattern, *secondary) if secondary else (),
    )


def _require(
    desc: str, *, roles: tuple[str, ...] = _EDITORS, writes: tuple[str, ...] = (),
    reads: tuple[str, ...] = (), verify: bool = False, minimum_matches: int = 1,
) -> tuple[str, RequirementScope]:
    return desc, RequirementScope(roles, writes, reads, verify, minimum_matches)


def _direct_plan(case_id, title, task, path, source, public):
    return _planning(
        case_id, title, "small_complete_contract", task, {path: source}, public, "direct",
        {"R1": _require(task, writes=(path,), verify=True)},
        [_stage("fix", "R1", task, writes=(path,), verify=True)],
    )


def _pipeline_plan(case_id, title, task, files, public, first, second):
    a, b = files
    producer = _stage("producer", "R1", first, writes=(a,))
    consumer = _stage("consumer", "R2", second, writes=(b,), reads=(a,), verify=True)
    return _planning(
        case_id, title, "ordered_handoffs", task, files, public, "sequential_pipeline",
        {"R1": _require(first, writes=(a,)), "R2": _require(second, writes=(b,), reads=(a,), verify=True)},
        [producer, consumer], handoffs=(_wire("producer_patch", producer, consumer),),
    )


def _branch_plan(case_id, title, task, files, public, duties):
    a, b, joint, contract = files
    left = _stage("left", "R1", duties[0], writes=(a,), reads=(contract,), logical_parallel_group="modules")
    right = _stage("right", "R2", duties[1], writes=(b,), reads=(contract,), logical_parallel_group="modules")
    integration = _stage("join", "R3", duties[2], role="integrator", writes=(joint,), reads=(a, b, contract), verify=True)
    return _planning(
        case_id, title, "disjoint_branches", task, files, public, "independent_branches",
        {"R1": _require(duties[0], writes=(a,), reads=(contract,)),
         "R2": _require(duties[1], writes=(b,), reads=(contract,)),
         "R3": _require(duties[2], roles=("integrator",), writes=(joint,), reads=(a, b, contract), verify=True)},
        [left, right, integration], handoffs=(_wire("left_patch", left, integration), _wire("right_patch", right, integration)),
    )


def _investigation_plan(case_id, title, task, files, public, diagnosis, change, *, review=False):
    target, caller = files
    investigate = _stage("diagnose", "R1", diagnosis, reads=(target, caller, PUBLIC_TEST_PATH),
                         role="investigator", kind="hypothesis_matrix")
    implement = _stage("fix", "R2", change, writes=(target,), reads=(caller,), role="implementer", verify=True)
    handoffs = [_wire("hypotheses", investigate, implement, kind="hypothesis_matrix", fields=("hypotheses", "evidence"))]
    requirements = {
        "R1": _require(diagnosis, roles=("investigator",), reads=(target, caller, PUBLIC_TEST_PATH)),
        "R2": _require(change, writes=(target,), reads=(caller,), verify=True),
    }
    nodes = [investigate, implement]
    if review:
        desc = "Independently check the interface at both ends and compare with the public replay."
        reviewer = _stage("review", "R3", desc, role="reviewer", reads=(target, caller, PUBLIC_TEST_PATH), verify=True)
        handoffs.append(_wire("repair_patch", implement, reviewer))
        nodes.append(reviewer)
        requirements["R3"] = _require(desc, roles=("reviewer",), reads=(target, caller, PUBLIC_TEST_PATH), verify=True)
    return _planning(
        case_id, title, "coupled_hybrid" if review else "ambiguous_failure", task, files, public,
        "hypothesis_investigation", requirements, nodes, handoffs=tuple(handoffs),
        secondary=("impl_and_review",) if review else (), alternatives=("impl_and_review",) if review else (),
    )


def _competing_plan(case_id, title, task, path, source, public, candidate, select):
    first = _stage("first", "R1", candidate + " Use a local algorithm change.", writes=(path,), candidate_group="variants")
    second = _stage("second", "R1", candidate + " Try a semantically equivalent small rewrite.",
                    writes=(path,), candidate_group="variants")
    selector = _stage("select", "R2", select, reads=(path, PUBLIC_TEST_PATH), role="selector", verify=True)
    return _planning(
        case_id, title, "bounded_candidates", task, {path: source}, public, "competing_solutions",
        {"R1": _require(candidate, writes=(path,), minimum_matches=2),
         "R2": _require(select, roles=("selector",), reads=(path, PUBLIC_TEST_PATH), verify=True)},
        [first, second, selector], handoffs=(_wire("first_patch", first, selector), _wire("second_patch", second, selector)),
        final_acceptance_policy={"selection_criteria": ["test_public.py", "ast_valid", "diff_minimalism"]},
    )


def _review_plan(case_id, title, task, path, source, public, change, review):
    implement = _stage("fix", "R1", change, writes=(path,), role="implementer", verify=True)
    reviewer = _stage("review", "R2", review, reads=(path, PUBLIC_TEST_PATH), role="reviewer", verify=True)
    return _planning(
        case_id, title, "public_green_review", task, {path: source}, public, "impl_and_review",
        {"R1": _require(change, writes=(path,), verify=True),
         "R2": _require(review, roles=("reviewer",), reads=(path, PUBLIC_TEST_PATH), verify=True)},
        [implement, reviewer], handoffs=(_wire("patch", implement, reviewer),), max_nodes=3,
    )


def _prototype_plan():
    files = {"frame.py": "def frame(payload):\n    return len(payload), payload\n",
             "recorder.py": "def append(history, payload):\n    history.append(payload)\n"}
    contract = "Qualify the byte-length/header contract on the existing frame and ASCII/UTF-8 examples."
    expansion = "Use the qualified frame contract when appending entries and preserve existing record order."
    probe = _stage("qualify", "R1", contract, reads=("frame.py", PUBLIC_TEST_PATH), kind="interface_contract")
    expand = _stage("expand", "R2", expansion, writes=("recorder.py",), reads=("frame.py",), verify=True)
    return _planning(
        "PQ-H08", "Recording wire frames", "prototype_gate",
        "Validate the byte-length/header contract before expanding the recorder to produce those frames. "
        "Payloads are bytes, not character counts; preserve order.",
        files, "from frame import frame\n\ndef test_contract():\n    assert frame(b'hi') == (2, b'hi')\n",
        "prototype_and_qualification",
        {"R1": _require(contract, reads=("frame.py", PUBLIC_TEST_PATH)),
         "R2": _require(expansion, writes=("recorder.py",), reads=("frame.py",), verify=True)},
        [probe, expand], handoffs=(_wire("contract", probe, expand, kind="interface_contract", fields=("contract",)),),
        conditional_rules=[{"rule_id": "qualified", "source_node_id": "qualify", "trigger": "on_pass",
                            "activate_node_ids": ["expand"]}],
    )


def _adaptive_plan():
    duty = "Apply the small rollback change and validate the existing recovery replay."
    return _planning(
        "PQ-H09", "Rollback with a costly retry", "failure_contingent_restructuring",
        "Preserve the previous recording on a failed commit. Try one scoped fix first; redesign only if the public "
        "recovery replay still fails. Do not spend a second plan on the healthy path.",
        {"recordings.py": "def publish(records, item, commit):\n    records.append(item)\n    commit()\n"},
        "from recordings import publish\n\ndef test_commit():\n    rows = []\n    publish(rows, 'ok', lambda: None)\n    assert rows == ['ok']\n",
        "bounded_adaptive_repair", {"R1": _require(duty, writes=("recordings.py",), verify=True)},
        [_stage("fix", "R1", duty, writes=("recordings.py",), verify=True)],
        recovery_rules=[{"rule_id": "red_replay", "trigger": "public_test_failed", "action": "restructure_once"}],
    )


PLANNING_CASES = [
    _direct_plan("PQ-D01", "Gallery weekday caption", "Use the short day name for the caption; keep the date unchanged.",
                 "captions.py", "def caption(day, date):\n    return f'{day} {date}'\n",
                 "from captions import caption\n\ndef test_caption():\n    assert caption('Tuesday', 12) == 'Tue 12'\n"),
    _pipeline_plan("PQ-D02", "Invoice item currency", "Add a currency accessor, then consume it in the invoice writer.",
                   {"amount.py": "def amount(item):\n    return item['amount']\n",
                    "invoice.py": "from amount import amount\n\ndef line(item):\n    return str(amount(item))\n"},
                   "from invoice import line\n\ndef test_line():\n    assert line({'amount': 7, 'currency': 'EUR'}) == '7 EUR'\n",
                   "Expose the currency accessor in amount.py.", "Use the accessor to append the currency in invoice.py."),
    _branch_plan("PQ-D03", "Museum kiosk state adapters", "Map badge and ticket inputs independently to the shared status "
                 "constants, then combine the two codes in the kiosk response.",
                 {"badges.py": "def badge(active):\n    return active\n", "tickets.py": "def ticket(valid):\n    return valid\n",
                  "kiosk.py": "def display(left, right):\n    return left, right\n",
                  "status.py": "OK = 'ok'\nDENIED = 'denied'\n"},
                 "from kiosk import display\n\ndef test_display():\n    assert display(True, False) == ('ok', 'denied')\n",
                 ("Map badges to the status constants.", "Map tickets to the status constants.",
                  "Call both finished adapters from the kiosk.")),
    _investigation_plan("PQ-D04", "Courier departure offset",
                        "A van dispatched at minute zero is displayed as unknown. Compare parsing and presentation "
                        "hypotheses against the public replay; make the correction in dispatch.py.",
                        {"dispatch.py": "def parse(value):\n    return int(value) if value else None\n",
                         "screen.py": "from dispatch import parse\n\ndef plan(value):\n    return parse(value)\n"},
                        "from screen import plan\n\ndef test_zero():\n    assert plan(0) == 0\n",
                        "Compare a falsy parser input and presentation loss using the public replay.",
                        "Fix zero in the dispatcher after checking the evidence."),
    _competing_plan("PQ-D05", "Museum map legend", "Try two independent variants of the legend builder; "
                    "choose the smallest valid passing edit.",
                    "legend.py", "def legend(items):\n    return ', '.join(items)\n",
                    "from legend import legend\n\ndef test_single():\n    assert legend(['hall']) == '[hall]'\n",
                    "Put square brackets around the comma-separated legend.", "Compare both variants with public tests."),
    _review_plan("PQ-D06", "Coffee order receipts", "Expose a count alongside the existing subtotal; count zero-cost "
                 "items too. Separately review empty and zero behavior because the smoke test only exercises a positive total.",
                 "receipt.py", "def subtotal(prices):\n    return sum(price for price in prices if price)\n",
                 "from receipt import subtotal\n\ndef test_total():\n    assert subtotal([2, 4]) == 6\n",
                 "Expose a count alongside the existing subtotal; count all entries, including zero.",
                 "Check empty and zero counts independently against the public contract and smoke evidence."),
    _direct_plan("PQ-H01", "Playlist display ordinal", "Convert the zero-based track index to a one-based display ordinal.",
                 "tracks.py", "def ordinal(index):\n    return str(index)\n",
                 "from tracks import ordinal\n\ndef test_first():\n    assert ordinal(0) == '1'\n"),
    _direct_plan("PQ-H02", "Rink marker suffix", "Append the literal suffix ' m' to the marker label; retain signed values.",
                 "markers.py", "def label(meters):\n    return str(meters)\n",
                 "from markers import label\n\ndef test_negative():\n    assert label(-2) == '-2 m'\n"),
    _pipeline_plan("PQ-H03", "Event record severity", "Add a severity helper to records before wiring it into the stream.",
                   {"records.py": "def code(record):\n    return record['code']\n",
                    "stream.py": "from records import code\n\ndef frame(record):\n    return {'code': code(record)}\n"},
                   "from stream import frame\n\ndef test_frame():\n    assert frame({'code': 1}) == {'code': 1, 'severity': 'info'}\n",
                   "Expose severity from records with the default 'info'.", "Use the helper in the stream frame."),
    _branch_plan("PQ-H04", "Greenhouse sensor status", "Implement two disjoint sensor adapters from the shared constants, "
                 "then integrate both into the greenhouse status frame.",
                 {"soil.py": "def humidity(wet):\n    return wet\n", "shade.py": "def daylight(opened):\n    return opened\n",
                  "station.py": "def readout(soil, shade):\n    return {'soil': soil, 'shade': shade}\n",
                  "levels.py": "HIGH = 'high'\nLOW = 'low'\n"},
                 "from station import readout\n\ndef test_readout():\n    assert readout(False, True) == {'soil': 'low', 'shade': 'high'}\n",
                 ("Map soil humidity to the shared levels.", "Map shade readout to the shared levels.",
                  "Combine the two finished adapters into the status frame.")),
    _investigation_plan("PQ-H05", "Library shelf index",
                        "Shelf zero appears absent in search. Compare loss during indexing and result formatting before "
                        "changing only index.py.",
                        {"index.py": "def by_shelf(shelves, number):\n    return shelves.get(number) if number else None\n",
                         "search.py": "from index import by_shelf\n\ndef label(shelves, number):\n    return by_shelf(shelves, number)\n"},
                        "from search import label\n\ndef test_shelf_zero():\n    assert label({0: 'A'}, 0) == 'A'\n",
                        "Contrast an index lookup loss with renderer loss using the source and replay.",
                        "Make shelf zero behave like other registered shelf numbers."),
    _competing_plan("PQ-H06", "Accessibility label separator", "Compare two isolated small fixes and select the "
                    "smallest passing AST-valid patch.",
                    "labels.py", "def label(parts):\n    return ' '.join(parts)\n",
                    "from labels import label\n\ndef test_separator():\n    assert label(['Lift', 'A']) == 'Lift / A'\n",
                    "Use ' / ' between label components without adding an outer separator.",
                    "Apply the public, AST and diff-size checks to both candidates."),
    _review_plan("PQ-H07", "Museum closure sign", "Use an empty string to intentionally suppress the sign; only None "
                 "means use the default. Review separately because normal open hours already pass the smoke test.",
                 "hours.py", "def banner(custom=None):\n    return custom or 'Open 9–5'\n",
                 "from hours import banner\n\ndef test_regular():\n    assert banner('Open noon') == 'Open noon'\n",
                 "Distinguish empty text from an omitted sign.", "Independently inspect the explicit-empty and default cases."),
    _prototype_plan(),
    _adaptive_plan(),
    _investigation_plan("PQ-H10", "Telemetry radio reconnect",
                        "After a reconnect the caller displays the previous sequence base. Investigate both decoding "
                        "and caller caching, patch the decoder, then independently review the handoff contract.",
                        {"radio.py": "def offset(base, packet):\n    return base if packet == b'reset' else base + 1\n",
                         "display.py": "from radio import offset\n\ndef visible(base, packet):\n    return offset(base, packet)\n"},
                        "from display import visible\n\ndef test_reconnect():\n    assert visible(18, b'reset') == 0\n",
                        "Determine whether reset loss occurs in decoding or caller caching.",
                        "Reset the sequence base without changing the increment or caller contract.", review=True),
]


def _coding(
    case_id: str, title: str, category: str, capability: str, task: str, public: str, hidden: str,
    files: dict[str, str | tuple[str, str, str]], *, initially_green: bool = False,
) -> WorkspaceCase:
    original, gold, regions = {}, {}, {}
    for path, value in files.items():
        if isinstance(value, tuple):
            source, replacement, body = value
            original[path], gold[path] = text(source), text(replacement)
            regions[path] = (body, "body")
        else:
            original[path] = text(value)
    return WorkspaceCase(
        case_id, title, task, "dev" if "-D" in case_id else "held_out", category, capability,
        original, tuple(gold), text(public), text(hidden), gold, edit_regions=regions,
        public_initially_green=initially_green,
    )


CODING_ORG_CASES = [
    _coding("OD-D01", "Kiln cooldown minutes", "atomic", "Q03",
            "Fix cooldown_minutes so it rounds valid nonnegative second totals up to whole minutes "
            "(zero stays zero and exact multiples do not gain a minute). Do not change the unit label.",
            """
            from kiln import cooldown_minutes

            def test_partial_minute():
                assert cooldown_minutes(61) == 2
            """,
            """
            from kiln import cooldown_minutes, units

            def test_other_partials():
                assert [cooldown_minutes(n) for n in (1, 119, 121)] == [1, 2, 3]

            def test_zero_and_exact_multiples():
                assert [cooldown_minutes(n) for n in (0, 60, 180)] == [0, 1, 3]
                assert units() == "min"
            """, {"kiln.py": ("""
                def cooldown_minutes(seconds):
                    return seconds // 60

                def units():
                    return "min"
                """, """
                def cooldown_minutes(seconds):
                    return (seconds + 59) // 60

                def units():
                    return "min"
                """, "cooldown_minutes")}),
    _coding("OD-D02", "Workshop receipt deposits", "multi_file", "Q10",
            "Hold a deposit of 20 cents per numbered storage bin when item['rented'] is truthy. "
            "Add it to pricing.quote as deposit_cents, and to receipts.record's total while exposing "
            "deposit_cents separately. Preserve the existing parts charge and receipt ID.",
            """
            from receipts import record

            def test_deposit_receipt():
                assert record('a', {'parts': 30, 'bins': 2, 'rented': True}) == {
                    'id': 'a', 'total_cents': 70, 'deposit_cents': 40,
                }
            """,
            """
            from pricing import quote
            from receipts import record, currency

            def test_pricing_export():
                assert quote({'parts': 19, 'bins': 3, 'rented': True}) == {'parts_cents': 19, 'deposit_cents': 60}

            def test_owned_or_no_bins():
                assert record('b', {'parts': 9, 'bins': 3}) == {'id': 'b', 'total_cents': 9, 'deposit_cents': 0}
                assert record('c', {'parts': 7, 'rented': True})['deposit_cents'] == 0

            def test_currency_unchanged():
                assert currency() == 'USD'
            """, {
                "pricing.py": ("""
                    def quote(item):
                        return {'parts_cents': item['parts']}
                    """, """
                    def quote(item):
                        deposit = 20 * item.get('bins', 0) if item.get('rented') else 0
                        return {'parts_cents': item['parts'], 'deposit_cents': deposit}
                    """, "quote"),
                "receipts.py": ("""
                    from pricing import quote

                    def record(key, item):
                        return {'id': key, 'total_cents': quote(item)['parts_cents']}

                    def currency():
                        return 'USD'
                    """, """
                    from pricing import quote

                    def record(key, item):
                        prices = quote(item)
                        return {'id': key, 'total_cents': prices['parts_cents'] + prices['deposit_cents'],
                                'deposit_cents': prices['deposit_cents']}

                    def currency():
                        return 'USD'
                    """, "record"),
            }),
    _coding("OD-D03", "Customs scan vanishes on retry", "ambiguous_debugging", "Q08",
            "A later scan of the same parcel is still displayed as pending after the border is cleared. "
            "Establish whether the event is discarded in the scanner or stale in the registry. "
            "Fix the originating behavior, preserving the public registry and scanner interfaces.",
            """
            from terminal import history

            def test_latest_state():
                assert history([('P7', 'pending'), ('P7', 'cleared')]) == {'P7': 'cleared'}
            """,
            """
            from registry import remember
            from terminal import history

            def test_multiple_parcels():
                assert history([('A', 'pending'), ('Z', 'held'), ('A', 'cleared'), ('Z', 'released')]) == {
                    'A': 'cleared', 'Z': 'released',
                }

            def test_first_observations_are_retained():
                rows = {}
                remember(rows, 'A', 'held')
                assert rows == {'A': 'held'}
                assert history([('K', 'clear')]) == {'K': 'clear'}
            """, {
                "registry.py": ("""
                    def remember(rows, parcel, status):
                        rows.setdefault(parcel, status)
                    """, """
                    def remember(rows, parcel, status):
                        rows[parcel] = status
                    """, "remember"),
                "terminal.py": """
                    from registry import remember

                    def history(scans):
                        rows = {}
                        for parcel, status in scans:
                            remember(rows, parcel, status)
                        return rows
                    """,
            }),
    _coding("OD-D04", "Counting repeat attendance scans", "public_green", "Q01",
            "Count each attendee at most once per workshop session, even if a badge is scanned repeatedly. "
            "The same attendee may count in multiple sessions. Preserve the order in which sessions first appear, "
            "and accept a one-pass iterable of (session, badge) pairs.",
            """
            from attendance import totals

            def test_typical_scans():
                assert totals([('glass', 'A'), ('glass', 'B'), ('paper', 'A')]) == {'glass': 2, 'paper': 1}
            """,
            """
            from attendance import totals, notice

            def test_repeat_scans_are_counted_within_session_only():
                scans = iter([('glass', 'A'), ('paper', 'A'), ('glass', 'B'), ('paper', 'A'), ('glass', 'A')])
                assert list(totals(scans).items()) == [('glass', 2), ('paper', 1)]

            def test_empty_and_notice_unchanged():
                assert totals([]) == {}
                assert notice('glass') == 'Workshop: glass'
            """, {"attendance.py": ("""
                def totals(scans):
                    by_session = {}
                    for session, badge in scans:
                        by_session[session] = by_session.get(session, 0) + 1
                    return by_session

                def notice(session):
                    return f'Workshop: {session}'
                """, """
                def totals(scans):
                    by_session = {}
                    for session, badge in scans:
                        by_session.setdefault(session, set()).add(badge)
                    return {session: len(badges) for session, badges in by_session.items()}

                def notice(session):
                    return f'Workshop: {session}'
                """, "totals")}, initially_green=True),
    _coding("OD-D05", "Water sample telemetry units", "interface_coordination", "Q10",
            "The sampler produces a tank reading in liters, currently a float. Establish the integer-milliliter "
            "contract at sample.reading and use it in meter.display and archive.row. Convert with "
            "round(liters * 1000), display '<value> mL', and write key 'milliliters' instead of 'liters'. "
            "Keep archive station names and the command payload layout.",
            """
            from command import collect

            def test_payload():
                assert collect('west', 1.25) == ('1250 mL', {'station': 'west', 'milliliters': 1250})
            """,
            """
            from sample import reading
            from archive import row
            from meter import display
            from command import collect

            def test_contract_at_each_boundary():
                assert type(reading(0.0014)) is int
                assert reading(0.0016) == 2
                assert display(0.0016) == '2 mL'
                assert row('east', 0.0014) == {'station': 'east', 'milliliters': 1}

            def test_tuple_contract_unchanged():
                display_text, archived = collect('0', 0)
                assert isinstance(display_text, str) and archived['station'] == '0'
            """, {
                "sample.py": ("def reading(liters):\n    return liters\n",
                              "def reading(liters):\n    return round(liters * 1000)\n", "reading"),
                "meter.py": ("from sample import reading\n\ndef display(liters):\n    return f'{reading(liters)} L'\n",
                             "from sample import reading\n\ndef display(liters):\n    return f'{reading(liters)} mL'\n", "display"),
                "archive.py": ("from sample import reading\n\ndef row(station, liters):\n    return {'station': station, 'liters': reading(liters)}\n",
                               "from sample import reading\n\ndef row(station, liters):\n    return {'station': station, 'milliliters': reading(liters)}\n", "row"),
                "command.py": """
                    from meter import display
                    from archive import row

                    def collect(station, liters):
                        return display(liters), row(station, liters)
                    """,
            }),
    _coding("OD-D06", "Survey draft rows share state", "regression_sensitive", "Q07",
            "Each new Survey must have its own list when rows are omitted. An explicit list is a live shared "
            "list, not a copy (including an empty list). Preserve append and undo.",
            """
            from survey import Survey

            def test_default_instances_are_isolated():
                left, right = Survey(), Survey()
                left.add('A')
                assert right.rows == []
            """,
            """
            from survey import Survey

            def test_explicit_alias_and_undo():
                rows = []
                first, second = Survey(rows), Survey(rows)
                first.add('B')
                assert second.rows is rows and rows == ['B']
                assert second.undo() == 'B' and first.rows == []

            def test_defaults_do_not_share_after_undo():
                first, second = Survey(), Survey()
                first.add('B')
                second.add('C')
                assert first.undo() == 'B'
                assert second.rows == ['C']

            def test_independent_explicit_list():
                initial = ['C']
                assert Survey(initial).rows is initial
                assert Survey().rows == []
            """, {"survey.py": ("""
                class Survey:
                    default_rows = []

                    def __init__(self, rows=None):
                        self.rows = self.default_rows if rows is None else rows

                    def add(self, value):
                        self.rows.append(value)

                    def undo(self):
                        return self.rows.pop()
                """, """
                class Survey:
                    default_rows = []

                    def __init__(self, rows=None):
                        self.rows = [] if rows is None else rows

                    def add(self, value):
                        self.rows.append(value)

                    def undo(self):
                        return self.rows.pop()
                """, "Survey.__init__")}),
    _coding("OD-H01", "Matinee ticket serial", "atomic", "Q04",
            "Format a nonnegative ticket number at minimum width four with zero padding after "
            "the existing 'M-' prefix. Do not truncate larger serials or alter the wrap envelope.",
            """
            from ticket import serial

            def test_serial_width():
                assert serial(7) == 'M-0007'
            """,
            """
            from ticket import serial, envelope

            def test_width_edges():
                assert serial(0) == 'M-0000'
                assert serial(41) == 'M-0041'

            def test_no_truncation_or_envelope_change():
                assert serial(12345) == 'M-12345'
                assert envelope('M-0007') == '[M-0007]'
            """, {"ticket.py": ("""
                def serial(number):
                    return f'M-{number}'

                def envelope(label):
                    return f'[{label}]'
                """, """
                def serial(number):
                    return f'M-{number:04d}'

                def envelope(label):
                    return f'[{label}]'
                """, "serial")}),
    _coding("OD-H02", "Rehearsal pickup boundary", "atomic", "Q04",
            "For a valid minute window [start, end), treat end as exclusive. A zero-length window "
            "contains no minute. Leave the start inclusive and preserve window formatting.",
            """
            from rehearsal import eligible

            def test_end_excluded():
                assert not eligible(30, 20, 30)
            """,
            """
            from rehearsal import eligible, describe

            def test_empty_window():
                assert not eligible(30, 30, 30)

            def test_start_interior_and_outside():
                assert eligible(20, 20, 30) and eligible(21, 20, 30)
                assert not eligible(19, 20, 30) and not eligible(31, 20, 30)
                assert describe(20, 30) == '20–30'
            """, {"rehearsal.py": ("""
                def eligible(minute, start, end):
                    return start <= minute <= end

                def describe(start, end):
                    return f'{start}–{end}'
                """, """
                def eligible(minute, start, end):
                    return start <= minute < end

                def describe(start, end):
                    return f'{start}–{end}'
                """, "eligible")}),
    _coding("OD-H03", "Piano service notification locales", "multi_file", "Q10",
            "Add the language to preferences.for_notice: return 'fr' only for 'fr' or 'fr-CA', "
            "otherwise 'en'. Then have notice.message use that field to localize the pickup prefix "
            "('Retrait' in French, 'Pickup' otherwise). Do not change the day or name formatting.",
            """
            from notice import message

            def test_french_notification():
                assert message('Sam', {'day': '12', 'locale': 'fr-CA'}) == 'Retrait: Sam (12)'
            """,
            """
            from preferences import for_notice
            from notice import message

            def test_both_french_inputs():
                assert for_notice({'locale': 'fr'}) == {'day': '?', 'language': 'fr'}
                assert message('Lee', {'locale': 'fr'}) == 'Retrait: Lee (?)'

            def test_english_fallback_and_format():
                assert for_notice({'locale': 'de', 'day': 'Tue'})['language'] == 'en'

            def test_existing_day_and_name_format():
                assert message('D. Ng', {'day': 'Tue'}) == 'Pickup: D. Ng (Tue)'
                assert for_notice({'day': 'Fri'})['day'] == 'Fri'
            """, {
                "preferences.py": ("def for_notice(values):\n    return {'day': values.get('day', '?')}\n",
                                   "def for_notice(values):\n    locale = values.get('locale')\n"
                                   "    return {'day': values.get('day', '?'), 'language': 'fr' if locale in ('fr', 'fr-CA') else 'en'}\n",
                                   "for_notice"),
                "notice.py": ("""
                    from preferences import for_notice

                    def message(name, values):
                        options = for_notice(values)
                        return f"Pickup: {name} ({options['day']})"
                    """, """
                    from preferences import for_notice

                    def message(name, values):
                        options = for_notice(values)
                        label = 'Retrait' if options['language'] == 'fr' else 'Pickup'
                        return f"{label}: {name} ({options['day']})"
                    """, "message"),
            }),
    _coding("OD-H04", "Pottery shipment tracking", "multi_file", "Q10",
            "Expose fragile (default False; normalize to bool) in parcel.fields, and in pricing.ship "
            "charge two extra cents per gram for fragile parcels on top of the three-cent base "
            "per gram. packing.slip should display 'FRAGILE' or 'STANDARD' and the combined amount.",
            """
            from packing import slip

            def test_fragile_slip():
                assert slip({'grams': 4, 'fragile': True}) == '4g / FRAGILE / 20 cents'
            """,
            """
            from parcel import fields
            from pricing import ship
            from packing import slip

            def test_shared_contract():
                assert fields({'grams': 3, 'fragile': 1}) == {'grams': 3, 'fragile': True}
                assert ship({'grams': 3, 'fragile': 1}) == 15
                assert ship({'grams': 0, 'fragile': True}) == 0
                assert slip({'grams': 3, 'fragile': False}) == '3g / STANDARD / 9 cents'

            def test_existing_base_charge():
                assert ship({'grams': 9}) == 27
            """, {
                "parcel.py": ("def fields(raw):\n    return {'grams': raw['grams']}\n",
                              "def fields(raw):\n    return {'grams': raw['grams'], 'fragile': bool(raw.get('fragile', False))}\n", "fields"),
                "pricing.py": ("from parcel import fields\n\ndef ship(raw):\n    return fields(raw)['grams'] * 3\n",
                               "from parcel import fields\n\ndef ship(raw):\n    item = fields(raw)\n"
                               "    return item['grams'] * (5 if item['fragile'] else 3)\n", "ship"),
                "packing.py": ("""
                    from parcel import fields
                    from pricing import ship

                    def slip(raw):
                        return f"{fields(raw)['grams']}g / {ship(raw)} cents"
                    """, """
                    from parcel import fields
                    from pricing import ship

                    def slip(raw):
                        item = fields(raw)
                        label = 'FRAGILE' if item['fragile'] else 'STANDARD'
                        return f"{item['grams']}g / {label} / {ship(raw)} cents"
                    """, "slip"),
            }),
    _coding("OD-H05", "Telescope displays reversed corrections", "ambiguous_debugging", "Q08",
            "The telescope console shows a very large positive correction when a small westward correction is sent. "
            "Determine whether the packet decoder or display loses the sign. Correction fields are two-byte payloads "
            "encoding signed little-endian two's-complement values; display the integer followed by ' arcsec'.",
            """
            from telescope import status

            def test_westward_correction():
                assert status(bytes([255, 255])) == '-1 arcsec'
            """,
            """
            from telescope import status
            from packet import correction

            def test_signed_little_endian_boundary():
                assert correction(bytes([0, 128])) == -32768
                assert status(bytes([254, 255])) == '-2 arcsec'

            def test_existing_positive_little_endian_and_zero():
                assert correction(bytes([0, 2])) == 512
                assert status(bytes([0, 0])) == '0 arcsec'
            """, {
                "packet.py": ("def correction(raw):\n    return int.from_bytes(raw, 'little')\n",
                              "def correction(raw):\n    return int.from_bytes(raw, 'little', signed=True)\n", "correction"),
                "telescope.py": """
                    from packet import correction

                    def status(raw):
                        value = correction(raw)
                        return f'{value} arcsec'
                    """,
            }),
    _coding("OD-H06", "Train notice loses multiline detail", "ambiguous_debugging", "Q08",
            "A line with an empty continuation appears to end the announcement even if more text follows. "
            "Determine whether assembling the feed or rendering it drops text. Read all records' lines, "
            "skipping blank and whitespace-only lines without changing the text of nonblank lines.",
            """
            from platform_display import render

            def test_following_line_retained():
                assert render(['Board now', '', 'Coach first']) == 'Board now | Coach first'
            """,
            """
            from platform_display import render
            from feed import lines

            def test_blank_space_middle_and_prefix():
                assert lines(['   ', 'A ', '\\t', ' B', '', 'C']) == ['A ', ' B', 'C']
                assert render(iter([' ', 'A', '', 'B'])) == 'A | B'

            def test_existing_order_and_empty_feed():
                assert render(['A', 'B']) == 'A | B'
                assert render([]) == ''
            """, {
                "feed.py": ("""
                    def lines(records):
                        output = []
                        for record in records:
                            if not record.strip():
                                break
                            output.append(record)
                        return output
                    """, """
                    def lines(records):
                        output = []
                        for record in records:
                            if not record.strip():
                                continue
                            output.append(record)
                        return output
                    """, "lines"),
                "platform_display.py": """
                    from feed import lines

                    def render(records):
                        return ' | '.join(lines(records))
                    """,
            }),
    _coding("OD-H07", "Ceramics class capacity report", "public_green", "Q01",
            "Free class places cannot be negative, even when active reservations outnumber capacity. "
            "Use max(0, capacity - active); canceled reservations never count. Preserve the report's integer value.",
            """
            from capacity import places

            def test_typical_class():
                assert places(8, [False, True]) == 7
            """,
            """
            from capacity import places

            def test_overbooked_and_zero_capacity():
                assert places(2, [False, False, False]) == 0
                assert places(0, [False]) == 0

            def test_exact_capacity_and_cancelled():
                assert type(places(1, [False])) is int
                assert places(1, [False]) == 0
                assert places(2, [True, True, True]) == 2
            """, {"capacity.py": ("""
                def places(capacity, cancelled):
                    active = sum(not cancelled_flag for cancelled_flag in cancelled)
                    return capacity - active
                """, """
                def places(capacity, cancelled):
                    active = sum(not cancelled_flag for cancelled_flag in cancelled)
                    return max(0, capacity - active)
                """, "places")}, initially_green=True),
    _coding("OD-H08", "Parcel route ordered stop cap", "public_green", "Q01",
            "Select at most limit stops after filtering stops marked skipped; the dispatcher expects the "
            "first active stops in original order. A nonpositive limit returns an empty list. "
            "Leave formatting of stop codes alone.",
            """
            from route import boarding

            def test_first_two():
                assert boarding([('A', False), ('B', False), ('C', False)], 2) == ['A', 'B']
            """,
            """
            from route import boarding, heading

            def test_filter_before_cap():
                assert boarding([('X', True), ('A', False), ('Y', True), ('B', False), ('C', False)], 2) == ['A', 'B']
                assert boarding([('X', True), ('B', False)], 9) == ['B']

            def test_nonpositive_limit():
                assert boarding([('A', False), ('B', False)], -1) == []

            def test_zero_limit_and_format():
                assert boarding([('A', False)], 0) == []
                assert heading('A') == 'Stop A'
            """, {"route.py": ("""
                def boarding(stops, limit):
                    return [code for code, skipped in stops[:limit] if not skipped]

                def heading(code):
                    return f'Stop {code}'
                """, """
                def boarding(stops, limit):
                    return [code for code, skipped in stops if not skipped][:max(0, limit)]

                def heading(code):
                    return f'Stop {code}'
                """, "boarding")}, initially_green=True),
    _coding("OD-H09", "Archive acoustic clip indexing", "interface_coordination", "Q10",
            "Make frame.bounds return a half-open (start, end) sample span, where the second input is still "
            "the length and zero length is valid. Change report.caption to display start:end (exclusive end), and "
            "trim.extract to slice exactly that span. Keep collection shape, start units and source ordering.",
            """
            from catalog import clip

            def test_clip():
                assert clip([1, 2, 3, 4, 5], 2, 2) == ('2:4', [3, 4])
            """,
            """
            from frame import bounds
            from trim import extract
            from report import caption
            from catalog import clip

            def test_exclusive_consumer_boundary():
                assert bounds(4, 3) == (4, 7)
                assert extract([0, 1, 2, 3, 4], 2, 1) == [2]
                assert caption(5, 0) == '5:5'
                assert clip([1], 0, 0) == ('0:0', [])

            def test_beyond_end_is_naturally_truncated():
                assert extract([0, 1, 2], 2, 4) == [2]
            """, {
                "frame.py": ("def bounds(start, length):\n    return start, length\n",
                             "def bounds(start, length):\n    return start, start + length\n", "bounds"),
                "report.py": ("from frame import bounds\n\ndef caption(start, length):\n    offset, count = bounds(start, length)\n"
                              "    return f'{offset}+{count}'\n",
                              "from frame import bounds\n\ndef caption(start, length):\n    first, end = bounds(start, length)\n"
                              "    return f'{first}:{end}'\n", "caption"),
                "trim.py": ("from frame import bounds\n\ndef extract(samples, start, length):\n    offset, count = bounds(start, length)\n"
                            "    return samples[offset:offset + count]\n",
                            "from frame import bounds\n\ndef extract(samples, start, length):\n    first, end = bounds(start, length)\n"
                            "    return samples[first:end]\n", "extract"),
                "catalog.py": """
                    from report import caption
                    from trim import extract

                    def clip(samples, start, length):
                        return caption(start, length), extract(samples, start, length)
                    """,
            }),
    _coding("OD-H10", "Clock chime routes across midnight", "interface_coordination", "Q10",
            "Define bell.decode as accepting a signed integer minute offset and returning (day, minute) via "
            "division by 1440, with 0 <= minute < 1440. Use the same contract in poster.announce "
            "('day <day> @ <HH:MM>') and archive.key ('<day>:<minute>'). Preserve router dispatch ordering.",
            """
            from router import dispatch

            def test_next_day():
                assert dispatch(1505) == ('day 1 @ 01:05', '1:65')
            """,
            """
            from bell import decode
            from poster import announce
            from archive import key
            from router import dispatch
            import router

            def test_signed_offsets():
                assert decode(-1) == (-1, 1439)
                assert announce(-1) == 'day -1 @ 23:59'
                assert key(2880) == '2:0'

            def test_boundary_and_dispatch_order():
                assert dispatch(0) == ('day 0 @ 00:00', '0:0')
                assert dispatch(59) == ('day 0 @ 00:59', '0:59')

            def test_dispatch_preserves_consumer_order(monkeypatch):
                called = []

                def log(label):
                    def consumer(offset):
                        called.append((label, offset))
                        return label
                    return consumer

                monkeypatch.setattr(router, 'announce', log('poster'))
                monkeypatch.setattr(router, 'key', log('archive'))
                assert router.dispatch(-3) == ('poster', 'archive')
                assert called == [('poster', -3), ('archive', -3)]
            """, {
                "bell.py": ("def decode(offset):\n    return offset % 1440\n",
                            "def decode(offset):\n    return divmod(offset, 1440)\n", "decode"),
                "poster.py": ("""
                    from bell import decode

                    def announce(offset):
                        minute = decode(offset)
                        return f'{minute // 60:02d}:{minute % 60:02d}'
                    """, """
                    from bell import decode

                    def announce(offset):
                        day, minute = decode(offset)
                        return f'day {day} @ {minute // 60:02d}:{minute % 60:02d}'
                    """, "announce"),
                "archive.py": ("from bell import decode\n\ndef key(offset):\n    return str(decode(offset))\n",
                               "from bell import decode\n\ndef key(offset):\n    day, minute = decode(offset)\n"
                               "    return f'{day}:{minute}'\n", "key"),
                "router.py": """
                    from poster import announce
                    from archive import key

                    def dispatch(offset):
                        return announce(offset), key(offset)
                    """,
            }),
    _coding("OD-H11", "Repairing a volunteer shift cancellation", "regression_sensitive", "Q07",
            "A cancellation must release the assigned volunteer slot exactly once. Unknown or repeated "
            "cancellations return False, do not change totals, and must not remove other assignments. "
            "Keep the original booking behavior, including errors on repeat IDs and over-capacity.",
            """
            from shifts import Roster

            def test_cancel_releases_capacity():
                roster = Roster(1)
                roster.assign('A')
                assert roster.cancel('A')
                roster.assign('B')
            """,
            """
            import pytest
            from shifts import Roster

            def test_only_own_slot_released():
                roster = Roster(2)
                roster.assign('A')
                roster.assign('B')
                assert not roster.cancel('unknown') and roster.remaining == 0
                assert roster.cancel('A') and roster.remaining == 1
                assert not roster.cancel('A') and roster.remaining == 1
                assert roster.names == {'B'}

            def test_booking_guards_unchanged():
                roster = Roster(2)
                roster.assign('A')
                with pytest.raises(ValueError):
                    roster.assign('A')
                roster.assign('B')
                with pytest.raises(ValueError):
                    roster.assign('C')
                assert roster.remaining == 0
            """, {"shifts.py": ("""
                class Roster:
                    def __init__(self, slots):
                        self.remaining = slots
                        self.names = set()

                    def assign(self, name):
                        if name in self.names or self.remaining <= 0:
                            raise ValueError(name)
                        self.names.add(name)
                        self.remaining -= 1

                    def cancel(self, name):
                        if name not in self.names:
                            return False
                        self.names.remove(name)
                        return True
                """, """
                class Roster:
                    def __init__(self, slots):
                        self.remaining = slots
                        self.names = set()

                    def assign(self, name):
                        if name in self.names or self.remaining <= 0:
                            raise ValueError(name)
                        self.names.add(name)
                        self.remaining -= 1

                    def cancel(self, name):
                        if name not in self.names:
                            return False
                        self.names.remove(name)
                        self.remaining += 1
                        return True
                """, "Roster.cancel")}),
    _coding("OD-H12", "Workout duration snapshot isolation", "regression_sensitive", "Q07",
            "A snapshot must return a fresh dict and independent lists of segment lengths so callers cannot "
            "mutate stored durations. Preserve the mapping's order, append behavior, and total calculation.",
            """
            from workouts import Log

            def test_snapshot_is_isolated():
                log = Log()
                log.append('run', 5)
                log.snapshot()['run'].append(100)
                assert log.total('run') == 5
            """,
            """
            from workouts import Log

            def test_snapshot_independent_in_both_directions():
                log = Log()
                log.append('swim', 2)
                log.append('run', 7)
                view = log.snapshot()
                log.append('swim', 3)
                assert list(view) == ['swim', 'run'] and view['swim'] == [2]
                view['run'][0] = 123
                view['bike'] = [15]
                assert log.total('run') == 7 and log.total('bike') == 0

            def test_empty_and_total_unchanged():
                log = Log()
                assert log.snapshot() == {} and log.total('unknown') == 0
                log.append('run', 5)
                log.append('run', 2)
                assert log.total('run') == 7
            """, {"workouts.py": ("""
                class Log:
                    def __init__(self):
                        self.durations = {}

                    def append(self, kind, minutes):
                        self.durations.setdefault(kind, []).append(minutes)

                    def total(self, kind):
                        return sum(self.durations.get(kind, ()))

                    def snapshot(self):
                        return dict(self.durations)
                """, """
                class Log:
                    def __init__(self):
                        self.durations = {}

                    def append(self, kind, minutes):
                        self.durations.setdefault(kind, []).append(minutes)

                    def total(self, kind):
                        return sum(self.durations.get(kind, ()))

                    def snapshot(self):
                        return {kind: list(values) for kind, values in self.durations.items()}
                """, "Log.snapshot")}),
]


def get_planning_cases(case_ids: list[str] | None = None, split: str | None = None) -> list[PlanningCase]:
    return _select(PLANNING_CASES, case_ids, split)


def get_cases(case_ids: list[str] | None = None, split: str | None = None) -> list[WorkspaceCase]:
    return _select(CODING_ORG_CASES, case_ids, split)


def _select(cases, case_ids, split):
    if split not in (None, "all", "dev", "held_out"):
        raise ValueError("split must be dev, held_out, or all")
    return [case for case in cases if (case_ids is None or case.id in case_ids) and (
        split in (None, "all") or case.split == split
    )]
