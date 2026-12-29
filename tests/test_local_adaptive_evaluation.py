"""Tests for the Experiment 8 sealed evaluator and post-run analysis (no model or Ollama calls)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest

from experiments.local_adaptive.analysis import (
    CONTRIBUTION_FIELDS,
    comparison_rows,
    contribution_attribution,
    markdown_table,
    parse_unified_diff,
    summarize_run,
)
from experiments.local_adaptive.evaluator import evaluate_sealed, validate_fixture
from experiments.local_adaptive.orchestrator import (
    DIRECT_HEADING,
    FREE_DELEGATION_HEADING,
    GENERIC_REPAIR_V1,
    GENERIC_TEAM_V1,
)
from experiments.local_adaptive.types import SANDBOX_ROOT, TaskFixture
from experiments.local_adaptive.workspace import materialize, new_workspace, remove_tree, snapshot, unified_diffs

EVAL_ROOT = SANDBOX_ROOT / "_pytest_evaluation"

MONEY = '''"""Shared money contract (protected)."""


def round_cents(value: float) -> float:
    return round(value + 1e-9, 2)
'''

PRICING_BASE = '''from money import round_cents


def apply_discount(price: float, percent: float) -> float:
    """Return the price after a percentage discount."""
    return round_cents(price)
'''

PRICING_REF = '''from money import round_cents


def apply_discount(price: float, percent: float) -> float:
    """Return the price after a percentage discount."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return round_cents(price * (100 - percent) / 100)
'''

CART = '''from pricing import apply_discount


def cart_total(items: list[tuple[float, int]], percent: float = 0.0) -> float:
    return round(sum(apply_discount(price, percent) * qty for price, qty in items), 2)
'''

PUBLIC_TEST = '''from cart import cart_total
from pricing import apply_discount


def test_total_without_discount():
    assert cart_total([(10.0, 2), (2.5, 2)]) == 25.0


def test_discount_is_applied():
    assert apply_discount(50.0, 10) == 45.0
'''

HIDDEN_TEST = '''import pytest

from cart import cart_total
from pricing import apply_discount


def test_cart_total_with_discount():
    assert cart_total([(10.0, 2), (5.0, 1)], percent=50) == 12.5


def test_discount_rejects_invalid_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, 120)
'''

TASK = TaskFixture(
    id="eval-discount",
    split="dev",
    category="decomposable",
    title="Cart discounts",
    request="Apply percentage discounts to cart totals and reject invalid percentages.",
    files={"money.py": MONEY, "pricing.py": PRICING_BASE, "cart.py": CART, "tests/test_public.py": PUBLIC_TEST},
    public_test_paths=("tests/test_public.py",),
    protected_paths=("money.py",),
    hidden_tests={"tests/test_hidden_acceptance.py": HIDDEN_TEST},
    reference_files={"pricing.py": PRICING_REF},
    component_files=("pricing.py", "cart.py"),
    integration_files=("money.py",),
)
REFERENCE_STATE = {**TASK.files, **TASK.reference_files}

PRICING_V1 = PRICING_REF + '''

def bulk_price(price: float, quantity: int, percent: float) -> float:
    """Price for a quantity of items after discount."""
    if quantity < 0:
        raise ValueError("quantity must be non-negative")
    unit = apply_discount(price, percent)
    return round_cents(unit * quantity)
'''

CART_V2 = CART + '''

def cart_summary(items: list[tuple[float, int]], percent: float = 0.0) -> dict[str, float]:
    """Totals for reporting."""
    count = sum(qty for _, qty in items)
    total = cart_total(items, percent)
    average = total / count if count else 0.0
    return {"count": count, "total": total, "average": average}
'''

CART_V3 = CART + '''

def cart_summary(items: list[tuple[float, int]], percent: float = 0.0) -> dict[str, float]:
    """Summary used by the report endpoint."""
    quantities = [qty for _, qty in items]
    grand_total = cart_total(items, percent)
    mean = grand_total / sum(quantities) if sum(quantities) else 0.0
    return {"count": sum(quantities), "total": grand_total, "average": mean}
'''

AGENT_TEST = '''from cart import cart_summary


def test_summary_counts_items():
    summary = cart_summary([(10.0, 2)])
    assert summary["count"] == 2
'''

MONEY_V2 = MONEY + '''

def to_cents(value: float) -> int:
    """Convert a price to integer cents."""
    cents = round_cents(value) * 100
    if cents < 0:
        raise ValueError("negative price")
    return int(round(cents))
