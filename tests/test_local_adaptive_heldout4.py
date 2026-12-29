"""Checks for the sealed Experiment 8 held-out fixtures, set 4.

Mirrors the quality checks of the development fixtures. Test names and messages stay generic on purpose: this file
must not reveal what the sealed tasks are about. Repositories are materialized under the sandbox, outside both the
checkout and the system temp directory.
"""

from __future__ import annotations

import ast
import re
import sys
import uuid
from itertools import combinations
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Iterator

import pytest

from experiments.local_adaptive import workspace
from experiments.local_adaptive.fixtures_heldout4 import (
    HELDOUT4_FIXTURE_IDS,
    get_heldout4_fixture,
    get_heldout4_fixtures,
)
from experiments.local_adaptive.types import (
    CATEGORY_CONTROL,
    CATEGORY_DEBUGGING,
    CATEGORY_DECOMPOSABLE,
    SANDBOX_ROOT,
    SPLIT_HELDOUT,
    TaskFixture,
)
from experiments.local_adaptive.types import TestRunSummary as RunSummary

FIXTURES = get_heldout4_fixtures()
DECOMPOSABLE = [fixture for fixture in FIXTURES if fixture.category == CATEGORY_DECOMPOSABLE]
FIXTURE_SANDBOX = SANDBOX_ROOT / "_pytest_fixtures_heldout4"
MAX_MODULE_LINES = 120
MAX_REPO_LINES = 400
MAX_COMPONENT_LINES = 60
MIN_HIDDEN_FAILURE_RATE = 0.4
# (public, hidden) test-count ranges per category.
TEST_COUNTS = {
    CATEGORY_DECOMPOSABLE: ((3, 5), (20, 30)),
    CATEGORY_DEBUGGING: ((2, 3), (10, 16)),
    CATEGORY_CONTROL: ((2, 3), (8, 12)),
}
DECOMPOSITION_MARKERS = (
    r"\bassign",
    r"\bworker\s*#?\d",
    r"\bstep\s*\d",
    r"\bphase\s*\d",
    r"\bsub-?agents?\b",
    r"^\s*\d+[.)]\s",
)
NONDETERMINISTIC_MODULES = frozenset({
    "_thread", "asyncio", "concurrent", "http", "multiprocessing", "random", "sched", "secrets", "socket", "ssl",
    "subprocess", "threading", "time", "urllib", "uuid",
})

MakeRepo = Callable[..., Path]
by_fixture = pytest.mark.parametrize("fixture", FIXTURES, ids=lambda fixture: fixture.id)


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return name.startswith("test_") or name == "conftest.py"


def _stem(path: str) -> str:
    return PurePosixPath(path).stem


def _lines(source: str) -> int:
    return len(source.splitlines())


def _modules(tree: dict[str, str]) -> dict[str, str]:
    """Non-test Python modules of a repository tree."""
    return {path: source for path, source in tree.items() if path.endswith(".py") and not _is_test_file(path)}


def _test_names(sources: Iterable[str]) -> list[str]:
    """Module-level test functions (the fixtures use neither test classes nor parametrization)."""
    return [
        node.name
        for source in sources
        for node in ast.parse(source).body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test")
    ]


def _imports(source: str) -> set[str]:
    """Top-level modules imported by `source`; relative imports keep their leading dots."""
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or "").split(".")[0])
    return modules


def _from_imports(source: str) -> dict[str, set[str]]:
    """Names imported with absolute `from module import name`, grouped by module."""
    found: dict[str, set[str]] = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.setdefault(node.module, set()).update(alias.name for alias in node.names)
    return found


def _failures(summary: RunSummary) -> int:
    return summary.failed + summary.errors


@pytest.fixture
def make_repo() -> Iterator[MakeRepo]:
    """Materialize repositories under the sandbox; everything is removed after the test."""
    run_id = f"ho4fx-{uuid.uuid4().hex[:12]}"
    created: list[Path] = []

    def _make(label: str, files: dict[str, str], protected: Iterable[str] = ()) -> Path:
        root = workspace.new_workspace(run_id, label=label, root=FIXTURE_SANDBOX)
        created.append(root)
        return workspace.materialize(files, root, protected=protected)

    yield _make
    for run_dir in {root.parent for root in created}:
        workspace.remove_tree(run_dir)
    try:
        FIXTURE_SANDBOX.rmdir()  # succeeds only when no other run is using the directory
    except OSError:
        pass


