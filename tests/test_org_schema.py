"""Pure, offline admission checks for Experiment 6 organization plans."""

from copy import deepcopy
import json

import pytest

from experiments.organization_design.schema import (
    ORGANIZATION_JSON_SCHEMA, PATTERNS, OrganizationSpec, normalize_organization_dict, validate_organization,
)

PROFILE = "gpt-oss-20b-low"
PUBLIC_FILES = {"a.py": "", "pkg/b.py": "", "docs.md": "", "test_public.py": ""}
EDITABLE_FILES = ("a.py", "pkg/b.py")


def node(key, *, writes=(), **fields):
    return {
        "id": key, "model_profile_id": PROFILE, "responsibility": f"Complete {key}'s scoped work.",
        "acceptance_checks": ["scope_clean"], **({"write_scope": list(writes)} if writes else {}), **fields,
    }


def plan(pattern, *nodes, **fields):
    return {"org_id": "fixture", "selected_pattern": pattern, "rationale": "Match the task and scope.",
            "nodes": list(nodes), **fields}


def handoff(key, src, dst, kind="code_patch", fields=("changed_paths",)):
    return {"artifact_id": key, "producer_node_id": src, "consumer_node_ids": [dst],
            "artifact_type": kind, "required_fields": list(fields)}


def check(org, **context):
    return validate_organization(org, **{
        "agent_files": PUBLIC_FILES, "editable_files": EDITABLE_FILES, "available_profiles": {PROFILE},
        "remaining_budget": {"tokens": 14000, "requests": 24}, **context,
    })


def direct(**fields):
    return plan("direct", node("fix", writes=["a.py"], **fields))


def pipeline():
    return plan(
        "sequential_pipeline",
        node("add", writes=["a.py"]),
        node("finish", writes=["a.py"], depends_on=["add"], inputs=["patch"]),
        handoff_artifacts=[handoff("patch", "add", "finish")],
    )


def independent():
    return plan(
        "independent_branches",
        node("second", writes=["pkg/b.py"], logical_parallel_group="changes"),
        node("first", writes=["a.py"], logical_parallel_group="changes"),
        node("merge", role="integrator", depends_on=["first", "second"], inputs=["one", "two"],
             expected_artifact_type="interface_contract"),
        handoff_artifacts=[handoff("one", "first", "merge"), handoff("two", "second", "merge")],
    )


def investigation():
    return plan(
        "hypothesis_investigation",
        node("diagnose", role="investigator", read_scope=["a.py", "test_public.py"],
             allowed_tools=["read_file", "run_tests", "submit_final"]),
        node("fix", role="implementer", writes=["a.py"], depends_on=["diagnose"], inputs=["findings"]),
        handoff_artifacts=[handoff("findings", "diagnose", "fix", "hypothesis_matrix", ("hypotheses", "evidence"))],
    )


def competing():
    return plan(
        "competing_solutions",
        node("first", writes=["a.py"], candidate_group="alternatives"),
        node("second", writes=["a.py"], candidate_group="alternatives"),
        node("select", role="selector", depends_on=["first", "second"], inputs=["one", "two"]),
        handoff_artifacts=[handoff("one", "first", "select"), handoff("two", "second", "select")],
        final_acceptance_policy={"selection_criteria": ["test_public.py", "ast_valid", "diff_minimalism"]},
    )


def review():
    return plan(
        "impl_and_review",
        node("fix", writes=["a.py"]),
        node("review", role="reviewer", depends_on=["fix"], read_scope=["a.py", "test_public.py"],
             acceptance_checks=["Check default behavior against the task.", "test_public.py"]),
    )


def prototype():
    return plan(
        "prototype_and_qualification",
        node("qualify", expected_artifact_type="interface_contract"),
        node("expand", writes=["a.py"], depends_on=["qualify"], inputs=["contract"]),
        handoff_artifacts=[handoff("contract", "qualify", "expand", "interface_contract", ("signature",))],
        conditional_rules=[{"rule_id": "qualifies", "source_node_id": "qualify", "trigger": "on_pass",
                            "activate_node_ids": ["expand"]}],
    )


def adaptive():
    return plan(
        "bounded_adaptive_repair", node("fix", writes=["a.py"]),
        recovery_rules=[{"rule_id": "repair", "trigger": "public_test_failed", "action": "restructure_once"}],
    )