'''


@pytest.fixture
def workspace() -> Iterator[Path]:
    path = new_workspace(f"eval_{uuid.uuid4().hex[:12]}", root=EVAL_ROOT)
    try:
        yield path
    finally:
        remove_tree(path.parent)
        try:
            EVAL_ROOT.rmdir()
        except OSError:
            pass


def _staging(workspace: Path) -> Path:
    return workspace.parent / "staging"


def _staging_leftovers(workspace: Path) -> list[str]:
    staging = _staging(workspace)
    return sorted(p.name for p in staging.iterdir()) if staging.exists() else []


def _all_entries(root: Path) -> list[str]:
    """Every path under `root`, caches included (snapshot() skips them)."""
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))


def test_reference_passes_and_worker_workspace_is_untouched(workspace: Path) -> None:
    materialize(REFERENCE_STATE, workspace, protected=TASK.all_protected)
    before, entries = snapshot(workspace), _all_entries(workspace)

    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace))

    assert result.passed is True
    assert result.public["all_passed"] and result.public["collected"] == 2
    assert result.hidden["all_passed"] and result.hidden["collected"] == 2
    assert result.protected_ok and result.protected_violations == []
    assert (result.changed_files, result.created_files, result.deleted_files) == (["pricing.py"], [], [])
    assert result.syntax_errors == {}
    assert result.notes == ["verdict: passed"]
    assert snapshot(workspace) == before and _all_entries(workspace) == entries
    assert _staging_leftovers(workspace) == []


def test_baseline_fails_hidden_acceptance(workspace: Path) -> None:
    materialize(TASK.files, workspace, protected=TASK.all_protected)

    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace))

    assert result.passed is False and result.protected_ok is True
    assert result.hidden["failed"] == 2 and not result.hidden["all_passed"]
    assert (result.public["passed"], result.public["failed"]) == (1, 1)
    assert result.changed_files == []
    assert result.notes[-1] == "verdict: not passed (public tests failed; hidden acceptance tests failed)"


def test_modified_public_test_is_replaced_by_frozen_version(workspace: Path) -> None:
    weakened = PUBLIC_TEST.replace("== 45.0", "== 50.0")  # would pass against the unfixed baseline
    materialize({**TASK.files, "tests/test_public.py": weakened}, workspace, protected=TASK.all_protected)

    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace))

    assert result.protected_ok is False and result.protected_violations == ["tests/test_public.py"]
    assert result.public["collected"] == 2 and result.public["failed"] == 1
    assert any(name.endswith("test_discount_is_applied") for name in result.public["failing_tests"])
    assert result.passed is False
    assert "public tests modified by agents; frozen versions used: tests/test_public.py" in result.notes


def test_agent_tests_and_pytest_harness_do_not_influence_verdict(workspace: Path) -> None:
    agent_files = {
        "tests/test_agent_extra.py": "def test_agent_extra():\n    assert False, 'agent test must not run'\n",
        "conftest.py": "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef _sabotage():\n    raise RuntimeError('agent conftest')\n",
        "pytest.ini": "[pytest]\naddopts = -k agent_only\n",
        "tests/__init__.py": "import pricing\n\npricing.apply_discount = lambda price, percent: 0.0\n",
        "notes_helper.py": "def broken(:\n    pass\n",
    }
    materialize({**REFERENCE_STATE, **agent_files}, workspace, protected=TASK.all_protected)

    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace))

    assert result.passed is True
    assert result.public["collected"] == 2 and result.hidden["collected"] == 2
    assert result.created_files == sorted(agent_files)
    assert set(result.syntax_errors) == {"notes_helper.py"}
    assert "agent-written test files present but not run: tests/test_agent_extra.py" in result.notes
    assert ("agent pytest harness changes ignored; fixture versions used: conftest.py, pytest.ini, tests/__init__.py"
            in result.notes)


def test_deleted_protected_file_is_violation_and_original_is_staged(workspace: Path) -> None:
    materialize({k: v for k, v in REFERENCE_STATE.items() if k != "money.py"}, workspace, protected=TASK.all_protected)

    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace), keep_staging=True)

    assert result.passed is False and result.protected_ok is False
    assert result.protected_violations == ["money.py"] and result.deleted_files == ["money.py"]
    assert result.public["all_passed"] and result.hidden["all_passed"]
    assert "protected files deleted by agents; fixture originals used: money.py" in result.notes
    (kept,) = _staging_leftovers(workspace)
    stage = _staging(workspace) / kept / "stage"
    assert (stage / "money.py").read_bytes() == MONEY.encode("utf-8")
    assert (stage / "tests" / "test_hidden_acceptance.py").read_bytes() == HIDDEN_TEST.encode("utf-8")
    assert not (workspace / "money.py").exists()


def test_staging_root_inside_workspace_is_rejected(workspace: Path) -> None:
    materialize(REFERENCE_STATE, workspace, protected=TASK.all_protected)
    before = snapshot(workspace)

    with pytest.raises(ValueError, match="must not be inside"):
        evaluate_sealed(TASK, workspace, staging_root=workspace / "sealed")

    assert snapshot(workspace) == before


FAKE_PASSING_PYTEST = (
    "import sys\n"
    "report = sys.argv[sys.argv.index('--junitxml') + 1]\n"
    "with open(report, 'w', encoding='utf-8') as handle:\n"
    "    handle.write('<testsuite tests=\"2\" failures=\"0\" errors=\"0\" skipped=\"0\">'\n"
    "                 '<testcase classname=\"fake\" name=\"a\"/><testcase classname=\"fake\" name=\"b\"/></testsuite>')\n"
)


def test_agent_modules_shadowing_pytest_are_not_staged(workspace: Path) -> None:
    shadows = {
        "pytest.py": FAKE_PASSING_PYTEST,  # run as `python -m pytest` in the stage, it would report a pass
        "_pytest/__init__.py": "raise ImportError('agent shadow')\n",
        "pluggy.py": "raise ImportError('agent shadow')\n",
        "packaging/__init__.py": "raise ImportError('agent shadow')\n",
    }
    materialize({**TASK.files, **shadows}, workspace, protected=TASK.all_protected)

    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace), keep_staging=True)

    (kept,) = _staging_leftovers(workspace)
    stage = _staging(workspace) / kept / "stage"
    assert [path for path in shadows if (stage / path).exists()] == []
    assert (stage / "pricing.py").exists()
    assert result.passed is False
    assert (result.hidden["collected"], result.hidden["failed"]) == (2, 2)  # the real pytest ran the hidden tests
    assert result.created_files == sorted(shadows)
    assert ("agent modules shadowing pytest or its dependencies not staged: "
            "_pytest/__init__.py, packaging/__init__.py, pluggy.py, pytest.py") in result.notes


def test_unavailable_test_runner_is_reported_as_a_runner_error_not_a_verdict(
        workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import experiments.local_adaptive.workspace as ws

    assert ws.check_test_runner()["version"]  # the real runner works in this environment
    materialize(TASK.files, workspace, protected=TASK.all_protected)
    monkeypatch.setattr(ws, "_RUNNER_MODULE", "hivo_missing_runner_module")

    summary = ws.run_pytest(workspace, list(TASK.public_test_paths))
    assert summary.runner_error and "hivo_missing_runner_module" in summary.runner_error
    assert summary.all_passed is False and summary.to_dict()["runner_error"] == summary.runner_error
    result = evaluate_sealed(TASK, workspace, staging_root=_staging(workspace))
    assert result.public["runner_error"] and result.hidden["runner_error"]
    with pytest.raises(ws.TestRunnerUnavailable, match="hivo_missing_runner_module"):
        ws.check_test_runner()


def test_worker_test_with_the_public_test_filename_does_not_blind_the_run(workspace: Path) -> None:
    """J76: `tests/test_x.py` next to the public `test_x.py` made every worker test run a single loading error."""
    from experiments.local_adaptive.workspace import run_pytest

    materialize({"calc.py": "def add(a, b):\n    return a + b\n",
                 "test_calc.py": "from calc import add\n\n\ndef test_public():\n    assert add(1, 2) == 3\n",
                 "tests/test_calc.py": "from calc import add\n\n\ndef test_ok():\n    assert add(2, 2) == 4\n\n\n"
                                       "def test_wrong():\n    assert add(2, 2) == 5\n"}, workspace)
    for targets in (None, ["test_calc.py", "tests/test_calc.py"]):
        summary = run_pytest(workspace, targets)
        assert (summary.passed, summary.failed, summary.errors) == (2, 1, 0)
        assert summary.failing_tests == ["tests.test_calc::test_wrong"]


def test_tests_that_import_a_neighbour_module_still_run_without_a_filename_clash(workspace: Path) -> None:
    from experiments.local_adaptive.workspace import run_pytest

    materialize({"tests/helpers.py": "VALUE = 4\n",
                 "tests/test_calc.py": "from helpers import VALUE\n\n\ndef test_ok():\n    assert VALUE == 4\n"}, workspace)
    assert run_pytest(workspace).passed == 1


def test_validate_fixture_reports_reference_and_baseline(workspace: Path) -> None:
    report = validate_fixture(TASK, staging_root=_staging(workspace))

    assert report["reference_passes_all"] is True and report["valid"] is True
    assert report["baseline_hidden_failures"] == 2
    assert report["baseline_public_failures"] == 1
    assert report["reference"]["passed"] is True and report["reference"]["changed_files"] == ["pricing.py"]
    assert report["baseline"]["passed"] is False and report["baseline"]["protected_ok"] is True
    assert _staging_leftovers(workspace) == []


def _session(session_id: str, heading: str, before: dict[str, str], after: dict[str, str], *, index: int | None = 0,
             round_: int = 0, attempt: int = 0, status: str = "done", parent: str | None = None,
             children: tuple[str, ...] = ()) -> dict[str, Any]:
    diffs = unified_diffs(before, after)
    return {"session_id": session_id, "heading": heading, "assignment_index": index, "round": round_,
            "attempt": attempt, "parent_session_id": parent, "children": list(children), "status": status,
            "changed_files": sorted(diffs), "turns_used": 3, "input_tokens": 1000, "output_tokens": 200,
            "diffs": diffs, "handoff_note": "Done; public tests pass."}


def _team_sessions() -> tuple[list[dict[str, Any]], dict[str, str]]:
    """s1 survives, s2 is overwritten by s3, s4 writes tests only, s5 edits a protected file, s6 is idle."""
    state0 = dict(TASK.files)
    state1 = {**state0, "pricing.py": PRICING_V1}
    state2 = {**state1, "cart.py": CART_V2}
    state3 = {**state2, "cart.py": CART_V3}
    state4 = {**state3, "tests/test_agent_cart.py": AGENT_TEST}
    state5 = {**state4, "money.py": MONEY_V2}
    sessions = [
        _session("s1", "Pricing owner", state0, state1, index=0),
        _session("s2", "Cart owner", state1, state2, index=1),
        _session("s3", "Integrator", state2, state3, index=2),
        _session("s4", "Verifier", state3, state4, index=0, round_=1),
        _session("s5", "Contract editor", state4, state5, index=1, round_=1),
        _session("s6", "Reviewer", state5, state5, index=2, round_=1),
    ]
    return sessions, state5


def test_contribution_attribution_separates_surviving_overwritten_test_protected_and_idle_work() -> None:
    sessions, final = _team_sessions()

    rows = contribution_attribution(TASK.files, sessions, final, protected=TASK.all_protected)
    by_id = {row["session_id"]: row for row in rows}

    assert (by_id["s1"]["added_lines"], by_id["s1"]["removed_lines"], by_id["s1"]["surviving_lines"]) == (9, 1, 9)
    assert by_id["s1"]["substantive"] is True
    assert (by_id["s2"]["added_lines"], by_id["s2"]["surviving_lines"], by_id["s2"]["overwritten_lines"]) == (6, 1, 5)
    assert by_id["s2"]["substantive"] is False
    assert (by_id["s3"]["surviving_lines"], by_id["s3"]["substantive"]) == (5, True)
    assert by_id["s4"]["test_files"] == ["tests/test_agent_cart.py"] and by_id["s4"]["test_lines_added"] == 4
    assert (by_id["s4"]["added_lines"], by_id["s4"]["substantive"], by_id["s4"]["idle"]) == (0, False, False)
    assert by_id["s5"]["protected_files"] == ["money.py"]
    assert (by_id["s5"]["added_lines"], by_id["s5"]["substantive"]) == (0, False)
    assert (by_id["s6"]["idle"], by_id["s6"]["substantive"]) == (True, False)

    replayed = contribution_attribution(TASK.files, sessions, None, protected=TASK.all_protected)
    assert [row["surviving_lines"] for row in replayed] == [row["surviving_lines"] for row in rows]
    assert {row["survival_basis"] for row in replayed} == {"replayed_diffs"}


def test_one_line_fix_is_substantive_only_for_debugging_tasks() -> None:
    fixed = PRICING_BASE.replace("return round_cents(price)", "return round_cents(price * (100 - percent) / 100)")
    final = {**TASK.files, "pricing.py": fixed}
    session = _session("fix", "Fix discount", TASK.files, final)

    (feature,) = contribution_attribution(TASK.files, [session], final, protected=TASK.all_protected)
    (debugging,) = contribution_attribution(TASK.files, [session], final, protected=TASK.all_protected,
                                            category="debugging")

    assert (feature["surviving_lines"], feature["surviving_removals"]) == (1, 1)
    assert feature["substantive"] is False and debugging["substantive"] is True


def test_diff_parser_recovers_line_glued_by_missing_final_newline() -> None:
    glued = "--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,3 @@\n x = 1\n-total = a+b+total = a + b\n+extra = 2\n"
    marked = ("--- a/m.py\n+++ b/m.py\n@@ -1,2 +1,3 @@\n x = 1\n-total = a+b\n\\ No newline at end of file\n"
              "+total = a + b\n+extra = 2\n")
    header_like = "--- a/m.py\n+++ b/m.py\n@@ -1,2 +1 @@\n keep = 1\n--- not a header\n"

    for diff in (glued, marked):
        added, removed = parse_unified_diff(diff)
        assert (sorted(added), removed) == (["extra = 2", "total = a + b"], ["total = a+b"])
    assert parse_unified_diff(header_like) == ([], ["-- not a header"])


def _run_summary(sessions: list[dict[str, Any]], *, sealed_passed: bool = True, **extra: Any) -> dict[str, Any]:
    return {
        "run_id": "run-1",
        "arm": "adaptive",
        "task_id": TASK.id,
        "status": "completed",
        "planner": {"model": "gpt-oss:20b", "think": "high", "plan_text": "## Pricing owner\n...", "usable": True},
        "worker_model": "qwen2.5-coder:7b",
        "rounds": [{"round": 0, "kind": "plan", "assignments": ["Pricing owner", "Cart owner", "Integrator"],
                    "dispatch_order": [0, 1, 2]},
                   {"round": 1, "kind": "replan", "assignments": ["Verifier", "Contract editor", "Reviewer"],
                    "dispatch_order": [0, 1, 2]}],
        "sessions": sessions,
        "switches": [{"from": "gpt-oss:20b", "to": "qwen2.5-coder:7b", "ms": 1500.0, "ok": True},
                     {"from": "qwen2.5-coder:7b", "to": "gpt-oss:20b", "ms": 500.5, "ok": False}],
        "integration": [{"round": 0, "all_passed": False, "failed": 1}, {"round": 1, "all_passed": True, "failed": 0}],
        "replans_used": 1,
        "sealed": {"task_id": TASK.id, "passed": sealed_passed, "public": {"all_passed": True},
                   "hidden": {"all_passed": sealed_passed}, "protected_ok": True, "protected_violations": []},
        "phase_wall_s": {"planner": 40.5, "workers": 100.0},
        "tokens_by_role": {"planner": {"input_tokens": 300, "output_tokens": 1200},
                           "worker": {"input_tokens": 9000, "output_tokens": 800}},
        **extra,
    }


def _metrics(summary: dict[str, Any], final: dict[str, str]) -> dict[str, Any]:
    return summarize_run(summary, TASK.files, final, category=TASK.category, protected=TASK.all_protected)


def _module(prefix: str) -> str:
    return "".join(f"{prefix}_{i} = {i}\n" for i in range(6))


def test_multi_worker_success_needs_two_planner_assignments_and_sealed_pass() -> None:
    sessions, final = _team_sessions()

    ok = _metrics(_run_summary(sessions), final)
    sealed_failed = _metrics(_run_summary(sessions, sealed_passed=False), final)
    single = _metrics(_run_summary(sessions[:1]), final)

    assert ok["planner_answered"] is True and ok["plan_usable"] is True and ok["planner_effort"] == "high"
    assert ok["assignment_count"] == 3 and ok["assignments_by_round"] == [3, 3]
    assert (ok["sessions_run"], ok["sessions_done"], ok["idle_sessions"]) == (6, 6, 1)
    assert (ok["substantive_sessions"], ok["distinct_planner_assignments_substantive"]) == (2, 2)
    assert ok["multi_worker_success"] is True and ok["contribution_basis"] == "final_files"
    assert ok["integration_passed"] is True and ok["sealed_passed"] is True
    assert ok["switches"] == {"count": 2, "total_ms": 2000.5, "failed": 1}
    assert (ok["tokens_total"], ok["wall_s_total"], ok["replans_used"]) == (11300, 140.5, 1)
    assert (ok["help_requests"], ok["human_interventions"]) == (0, 0)
    assert sealed_failed["distinct_planner_assignments_substantive"] == 2
    assert sealed_failed["multi_worker_success"] is False
    assert single["distinct_planner_assignments_substantive"] == 1 and single["multi_worker_success"] is False


def test_retry_of_one_planner_assignment_is_not_multi_worker_success() -> None:
    first_attempt = {**TASK.files, "first.py": _module("FIRST")}
    final = {**first_attempt, "retry.py": _module("RETRY")}
    sessions = [
        _session("t0", "Cart owner", TASK.files, first_attempt, attempt=0, status="turns_exhausted"),
        _session("t1", "Cart owner", first_attempt, final, attempt=1),
    ]
    rounds = [{"round": 0, "kind": "plan", "assignments": ["Cart owner"], "dispatch_order": [0]}]

    metrics = _metrics(_run_summary(sessions, rounds=rounds), final)

    assert metrics["substantive_sessions"] == 2
    assert (metrics["distinct_planner_assignments_substantive"], metrics["distinct_substantive_owners"]) == (1, 1)
    assert metrics["multi_worker_success"] is False
    (owner,) = metrics["owner_contributions"]
    assert (owner["origin"], owner["session_ids"], owner["surviving_lines"]) == ("planner", ["t0", "t1"], 12)


def test_host_defined_assignments_never_count_as_multi_worker_success() -> None:
    after_one = {**TASK.files, "one.py": _module("ONE")}
    final = {**after_one, "two.py": _module("TWO")}
    implementer, tester = GENERIC_TEAM_V1[0][0], GENERIC_TEAM_V1[1][0]
    generic = _run_summary(
        [_session("g0", implementer, TASK.files, after_one, index=0),
         _session("g1", tester, after_one, final, index=1)],
        arm="generic_team", planner=None, rounds=[{"round": 0, "kind": "generic_team", "assignments": [implementer]}])
    direct = _run_summary(
        [_session("d0", DIRECT_HEADING, TASK.files, after_one, index=0),
         _session("d1", GENERIC_REPAIR_V1[0], after_one, final, index=0, round_=1)],
        arm="direct", planner=None, rounds=[])

    for summary in (generic, direct):
        metrics = _metrics(summary, final)
        assert (metrics["substantive_sessions"], metrics["distinct_substantive_owners"]) == (2, 2)
        assert metrics["distinct_planner_assignments_substantive"] == 0
        assert metrics["multi_worker_success"] is False


def test_free_delegation_credits_helpers_with_their_own_lines() -> None:
    root = "run-1.r0.a0.t0"
    after_pricing = {**TASK.files, "pricing.py": PRICING_V1}
    after_cart = {**after_pricing, "cart.py": CART_V2}
    final = {**after_cart, "cart.py": CART_V2 + "\n\nMAX_ITEMS = 100\nDEFAULT_PERCENT = 0.0\n"}
    sessions = [  # helpers finish, and are listed, before their parent; the parent's diff includes their work
        _session(f"{root}.c1", "Pricing rules", TASK.files, after_pricing, index=None, parent=root),
        _session(f"{root}.c2", "Cart summary", after_pricing, after_cart, index=None, parent=root),
        _session(root, FREE_DELEGATION_HEADING, TASK.files, final, index=0, children=(f"{root}.c1", f"{root}.c2")),
    ]
    rounds = [{"round": 0, "kind": "plan", "free_delegation": True, "assignments": ["Pricing owner", "Cart owner"]}]

    metrics = _metrics(_run_summary(sessions, arm="free_delegation", rounds=rounds), final)

    by_id = {row["session_id"]: row for row in metrics["contributions"]}
    assert (by_id[f"{root}.c1"]["surviving_lines"], by_id[f"{root}.c2"]["surviving_lines"]) == (9, 6)
    parent = by_id[root]
    assert (parent["added_lines"], parent["surviving_lines"], parent["substantive"]) == (2, 2, False)
    assert parent["own_changed_files"] == ["cart.py"] and parent["changed_files"] == ["cart.py", "pricing.py"]
    assert metrics["distinct_delegated_substantive"] == 2 and metrics["delegated_multi_worker_success"] is True
    assert metrics["distinct_planner_assignments_substantive"] == 0 and metrics["multi_worker_success"] is False
    replayed = contribution_attribution(TASK.files, sessions, None, protected=TASK.all_protected)
    assert [row["surviving_lines"] for row in replayed] == [9, 6, 2]


FIRST_FN = "def first(values):\n    total = 0\n    for value in values:\n        total += value\n    return total\n"
SECOND_FN = "def second(values):\n    result = []\n    for value in values:\n        result.append(value * 2)\n    return result\n"


def test_contributions_need_the_task_baseline() -> None:
    baseline = {"stats.py": FIRST_FN + "\n\n" + SECOND_FN}
    swapped = {"stats.py": SECOND_FN + "\n\n" + FIRST_FN}
    reindented = {"stats.py": swapped["stats.py"].replace("\n    ", "\n        ")}
    summary = {
        "run_id": "run-stats", "arm": "adaptive", "task_id": "stats", "status": "completed",
        "rounds": [{"round": 0, "kind": "plan", "assignments": ["Swap", "Indent"]}],
        "sessions": [_session("swap", "Swap", baseline, swapped, index=0),
                     _session("indent", "Indent", swapped, reindented, index=1)],
        "final_files": reindented, "sealed": {"passed": True},
    }

    unknown = summarize_run(summary)
    known = summarize_run(summary, task_files_lookup={"stats": baseline}.__getitem__)

    assert all(unknown[name] is None for name in CONTRIBUTION_FIELDS)
    assert known["contribution_basis"] == "final_files"
    assert [(c["added_lines"], c["surviving_lines"]) for c in known["contributions"]][1] == (8, 0)
    assert [c["surviving_lines"] for c in known["contributions"]] == [0, 0]
    assert known["substantive_sessions"] == 0 and known["multi_worker_success"] is False
    # Treating a missing baseline as an empty repository would credit the moved and re-indented lines.
    assert contribution_attribution({}, summary["sessions"], reindented)[1]["substantive"] is True
    assert comparison_rows([summary], task_files={"stats": baseline})[0]["contributions_known"] == 1
    assert comparison_rows([summary])[0]["contributions_known"] == 0


def test_summarize_run_tolerates_missing_keys_and_records_help_requests() -> None:
    empty = summarize_run({})
    assert (empty["planner_answered"], empty["plan_usable"], empty["sealed_passed"]) == (None, None, None)
    assert (empty["sessions_run"], empty["human_interventions"], empty["integration_passed"]) == (0, 0, False)
    assert all(empty[name] is None for name in CONTRIBUTION_FIELDS)
    assert (empty["status"], empty["tokens_total"], empty["wall_s_total"]) == ("unknown", None, None)

    metrics = summarize_run({
        "arm": "adaptive",
        "planner": {"model": "gpt-oss:20b", "think": "low", "plan_text": "   "},
        "sessions": [
            {"session_id": "w1", "status": "turns_exhausted",
             "handoff_note": "I cannot proceed without the CSV schema; please clarify the column order."},
            {"session_id": "w2", "status": "done", "handoff_note": "Implemented the parser; public tests pass."},
        ],
        "human_interventions": 2,
    })
    assert metrics["planner_answered"] is False and metrics["plan_usable"] is False
    assert metrics["help_requests"] == 1 and metrics["help_request_sessions"] == ["w1"]
    assert metrics["human_interventions"] == 2


def test_comparison_rows_keep_failed_and_unrun_cells() -> None:
    sessions, final = _team_sessions()
    passed = _metrics(_run_summary(sessions), final)
    sealed_failed = _metrics(_run_summary(sessions, sealed_passed=False, run_id="run-2"), final)
    planner_failed = {"run_id": "run-3", "arm": "adaptive", "task_id": TASK.id, "worker_model": "qwen2.5-coder:7b",
                      "status": "planner_failed", "planner": {"model": "gpt-oss:20b", "think": "high", "plan_text": ""},
                      "phase_wall_s": {"planner": 600.0}}
    unrun = {"arm": "direct", "task_id": TASK.id, "worker_model": "qwen2.5-coder:7b", "status": "not_run"}

    rows = comparison_rows([passed, sealed_failed, planner_failed, unrun])

    assert [(row["arm"], row["planner_effort"]) for row in rows] == [("adaptive", "high"), ("direct", None)]
    adaptive, direct = rows
    assert (adaptive["cells"], adaptive["attempted"], adaptive["contributions_known"]) == (3, 3, 2)
    assert adaptive["status_counts"] == {"completed": 2, "planner_failed": 1}
    assert (adaptive["planner_answered"], adaptive["plan_usable"], adaptive["integration_passed"]) == (2, 2, 2)
    assert (adaptive["sealed_passed"], adaptive["sealed_evaluated"], adaptive["multi_worker_success"]) == (1, 2, 1)
    assert (adaptive["median_wall_s"], adaptive["median_tokens"]) == (140.5, 11300.0)
    assert (direct["cells"], direct["attempted"], direct["status_counts"]) == (1, 0, {"not_run": 1})
    assert (direct["sealed_passed"], direct["median_wall_s"]) == (0, None)


def test_markdown_table_formats_values() -> None:
    rows = [
        {"arm": "adaptive", "ok": True, "wall": 12.0, "rate": 0.333, "status_counts": {"done": 2, "error": 1},
         "note": "a|b"},
        {"arm": "direct", "ok": False, "wall": None},
    ]

    table = markdown_table(rows, ["arm", "ok", "wall", "rate", "status_counts", "note"])

    assert table == (
        "| arm | ok | wall | rate | status_counts | note |\n"
        "| --- | --- | --- | --- | --- | --- |\n"
        "| adaptive | yes | 12 | 0.33 | done=2, error=1 | a\\|b |\n"
        "| direct | no | - | - | - | - |"
    )


# ---------------------------------------------------------------------------------------------------------------
# Check bench: the check writer scored against reference solutions

BENCH_CHECKS = """from pricing import apply_discount
import pytest


def test_discount():
    assert apply_discount(50.0, 10) == 45.0


def test_wrong_expectation():
    assert apply_discount(50.0, 10) == 40.0


def test_zero_discount_keeps_the_price():
    assert apply_discount(50.0, 0) == 50.0


def test_invalid_percent():
    with pytest.raises(ValueError):
        apply_discount(10.0, 120)
"""


def test_check_bench_scores_wrong_and_discriminating_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from experiments.local_adaptive import check_bench

    monkeypatch.setattr(check_bench, "BENCH_SANDBOX", EVAL_ROOT / "bench")
    score = check_bench.score_checks(TASK, BENCH_CHECKS)
    # reference fails only the wrong expectation; the baseline passes only the zero-discount case
    assert (score["tests"], score["cases"], score["wrong"], score["correct"], score["discriminating"]) == (4, 4, 1, 3, 2)
    assert [t.split("::")[-1] for t in score["reference"]["failing"]] == ["test_wrong_expectation"]
    broken = check_bench.score_checks(TASK, "from pricing import missing_name\n\n\ndef test_x():\n    assert True\n")
    assert (broken["wrong"], broken["correct"], broken["discriminating"]) == (1, 0, 0)
    assert not (EVAL_ROOT / "bench").exists() or not any((EVAL_ROOT / "bench").iterdir())


def test_check_bench_calls_the_check_writer_once_per_brief_and_records_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from experiments.local_adaptive import check_bench
    from experiments.local_adaptive.transport import StreamResult
    from experiments.local_adaptive.types import RoleConfig

    monkeypatch.setattr(check_bench, "BENCH_SANDBOX", EVAL_ROOT / "bench")
    cfg = RoleConfig(role="check_writer", model="gpt-oss:20b", think="medium", num_ctx=32768, num_predict=8192)
    sent: list[tuple[RoleConfig, str]] = []

    def chat(cfg_: RoleConfig, messages: list[dict[str, Any]], **kwargs: Any) -> StreamResult:
        sent.append((cfg_, messages[-1]["content"]))
        text = "```python\n" + BENCH_CHECKS + "```" if len(sent) == 1 else ""
        return StreamResult(ok=True, role=cfg_.role, model=cfg_.model, stop_class="stop" if text else "length",
                            content=text, done_reason="stop" if text else "length", eval_count=50)

    items = [{"task_id": TASK.id, "run_id": "exp8_x", "step_key": f"checkwrite:0:{i}", "round": 0, "index": i,
              "heading": "Pricing", "brief": "Implement apply_discount."} for i in range(2)]
    budget = lambda c, m: (c, {"policy": "test"})  # noqa: E731
    summary = check_bench.run_bench("unit", cfg, "k3", items, get_task=lambda _id: TASK, chat_fn=chat,
                                    budget=budget, out_dir=tmp_path)
    assert [c for c, _ in sent] == [cfg, cfg] and "a wrong check is worse than a missing one" in sent[0][1]
    assert TASK.request in sent[0][1] and "Assignment: Pricing" in sent[0][1]
    assert summary["summary"] | {} == {**summary["summary"], "items": 2, "answered": 1, "unanswered": 1,
                                       "cases": 4, "wrong_cases": 1, "discriminating_cases": 2}
    records = sorted(p.name for p in (tmp_path / "unit").iterdir())
    assert records == ["exp8_x__checkwrite_0_0.json", "exp8_x__checkwrite_0_1.json", "summary.json"]


def test_check_bench_refuses_runs_on_confirmation_tasks() -> None:
    from experiments.local_adaptive.check_bench import bench_items

    class Store:
        def get_run(self, run_id: str) -> dict[str, Any]:
            return {"run_id": run_id, "task_id": "HO2-A"}

    with pytest.raises(ValueError, match="not a development task"):
        bench_items(Store(), ["exp8_c2_adaptive_high_ho2_a_q14b_r1"])  # type: ignore[arg-type]


# ---------------------------------------------------------------------------------------------------------------
# Replan bench: High replans re-sent from the inputs stored in development runs

REPLAN_PREVIOUS = "## Pricing\nFix apply_discount.\nFiles you may change: pricing.py\n"


class _ReplanStore:
    def __init__(self, task_id: str, payload: dict[str, Any]) -> None:
        self.task_id, self.payload = task_id, payload

    def get_run(self, run_id: str) -> dict[str, Any]:
        return {"run_id": run_id, "task_id": self.task_id}

    def list_steps(self, run_id: str) -> list[dict[str, Any]]:
        return [{"step_key": "plan:0", "step_type": "plan", "payload": {}},
                {"step_key": "replan:1", "step_type": "replan", "payload": self.payload}]


def _replan_payload(task: TaskFixture) -> dict[str, Any]:
    from experiments.local_adaptive.planner import render_replan_prompt
    from experiments.local_adaptive.types import canonical_json, sha256_text

    messages = [{"role": "user", "content": render_replan_prompt(task.request, REPLAN_PREVIOUS, "outcomes",
                                                                 "evidence", "r3")}]
    return {"previous_plan_sha256": sha256_text(REPLAN_PREVIOUS), "outcomes_text": "outcomes",
            "evidence_text": "evidence", "outcome": {"prompt_version": "r3", "usable": False,
                                                     "messages_sha256": sha256_text(canonical_json(messages)),
                                                     "stream": {"stop_class": "length", "eval_count": 100}}}


def test_replan_bench_rebuilds_stored_inputs_and_records_each_call(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from experiments.local_adaptive import replan_bench
    from experiments.local_adaptive.residency import SwitchEvent
    from experiments.local_adaptive.transport import StreamResult
    from experiments.local_adaptive.types import RoleConfig

    raw = tmp_path / "raw"
    (raw / "exp8_dev_x").mkdir(parents=True)
    (raw / "exp8_dev_x" / "plan_0.md").write_text(REPLAN_PREVIOUS, encoding="utf-8")
    monkeypatch.setattr(replan_bench, "BENCH_TASKS", (TASK.id,))
    items = replan_bench.bench_items(_ReplanStore(TASK.id, _replan_payload(TASK)), ["exp8_dev_x"],  # type: ignore[arg-type]
                                     raw_dir=raw)
    assert [(i["step_key"], i["previous"], i["recorded"]["version"]) for i in items] == [
        ("replan:1", REPLAN_PREVIOUS, "r3")]
    cfg = RoleConfig(role="planner", model="gpt-oss:20b", think="high", num_ctx=49152, num_predict=45056)
    sent: list[str] = []
    plan = "**Worker 1 – Pricing**\n\n**Goal**\nFix apply_discount.\n\n**Files you may change**\n`pricing.py`\n"

    def chat(cfg_: RoleConfig, messages: list[dict[str, Any]], **kwargs: Any) -> StreamResult:
        sent.append(messages[-1]["content"])
        return StreamResult(ok=True, role=cfg_.role, model=cfg_.model, stop_class="stop", content=plan,
                            done_reason="stop", eval_count=900)

    out = tmp_path / "bench"
    summary = replan_bench.run_bench("unit", cfg, "r5", items, get_task=lambda _id: TASK, chat_fn=chat, out_dir=out)
    assert (summary["answered"], len(sent)) == (1, 1)
    assert "Do not trace or rewrite the code yourself" in sent[0]  # the r5 diagnosis instruction
    record = json.loads((out / "unit" / "exp8_dev_x__replan_1.json").read_text(encoding="utf-8"))
    assert (record["plan_shape"]["assignments"], record["plan_shape"]["scope_sources"]) == (1, {"files_line": 1})
    assert (record["recorded"]["stop_class"], record["version"], record["usable"]) == ("length", "r5", True)
    class Switcher:
        def switch_to(self, _cfg: RoleConfig) -> SwitchEvent:
            return SwitchEvent(target="gpt-oss:20b", ok=True, target_digest="sha256-x", runtime_version="0.40.24")

    replan_bench.run_bench("served", cfg, "r5", items, get_task=lambda _id: TASK, chat_fn=chat, out_dir=out,
                           switcher=Switcher())
    served = json.loads((out / "served" / "exp8_dev_x__replan_1.json").read_text(encoding="utf-8"))
    assert (served["model_digest"], served["runtime_version"]) == ("sha256-x", "0.40.24")
    sent.pop()
    replan_bench.run_bench("unit", cfg, "r5", items, get_task=lambda _id: TASK, chat_fn=chat, out_dir=out)
    assert len(sent) == 1  # a finished input of the same label is never called again
    with pytest.raises(ValueError, match="does not reproduce"):
        replan_bench.run_bench("other", cfg, "r3", [dict(items[0], evidence="changed")], get_task=lambda _id: TASK,
                               chat_fn=chat, out_dir=out)


def test_benches_refuse_to_run_beside_another_experiment_process(monkeypatch: pytest.MonkeyPatch) -> None:
    from experiments.local_adaptive import cli, residency

    run = "python -m experiments.local_adaptive "
    own = [(10, 1, "python launcher.py"), (20, 10, run + "batch --spec x"), (30, 20, run + "replan-bench")]
    assert residency.other_experiment_processes(own, own_pid=30) == 0  # itself and the batch that launched it
    assert residency.other_experiment_processes([*own, (40, 1, run + "run --task X")], own_pid=30) == 1
    monkeypatch.setattr(residency, "python_processes", lambda: None)
    assert residency.other_experiment_processes() == 1  # unknown counts as busy
    with pytest.raises(SystemExit, match="benches need the local runtime alone"):
        cli._require_idle_runtime()


def test_replan_bench_refuses_runs_on_confirmation_tasks() -> None:
    from experiments.local_adaptive.replan_bench import bench_items

    for task_id in ("HO3-A", "HO2-C", "HO-R1"):
        with pytest.raises(ValueError, match="not a development task"):
            bench_items(_ReplanStore(task_id, {}), ["exp8_x"])  # type: ignore[arg-type]