def test_catalogue_lists_the_four_sealed_fixtures() -> None:
    assert HELDOUT4_FIXTURE_IDS == ("HO4-A", "HO4-B", "HO4-C", "HO4-CONTROL")
    assert [fixture.id for fixture in FIXTURES] == list(HELDOUT4_FIXTURE_IDS)
    assert {fixture.id: fixture.category for fixture in FIXTURES} == {
        "HO4-A": CATEGORY_DECOMPOSABLE,
        "HO4-B": CATEGORY_DECOMPOSABLE,
        "HO4-C": CATEGORY_DEBUGGING,
        "HO4-CONTROL": CATEGORY_CONTROL,
    }
    for fixture in FIXTURES:
        assert fixture.split == SPLIT_HELDOUT
        assert fixture.title and fixture.notes
        assert get_heldout4_fixture(fixture.id).fingerprint() == fixture.fingerprint()
    assert len(get_heldout4_fixture("HO4-CONTROL").reference_files) == 1
    with pytest.raises(KeyError):
        get_heldout4_fixture("HO4-UNKNOWN")


@by_fixture
def test_baseline_fails_public_smoke_tests(fixture: TaskFixture, make_repo: MakeRepo) -> None:
    root = make_repo("baseline", fixture.files, protected=fixture.all_protected)
    summary = workspace.run_pytest(root, list(fixture.public_test_paths))
    expected = len(_test_names(fixture.files[path] for path in fixture.public_test_paths))
    assert summary.collected == expected, summary.output_excerpt
    assert _failures(summary) >= 1, summary.output_excerpt
    assert workspace.read_tree(root) == fixture.files, "running the public tests must not write into the repo"


@by_fixture
def test_baseline_fails_most_hidden_tests(fixture: TaskFixture, make_repo: MakeRepo) -> None:
    staging = make_repo("hidden-staging", {**fixture.files, **fixture.hidden_tests}, protected=fixture.all_protected)
    summary = workspace.run_pytest(staging, sorted(fixture.hidden_tests))
    expected = len(_test_names(fixture.hidden_tests.values()))
    assert summary.collected == expected, summary.output_excerpt
    assert _failures(summary) >= MIN_HIDDEN_FAILURE_RATE * expected, summary.output_excerpt


@by_fixture
def test_reference_passes_public_and_hidden_tests(fixture: TaskFixture, make_repo: MakeRepo) -> None:
    tree = {**fixture.files, **fixture.reference_files, **fixture.hidden_tests}
    root = make_repo("reference", tree, protected=fixture.all_protected)
    summary = workspace.run_pytest(root, [*fixture.public_test_paths, *sorted(fixture.hidden_tests)])
    public = _test_names(fixture.files[path] for path in fixture.public_test_paths)
    hidden = _test_names(fixture.hidden_tests.values())
    assert summary.all_passed, summary.output_excerpt
    assert summary.collected == len(public) + len(hidden)


def test_debug_fixture_needs_the_coordinated_fix(make_repo: MakeRepo) -> None:
    """No proper subset of the reference changes passes the hidden tests, so the modules must change together."""
    fixture = get_heldout4_fixture("HO4-C")
    changed = sorted(fixture.reference_files)
    assert len(changed) >= 2
    subsets = [subset for size in range(1, len(changed)) for subset in combinations(changed, size)]
    for index, subset in enumerate(subsets):
        partial = {path: fixture.reference_files[path] for path in subset}
        root = make_repo(f"partial-{index}", {**fixture.files, **partial, **fixture.hidden_tests})
        summary = workspace.run_pytest(root, sorted(fixture.hidden_tests))
        assert _failures(summary) >= 1, f"changing only {len(subset)} module(s) is enough"
    private = {
        node.name
        for source in _modules(fixture.files).values()
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name.startswith("_")
    }
    named = [name for name in private if re.search(rf"\b{re.escape(name)}\b", fixture.request)]
    assert not named, "the request points at the faulty helper"


@by_fixture
def test_sealed_material_stays_out_of_the_public_view(fixture: TaskFixture) -> None:
    assert fixture.public_test_paths and fixture.hidden_tests and fixture.reference_files
    view = fixture.public_view()
    public_text = "\n".join([view["title"], view["request"], *view["files"], *view["files"].values()])
    for name in fixture.hidden_tests:
        assert name not in fixture.files and name not in fixture.reference_files
        assert name not in public_text, name
    for test_name in _test_names(fixture.hidden_tests.values()):
        assert not re.search(rf"\b{re.escape(test_name)}\b", public_text), test_name
    assert fixture.notes not in public_text
    protected = set(fixture.all_protected)
    for path, content in fixture.reference_files.items():
        assert path not in protected and not _is_test_file(path), path
        assert fixture.files.get(path) != content, f"reference leaves {path} unchanged"
        assert content not in public_text, path


