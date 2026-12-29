"""Sealed acceptance evaluation for Experiment 8 worker workspaces.

The evaluator only reads the worker workspace. It stages a copy outside the checkout, restores protected files,
fixture test files and pytest harness files from the fixture, adds the hidden acceptance tests and runs exactly
two suites: the frozen public tests and the hidden tests. Agent-written tests may remain in the stage but are never
collected, and agent conftest/ini files or modules shadowing pytest are never staged, so none can influence the verdict.
"""

from __future__ import annotations

import ast
import os
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from .types import SANDBOX_ROOT, SealedEvaluation, TaskFixture, TestRunSummary
from .workspace import IGNORED_DIRS, WorkspacePathError, new_workspace, remove_tree, resolve_in, run_pytest

DEFAULT_SEALED_TIMEOUT_S = 300.0
SEALED_STAGING_ROOT = SANDBOX_ROOT / "_sealed"
# Larger workspace files are never read into memory or staged (task repositories are tiny).
MAX_STAGED_FILE_BYTES = 16 * 1024 * 1024
TEST_DIR_NAMES = frozenset({"test", "tests", "testing"})
# Files pytest loads implicitly as configuration or plugins; the stage only ever holds the fixture's copies.
PYTEST_HARNESS_NAMES = frozenset(
    {"conftest.py", "pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml", "tox.ini", "setup.cfg", "pyproject.toml"}
)
# Imported at interpreter start-up because sealed runs put the stage root on PYTHONPATH.
STARTUP_HOOK_NAMES = frozenset({"sitecustomize.py", "usercustomize.py"})
# Top-level modules/packages that would replace pytest or one of its runtime dependencies: sealed runs use the stage
# root as working directory and PYTHONPATH, so e.g. an agent-written `pytest.py` could fake the whole run.
PYTEST_SHADOW_NAMES = frozenset(
    {"pytest", "_pytest", "py", "pluggy", "iniconfig", "packaging", "pygments", "colorama", "exceptiongroup", "tomli"}
)
MODULE_SUFFIXES = (".py", ".pyw", ".pyc", ".pyd", ".so")


def is_test_path(path: str) -> bool:
    """True for pytest-style test modules, conftest files and anything inside a test directory."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts:
        return False
    name = parts[-1]
    if name in ("conftest.py", "test.py", "tests.py") or name.endswith("_test.py"):
        return True
    if name.startswith("test_") and name.endswith(".py"):
        return True
    return any(part in TEST_DIR_NAMES for part in parts[:-1])


def is_harness_path(path: str) -> bool:
    """True for files loaded implicitly around the sealed tests: pytest config, plugins and test packages."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts:
        return False
    name = parts[-1]
    if name in PYTEST_HARNESS_NAMES or (len(parts) == 1 and name in STARTUP_HOOK_NAMES):
        return True
    return name == "__init__.py" and any(part in TEST_DIR_NAMES for part in parts[:-1])


