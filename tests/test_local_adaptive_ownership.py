"""Tests for host write scopes derived from the planner's allocation (experiments/local_adaptive/ownership.py)."""

from __future__ import annotations

from experiments.local_adaptive.ownership import (
    SCOPE_NONE,
    SCOPE_PLAN_OWNS,
    SCOPE_PLAN_OWNS_SHARED,
    derive_write_scopes,
    files_line,
    mentioned_files,
    ownership_text,
)
from experiments.local_adaptive.types import Assignment

REPO = ["checkpoint_store.py", "dedupe.py", "importer.py", "progress.py", "records.py", "test_import_smoke.py"]
PROTECTED = ["records.py", "test_import_smoke.py"]


def _a(index: int, brief: str, heading: str = "") -> Assignment:
    return Assignment(index=index, heading=heading or f"Assignment {index}", brief=brief)


def test_files_line_lists_existing_files_and_ignores_protected() -> None:
    brief = "Implement the store.\nFiles you may change: `checkpoint_store.py`, records.py"
    scopes = derive_write_scopes([_a(0, brief)], REPO, policy=SCOPE_PLAN_OWNS, protected=PROTECTED)
    assert scopes[0].allowed_existing == ["checkpoint_store.py"]
    assert scopes[0].source == "files_line"


def test_files_line_none_makes_existing_files_read_only() -> None:
    scopes = derive_write_scopes([_a(0, "Inspect and report.\n**Files you may change:** none")], REPO,
                                 policy=SCOPE_PLAN_OWNS, protected=PROTECTED)
    assert scopes[0].allowed_existing == []
    assert scopes[0].source == "files_line_none"


def test_unmapped_files_line_is_unrestricted_and_noted() -> None:
    scopes = derive_write_scopes([_a(0, "Files you may change: the module that defines X (discover)")], REPO,
                                 policy=SCOPE_PLAN_OWNS)
    assert scopes[0].allowed_existing is None
    assert scopes[0].source == "files_line_unmapped"


def test_files_line_naming_only_new_files_keeps_existing_read_only() -> None:
    scopes = derive_write_scopes([_a(0, "Files you may change: `tests/test_importer.py` (create if missing)")], REPO,
                                 policy=SCOPE_PLAN_OWNS)
    assert scopes[0].allowed_existing == []
    assert scopes[0].source == "files_line_new_only"


def test_owns_field_fallback_and_unrestricted_without_files() -> None:
    owns = "**Goal:** x\n**What It Owns**\nThe implementation in `dedupe.py`.\n\n**Needs:** nothing from `importer.py`"
    tests_only = "**What It Owns**\nThe test suite for the import logic."
    scopes = derive_write_scopes([_a(0, owns), _a(1, tests_only)], REPO, policy=SCOPE_PLAN_OWNS, protected=PROTECTED)
    assert scopes[0].allowed_existing == ["dedupe.py"]
    assert scopes[0].source == "owns_field"
    assert "importer.py" not in scopes[0].ownership_text
    assert scopes[1].allowed_existing is None
    assert scopes[1].source == "unrestricted_no_owned_files"


def test_policy_none_never_restricts() -> None:
    scopes = derive_write_scopes([_a(0, "Files you may change: dedupe.py")], REPO, policy=SCOPE_NONE)
    assert scopes[0].allowed_existing is None and scopes[0].source == "policy_none"


def test_plan_owns_shared_lists_the_files_no_assignment_owns() -> None:
    briefs = [_a(0, "Files you may change: dedupe.py"), _a(1, "Inspect only.\nFiles you may change: none"),
              _a(2, "**What It Owns**\nThe end-to-end tests.")]
    shared = derive_write_scopes(briefs, REPO, policy=SCOPE_PLAN_OWNS_SHARED, protected=PROTECTED)
    plain = derive_write_scopes(briefs, REPO, policy=SCOPE_PLAN_OWNS, protected=PROTECTED)
    unowned = ["checkpoint_store.py", "importer.py", "progress.py"]  # not owned, not protected, not tests
    assert [s.shared_existing for s in shared.values()] == [unowned, unowned, []]  # unrestricted: needs none
    assert [s.allowed_existing for s in shared.values()] == [s.allowed_existing for s in plain.values()]
    assert shared[0].to_dict()["shared_existing"] == unowned
    assert "shared_existing" not in plain[0].to_dict()  # the plan_owns record keeps its shape
    limited = derive_write_scopes(briefs, REPO, policy=SCOPE_PLAN_OWNS_SHARED, protected=PROTECTED,
                                  shareable=["importer.py", "dedupe.py", "notes.md"])
    assert limited[0].shared_existing == ["importer.py"]  # owned, absent and non-shareable files are never shared


def test_helpers_match_paths_by_name_and_last_files_line_wins() -> None:
    assert mentioned_files("edit ./progress.py and pkg\\progress.py", REPO) == ["progress.py"]
    assert files_line("Files you may change: a.py\nlater\nFiles you may change: none") == "none"
    assert ownership_text("no ownership here") == ""


def test_files_line_value_on_the_lines_below_the_label() -> None:
    below = "Do it.\n**Files you may change:**  \n`dedupe.py`, `tests/test_dedupe.py`  \n\n\n---"
    assert files_line(below) == "`dedupe.py`, `tests/test_dedupe.py`"
    scope = derive_write_scopes([_a(0, below)], REPO, policy=SCOPE_PLAN_OWNS, protected=PROTECTED)[0]
    assert (scope.allowed_existing, scope.source) == (["dedupe.py"], "files_line")
    bullets = "**Files you may change:**\n- `dedupe.py`\n- `importer.py`\n\n**Recovery:** retry with `progress.py`"
    assert derive_write_scopes([_a(0, bullets)], REPO, policy=SCOPE_PLAN_OWNS)[0].allowed_existing == ["dedupe.py",
                                                                                                       "importer.py"]
    for alone in ("**Files you may change:**\n**Recovery:** read `dedupe.py`", "**Files you may change:**\n---"):
        assert derive_write_scopes([_a(0, alone)], REPO, policy=SCOPE_PLAN_OWNS)[0].source == "files_line_unmapped"


def test_files_line_label_without_colon_and_every_bullet_below_a_label() -> None:
    assert files_line("Do it.\n**Files you may change**  \n`dedupe.py`\n\n**Recovery strategy**\nRetry.") == "`dedupe.py`"
    assert files_line("### Files you may change\n- `dedupe.py`\n- `importer.py`\n") == "`dedupe.py`, `importer.py`"
    # Every bullet below a colon label, not only the first one (the old pattern read across the line break, J51).
    assert files_line("**Files you may change:**\n- `tests/test_a.py`\n- `tests/test_b.py`\n") == (
        "`tests/test_a.py`, `tests/test_b.py`")
    assert files_line("Read the files you may change later.") is None
    assert files_line("You decide which files you may change") is None
