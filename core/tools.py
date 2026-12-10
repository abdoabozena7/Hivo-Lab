"""Minimal sandboxed workspace tools for Hivo Lab experiments.

Implements only the four foundational tools:
- list_files
- read_file
- edit_file
- run_tests
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import difflib
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

IGNORED_DIRS = {"__pycache__", ".pytest_cache", ".git", ".venv", "node_modules"}
DEFAULT_TEST_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


@dataclass
class ToolResult:
    ok: bool
    tool: str
    output: str = ""
    error: str | None = None
    error_code: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


TOOL_SPECS: dict[str, ToolSpec] = {
    "list_files": ToolSpec(
        name="list_files",
        description="List files inside the workspace directory (relative path).",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative directory path inside the workspace. Defaults to '.'.",
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
    "read_file": ToolSpec(
        name="read_file",
        description="Read a UTF-8 text file inside the workspace.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the file inside the workspace.",
                },
                "start_line": {
                    "type": "integer",
                    "description": "Optional 1-based start line.",
                },
                "end_line": {
                    "type": "integer",
                    "description": "Optional 1-based inclusive end line.",
                },
            },
            "required": ["path"],
            "additionalProperties": False,
        },
    ),
    "edit_file": ToolSpec(
        name="edit_file",
        description="Replace an exact unique substring in a workspace file.",
        parameters={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Relative path to the file to edit.",
                },
                "old_text": {
                    "type": "string",
                    "description": "Exact existing text to replace (must occur exactly once).",
                },
                "new_text": {
                    "type": "string",
                    "description": "Replacement text.",
                },
            },
            "required": ["path", "old_text", "new_text"],
            "additionalProperties": False,
        },
    ),
    "run_tests": ToolSpec(
        name="run_tests",
        description="Run pytest inside the workspace and return pass/fail output.",
        parameters={
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Optional relative test file or directory path inside the workspace.",
                }
            },
            "required": [],
            "additionalProperties": False,
        },
    ),
}


def get_tool_specs(allowed_tools: list[str] | None = None) -> list[ToolSpec]:
    if allowed_tools is None:
        return list(TOOL_SPECS.values())
    return [TOOL_SPECS[name] for name in allowed_tools if name in TOOL_SPECS]


def materialize_files(workspace: Path, files: dict[str, str]) -> Path:
    """Write a mapping of relative paths -> UTF-8 contents into an isolated workspace."""
    for rel, content in files.items():
        target = workspace / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
    return workspace


def resolve_sandbox_path(workspace: Path, raw_path: str) -> tuple[Path | None, str | None, str | None]:
    """Resolve a relative path strictly inside `workspace`."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None, None, "Path must be a non-empty string."

    cleaned = raw_path.strip().replace("\\", "/")
    candidate_rel = Path(cleaned)
    if candidate_rel.is_absolute():
        return None, None, f"Absolute paths are not allowed: {raw_path!r}"

    root = workspace.resolve()
    resolved = (root / candidate_rel).resolve()
    try:
        rel = resolved.relative_to(root).as_posix()
    except ValueError:
        return None, None, f"Path escapes workspace boundary: {raw_path!r}"

    return resolved, rel, None


def tool_list_files(workspace: Path, arguments: dict[str, Any]) -> ToolResult:
    path_arg = arguments.get("path", ".")
    if path_arg is None or path_arg == "":
        path_arg = "."
    if not isinstance(path_arg, str):
        return ToolResult(
            ok=False,
            tool="list_files",
            error="'path' must be a string.",
            error_code="invalid_arguments",
        )

    resolved, rel, err = resolve_sandbox_path(workspace, path_arg)
    if err or resolved is None or rel is None:
        return ToolResult(ok=False, tool="list_files", error=err, error_code="path_outside_workspace")
    if not resolved.exists():
        return ToolResult(
            ok=False,
            tool="list_files",
            error=f"Directory not found: {rel}",
            error_code="not_found",
        )
    if not resolved.is_dir():
        return ToolResult(
            ok=False,
            tool="list_files",
            error=f"Not a directory: {rel}",
            error_code="invalid_arguments",
        )

    root = workspace.resolve()
    files: list[str] = []
    for item in sorted(resolved.rglob("*")):
        if any(part in IGNORED_DIRS for part in item.relative_to(root).parts):
            continue
        if item.is_file():
            files.append(item.relative_to(root).as_posix())

    return ToolResult(
        ok=True,
        tool="list_files",
        output="\n".join(files) if files else "(empty)",
        evidence={"directory": rel, "files": files, "count": len(files)},
    )