@pytest.mark.parametrize(("pattern", "make", "order"), [
    ("direct", direct, ["fix"]),
    ("sequential_pipeline", pipeline, ["add", "finish"]),
    ("independent_branches", independent, ["first", "second", "merge"]),
    ("hypothesis_investigation", investigation, ["diagnose", "fix"]),
    ("competing_solutions", competing, ["first", "second", "select"]),
    ("impl_and_review", review, ["fix", "review"]),
    ("prototype_and_qualification", prototype, ["qualify", "expand"]),
    ("bounded_adaptive_repair", adaptive, ["fix"]),
], ids=PATTERNS)
def test_admits_each_pattern_and_round_trips_executable_spec(pattern, make, order):
    original = make()
    normalized = normalize_organization_dict(original)
    result = check(original)
    assert result.ok, result.errors
    assert isinstance(result.spec, OrganizationSpec)
    assert result.spec.selected_pattern == pattern
    assert result.node_order == order
    assert result.spec.to_dict() == normalized
    assert check(result.spec) == result
    assert original == make()


def test_small_model_omissions_infer_only_scoped_tools_and_leave_explicit_fields_untouched():
    original = plan("direct", node("fix", writes=["pkg\\b.py"]))
    wire_schema = json.loads(json.dumps(ORGANIZATION_JSON_SCHEMA))
    assert set(wire_schema["required"]) <= original.keys()
    assert set(wire_schema["properties"]["nodes"]["items"]["required"]) <= original["nodes"][0].keys()
    original["primary_pattern"] = original.pop("selected_pattern")
    result = check(original, allowed_tools={"read_file", "edit_file", "submit_final"})
    assert result.ok, result.errors
    fix, = result.spec.nodes
    assert fix.read_scope == fix.write_scope == ["pkg/b.py"]
    assert set(fix.allowed_tools) == {"read_file", "edit_file", "submit_final"}
    assert len(result.node_order) == 1
    assert original["nodes"][0]["write_scope"] == ["pkg\\b.py"]
    assert "allowed_tools" not in original["nodes"][0]
    assert "selected_pattern" not in original


def test_admits_hybrid_investigation_implementation_review():
    org = investigation()
    org["secondary_patterns"] = ["impl_and_review"]
    org["nodes"].append(node("review", role="reviewer", depends_on=["fix"]))
    result = check(org)
    assert result.ok, result.errors
    assert result.node_order == ["diagnose", "fix", "review"]


@pytest.mark.parametrize(("trigger", "source"), [("on_fail", "fix"), ("on_review_issue", "review")])
def test_conditional_repair_can_reuse_write_scope_without_inflating_mandatory_request_allocation(trigger, source):
    org = review()
    org["nodes"].append(node("repair", writes=["a.py"], max_requests=16))
    org["conditional_rules"] = [
        {"rule_id": "repair-on-issue", "source_node_id": source, "trigger": trigger, "activate_node_ids": ["repair"]},
    ]
    result = check(org, remaining_budget={"requests": 6})
    assert result.ok, result.errors
    assert result.spec.nodes[-1].condition == "repair-on-issue"
    assert result.node_order.index(source) < result.node_order.index("repair")


def test_rejection_codes_are_machine_readable_and_stable():
    org = direct()
    org["nodes"][0].update({
        "model_profile_id": "test-profile",
        "write_scope": ["test_public.py"],
        "acceptance_checks": ["private_oracle_status"],
        "depends_on": ["not-a-node"],
    })
    original = deepcopy(org)
    first = check(org)
    assert first == check(org)
    assert not first.ok and first.spec is None
    assert first.error_codes == [
        "invalid_model_profile", "unauthorized_test_modification", "unauthorized_file_access",
        "unsupported_acceptance_condition", "dependency_cycle",
    ]
    assert all(isinstance(error, str) and error for error in first.errors)
    assert org == original