@by_fixture
def test_request_states_the_contract_without_a_decomposition(fixture: TaskFixture) -> None:
    for pattern in DECOMPOSITION_MARKERS:
        assert not re.search(pattern, fixture.request, flags=re.IGNORECASE | re.MULTILINE), pattern
    baseline_modules = {_stem(path) for path in _modules(fixture.files)}
    for source in fixture.hidden_tests.values():
        for module, names in _from_imports(source).items():
            if module in baseline_modules:
                for name in names:
                    assert re.search(rf"\b{re.escape(name)}\b", fixture.request), f"{module}.{name} is not stated"


def test_worked_example_in_a_request_matches_the_reference(make_repo: MakeRepo) -> None:
    """Fenced input/output examples in a request are checked by running the reference solution."""
    checked = 0
    for fixture in DECOMPOSABLE:
        blocks = re.findall(r"```\n(.*?)\n```", fixture.request, flags=re.DOTALL)
        if not blocks:
            continue
        given, wanted = blocks
        call = re.search(r"`(\w+)\(text, (\w+=-?\d+)\)` must return", fixture.request)
        assert call is not None
        module = _stem(fixture.integration_files[0])
        test = (
            f"from {module} import {call[1]}\n\n\n"
            f"def test_example() -> None:\n    assert {call[1]}({given!r}, {call[2]}) == {wanted!r}\n"
        )
        root = make_repo("example", {**fixture.files, **fixture.reference_files, "test_example.py": test})
        summary = workspace.run_pytest(root, ["test_example.py"])
        assert summary.all_passed, summary.output_excerpt
        checked += 1
    assert checked >= 1


@by_fixture
def test_repositories_stay_small(fixture: TaskFixture) -> None:
    final = {**fixture.files, **fixture.reference_files}
    assert 2 <= len(fixture.files) <= 7
    for label, tree in (("baseline", fixture.files), ("reference", final)):
        modules = _modules(tree)
        for path, source in modules.items():
            assert _lines(source) <= MAX_MODULE_LINES, f"{label} {path}"
        assert sum(_lines(source) for source in modules.values()) <= MAX_REPO_LINES, label
    for path in fixture.component_files:
        assert _lines(final[path]) <= MAX_COMPONENT_LINES, path


@by_fixture
def test_test_counts_match_the_category(fixture: TaskFixture) -> None:
    public = _test_names(fixture.files[path] for path in fixture.public_test_paths)
    hidden = _test_names(fixture.hidden_tests.values())
    (public_min, public_max), (hidden_min, hidden_max) = TEST_COUNTS[fixture.category]
    assert public_min <= len(public) <= public_max
    assert hidden_min <= len(hidden) <= hidden_max
    assert len(set(public + hidden)) == len(public) + len(hidden), "test names must be unique"


@by_fixture
def test_sources_are_flat_deterministic_and_stdlib_only(fixture: TaskFixture) -> None:
    sources = [*fixture.files.items(), *fixture.reference_files.items(), *fixture.hidden_tests.items()]
    local = {_stem(path) for path, _ in sources}
    stdlib = set(sys.stdlib_module_names)
    assert not local & stdlib, "repository modules must not shadow the standard library"
    for path, source in sources:
        assert "/" not in path and path.endswith(".py"), path
        modules = _imports(source)
        assert not [name for name in modules if name.startswith(".")], f"{path} uses relative imports"
        assert not modules & NONDETERMINISTIC_MODULES, (path, sorted(modules & NONDETERMINISTIC_MODULES))
        allowed = stdlib | local | ({"pytest"} if _is_test_file(path) else set())
        assert modules <= allowed, (path, sorted(modules - allowed))


@pytest.mark.parametrize("fixture", DECOMPOSABLE, ids=lambda fixture: fixture.id)
def test_components_meet_only_in_the_integration_module(fixture: TaskFixture) -> None:
    assert 3 <= len(fixture.component_files) <= 4 and len(fixture.integration_files) == 1
    final = {**fixture.files, **fixture.reference_files}
    parts = {_stem(path) for path in (*fixture.component_files, *fixture.integration_files)}
    for path in fixture.component_files:
        for source in (fixture.files[path], final[path]):
            assert not _imports(source) & (parts - {_stem(path)}), f"{path} imports another component"
    integration_imports = set().union(*(_imports(final[path]) for path in fixture.integration_files))
    assert {_stem(path) for path in fixture.component_files} <= integration_imports
    hidden_imports = set().union(*(_imports(source) for source in fixture.hidden_tests.values()))
    assert parts <= hidden_imports, "every component and the integration need hidden acceptance tests"
