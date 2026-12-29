"""Checks for the third sealed held-out set of Experiment 8.

Mirrors the development fixture checks. Repositories are materialized under the sandbox, outside both the checkout
and the system temp directory. Baselines must fail their public smoke tests and at least 40 % of the hidden
acceptance tests, while baseline + reference passes everything. Static checks keep the requests free of ready-made
decompositions and the repositories small, flat, deterministic and standard-library only.
"""

from __future__ import annotations

import ast
import itertools
import re
import sys
import uuid
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable, Iterator

import pytest

from experiments.local_adaptive import workspace
from experiments.local_adaptive.fixtures_dev import get_dev_fixtures
from experiments.local_adaptive.fixtures_heldout3 import (
    HELDOUT3_FIXTURE_IDS,
    get_heldout3_fixture,
    get_heldout3_fixtures,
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

FIXTURES = get_heldout3_fixtures()
DECOMPOSABLE = [fixture for fixture in FIXTURES if fixture.category == CATEGORY_DECOMPOSABLE]
DEBUGGING = [fixture for fixture in FIXTURES if fixture.category == CATEGORY_DEBUGGING]
FIXTURE_SANDBOX = SANDBOX_ROOT / "_pytest_heldout3"
MAX_MODULE_LINES = 120
MAX_REPO_LINES = 400
MAX_COMPONENT_LINES = 60
MIN_HIDDEN_FAILURE_RATE = 0.4
MIN_BASELINE_FILES, MAX_BASELINE_FILES = 2, 7
# Per category: (min, max) public smoke tests and (min, max) hidden acceptance tests.
TEST_COUNT_ENVELOPES = {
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


def _private_names(tree: dict[str, str]) -> set[str]:
    """Functions and classes with a leading underscore defined in the non-test modules of `tree`."""
    return {
        node.name
        for source in _modules(tree).values()
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name.startswith("_")
    }


def _failures(summary: RunSummary) -> int:
    return summary.failed + summary.errors


@pytest.fixture
def make_repo() -> Iterator[MakeRepo]:
    """Materialize repositories under the sandbox; everything is removed after the test."""
    run_id = f"ho3fx-{uuid.uuid4().hex[:12]}"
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


def test_catalogue_lists_the_four_fixtures() -> None:
    assert HELDOUT3_FIXTURE_IDS == ("HO3-A", "HO3-B", "HO3-C", "HO3-CONTROL")
    assert [fixture.id for fixture in FIXTURES] == list(HELDOUT3_FIXTURE_IDS)
    assert {fixture.id: fixture.category for fixture in FIXTURES} == {
        "HO3-A": CATEGORY_DECOMPOSABLE,
        "HO3-B": CATEGORY_DECOMPOSABLE,
        "HO3-C": CATEGORY_DEBUGGING,
        "HO3-CONTROL": CATEGORY_CONTROL,
    }
    for fixture in FIXTURES:
        assert fixture.split == SPLIT_HELDOUT
        assert fixture.title and fixture.notes
        assert get_heldout3_fixture(fixture.id).fingerprint() == fixture.fingerprint()
    assert len(get_heldout3_fixture("HO3-CONTROL").reference_files) == 1
    with pytest.raises(KeyError):
        get_heldout3_fixture("HO3-UNKNOWN")


def test_repositories_share_no_files_with_the_development_set() -> None:
    dev_paths = {path for fixture in get_dev_fixtures() for path in (*fixture.files, *fixture.hidden_tests)}
    for fixture in FIXTURES:
        paths = {*fixture.files, *fixture.hidden_tests, *fixture.reference_files}
        assert not paths & dev_paths, (fixture.id, sorted(paths & dev_paths))
    for first, second in itertools.combinations(FIXTURES, 2):
        assert not set(first.files) & set(second.files), (first.id, second.id)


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


@pytest.mark.parametrize("fixture", DEBUGGING, ids=lambda fixture: fixture.id)
def test_debug_fixture_needs_the_coordinated_fix(fixture: TaskFixture, make_repo: MakeRepo) -> None:
    """Applying any single part of the reference fix still leaves a public test failing."""
    assert len(fixture.reference_files) >= 2
    for path, content in sorted(fixture.reference_files.items()):
        root = make_repo(f"only-{_stem(path)}", {**fixture.files, path: content}, protected=fixture.all_protected)
        summary = workspace.run_pytest(root, list(fixture.public_test_paths))
        assert _failures(summary) >= 1, (path, summary.output_excerpt)
    for name in _private_names(fixture.files):
        assert name not in fixture.request, name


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
    protected = set(fixture.all_protected)
    for path, content in fixture.reference_files.items():
        assert path not in protected and not _is_test_file(path), path
        assert fixture.files.get(path) != content, f"reference leaves {path} unchanged"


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


@by_fixture
def test_repositories_stay_small(fixture: TaskFixture) -> None:
    final = {**fixture.files, **fixture.reference_files}
    for label, tree in (("baseline", fixture.files), ("reference", final)):
        modules = _modules(tree)
        for path, source in modules.items():
            assert _lines(source) <= MAX_MODULE_LINES, f"{label} {path}"
        assert sum(_lines(source) for source in modules.values()) <= MAX_REPO_LINES, label
    for path in fixture.component_files:
        assert _lines(final[path]) <= MAX_COMPONENT_LINES, path
    public = _test_names(fixture.files[path] for path in fixture.public_test_paths)
    assert 1 <= len(public) < len(_test_names(fixture.hidden_tests.values()))


@by_fixture
def test_test_counts_fit_the_category_envelope(fixture: TaskFixture) -> None:
    (public_min, public_max), (hidden_min, hidden_max) = TEST_COUNT_ENVELOPES[fixture.category]
    public = _test_names(fixture.files[path] for path in fixture.public_test_paths)
    hidden = _test_names(fixture.hidden_tests.values())
    assert public_min <= len(public) <= public_max, len(public)
    assert hidden_min <= len(hidden) <= hidden_max, len(hidden)
    assert len(set(hidden)) == len(hidden), "hidden test names must be unique"
    assert MIN_BASELINE_FILES <= len(fixture.files) <= MAX_BASELINE_FILES, len(fixture.files)


@by_fixture
def test_sources_are_flat_deterministic_and_stdlib_only(fixture: TaskFixture) -> None:
    sources = [*fixture.files.items(), *fixture.reference_files.items(), *fixture.hidden_tests.items()]
    local = {_stem(path) for path, _ in sources}
    stdlib = set(sys.stdlib_module_names)
    for path, source in sources:
        assert "/" not in path and path.endswith(".py"), path
        modules = _imports(source)
        assert not [name for name in modules if name.startswith(".")], f"{path} uses relative imports"
        assert not modules & NONDETERMINISTIC_MODULES, (path, sorted(modules & NONDETERMINISTIC_MODULES))
        allowed = stdlib | local | ({"pytest"} if _is_test_file(path) else set())
        assert modules <= allowed, (path, sorted(modules - allowed))
        assert not re.search(r"\b(?:date|datetime)\.(?:today|now|utcnow)\(", source), f"{path} reads the clock"


@pytest.mark.parametrize("fixture", DECOMPOSABLE, ids=lambda fixture: fixture.id)
def test_components_meet_only_in_the_integration_module(fixture: TaskFixture) -> None:
    assert len(fixture.component_files) >= 2 and fixture.integration_files
    final = {**fixture.files, **fixture.reference_files}
    parts = {_stem(path) for path in (*fixture.component_files, *fixture.integration_files)}
    for path in fixture.component_files:
        for source in (fixture.files[path], final[path]):
            assert not _imports(source) & (parts - {_stem(path)}), f"{path} imports another component"
    integration_imports = set().union(*(_imports(final[path]) for path in fixture.integration_files))
    assert {_stem(path) for path in fixture.component_files} <= integration_imports
    hidden_imports = set().union(*(_imports(source) for source in fixture.hidden_tests.values()))
    assert parts <= hidden_imports, "every component and the integration need hidden acceptance tests"
