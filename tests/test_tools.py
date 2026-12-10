"""Gate 2 verification tests for core/tools.py against isolated fixtures."""

from __future__ import annotations

from pathlib import Path

from core.tools import execute_tool


def _make_sample_workspace(tmp_path: Path) -> Path:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "math_ops.py").write_text(
        "def add(a: int, b: int) -> int:\n"
        "    return a - b\n"
        "\n"
        "def double(x: int) -> int:\n"
        "    return x * 2\n",
        encoding="utf-8",
    )
    (tmp_path / "test_math_ops.py").write_text(
        "from src.math_ops import add, double\n"
        "\n"
        "def test_add():\n"
        "    assert add(2, 3) == 5\n"
        "\n"
        "def test_double():\n"
        "    assert double(4) == 8\n",
        encoding="utf-8",
    )
    return tmp_path


def test_list_read_edit_and_run_tests_end_to_end(tmp_path: Path) -> None:
    ws = _make_sample_workspace(tmp_path)

    listed = execute_tool(ws, "list_files", {})
    assert listed.ok is True
    assert listed.evidence["files"] == ["src/math_ops.py", "test_math_ops.py"]

    before_tests = execute_tool(ws, "run_tests", {})
    assert before_tests.ok is True
    assert before_tests.evidence["passed"] is False

    read_res = execute_tool(ws, "read_file", {"path": "src/math_ops.py", "start_line": 1, "end_line": 2})
    assert read_res.ok is True
    assert "return a - b" in read_res.output

    edit_res = execute_tool(
        ws,
        "edit_file",
        {"path": "src/math_ops.py", "old_text": "return a - b", "new_text": "return a + b"},
    )
    assert edit_res.ok is True
    assert edit_res.evidence["changed"] is True
    assert "+    return a + b" in edit_res.evidence["diff"]
    # Independently verify filesystem state
    assert "return a + b" in (ws / "src" / "math_ops.py").read_text(encoding="utf-8")

    after_tests = execute_tool(ws, "run_tests", {"target": "test_math_ops.py"})
    assert after_tests.ok is True
    assert after_tests.evidence["passed"] is True
    assert after_tests.evidence["exit_code"] == 0


def test_path_traversal_and_absolute_paths_blocked(tmp_path: Path) -> None:
    ws = _make_sample_workspace(tmp_path)
    r1 = execute_tool(ws, "read_file", {"path": "../secret.txt"})
    assert r1.ok is False and r1.error_code == "path_outside_workspace"

    r2 = execute_tool(ws, "list_files", {"path": str(tmp_path.parent)})
    assert r2.ok is False and r2.error_code == "path_outside_workspace"

    r3 = execute_tool(ws, "run_tests", {"target": "../outside.py"})
    assert r3.ok is False and r3.error_code == "path_outside_workspace"


def test_edit_failure_modes_and_validation(tmp_path: Path) -> None:
    ws = tmp_path
    (ws / "dup.py").write_text("x = 1\nx = 1\n", encoding="utf-8")

    ambiguous = execute_tool(ws, "edit_file", {"path": "dup.py", "old_text": "x = 1", "new_text": "x = 2"})
    assert ambiguous.ok is False and ambiguous.error_code == "ambiguous_match"
    assert (ws / "dup.py").read_text(encoding="utf-8") == "x = 1\nx = 1\n"

    missing = execute_tool(ws, "edit_file", {"path": "dup.py", "old_text": "y = 9", "new_text": "y = 0"})
    assert missing.ok is False and missing.error_code == "edit_not_found"

    bad_args = execute_tool(ws, "read_file", {"wrong_key": "dup.py"})
    assert bad_args.ok is False and bad_args.error_code == "invalid_arguments"

    unknown = execute_tool(ws, "delete_everything", {})
    assert unknown.ok is False and unknown.error_code == "unknown_tool"

    disallowed = execute_tool(ws, "edit_file", {"path": "dup.py", "old_text": "a", "new_text": "b"}, allowed_tools=["read_file"])
    assert disallowed.ok is False and disallowed.error_code == "tool_not_allowed"


def test_run_tests_timeout_enforced(tmp_path: Path) -> None:
    (tmp_path / "test_slow.py").write_text(
        "import time\ndef test_hang():\n    time.sleep(5)\n",
        encoding="utf-8",
    )
    res = execute_tool(tmp_path, "run_tests", {"target": "test_slow.py"}, test_timeout_seconds=0.8)
    assert res.ok is False
    assert res.error_code == "timeout"