def tool_read_file(workspace: Path, arguments: dict[str, Any]) -> ToolResult:
    path_arg = arguments.get("path")
    if not isinstance(path_arg, str) or not path_arg.strip():
        return ToolResult(
            ok=False,
            tool="read_file",
            error="Missing required string argument 'path'.",
            error_code="invalid_arguments",
        )

    resolved, rel, err = resolve_sandbox_path(workspace, path_arg)
    if err or resolved is None or rel is None:
        return ToolResult(ok=False, tool="read_file", error=err, error_code="path_outside_workspace")
    if not resolved.exists():
        return ToolResult(ok=False, tool="read_file", error=f"File not found: {rel}", error_code="not_found")
    if not resolved.is_file():
        return ToolResult(ok=False, tool="read_file", error=f"Not a file: {rel}", error_code="invalid_arguments")

    content = resolved.read_text(encoding="utf-8")
    lines = content.splitlines()
    start_line = arguments.get("start_line")
    end_line = arguments.get("end_line")

    if start_line is not None or end_line is not None:
        if start_line is not None and (not isinstance(start_line, int) or isinstance(start_line, bool) or start_line < 1):
            return ToolResult(
                ok=False,
                tool="read_file",
                error="'start_line' must be a positive integer.",
                error_code="invalid_arguments",
            )
        if end_line is not None and (not isinstance(end_line, int) or isinstance(end_line, bool) or end_line < 1):
            return ToolResult(
                ok=False,
                tool="read_file",
                error="'end_line' must be a positive integer.",
                error_code="invalid_arguments",
            )
        s = (start_line or 1) - 1
        e = end_line if end_line is not None else len(lines)
        if s >= e:
            return ToolResult(
                ok=False,
                tool="read_file",
                error=f"Invalid line range: start_line={start_line}, end_line={end_line}.",
                error_code="invalid_arguments",
            )
        selected = lines[s:e]
        output = "\n".join(selected)
    else:
        output = content

    return ToolResult(
        ok=True,
        tool="read_file",
        output=output,
        evidence={"path": rel, "total_lines": len(lines), "bytes": len(content.encode("utf-8"))},
    )


def tool_edit_file(workspace: Path, arguments: dict[str, Any]) -> ToolResult:
    path_arg = arguments.get("path")
    old_text = arguments.get("old_text")
    new_text = arguments.get("new_text")

    if not isinstance(path_arg, str) or not path_arg.strip():
        return ToolResult(
            ok=False,
            tool="edit_file",
            error="Missing required string argument 'path'.",
            error_code="invalid_arguments",
        )
    if not isinstance(old_text, str) or old_text == "":
        return ToolResult(
            ok=False,
            tool="edit_file",
            error="'old_text' must be a non-empty string.",
            error_code="invalid_arguments",
        )
    if not isinstance(new_text, str):
        return ToolResult(
            ok=False,
            tool="edit_file",
            error="'new_text' must be a string.",
            error_code="invalid_arguments",
        )

    resolved, rel, err = resolve_sandbox_path(workspace, path_arg)
    if err or resolved is None or rel is None:
        return ToolResult(ok=False, tool="edit_file", error=err, error_code="path_outside_workspace")
    if not resolved.exists() or not resolved.is_file():
        return ToolResult(ok=False, tool="edit_file", error=f"File not found: {rel}", error_code="not_found")

    before = resolved.read_text(encoding="utf-8")
    normalized_before = before.replace("\r\n", "\n")
    normalized_old = old_text.replace("\r\n", "\n")
    normalized_new = new_text.replace("\r\n", "\n")

    match_count = normalized_before.count(normalized_old)
    if match_count == 0:
        return ToolResult(
            ok=False,
            tool="edit_file",
            error=f"'old_text' was not found in {rel}.",
            error_code="edit_not_found",
            evidence={"path": rel, "matches": 0},
        )
    if match_count > 1:
        return ToolResult(
            ok=False,
            tool="edit_file",
            error=f"'old_text' matched {match_count} locations in {rel}; expected exactly 1.",
            error_code="ambiguous_match",
            evidence={"path": rel, "matches": match_count},
        )

    after = normalized_before.replace(normalized_old, normalized_new, 1)
    resolved.write_text(after, encoding="utf-8", newline="\n")

    diff_text = "".join(
        difflib.unified_diff(
            normalized_before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{rel}",
            tofile=f"b/{rel}",
        )
    )
    return ToolResult(
        ok=True,
        tool="edit_file",
        output=f"Edited {rel} successfully.",
        evidence={"path": rel, "changed": normalized_before != after, "diff": diff_text},
    )