@pytest.mark.parametrize(("make", "code"), [
    (lambda: direct(allowed_tools=["repo_browser.open_file"]), "unknown_tool"),
    (lambda: direct(model_profile_id="unknown"), "invalid_model_profile"),
    (lambda: direct(read_scope=["private.py"]), "unauthorized_file_access"),
    (lambda: direct(write_scope=["test_public.py"]), "unauthorized_test_modification"),
    (lambda: plan("impl_and_review", node("first", writes=["a.py"]), node("second", writes=["a.py"]),
                  node("read", role="reviewer", depends_on=["first", "second"])), "contradictory_ownership"),
    (lambda: direct(depends_on=["fix"]), "dependency_cycle"),
    (lambda: direct(inputs=["not-produced"]), "missing_required_artifact"),
    (lambda: plan("impl_and_review", *review()["nodes"], conditional_rules=[
        {"rule_id": "r", "source_node_id": "fix", "trigger": "on_unknown", "skip_node_ids": ["review"]},
    ]), "invalid_conditional_branch"),
    (lambda: direct(max_requests=17), "unbounded_retries"),
    (lambda: direct(max_tokens_budget=14001), "impossible_budget_allocation"),
    (lambda: direct(acceptance_checks=[]), "unsupported_acceptance_condition"),
    (lambda: plan("direct", node("answer")), "unexecutable_mandatory_responsibility"),
], ids=[
    "tool", "profile", "file", "test-tamper", "ownership", "cycle", "artifact",
    "trigger", "retries", "budget", "acceptance", "responsibility",
])
def test_rejects_all_required_error_classes(make, code):
    result = check(make())
    assert not result.ok
    assert code in result.error_codes, result.errors


@pytest.mark.parametrize("role", ["investigator", "reviewer", "selector", "tester_public"])
def test_read_only_roles_cannot_request_edit_file(role):
    result = check(plan("direct", node("inspect", role=role, allowed_tools=["edit_file"])), edits_required=False)
    assert result.error_codes == ["unknown_tool"]


def test_known_tool_still_needs_host_permission():
    assert check(direct(), allowed_tools={"read_file", "submit_final"}).error_codes == ["unknown_tool"]


@pytest.mark.parametrize("path", ["..\\a.py", "D:\\a.py", "pkg/*", "pkg//b.py"])
def test_read_scope_does_not_expand_aliases_or_wildcards(path):
    assert check(direct(read_scope=[path])).error_codes == ["unauthorized_file_access"]


def test_editable_allowlist_cannot_authorize_test_writes():
    public = {**PUBLIC_FILES, "pkg/Test_Hidden.py": ""}
    for path in ("test_public.py", "pkg\\Test_Hidden.py"):
        result = check(direct(write_scope=[path]), agent_files=public, editable_files=[path])
        assert "unauthorized_test_modification" in result.error_codes
    assert check(direct(write_scope=["docs.md"])).error_codes == ["unauthorized_file_access"]


@pytest.mark.parametrize("check_name", ["hidden_tests_passed", "pytest -q test_hidden.py", "Private oracle checksum"])
def test_online_checks_cannot_depend_on_private_evidence(check_name):
    result = check(direct(acceptance_checks=[check_name]))
    assert "unsupported_acceptance_condition" in result.error_codes
    if check_name != "Private oracle checksum":
        assert "unauthorized_test_modification" in result.error_codes


def test_mandatory_acceptance_cannot_be_opened_by_policy():
    org = direct()
    org["final_acceptance_policy"] = {"require_scope_clean": False}
    assert check(org).error_codes == ["unsupported_acceptance_condition"]
    org["final_acceptance_policy"] = {"require_hidden_tests": True}
    assert check(org).error_codes == ["unsupported_acceptance_condition", "unauthorized_test_modification"]


def test_parallel_members_cannot_share_writes_even_if_ordered():
    org = independent()
    org["nodes"][0].update(write_scope=["a.py"], depends_on=["first"])
    assert "contradictory_ownership" in check(org).error_codes


def test_candidate_ownership_exception_requires_selector_and_public_selection_checks():
    org = competing()
    org["final_acceptance_policy"]["selection_criteria"] = ["Choose the clearest prose."]
    assert check(org).error_codes == ["unsupported_acceptance_condition"]
    org["nodes"].pop()
    org["handoff_artifacts"] = []
    assert check(org).error_codes == ["missing_required_artifact"]


def test_artifact_needs_upstream_dependency_and_matching_type():
    org = investigation()
    org["nodes"][1]["depends_on"] = []
    assert check(org).error_codes == ["missing_required_artifact"]
    org["nodes"][1]["depends_on"] = ["diagnose"]
    org["handoff_artifacts"][0]["artifact_type"] = "code_patch"
    assert check(org).error_codes == ["missing_required_artifact"]