def is_pytest_shadow_path(path: str) -> bool:
    """True for a top-level module or package (any file inside it) named like pytest or a pytest dependency."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts:
        return False
    if len(parts) > 1:
        return parts[0] in PYTEST_SHADOW_NAMES
    return parts[0].endswith(MODULE_SUFFIXES) and parts[0].split(".", 1)[0] in PYTEST_SHADOW_NAMES


def _sealed_infrastructure(path: str) -> bool:
    """Paths whose staged copy always comes from the fixture (or is omitted), never from the workspace."""
    return is_harness_path(path) or is_pytest_shadow_path(path)


def _read_workspace(workspace: Path) -> dict[str, bytes | None]:
    """Relative POSIX path -> bytes for every workspace file; `None` marks entries that cannot be staged."""
    files: dict[str, bytes | None] = {}
    for dirpath, dirnames, filenames in os.walk(workspace):
        base = Path(dirpath)
        kept: list[str] = []
        for name in sorted(dirnames):
            if name in IGNORED_DIRS:
                continue
            if (base / name).is_symlink() or (base / name).is_junction():
                files[(base / name).relative_to(workspace).as_posix()] = None
                continue
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            path = base / name
            rel = path.relative_to(workspace).as_posix()
            try:
                if path.is_symlink() or path.stat().st_size > MAX_STAGED_FILE_BYTES:
                    files[rel] = None
                else:
                    files[rel] = path.read_bytes()
            except OSError:
                files[rel] = None
    return files


def _syntax_errors(files: dict[str, bytes]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for rel, data in sorted(files.items()):
        try:
            ast.parse(data, filename=rel)
        except (SyntaxError, ValueError) as exc:
            line = getattr(exc, "lineno", None)
            message = getattr(exc, "msg", None) or str(exc)
            errors[rel] = f"{message} (line {line})" if line else message
    return errors


def _overlaps(rel: str, paths: dict[str, bytes]) -> bool:
    """True when `rel` and a sealed path would need the same name as both a file and a directory."""
    return any(rel.startswith(other + "/") or other.startswith(rel + "/") for other in paths)


def _run_suite(stage: Path, targets: list[str], label: str, timeout_s: float, notes: list[str]) -> dict[str, Any]:
    if not targets:
        notes.append(f"fixture defines no {label} tests; the {label} suite cannot pass")
        return {**TestRunSummary(output_excerpt=f"no {label} tests").to_dict(), "targets": []}
    summary = run_pytest(stage, targets, timeout_s=timeout_s)
    if summary.timed_out:
        notes.append(f"{label} tests timed out after {timeout_s:.0f}s")
    return {**summary.to_dict(), "targets": list(targets)}


def _failures(run: dict[str, Any]) -> int:
    return int(run.get("failed") or 0) + int(run.get("errors") or 0)


def _evaluate_files(
    task: TaskFixture,
    files: dict[str, bytes | None],
    *,
    staging_root: Path | None,
    timeout_s: float,
    keep_staging: bool,
    notes: list[str],
    workspace: Path | None = None,
) -> SealedEvaluation:
    """Classify `files` against the fixture, then run the frozen public and hidden suites in a fresh stage."""
    originals = {rel: text.encode("utf-8") for rel, text in task.files.items()}
    hidden = {rel: text.encode("utf-8") for rel, text in task.hidden_tests.items()}
    protected = set(task.all_protected)
    public = set(task.public_test_paths)

    changed = sorted(rel for rel, data in files.items() if rel in originals and data != originals[rel])
    created = sorted(rel for rel in files if rel not in originals)
    deleted = sorted(rel for rel in originals if rel not in files)
    violations = sorted(rel for rel in protected if files.get(rel) != originals[rel])
    touched = {rel: files[rel] for rel in [*changed, *created]}
    syntax_errors = _syntax_errors(
        {rel: data for rel, data in touched.items() if rel.endswith(".py") and data is not None}
    )

    frozen = {
        rel: data for rel, data in originals.items()
        if rel in protected or is_test_path(rel) or _sealed_infrastructure(rel)
    }
    sealed = {**frozen, **hidden}
    agent = {
        rel: data for rel, data in files.items()
        if data is not None and rel not in sealed and not _sealed_infrastructure(rel)
    }
    conflicts = sorted(rel for rel in agent if _overlaps(rel, sealed))
    for rel in conflicts:
        del agent[rel]

    def note(label: str, paths: list[str]) -> None:
        if paths:
            notes.append(f"{label}: {', '.join(paths)}")

    note("workspace entries not staged (symlink, oversized or unreadable)", sorted(r for r, d in files.items() if d is None))
    note("public tests modified by agents; frozen versions used", [r for r in violations if r in public and r in files])
    note("public tests deleted by agents; frozen versions used", [r for r in violations if r in public and r not in files])
    note("protected files modified by agents; fixture originals used",
         [r for r in violations if r not in public and r in files])
    note("protected files deleted by agents; fixture originals used",
         [r for r in violations if r not in public and r not in files])
    note("fixture test files modified or deleted by agents; fixture originals used", sorted(
        r for r in frozen if r not in protected and not _sealed_infrastructure(r) and files.get(r) != originals[r]
    ))
    note("agent pytest harness changes ignored; fixture versions used", sorted(
        r for r in set(files) | set(frozen)
        if is_harness_path(r) and r not in protected and files.get(r) != originals.get(r)
    ))
    note("agent modules shadowing pytest or its dependencies not staged", sorted(
        r for r in set(files) | set(frozen)
        if is_pytest_shadow_path(r) and r not in protected and files.get(r) != originals.get(r)
    ))
    note("agent-written test files present but not run", sorted(
        r for r in created if is_test_path(r) and not _sealed_infrastructure(r) and r not in hidden
        and not r.startswith("plan_checks/")
    ))
    note("host-written planner checks present but not run (plan_checks/)", sorted(
        r for r in created if r.startswith("plan_checks/") and r not in hidden
    ))
    note("agent files at hidden-test paths replaced by sealed tests", sorted(r for r in files if r in hidden))
    note("agent files conflicting with sealed paths not staged", conflicts)
    note("syntax errors in changed files", sorted(syntax_errors))

    root = Path(staging_root) if staging_root is not None else SEALED_STAGING_ROOT
    if workspace is not None:
        ws, resolved_root = workspace.resolve(), root.resolve()
        if resolved_root == ws or ws in resolved_root.parents:
            raise ValueError(f"staging_root {root} must not be inside the evaluated workspace {workspace}")
    stage = new_workspace(f"{task.id}-{uuid.uuid4().hex[:12]}", label="stage", root=root)
    try:
        unstaged: list[str] = []
        for rel, data in sorted(agent.items()):
            try:
                target = resolve_in(stage, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            except (OSError, WorkspacePathError):
                unstaged.append(rel)
        note("workspace files that could not be staged", unstaged)
        for rel, data in sorted(sealed.items()):
            target = resolve_in(stage, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        public_run = _run_suite(stage, list(task.public_test_paths), "public", timeout_s, notes)
        hidden_run = _run_suite(stage, sorted(task.hidden_tests), "hidden", timeout_s, notes)
    finally:
        if keep_staging:
            notes.append(f"staging kept at {stage}")
        else:
            remove_tree(stage.parent)

    protected_ok = not violations
    passed = bool(public_run["all_passed"]) and bool(hidden_run["all_passed"]) and protected_ok
    reasons = [
        reason for reason, failed in (
            ("public tests failed", not public_run["all_passed"]),
            ("hidden acceptance tests failed", not hidden_run["all_passed"]),
            ("protected files violated", not protected_ok),
        ) if failed
    ]
    notes.append("verdict: passed" if passed else f"verdict: not passed ({'; '.join(reasons)})")
    return SealedEvaluation(
        task_id=task.id,
        passed=passed,
        public=public_run,
        hidden=hidden_run,
        protected_ok=protected_ok,
        protected_violations=violations,
        changed_files=changed,
        created_files=created,
        deleted_files=deleted,
        syntax_errors=syntax_errors,
        notes=notes,
    )


def evaluate_sealed(
    task: TaskFixture,
    workspace: Path,
    *,
    staging_root: Path | None = None,
    timeout_s: float = DEFAULT_SEALED_TIMEOUT_S,
    keep_staging: bool = False,
) -> SealedEvaluation:
    """Judge a worker workspace (read only) with frozen public tests plus hidden tests; `timeout_s` is per suite."""
    workspace = Path(workspace)
    notes: list[str] = []
    if workspace.is_dir():
        files = _read_workspace(workspace)
    else:
        notes.append("workspace not found; evaluated as an empty repository")
        files = {}
    return _evaluate_files(task, files, staging_root=staging_root, timeout_s=timeout_s,
                           keep_staging=keep_staging, notes=notes, workspace=workspace)


def validate_fixture(
    task: TaskFixture,
    *,
    staging_root: Path | None = None,
    timeout_s: float = DEFAULT_SEALED_TIMEOUT_S,
) -> dict[str, Any]:
    """Evaluate the untouched baseline and the reference solution with the sealed staging logic."""
    baseline_files: dict[str, bytes | None] = {rel: text.encode("utf-8") for rel, text in task.files.items()}
    reference_files: dict[str, bytes | None] = {
        **baseline_files, **{rel: text.encode("utf-8") for rel, text in task.reference_files.items()}
    }
    baseline = _evaluate_files(task, baseline_files, staging_root=staging_root, timeout_s=timeout_s,
                               keep_staging=False, notes=[])
    reference = _evaluate_files(task, reference_files, staging_root=staging_root, timeout_s=timeout_s,
                                keep_staging=False, notes=[])
    baseline_hidden_passes = bool(baseline.hidden.get("all_passed"))
    return {
        "task_id": task.id,
        "fingerprint": task.fingerprint(),
        "reference_passes_all": reference.passed,
        "baseline_public_failures": _failures(baseline.public),
        "baseline_hidden_failures": _failures(baseline.hidden),
        "baseline_public_passes": bool(baseline.public.get("all_passed")),
        "baseline_hidden_passes": baseline_hidden_passes,
        # A usable fixture: the reference is accepted and the hidden tests reject the untouched baseline.
        "valid": reference.passed and not baseline_hidden_passes,
        "baseline": baseline.to_dict(),
        "reference": reference.to_dict(),
    }
