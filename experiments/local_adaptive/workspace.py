"""Workspace utilities shared by workers, the orchestrator and the sealed evaluator.

Workspaces always live under `SANDBOX_ROOT`, outside the Hivo Lab checkout, so local agents cannot reach
fixtures, hidden tests or scoring code. All agent-supplied paths go through `safe_relpath`.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Iterable

from .types import PROJECT_ROOT, SANDBOX_ROOT, TestRunSummary

IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
MAX_FILE_BYTES = 256 * 1024
DEFAULT_TEST_TIMEOUT_S = 180.0
EXCERPT_CHARS = 12000


class WorkspacePathError(ValueError):
    pass


def safe_relpath(path: str) -> str:
    """Normalize an agent-supplied path to a POSIX relative path inside the workspace or raise."""
    if not isinstance(path, str) or not path.strip():
        raise WorkspacePathError("path must be a non-empty string")
    cleaned = path.strip().strip("`'\"").replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if cleaned.startswith("/") or (len(cleaned) > 1 and cleaned[1] == ":"):
        raise WorkspacePathError(f"absolute paths are not allowed: {path!r}")
    parts = PurePosixPath(cleaned).parts
    if not parts or any(part in ("..", "") for part in parts):
        raise WorkspacePathError(f"path escapes the workspace: {path!r}")
    if parts[0].startswith("-"):
        raise WorkspacePathError(f"paths may not start with '-': {path!r}")
    if any(part in IGNORED_DIRS for part in parts):
        raise WorkspacePathError(f"cache paths are not workspace files: {path!r}")
    return str(PurePosixPath(*parts))


def resolve_in(root: Path, relpath: str) -> Path:
    rel = safe_relpath(relpath)
    target = (root / rel).resolve()
    root_resolved = root.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise WorkspacePathError(f"path escapes the workspace: {relpath!r}")
    for parent in [target, *target.parents]:
        if parent == root_resolved:
            break
        if parent.is_symlink():
            raise WorkspacePathError(f"symlinked paths are not allowed: {relpath!r}")
    return target


def new_workspace(run_id: str, label: str = "workspace", root: Path | None = None) -> Path:
    base = (root or SANDBOX_ROOT).resolve()
    project = PROJECT_ROOT.resolve()
    if base == project or project in base.parents:
        raise WorkspacePathError(f"workspaces must live outside the checkout: {base}")
    safe_run = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in run_id)
    path = base / safe_run / label
    if path.exists():
        remove_tree(path)
    path.mkdir(parents=True, exist_ok=False)
    return path


def _make_writable(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass


def remove_tree(path: Path) -> None:
    if not path.exists():
        return

    def onerror(func, failed, _exc):  # type: ignore[no-untyped-def]
        _make_writable(Path(failed))
        func(failed)

    shutil.rmtree(path, onerror=onerror)


def remove_file(root: Path, relpath: str) -> bool:
    """Delete one workspace file (read-only files included); True when a file was removed."""
    target = resolve_in(root, relpath)
    if not target.is_file():
        return False
    _make_writable(target)
    target.unlink()
    return True


def materialize(files: dict[str, str], root: Path, *, protected: Iterable[str] = ()) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in sorted(files.items()):
        target = resolve_in(root, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            _make_writable(target)
        target.write_text(content, encoding="utf-8", newline="\n")
    for rel in protected:
        target = resolve_in(root, rel)
        if target.exists():
            os.chmod(target, stat.S_IREAD)
    return root


def _iter_files(root: Path) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                continue
            yield Path(dirpath) / name


def snapshot(root: Path) -> dict[str, str]:
    """Relative POSIX path -> SHA-256 of file bytes (caches excluded)."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in _iter_files(root)
    }