@pytest.mark.parametrize(("rules", "code"), [
    ([{"rule_id": "r", "source_node_id": "fix", "trigger": "on_pass", "skip_node_ids": ["fix"]}],
     "dependency_cycle"),
    ([{"rule_id": "r", "source_node_id": "review", "trigger": "on_pass", "skip_node_ids": ["fix"]}],
     "dependency_cycle"),
    ([{"rule_id": "r", "source_node_id": "fix", "trigger": "on_pass",
       "activate_node_ids": ["review"], "skip_node_ids": ["review"]}], "invalid_conditional_branch"),
    ([{"rule_id": "r1", "source_node_id": "fix", "trigger": "on_pass", "activate_node_ids": ["review"]},
      {"rule_id": "r2", "source_node_id": "fix", "trigger": "on_pass", "skip_node_ids": ["review"]}],
     "invalid_conditional_branch"),
])
def test_control_edges_reject_cycles_and_contradictory_triggers(rules, code):
    org = review()
    org["conditional_rules"] = rules
    assert code in check(org).error_codes


def test_mandatory_node_unreachable_when_its_input_and_dependency_need_opposite_outcomes():
    org = prototype()
    org["conditional_rules"] = [
        {"rule_id": "on-error", "source_node_id": "qualify", "trigger": "on_fail",
         "activate_node_ids": ["diagnose"]},
    ]
    org["nodes"].append(node("diagnose", role="investigator"))
    org["nodes"][1]["depends_on"].append("diagnose")
    result = check(org)
    assert result.error_codes == ["unexecutable_mandatory_responsibility"]
    assert any("expand:" in message for message in result.errors)


def test_main_edit_path_cannot_depend_on_a_failure_only_node():
    org = review()
    org["nodes"].insert(0, node("setup"))
    org["nodes"].append(node("diagnose", role="investigator"))
    org["nodes"][1]["depends_on"] = ["diagnose"]
    org["conditional_rules"] = [
        {"rule_id": "on-error", "source_node_id": "setup", "trigger": "on_fail",
         "activate_node_ids": ["diagnose"]},
    ]
    assert check(org).error_codes == ["unexecutable_mandatory_responsibility"]


def test_dead_condition_and_extra_direct_node_are_rejected_but_read_only_direct_is_legitimate():
    assert "unexecutable_mandatory_responsibility" in check(direct(condition="absent")).error_codes
    org = direct()
    org["nodes"].append(node("extra"))
    assert check(org).error_codes == ["unexecutable_mandatory_responsibility"]
    assert check(plan("direct", node("answer")), edits_required=False).ok


@pytest.mark.parametrize("cap", [0, -1, True, 17])
def test_per_node_request_bound_rejects_nonpositive_excess_and_non_integer(cap):
    assert check(direct(max_requests=cap)).error_codes == ["unbounded_retries"]


@pytest.mark.parametrize("size", [0, 7])
def test_node_count_bound(size):
    assert check(plan("direct", *(node(str(i)) for i in range(size)))).error_codes == ["unbounded_retries"]


@pytest.mark.parametrize("attempts", [2, 3])
def test_recovery_rule_enforces_stricter_one_attempt_contract(attempts):
    org = adaptive()
    org["recovery_rules"][0]["max_attempts"] = attempts
    assert check(org).error_codes == ["unbounded_retries"]


def test_restructuring_limit_cannot_exceed_one():
    org = adaptive()
    org["budget_allocation"] = {"max_restructurings": 2}
    assert check(org).error_codes == ["unbounded_retries"]


def test_budget_cannot_overcommit_even_with_individually_admissible_caps():
    org = pipeline()
    for worker in org["nodes"]:
        worker.update(max_tokens_budget=100, max_requests=5)
    assert check(org, remaining_budget={"tokens": 200, "requests": 10}).ok
    assert check(org, remaining_budget={"tokens": 200, "requests": 9}).error_codes == ["impossible_budget_allocation"]
    assert check(org, remaining_budget={"tokens": 199, "requests": 10}).error_codes == ["impossible_budget_allocation"]
    org["budget_allocation"] = {"total_token_cap": 210, "verification_reserve_tokens": 11}
    assert check(org).error_codes == ["impossible_budget_allocation"]