def tool_run_tests(
    workspace: Path,
    arguments: dict[str, Any],
    *,
    timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
) -> ToolResult:
    target = arguments.get("target", "")
    if target is None:
        target = ""
    if not isinstance(target, str):
        return ToolResult(
            ok=False,
            tool="run_tests",
            error="'target' must be a string.",
            error_code="invalid_arguments",
        )

    cmd = [sys.executable, "-m", "pytest", "-q"]
    rel_target = "."
    if target.strip():
        resolved, rel, err = resolve_sandbox_path(workspace, target)
        if err or resolved is None or rel is None:
            return ToolResult(ok=False, tool="run_tests", error=err, error_code="path_outside_workspace")
        if not resolved.exists():
            return ToolResult(ok=False, tool="run_tests", error=f"Test target not found: {rel}", error_code="not_found")
        rel_target = rel
        cmd.append(rel)

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workspace.resolve()),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        return ToolResult(
            ok=False,
            tool="run_tests",
            error=f"Tests timed out after {timeout_seconds}s.",
            error_code="timeout",
            evidence={"target": rel_target, "timeout_seconds": timeout_seconds, "stdout": exc.stdout or ""},
        )

    combined = (proc.stdout + ("\n" + proc.stderr if proc.stderr else "")).strip()
    passed = proc.returncode == 0
    return ToolResult(
        ok=True,
        tool="run_tests",
        output=combined,
        evidence={"target": rel_target, "exit_code": proc.returncode, "passed": passed},
    )


def validate_tool_arguments(spec: ToolSpec, arguments: Any) -> str | None:
    """Validate arguments against the tool's explicit JSON schema."""
    if not isinstance(arguments, dict):
        return "Tool arguments must be a JSON object."

    props = spec.parameters.get("properties", {})
    required = spec.parameters.get("required", [])
    for key in required:
        if key not in arguments:
            return f"Missing required argument '{key}'."

    if spec.parameters.get("additionalProperties") is False:
        unknown = [k for k in arguments if k not in props]
        if unknown:
            return f"Unexpected argument(s): {', '.join(unknown)}."

    for key, val in arguments.items():
        if val is None and key not in required:
            continue
        expected_type = (props.get(key) or {}).get("type")
        if expected_type == "string" and not isinstance(val, str):
            return f"Argument '{key}' must be a string."
        if expected_type == "integer" and (not isinstance(val, int) or isinstance(val, bool)):
            return f"Argument '{key}' must be an integer."
    return None


def execute_tool(
    workspace: Path,
    name: str,
    arguments: Any,
    *,
    allowed_tools: list[str] | None = None,
    test_timeout_seconds: float = DEFAULT_TEST_TIMEOUT_SECONDS,
) -> ToolResult:
    """Validate and execute one named tool against an isolated workspace."""
    start = time.perf_counter()
    if name not in TOOL_SPECS:
        return ToolResult(
            ok=False,
            tool=str(name),
            error=f"Unknown tool: {name!r}",
            error_code="unknown_tool",
            duration_ms=round((time.perf_counter() - start) * 1000.0, 2),
        )
    if allowed_tools is not None and name not in allowed_tools:
        return ToolResult(
            ok=False,
            tool=name,
            error=f"Tool '{name}' is not allowed in this run (allowed: {allowed_tools}).",
            error_code="tool_not_allowed",
            duration_ms=round((time.perf_counter() - start) * 1000.0, 2),
        )

    spec = TOOL_SPECS[name]
    validation_error = validate_tool_arguments(spec, arguments)
    if validation_error is not None:
        return ToolResult(
            ok=False,
            tool=name,
            error=validation_error,
            error_code="invalid_arguments",
            duration_ms=round((time.perf_counter() - start) * 1000.0, 2),
        )

    if name == "list_files":
        result = tool_list_files(workspace, arguments)
    elif name == "read_file":
        result = tool_read_file(workspace, arguments)
    elif name == "edit_file":
        result = tool_edit_file(workspace, arguments)
    elif name == "run_tests":
        result = tool_run_tests(workspace, arguments, timeout_seconds=test_timeout_seconds)
    else:  # pragma: no cover
        result = ToolResult(ok=False, tool=name, error="Unimplemented tool.", error_code="unknown_tool")

    result.duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
    return result
