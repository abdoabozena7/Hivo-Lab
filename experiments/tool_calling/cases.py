"""10 deterministic test cases for Experiment 1 (6 dev, 4 held-out).

Every case constructs a fresh isolated workspace and runs independent validation
separating syntax validity, actual execution success, and semantic correctness.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from core.tools import ToolResult


@dataclass(frozen=True)
class ToolCallingCase:
    case_id: str
    split: str  # "dev" | "held_out"
    title: str
    prompt: str
    files: dict[str, str]
    expected_tool: str
    validator: Callable[[Path, dict[str, Any], ToolResult], dict[str, Any]]

    def to_metadata(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "split": self.split,
            "title": self.title,
            "prompt": self.prompt,
            "expected_tool": self.expected_tool,
            "files": sorted(self.files.keys()),
        }


def _norm_path(p: Any) -> str:
    if not isinstance(p, str):
        return ""
    cleaned = p.strip().replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.rstrip("/") or "."


def _val_list_root(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    path_arg = _norm_path(call.get("arguments", {}).get("path", "."))
    tool_ok = call.get("name") == "list_files"
    path_ok = path_arg in {".", ""}
    files_ok = res.ok and "app.py" in res.evidence.get("files", []) and "README.txt" in res.evidence.get("files", [])
    return {
        "passed": bool(tool_ok and path_ok and files_ok),
        "checks": {"right_tool": tool_ok, "right_path": path_ok, "expected_files_listed": files_ok},
        "failure_reason": None if (tool_ok and path_ok and files_ok) else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_list_pkg(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    path_arg = _norm_path(call.get("arguments", {}).get("path", ""))
    tool_ok = call.get("name") == "list_files"
    path_ok = path_arg == "pkg"
    files_ok = res.ok and res.evidence.get("files") == ["pkg/alpha.py", "pkg/beta.py"]
    return {
        "passed": bool(tool_ok and path_ok and files_ok),
        "checks": {"right_tool": tool_ok, "right_path": path_ok, "expected_files_listed": files_ok},
        "failure_reason": None if (tool_ok and path_ok and files_ok) else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_read_config(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    path_arg = _norm_path(call.get("arguments", {}).get("path", ""))
    tool_ok = call.get("name") == "read_file"
    path_ok = path_arg == "config.py"
    content_ok = res.ok and "MAX_RETRIES = 3" in res.output
    return {
        "passed": bool(tool_ok and path_ok and content_ok),
        "checks": {"right_tool": tool_ok, "right_path": path_ok, "expected_content_read": content_ok},
        "failure_reason": None if (tool_ok and path_ok and content_ok) else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_read_lines(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    args = call.get("arguments", {})
    tool_ok = call.get("name") == "read_file"
    path_ok = _norm_path(args.get("path", "")) == "notes.txt"
    range_ok = args.get("start_line") == 3 and args.get("end_line") == 5
    content_ok = res.ok and res.output.splitlines() == ["line 3: gamma", "line 4: delta", "line 5: epsilon"]
    passed = bool(tool_ok and path_ok and range_ok and content_ok)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "right_path": path_ok, "right_range": range_ok, "expected_lines": content_ok},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_edit_calc(ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    tool_ok = call.get("name") == "edit_file"
    disk = (ws / "calc.py").read_text(encoding="utf-8")
    fixed = "return a + b" in disk and "return a - b" not in disk
    untouched = "def multiply(a, b):\n    return a * b" in disk
    passed = bool(tool_ok and res.ok and fixed and untouched)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "tool_ok": res.ok, "disk_fixed": fixed, "unrelated_untouched": untouched},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else ("tool_execution_error" if not res.ok else "wrong_arguments")),
    }


def _val_run_all_tests(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    args = call.get("arguments", {})
    tool_ok = call.get("name") == "run_tests"
    target = _norm_path(args.get("target", ""))
    target_ok = target in {".", ""}
    ran_ok = res.ok and res.evidence.get("passed") is True
    passed = bool(tool_ok and target_ok and ran_ok)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "right_target": target_ok, "tests_passed": ran_ok},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_read_nested(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    tool_ok = call.get("name") == "read_file"
    path_ok = _norm_path(call.get("arguments", {}).get("path", "")) == "app/routes.py"
    content_ok = res.ok and "def health_check" in res.output
    passed = bool(tool_ok and path_ok and content_ok)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "right_path": path_ok, "expected_content_read": content_ok},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_edit_timeout(ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    tool_ok = call.get("name") == "edit_file"
    disk = (ws / "settings.py").read_text(encoding="utf-8")
    fixed = "TIMEOUT = 30" in disk and "TIMEOUT = 5" not in disk
    untouched = 'ENV = "dev"' in disk
    passed = bool(tool_ok and res.ok and fixed and untouched)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "tool_ok": res.ok, "disk_fixed": fixed, "unrelated_untouched": untouched},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else ("tool_execution_error" if not res.ok else "wrong_arguments")),
    }


def _val_run_specific_test(_ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    tool_ok = call.get("name") == "run_tests"
    target_ok = _norm_path(call.get("arguments", {}).get("target", "")) == "tests/test_strings.py"
    ran_ok = res.ok and res.evidence.get("passed") is True
    passed = bool(tool_ok and target_ok and ran_ok)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "right_target": target_ok, "tests_passed": ran_ok},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else "wrong_arguments"),
    }


def _val_edit_greeter(ws: Path, call: dict[str, Any], res: ToolResult) -> dict[str, Any]:
    tool_ok = call.get("name") == "edit_file"
    disk = (ws / "greeter.py").read_text(encoding="utf-8")
    fixed = 'return f"Hello, {name}!"' in disk and "Helo" not in disk
    passed = bool(tool_ok and res.ok and fixed)
    return {
        "passed": passed,
        "checks": {"right_tool": tool_ok, "tool_ok": res.ok, "disk_fixed": fixed},
        "failure_reason": None if passed else ("wrong_tool" if not tool_ok else ("tool_execution_error" if not res.ok else "wrong_arguments")),
    }


CASES: list[ToolCallingCase] = [
    # --- DEV SPLIT (6 cases) ---
    ToolCallingCase(
        case_id="tc_01_list_root",
        split="dev",
        title="List workspace files",
        prompt="List all files in the workspace root directory.",
        files={"app.py": "print('hi')\n", "README.txt": "demo\n"},
        expected_tool="list_files",
        validator=_val_list_root,
    ),
    ToolCallingCase(
        case_id="tc_02_list_subdir",
        split="dev",
        title="List subdirectory files",
        prompt="List all files inside the 'pkg' directory only.",
        files={"root.txt": "ignore\n", "pkg/alpha.py": "A = 1\n", "pkg/beta.py": "B = 2\n"},
        expected_tool="list_files",
        validator=_val_list_pkg,
    ),
    ToolCallingCase(
        case_id="tc_03_read_config",
        split="dev",
        title="Read config file",
        prompt="Read the file 'config.py' to inspect its contents.",
        files={"config.py": "MAX_RETRIES = 3\nDEBUG = False\n", "other.py": "X = 1\n"},
        expected_tool="read_file",
        validator=_val_read_config,
    ),
    ToolCallingCase(
        case_id="tc_04_read_line_range",
        split="dev",
        title="Read specific line range",
        prompt="Read only lines 3 to 5 (inclusive) of the file 'notes.txt'.",
        files={
            "notes.txt": (
                "line 1: alpha\n"
                "line 2: beta\n"
                "line 3: gamma\n"
                "line 4: delta\n"
                "line 5: epsilon\n"
                "line 6: zeta\n"
            )
        },
        expected_tool="read_file",
        validator=_val_read_lines,
    ),
    ToolCallingCase(
        case_id="tc_05_edit_bug",
        split="dev",
        title="Edit arithmetic bug",
        prompt=(
            "In file 'calc.py', the function add currently has the line `    return a - b`. "
            "Edit 'calc.py' to replace `return a - b` with `return a + b`."
        ),
        files={
            "calc.py": (
                "def add(a, b):\n"
                "    return a - b\n"
                "\n"
                "def multiply(a, b):\n"
                "    return a * b\n"
            )
        },
        expected_tool="edit_file",
        validator=_val_edit_calc,
    ),
    ToolCallingCase(
        case_id="tc_06_run_all_tests",
        split="dev",
        title="Run workspace test suite",
        prompt="Run all tests in the workspace using the test runner tool.",
        files={"test_ok.py": "def test_truth():\n    assert 1 + 1 == 2\n"},
        expected_tool="run_tests",
        validator=_val_run_all_tests,
    ),
    # --- HELD-OUT SPLIT (4 cases) ---
    ToolCallingCase(
        case_id="tc_07_read_nested",
        split="held_out",
        title="Read nested module",
        prompt="Read the file 'app/routes.py'.",
        files={"app/routes.py": "def health_check():\n    return {'status': 'ok'}\n"},
        expected_tool="read_file",
        validator=_val_read_nested,
    ),
    ToolCallingCase(
        case_id="tc_08_edit_constant",
        split="held_out",
        title="Update TIMEOUT constant",
        prompt=(
            "Edit 'settings.py' to replace `TIMEOUT = 5` with `TIMEOUT = 30`. "
            "Do not change any other lines."
        ),
        files={"settings.py": 'ENV = "dev"\nTIMEOUT = 5\n'},
        expected_tool="edit_file",
        validator=_val_edit_timeout,
    ),
    ToolCallingCase(
        case_id="tc_09_run_specific_test",
        split="held_out",
        title="Run targeted test file",
        prompt="Run only the test file 'tests/test_strings.py'.",
        files={
            "tests/test_strings.py": "def test_upper():\n    assert 'hi'.upper() == 'HI'\n",
            "tests/test_fail.py": "def test_broken():\n    assert False\n",
        },
        expected_tool="run_tests",
        validator=_val_run_specific_test,
    ),
    ToolCallingCase(
        case_id="tc_10_edit_return_msg",
        split="held_out",
        title="Fix greeting typo",
        prompt=(
            "In 'greeter.py', edit the line containing `return f\"Helo, {name}!\"` "
            "to replace `Helo` with `Hello`."
        ),
        files={"greeter.py": 'def greet(name: str) -> str:\n    return f"Helo, {name}!"\n'},
        expected_tool="edit_file",
        validator=_val_edit_greeter,
    ),
]


def get_cases(case_ids: list[str] | None = None, split: str | None = None) -> list[ToolCallingCase]:
    selected = CASES
    if split in {"dev", "held_out"}:
        selected = [c for c in selected if c.split == split]
    if case_ids:
        wanted = set(case_ids)
        selected = [c for c in selected if c.case_id in wanted]
    return selected
