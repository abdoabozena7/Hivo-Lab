"""Deterministic plan metrics: structure, requirement-identifier preservation and planner-written code detection.

These metrics support two report claims: (1) plan quality across Low/Medium/High, kept separate from whether
workers implemented the plan, and (2) that a combined-system success was not a planner-written implementation
copied by workers.
"""

from __future__ import annotations

import re
from typing import Any

from .plan_reader import parse_plan

_BACKTICK = re.compile(r"`([^`\n]{1,120})`")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FENCE = re.compile(r"^\s*(```|~~~)", re.MULTILINE)
_CODE_LINE = re.compile(
    r"^\s*(def |class |return\b|import |from \S+ import |if .*:\s*$|for .*:\s*$|while .*:\s*$|raise |with .*:\s*$)"
)
_STOP_IDENTS = {"None", "True", "False", "str", "int", "float", "list", "dict", "bool", "self", "n", "x", "py"}


def request_identifiers(request: str) -> list[str]:
    """Identifiers a user named explicitly (inside backticks), e.g. module, class, function and key names."""
    found: list[str] = []
    for span in _BACKTICK.findall(request):
        for ident in _IDENT.findall(span):
            if len(ident) >= 3 and ident not in _STOP_IDENTS and ident not in found:
                found.append(ident)
    return found


def identifier_preservation(request: str, plan_text: str) -> dict[str, Any]:
    idents = request_identifiers(request)
    present = [i for i in idents if re.search(rf"(?<![A-Za-z0-9_]){re.escape(i)}(?![A-Za-z0-9_])", plan_text)]
    missing = [i for i in idents if i not in present]
    return {
        "identifiers": len(idents),
        "preserved": len(present),
        "rate": round(len(present) / len(idents), 4) if idents else None,
        "missing": missing,
    }


def code_content(plan_text: str) -> dict[str, Any]:
    """Code in the plan: all fenced blocks, planner test blocks (pytest checks) and code-like lines outside them."""
    from .plan_checks import code_blocks

    fences = len(_FENCE.findall(plan_text)) // 2
    code_lines = [line for line in plan_text.splitlines() if _CODE_LINE.match(line)]
    test_blocks = [body for _, body in code_blocks(plan_text) if re.search(r"^\s*(?:async\s+)?def test_\w*\s*\(", body, re.M)]
    test_lines = {line for body in test_blocks for line in body.splitlines()}
    other = [line for line in code_lines if line not in test_lines]
    non_test_defs = [line.strip() for line in other if re.match(r"^\s*(def |class )", line)]
    return {"fenced_blocks": fences, "code_like_lines": len(code_lines), "test_blocks": len(test_blocks),
            "code_like_lines_outside_tests": len(other), "definitions_outside_tests": non_test_defs[:10]}


def plan_structure(plan_text: str) -> dict[str, Any]:
    parsed = parse_plan(plan_text)
    briefs = [a.brief for a in parsed.assignments]
    return {
        "parse_method": parsed.parse_method,
        "assignments": len(parsed.assignments),
        "headings": [a.heading for a in parsed.assignments],
        "mean_brief_chars": round(sum(map(len, briefs)) / len(briefs), 1) if briefs else 0,
        "has_integration_order": bool(parsed.integration_order),
        "has_acceptance_checks": bool(parsed.acceptance_checks),
        "dispatch_order_method": parsed.dispatch_order_method,
        "warnings": parsed.warnings,
    }


def plan_metrics(request: str, plan_text: str) -> dict[str, Any]:
    return {
        "visible_chars": len(plan_text),
        **plan_structure(plan_text),
        "identifier_preservation": identifier_preservation(request, plan_text),
        "code": code_content(plan_text),
    }


def _norm(line: str) -> str:
    return " ".join(line.split())


def plan_code_overlap(plan_text: str, baseline_files: dict[str, str], final_files: dict[str, str],
                      *, min_chars: int = 12) -> dict[str, Any]:
    """Share of the final changed source lines that appear verbatim in the plan (planner-written code signal)."""
    plan_lines = {_norm(line) for line in plan_text.splitlines() if len(_norm(line)) >= min_chars}
    added: list[str] = []
    for path, text in final_files.items():
        if not path.endswith(".py") or path.split("/")[-1].startswith("test_"):
            continue
        before = {_norm(line) for line in baseline_files.get(path, "").splitlines()}
        for line in text.splitlines():
            norm = _norm(line)
            if len(norm) >= min_chars and norm not in before and not norm.startswith("#"):
                added.append(norm)
    copied = [line for line in added if line in plan_lines]
    return {
        "added_source_lines": len(added),
        "lines_found_in_plan": len(copied),
        "share": round(len(copied) / len(added), 4) if added else None,
        "examples": copied[:5],
    }
