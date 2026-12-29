"""Checks for the sealed Experiment 8 held-out fixtures.

The held-out tasks must stay unseen until evaluation, so everything here is generic: test names carry only the
fixture id, assertion messages are fixed sentences, and every assertion compares plain counts or flags computed
beforehand (never fixture objects, task text, file names or test output, which pytest would print on failure).
Sealed runs go through `evaluator.validate_fixture` with staging directories under the sandbox, outside the
checkout, and are removed afterwards. The static checks mirror the development fixture conventions: small, flat,
deterministic standard-library repositories and requests without code or a ready-made decomposition.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import sys
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable, Iterator, TypeVar

import pytest

from experiments.local_adaptive import workspace
from experiments.local_adaptive.evaluator import validate_fixture
from experiments.local_adaptive.fixtures_dev import DEV_FIXTURE_IDS
from experiments.local_adaptive.fixtures_heldout import HELDOUT_FIXTURE_IDS, get_heldout_fixture, get_heldout_fixtures
from experiments.local_adaptive.types import (
    CATEGORY_CONTROL,
    CATEGORY_DEBUGGING,
    CATEGORY_DECOMPOSABLE,
    SANDBOX_ROOT,
    SPLIT_HELDOUT,
    TaskFixture,
)

EXPECTED_CATEGORIES = {
    "HO-A": CATEGORY_DECOMPOSABLE,
    "HO-B": CATEGORY_DECOMPOSABLE,
    "HO-C": CATEGORY_DEBUGGING,
    "HO-D": CATEGORY_DECOMPOSABLE,
    "HO-CONTROL": CATEGORY_CONTROL,
    "HO-R1": CATEGORY_DECOMPOSABLE,
}
IDS = list(EXPECTED_CATEGORIES)
DECOMPOSABLE_IDS = [task_id for task_id, category in EXPECTED_CATEGORIES.items() if category == CATEGORY_DECOMPOSABLE]
DEBUGGING_IDS = [task_id for task_id, category in EXPECTED_CATEGORIES.items() if category == CATEGORY_DEBUGGING]
HELDOUT_SANDBOX = SANDBOX_ROOT / "_pytest_heldout"

MIN_HIDDEN_FAILURE_RATE = 0.4
PUBLIC_TEST_RANGE = (3, 5)
HIDDEN_TEST_RANGE = {CATEGORY_CONTROL: (8, 12), CATEGORY_DEBUGGING: (15, 30), CATEGORY_DECOMPOSABLE: (15, 30)}
MODULE_COUNT_RANGE = {CATEGORY_CONTROL: (1, 1), CATEGORY_DEBUGGING: (4, 6), CATEGORY_DECOMPOSABLE: (4, 6)}
COMPONENT_COUNT_RANGE = (3, 4)
MAX_MODULE_LINES = 120
MAX_REPO_LINES = 400
MAX_COMPONENT_LINES = 60
MIN_QUOTED_LINE_CHARS = 40
FENCES = ("```", "~~~")
CODE_LINE = re.compile(r"^(?:[ \t]{4,}\S|\t|>>> |def |class |import |from \S+ import |return |raise )", re.MULTILINE)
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

by_fixture = pytest.mark.parametrize("task_id", IDS)
T = TypeVar("T")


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


def _public_text(fixture: TaskFixture) -> str:
    view = fixture.public_view()
    return "\n".join([view["title"], view["request"], *view["files"], *view["files"].values()])


def _mentions(name: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(name)}\b", text) is not None


def _sealed_call(label: str, function: Callable[..., T], *args: object, **kwargs: object) -> T:
    """Call `function`; an unexpected error fails the test without a traceback, whose frames could show task content."""
    try:
        return function(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - only the exception type may be reported
        error = type(exc).__name__
    pytest.fail(f"{label} raised {error}", pytrace=False)


def _fixture(task_id: str) -> TaskFixture:
    return _sealed_call("building the fixture", get_heldout_fixture, task_id)


def _validate(fixture: TaskFixture, staging_root: Path) -> dict[str, Any]:
    return _sealed_call("sealed validation", validate_fixture, fixture, staging_root=staging_root)


@pytest.fixture
def staging_root() -> Iterator[Path]:
    """A fresh staging directory under the sandbox; removed with everything in it after the test."""
    root = HELDOUT_SANDBOX / f"run-{uuid.uuid4().hex[:12]}"
    try:
        yield root
    finally:
        workspace.remove_tree(root)
        try:
            HELDOUT_SANDBOX.rmdir()  # succeeds only when no other run is using the directory
        except OSError:
            pass


def test_heldout_catalogue_is_complete() -> None:
    built = tuple(fixture.id for fixture in _sealed_call("building the catalogue", get_heldout_fixtures))
    assert built == HELDOUT_FIXTURE_IDS == tuple(IDS), "the catalogue must list every held-out fixture in order"
    clashes = len(set(built) & set(DEV_FIXTURE_IDS))
    assert clashes == 0, "held-out ids must differ from development ids"
    with pytest.raises(KeyError):
        get_heldout_fixture("HO-UNKNOWN")


@by_fixture
def test_heldout_fixture_is_valid(task_id: str, staging_root: Path) -> None:
    fixture = _fixture(task_id)
    public_count = len(_test_names(fixture.files[path] for path in fixture.public_test_paths))
    hidden_count = len(_test_names(fixture.hidden_tests.values()))
    report = _validate(fixture, staging_root)
    reference, baseline = report["reference"], report["baseline"]

    reference_passes = report["reference_passes_all"] is True and report["valid"] is True
    assert reference_passes, "the reference solution must pass the sealed evaluation"
    reference_public = (reference["public"]["collected"], reference["public"]["passed"])
    assert reference_public == (public_count, public_count), "the reference must pass every public test"
    reference_hidden = (reference["hidden"]["collected"], reference["hidden"]["passed"])
    assert reference_hidden == (hidden_count, hidden_count), "the reference must pass every hidden test"
    violations = len(reference["protected_violations"]) + len(baseline["protected_violations"])
    assert violations == 0, "protected files must stay unchanged"

    baseline_collected = baseline["hidden"]["collected"]
    assert baseline_collected == hidden_count, "every hidden test must be collected against the baseline"
    hidden_failures = report["baseline_hidden_failures"]
    assert hidden_failures >= MIN_HIDDEN_FAILURE_RATE * hidden_count, "the baseline must fail most hidden tests"
    public_failures = report["baseline_public_failures"]
    assert public_failures >= 1, "the baseline must fail the public smoke tests"
    leftovers = len(list(staging_root.iterdir())) if staging_root.exists() else 0
    assert leftovers == 0, "sealed staging directories must be removed"


@by_fixture
def test_heldout_fixture_metadata_is_consistent(task_id: str) -> None:
    fixture = _fixture(task_id)
    split_ok = fixture.split == SPLIT_HELDOUT
    assert split_ok, "held-out fixtures must use the held-out split"
    category_ok = fixture.category == EXPECTED_CATEGORIES[task_id]
    assert category_ok, "the fixture category must match the catalogue"
    described = all(text.strip() for text in (fixture.title, fixture.request, fixture.notes))
    assert described, "title, request and notes must be filled in"
    rebuilt = _fixture(task_id).fingerprint() == fixture.fingerprint()
    assert rebuilt, "fixtures must be rebuilt identically"

    files, hidden, reference = set(fixture.files), set(fixture.hidden_tests), set(fixture.reference_files)
    collisions = len(hidden & (files | reference))
    assert collisions == 0, "hidden test files must not collide with repository files"
    non_test_hidden = sum(1 for path in hidden if not _is_test_file(path))
    assert non_test_hidden == 0, "hidden tests must be test modules"
    public_ok = bool(fixture.public_test_paths) and all(_is_test_file(path) for path in fixture.public_test_paths)
    assert public_ok, "public smoke tests must be listed and be test modules"
    protected_replaced = len(reference & set(fixture.all_protected))
    assert protected_replaced == 0, "the reference must not replace protected files"
    tests_replaced = sum(1 for path in reference if _is_test_file(path))
    assert tests_replaced == 0, "the reference must not replace test files"
    unchanged = sum(1 for path in reference if fixture.files.get(path) == fixture.reference_files[path])
    assert unchanged == 0, "every reference file must change the baseline"
    dangling = sum(1 for path in (*fixture.component_files, *fixture.integration_files) if path not in files)
    assert dangling == 0, "component metadata must name baseline modules"


@by_fixture
def test_heldout_request_is_plain_language(task_id: str) -> None:
    fixture = _fixture(task_id)
    request = fixture.request
    fences = sum(request.count(fence) for fence in FENCES)
    assert fences == 0, "requests must not contain fenced code"
    code_lines = len(CODE_LINE.findall(request))
    assert code_lines == 0, "requests must not contain code lines"
    quoted = sum(
        1
        for source in fixture.reference_files.values()
        for line in source.splitlines()
        if len(line.strip()) >= MIN_QUOTED_LINE_CHARS and line.strip() in request
    )
    assert quoted == 0, "requests must not quote the reference solution"
    markers = sum(
        1 for pattern in DECOMPOSITION_MARKERS if re.search(pattern, request, flags=re.IGNORECASE | re.MULTILINE)
    )
    assert markers == 0, "requests must not contain a ready-made decomposition"
    baseline_modules = {_stem(path) for path in _modules(fixture.files)}
    unstated = sum(
        1
        for source in fixture.hidden_tests.values()
        for module, names in _from_imports(source).items()
        if module in baseline_modules
        for name in names
        if not _mentions(name, request)
    )
    assert unstated == 0, "every name the hidden tests import must be stated in the request"


@by_fixture
def test_heldout_sealed_material_stays_out_of_the_public_view(task_id: str) -> None:
    fixture = _fixture(task_id)
    public_text = _public_text(fixture)
    leaked_files = sum(1 for path in fixture.hidden_tests if path in public_text)
    assert leaked_files == 0, "hidden test file names must not appear in the public view"
    leaked_tests = sum(1 for name in _test_names(fixture.hidden_tests.values()) if _mentions(name, public_text))
    assert leaked_tests == 0, "hidden test names must not appear in the public view"
    leaked_reference = sum(1 for source in fixture.reference_files.values() if source in fixture.files.values())
    assert leaked_reference == 0, "reference sources must not appear in the baseline"


@by_fixture
def test_heldout_repository_is_small_flat_and_stdlib_only(task_id: str) -> None:
    fixture = _fixture(task_id)
    category = EXPECTED_CATEGORIES[task_id]
    final = {**fixture.files, **fixture.reference_files}
    oversized = 0
    for tree in (fixture.files, final):
        modules = _modules(tree)
        oversized += sum(1 for source in modules.values() if _lines(source) > MAX_MODULE_LINES)
        oversized += int(sum(_lines(source) for source in modules.values()) > MAX_REPO_LINES)
    oversized += sum(1 for path in fixture.component_files if _lines(final[path]) > MAX_COMPONENT_LINES)
    assert oversized == 0, "repositories must stay small"

    sources = [*fixture.files.items(), *fixture.reference_files.items(), *fixture.hidden_tests.items()]
    local = {_stem(path) for path, _ in sources}
    stdlib = set(sys.stdlib_module_names)
    problems = 0
    for path, source in sources:
        modules = _imports(source)
        allowed = stdlib | local | ({"pytest"} if _is_test_file(path) else set())
        problems += int("/" in path or "\\" in path or not path.endswith(".py"))
        problems += sum(1 for name in modules if name.startswith("."))
        problems += len(modules & NONDETERMINISTIC_MODULES)
        problems += len(modules - allowed)
    assert problems == 0, "sources must be flat, deterministic and standard-library only"

    module_count = len(_modules(fixture.files))
    low, high = MODULE_COUNT_RANGE[category]
    assert low <= module_count <= high, "unexpected number of baseline modules"
    public = len(_test_names(fixture.files[path] for path in fixture.public_test_paths))
    assert PUBLIC_TEST_RANGE[0] <= public <= PUBLIC_TEST_RANGE[1], "unexpected number of public tests"
    hidden = len(_test_names(fixture.hidden_tests.values()))
    low, high = HIDDEN_TEST_RANGE[category]
    assert low <= hidden <= high, "unexpected number of hidden tests"
    if category == CATEGORY_CONTROL:
        changed = len(fixture.reference_files)
        assert changed == 1, "the control must be a single-file change"


@pytest.mark.parametrize("task_id", DECOMPOSABLE_IDS)
def test_heldout_components_meet_only_in_the_integration_module(task_id: str) -> None:
    fixture = _fixture(task_id)
    components, integrations = len(fixture.component_files), len(fixture.integration_files)
    shape_ok = COMPONENT_COUNT_RANGE[0] <= components <= COMPONENT_COUNT_RANGE[1] and integrations >= 1
    assert shape_ok, "decomposable fixtures need several components and an integration module"
    shared_models = len(fixture.protected_paths)
    assert shared_models >= 1, "the shared data model must be protected"
    final = {**fixture.files, **fixture.reference_files}
    parts = {_stem(path) for path in (*fixture.component_files, *fixture.integration_files)}
    cross_imports = sum(
        len(_imports(source) & (parts - {_stem(path)}))
        for path in fixture.component_files
        for source in (fixture.files[path], final[path])
    )
    assert cross_imports == 0, "components must not import each other or the integration module"
    integration_imports = set().union(*(_imports(final[path]) for path in fixture.integration_files))
    unwired = len({_stem(path) for path in fixture.component_files} - integration_imports)
    assert unwired == 0, "the integration module must import every component"
    hidden_imports = set().union(*(_imports(source) for source in fixture.hidden_tests.values()))
    untested = len(parts - hidden_imports)
    assert untested == 0, "every component and the integration need hidden acceptance tests"


@pytest.mark.parametrize("task_id", DEBUGGING_IDS)
def test_heldout_debugging_fix_spans_modules(task_id: str, staging_root: Path) -> None:
    fixture = _fixture(task_id)
    changed = len(fixture.reference_files)
    assert changed >= 2, "the debugging fix must span at least two modules"
    partial_passes = 0
    for path, source in fixture.reference_files.items():
        partial = _sealed_call("building a partial fix", dataclasses.replace, fixture, reference_files={path: source})
        partial_passes += int(_validate(partial, staging_root)["reference_passes_all"] is True)
    assert partial_passes == 0, "no single-module part of the fix may pass on its own"
