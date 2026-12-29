"""Planner-written executable checks (planner prompt v4 / replan r4).

A code-changing assignment may carry a fenced python block with pytest test functions written by the local planner
from the user request. The host saves each block as a protected test file under `plan_checks/`, workers run it with
the other tests, and integration reports it as planner evidence. Checks never touch sealed scoring.
"""

from __future__ import annotations

import ast
import re
import textwrap
import warnings
from typing import Any

from .types import sha256_text

CHECKS_DIR = "plan_checks"
_FENCE_RE = re.compile(r"^\s{0,3}(?P<fence>`{3,}|~{3,})\s*(?P<info>[^`\n]*)$")
_TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def test_\w*\s*\(", re.M)
_PYTEST_USE_RE = re.compile(r"\bpytest\.")
_PYTEST_IMPORT_RE = re.compile(r"^\s*(?:import pytest\b|from pytest import\b)", re.M)
_PYTHON_INFO = ("", "python", "py", "python3", "pytest")


def code_blocks(text: str) -> list[tuple[str, str]]:
    """(info string, body) of every closed fenced block in `text`."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    blocks: list[tuple[str, str]] = []
    index = 0
    while index < len(lines):
        match = _FENCE_RE.match(lines[index])
        if match is None:
            index += 1
            continue
        fence, info = match.group("fence"), match.group("info").strip().lower()
        body: list[str] = []
        index += 1
        while index < len(lines):
            stripped = lines[index].strip()
            if stripped and set(stripped) == {fence[0]} and len(stripped) >= len(fence):
                blocks.append((info, "\n".join(body)))
                break
            body.append(lines[index])
            index += 1
        index += 1
    return blocks


def checks_source(text: str) -> tuple[str | None, str | None]:
    """(test module source, error) from the python blocks in `text` that define test functions; (None, None) if none."""
    blocks = [body for info, body in code_blocks(text)
              if (info.split() or [""])[0] in _PYTHON_INFO and _TEST_DEF_RE.search(body)]
    if not blocks:
        return None, None
    source = "\n\n\n".join(textwrap.dedent(body).strip("\n") for body in blocks) + "\n"
    if _PYTEST_USE_RE.search(source) and not _PYTEST_IMPORT_RE.search(source):
        source = "import pytest\n\n" + source
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None)
        return None, f"{type(exc).__name__}{f' at line {line}' if line else ''}: {getattr(exc, 'msg', exc)}"
    return source, None


def _slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", heading.lower()).strip("_")[:40] or "assignment"


def extract_plan_checks(assignments: list[Any], acceptance_text: str | None = None) -> list[dict[str, Any]]:
    """One entry per assignment (or the acceptance section) whose text carries planner checks."""
    items: list[dict[str, Any]] = []
    for index, assignment in enumerate(assignments):
        source, error = checks_source(assignment.brief)
        if source is None and error is None:
            continue
        items.append({"index": index, "heading": assignment.heading, "source": source, "error": error,
                      "path": f"{CHECKS_DIR}/test_plan_a{index}_{_slug(assignment.heading)}.py",
                      "tests": len(_TEST_DEF_RE.findall(source or "")),
                      "sha256": sha256_text(source) if source else None})
    source, error = checks_source(acceptance_text or "")
    if source is not None or error is not None:
        items.append({"index": None, "heading": "acceptance checks", "source": source, "error": error,
                      "path": f"{CHECKS_DIR}/test_plan_acceptance.py", "tests": len(_TEST_DEF_RE.findall(source or "")),
                      "sha256": sha256_text(source) if source else None})
    return items