def read_tree(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in _iter_files(root):
        if p.stat().st_size > MAX_FILE_BYTES:
            continue
        try:
            out[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
    return out


def _diff_lines(text: str | None) -> list[str]:
    lines = (text or "").splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
        lines.append("\\ No newline at end of file\n")
    return lines


def unified_diffs(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
    diffs: dict[str, str] = {}
    for rel in sorted(set(before) | set(after)):
        old, new = before.get(rel), after.get(rel)
        if old == new:
            continue
        diffs[rel] = "".join(
            difflib.unified_diff(
                _diff_lines(old),
                _diff_lines(new),
                fromfile=f"a/{rel}" if old is not None else "/dev/null",
                tofile=f"b/{rel}" if new is not None else "/dev/null",
            )
        )
    return diffs


def _test_env(root: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PYTEST_", "HIVO_", "COPILOT_")) and k.upper() != "PYTHONPATH"}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


# Import the real pytest before the workspace is on sys.path, so agent files such as `pytest.py` cannot shadow it.
# An import failure here happens before any workspace code is reachable, so it is a host tooling failure.
_RUNNER_MODULE = "pytest"
RUNNER_UNAVAILABLE_EXIT = 97
RUNNER_UNAVAILABLE_MARK = "HIVO_TEST_RUNNER_UNAVAILABLE"


class TestRunnerUnavailable(RuntimeError):
    """The host cannot run pytest with the interpreter and environment used for workspace tests."""

    __test__ = False


def _import_runner(module: str) -> str:
    return (
        "import sys\n"
        "try:\n"
        f"    import {module} as runner\n"
        "except ImportError as exc:\n"
        f"    print('{RUNNER_UNAVAILABLE_MARK}: %s' % exc, file=sys.stderr)\n"
        f"    sys.exit({RUNNER_UNAVAILABLE_EXIT})\n"
    )


def _bootstrap(module: str) -> str:
    return _import_runner(module) + "sys.path.insert(0, sys.argv[1])\nsys.exit(runner.main(sys.argv[2:]))\n"


# Host plugin for `run_pytest(values=...)`: for each failing test, the innermost line of the program (not of a test) on the
# traceback and the local values there. It only reads the exception, so the run and its output stay the same.
_VALUES_PLUGIN = """
import json, os, types


class HivoValues:
    def __init__(self, root, out):
        self.root, self.out = os.path.realpath(root), out

    def program_file(self, filename):
        path = os.path.realpath(filename)
        if not os.path.isfile(path) or os.path.splitdrive(path)[0].lower() != os.path.splitdrive(self.root)[0].lower():
            return None
        rel = os.path.relpath(path, self.root).replace(os.sep, "/")
        name = rel.rsplit("/", 1)[-1]
        test = name.startswith("test_") or name.endswith("_test.py") or name == "conftest.py" or rel.startswith("tests/")
        return None if rel.startswith("..") or test else rel

    def values(self, frame):
        pairs, found = [], []
        for name, value in list(frame.f_locals.items()):
            own = name == "self" and hasattr(value, "__dict__")
            pairs += [("self." + k, v) for k, v in vars(value).items()] if own else [(name, value)]
        for name, value in pairs:
            if name.startswith("__") or isinstance(value, (type, types.ModuleType, types.FunctionType)):
                continue
            try:
                text = repr(value)
            except Exception:
                continue
            if " object at 0x" not in text:
                found.append([name, text if len(text) <= 160 else text[:160] + "..."])
        return found[:12]

    def pytest_exception_interact(self, node, call, report):
        try:
            step, last = call.excinfo.tb, None
            while step is not None:
                rel = self.program_file(step.tb_frame.f_code.co_filename)
                if rel is not None and step.tb_frame.f_code.co_name != "<module>":
                    last = (rel, step.tb_lineno, step.tb_frame)
                step = step.tb_next
            if last is None:
                return
            parts = node.nodeid.split("::")
            parts[0] = parts[0].removesuffix(".py").replace("/", ".")
            test = ".".join(parts[:-1]) + "::" + parts[-1] if len(parts) > 1 else parts[0]
            row = [test, last[0], last[1], last[2].f_code.co_name, self.values(last[2])]
            with open(self.out, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\\n")
        except Exception:
            pass


"""
VALUES_PLACES = 5


def _values_bootstrap(module: str) -> str:
    return (_import_runner(module) + _VALUES_PLUGIN + "sys.path.insert(0, sys.argv[1])\n"
            "sys.exit(runner.main(sys.argv[3:], plugins=[HivoValues(sys.argv[1], sys.argv[2])]))\n")


def values_text(values: dict[str, dict], tests: Iterable[str] | None = None) -> str:
    """Where the program stopped and the values it had there: one entry per program line, at most two sets of values."""
    wanted = None if tests is None else set(tests)
    places: dict[tuple[str, int, str], list[str]] = {}
    for test, item in values.items():
        if item["values"] and (wanted is None or test in wanted):
            shown = places.setdefault((item["file"], item["line"], item["function"]), [])
            text = ", ".join(f"{name} = {value}" for name, value in item["values"])
            if text not in shown and len(shown) < 2:
                shown.append(text)
    if not places:
        return ""
    return "\n".join(["Values in the program at the line where it stopped (later lines of that function did not run):",
                      *(f"- {file}:{line} in {function}: {text}"
                        for (file, line, function), shown in list(places.items())[:VALUES_PLACES] for text in shown)])


def _runner_error(returncode: int | None, output: str) -> str | None:
    if returncode != RUNNER_UNAVAILABLE_EXIT or RUNNER_UNAVAILABLE_MARK not in output:
        return None
    line = next((ln for ln in output.splitlines() if RUNNER_UNAVAILABLE_MARK in ln), RUNNER_UNAVAILABLE_MARK)
    hint = " (PYTHONNOUSERSITE is set; pytest may live in the user site-packages)" \
        if os.environ.get("PYTHONNOUSERSITE") else ""
    return f"{line.strip()} [python: {sys.executable}]{hint}"


def check_test_runner(timeout_s: float = 120.0) -> dict[str, str]:
    """Verify pytest imports under the exact interpreter, flags and environment used for workspace tests.

    Raises `TestRunnerUnavailable` with a diagnosis; returns the runner identity for the run record otherwise.
    """
    with tempfile.TemporaryDirectory(prefix="hivo_exp8_runner_") as tmp:
        code = _import_runner(_RUNNER_MODULE) + "print(runner.__version__)\nprint(runner.__file__)\n"
        try:
            proc = subprocess.run([sys.executable, "-P", "-c", code], cwd=tmp, env=_test_env(Path(tmp)),
                                  capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=timeout_s, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise TestRunnerUnavailable(f"could not start {sys.executable}: {type(exc).__name__}: {exc}") from exc
    output = (proc.stdout or "") + (proc.stderr or "")
    error = _runner_error(proc.returncode, output)
    if error or proc.returncode != 0:
        raise TestRunnerUnavailable(error or f"runner check exited {proc.returncode}: {output.strip()[-500:]}")
    version, _, location = (proc.stdout or "").strip().partition("\n")
    return {"python": sys.executable, "runner": _RUNNER_MODULE, "version": version.strip(), "location": location.strip()}


def _parse_junit(path: Path) -> tuple[dict[str, int], list[str]]:
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    failing: list[str] = []
    if not path.exists():
        return counts, failing
    tree = ET.parse(path)
    suites = [tree.getroot()] if tree.getroot().tag == "testsuite" else list(tree.getroot())
    for suite in suites:
        for key in counts:
            counts[key] += int(suite.attrib.get(key, 0) or 0)
        for case in suite.iter("testcase"):
            if case.find("failure") is not None or case.find("error") is not None:
                classname = case.attrib.get("classname", "")
                failing.append(f"{classname}::{case.attrib.get('name', '')}".lstrip(":"))
    return counts, failing


def _same_test_filename(root: Path, targets: list[str]) -> bool:
    """Two test files in this run share a filename in different folders. Pytest's default import mode cannot load
    both and reports one loading error instead of any result (J76)."""
    names: list[str] = []
    for path in _iter_files(root):
        if not (path.name.startswith("test_") or path.stem.endswith("_test")) or path.suffix != ".py":
            continue
        rel = path.relative_to(root).as_posix()
        if not targets or any(rel == t or rel.startswith(t.rstrip("/") + "/") for t in targets):
            names.append(path.name.lower())
    return len(names) != len(set(names))


def run_pytest(root: Path, targets: list[str] | None = None, *, timeout_s: float = DEFAULT_TEST_TIMEOUT_S,
               values: dict[str, dict] | None = None) -> TestRunSummary:
    """Run pytest inside `root` with caches disabled and conftest discovery fenced to the workspace.

    A dict passed as `values` is filled with test id -> where the program stopped and its local values there (`values_text`).
    """
    safe_targets = [safe_relpath(t.split("::", 1)[0]) + ("::" + t.split("::", 1)[1] if "::" in t else "") for t in targets or []]
    # Only on a clash, so every other run keeps pytest's default import behaviour.
    import_mode = (["--import-mode=importlib"]
                   if _same_test_filename(root, [t.split("::", 1)[0] for t in safe_targets]) else [])
    with tempfile.TemporaryDirectory(prefix="hivo_exp8_junit_") as tmp:
        junit, record = Path(tmp) / "junit.xml", Path(tmp) / "values.jsonl"
        start = ([_bootstrap(_RUNNER_MODULE), str(root)] if values is None
                 else [_values_bootstrap(_RUNNER_MODULE), str(root), str(record)])
        cmd = [
            sys.executable, "-P", "-c", *start, "-q", "-p", "no:cacheprovider", "--tb=short",
            "-rf", "--rootdir", str(root), "--confcutdir", str(root), "--junitxml", str(junit), *import_mode, *safe_targets,
        ]
        try:
            proc = subprocess.run(cmd, cwd=str(root), env=_test_env(root), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout_s, check=False)
        except subprocess.TimeoutExpired as exc:
            out = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
            return TestRunSummary(exit_code=None, timed_out=True,
                                  output_excerpt=f"[pytest timed out after {timeout_s:.0f}s]\n{out[-EXCERPT_CHARS:]}")
        counts, failing = _parse_junit(junit)
        if values is not None and record.exists():
            for test, file, line, function, found in map(json.loads, record.read_text(encoding="utf-8").splitlines()):
                values[test] = {"file": file, "line": line, "function": function, "values": found}
        output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        passed = max(0, counts["tests"] - counts["failures"] - counts["errors"] - counts["skipped"])
        summary = TestRunSummary(
            passed=passed,
            failed=counts["failures"],
            errors=counts["errors"],
            skipped=counts["skipped"],
            collected=counts["tests"],
            exit_code=proc.returncode,
            failing_tests=failing,
            output_excerpt=output[-EXCERPT_CHARS:],
            runner_error=_runner_error(proc.returncode, output),
        )
        if proc.returncode not in (0, 1) and counts["tests"] == 0:
            summary.errors = max(summary.errors, 1)
        return summary
