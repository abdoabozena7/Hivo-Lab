"""Pure, explicit implementations of three code editing mechanisms:
- A: Search-and-Replace (exact unique substring match, Forge invariant)
- B: Unified Diff (standard @@ hunk applier)
- C: Hashline (LINE:HASH|content anchored edits, Oh My Pi / Mini Hivo concept)
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import hashlib
import re
from typing import Any

STRATEGIES = ["search_replace", "unified_diff", "hashline"]
STRATEGY_DESCRIPTIONS = {
    "search_replace": "Baseline: Exact unique `old_text` -> `new_text` replacement (fails on 0 or >1 matches).",
    "unified_diff": "Standard unified diff (`@@ -old +new @@` hunks with context, `-`, and `+` lines).",
    "hashline": "Content-anchored `LINE:HASH` operations (replace / insert_after / delete) rejecting stale hashes.",
}

_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")
_HASHLINE_REF_RE = re.compile(r"^\s*(\d+)\s*:\s*([0-9a-fA-F]{4})\s*$")


@dataclass
class EditApplyResult:
    ok: bool
    new_content: str | None = None
    error: str | None = None
    failure_category: str | None = None
    diff: str = ""
    changed_line_numbers: list[int] | None = None


def compute_line_hash(line: str) -> str:
    """Short 4-hex content anchor for a single source line."""
    digest = hashlib.sha256(line.encode("utf-8")).hexdigest()
    return digest[:4]


def format_hashline(content: str) -> str:
    """Render file as `LINE:HASH|text` (1-based line numbers)."""
    lines = content.replace("\r\n", "\n").splitlines()
    return "\n".join(f"{idx}:{compute_line_hash(line)}|{line}" for idx, line in enumerate(lines, start=1))


def _make_diff_and_changed_lines(path: str, before: str, after: str) -> tuple[str, list[int]]:
    b_lines = before.replace("\r\n", "\n").splitlines(keepends=True)
    a_lines = after.replace("\r\n", "\n").splitlines(keepends=True)
    diff = "".join(difflib.unified_diff(b_lines, a_lines, fromfile=f"a/{path}", tofile=f"b/{path}"))

    changed: set[int] = set()
    sm = difflib.SequenceMatcher(None, before.splitlines(), after.splitlines())
    for tag, i1, i2, _j1, _j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if i1 == i2:
            changed.add(max(1, i1 + 1))
        else:
            for ln in range(i1 + 1, i2 + 1):
                changed.add(ln)
    return diff, sorted(changed)


def apply_search_replace(path: str, original: str, old_text: str, new_text: str) -> EditApplyResult:
    norm_orig = original.replace("\r\n", "\n")
    norm_old = old_text.replace("\r\n", "\n")
    norm_new = new_text.replace("\r\n", "\n")

    if not norm_old:
        return EditApplyResult(ok=False, error="old_text cannot be empty.", failure_category="invalid_edit")

    matches = norm_orig.count(norm_old)
    if matches == 0:
        return EditApplyResult(ok=False, error="old_text not found in file.", failure_category="not_found")
    if matches > 1:
        return EditApplyResult(
            ok=False,
            error=f"old_text matched {matches} locations (ambiguous; expected 1).",
            failure_category="ambiguous_match",
        )

    after = norm_orig.replace(norm_old, norm_new, 1)
    diff, changed = _make_diff_and_changed_lines(path, norm_orig, after)
    return EditApplyResult(ok=True, new_content=after, diff=diff, changed_line_numbers=changed)


def apply_unified_diff(path: str, original: str, diff_text: str) -> EditApplyResult:
    """Apply a unified diff strictly verifying context and removed lines."""
    norm_orig = original.replace("\r\n", "\n")
    had_trailing_nl = norm_orig.endswith("\n")
    orig_lines = norm_orig.splitlines()

    raw_diff = diff_text.replace("\r\n", "\n").strip("\n")
    # Strip optional markdown fence
    fence = re.match(r"^```(?:diff|patch)?\s*\n(.*?)\n```$", raw_diff, re.DOTALL)
    if fence:
        raw_diff = fence.group(1)

    diff_lines = raw_diff.splitlines()
    hunks: list[tuple[int, list[str]]] = []
    i = 0
    while i < len(diff_lines):
        line = diff_lines[i]
        m = _HUNK_RE.match(line)
        if m:
            old_start = int(m.group(1))
            i += 1
            body: list[str] = []
            while i < len(diff_lines) and not _HUNK_RE.match(diff_lines[i]):
                if diff_lines[i].startswith(("--- ", "+++ ")):
                    break
                if diff_lines[i].startswith("\\ No newline"):
                    i += 1
                    continue
                body.append(diff_lines[i])
                i += 1
            hunks.append((old_start, body))
        else:
            i += 1

    if not hunks:
        return EditApplyResult(
            ok=False,
            error="No valid `@@ -old +new @@` hunk headers found in unified diff.",
            failure_category="parse_error",
        )

    out_lines = list(orig_lines)
    offset = 0
    for old_start, body in hunks:
        expected_old: list[str] = []
        replacement: list[str] = []
        for entry in body:
            if entry == "":
                # Empty context line
                expected_old.append("")
                replacement.append("")
            elif entry.startswith(" "):
                expected_old.append(entry[1:])
                replacement.append(entry[1:])
            elif entry.startswith("-"):
                expected_old.append(entry[1:])
            elif entry.startswith("+"):
                replacement.append(entry[1:])
            else:
                return EditApplyResult(
                    ok=False,
                    error=f"Invalid unified diff line prefix: {entry!r}",
                    failure_category="parse_error",
                )

        target_idx = max(0, old_start - 1 + offset)
        # Try exact header position first, then bounded +/-3 line search if unique
        matched_idx: int | None = None
        if expected_old:
            if out_lines[target_idx : target_idx + len(expected_old)] == expected_old:
                matched_idx = target_idx
            else:
                candidates = []
                low = max(0, target_idx - 3)
                high = min(len(out_lines) - len(expected_old), target_idx + 3)
                for cand in range(low, high + 1):
                    if out_lines[cand : cand + len(expected_old)] == expected_old:
                        candidates.append(cand)
                if len(candidates) == 1:
                    matched_idx = candidates[0]
        else:
            matched_idx = min(target_idx, len(out_lines))

        if matched_idx is None:
            return EditApplyResult(
                ok=False,
                error=f"Unified diff hunk at line {old_start} did not match file context.",
                failure_category="context_mismatch",
            )

        out_lines[matched_idx : matched_idx + len(expected_old)] = replacement
        offset += len(replacement) - len(expected_old)

    after = "\n".join(out_lines) + ("\n" if had_trailing_nl else "")
    diff, changed = _make_diff_and_changed_lines(path, norm_orig, after)
    return EditApplyResult(ok=True, new_content=after, diff=diff, changed_line_numbers=changed)


def _parse_ref(ref: str, lines: list[str]) -> tuple[int | None, str | None, str | None]:
    if not isinstance(ref, str):
        return None, None, "Reference must be a string 'LINE:HASH'."
    m = _HASHLINE_REF_RE.match(ref)
    if not m:
        return None, None, f"Invalid hashline reference {ref!r}; expected 'LINE:HASH' (e.g. '12:a1b2')."
    line_num = int(m.group(1))
    given_hash = m.group(2).lower()
    if line_num < 1 or line_num > len(lines):
        return None, "line_out_of_range", f"Line {line_num} out of range (1..{len(lines)})."
    actual_hash = compute_line_hash(lines[line_num - 1])
    if actual_hash != given_hash:
        return (
            None,
            "hash_mismatch",
            f"Hash mismatch at line {line_num}: expected {actual_hash}, got {given_hash}.",
        )
    return line_num, None, None


def apply_hashline_ops(path: str, original: str, ops: list[dict[str, Any]]) -> EditApplyResult:
    """Apply validated hashline operations in reverse line order so earlier line numbers never shift."""
    norm_orig = original.replace("\r\n", "\n")
    had_trailing_nl = norm_orig.endswith("\n")
    lines = norm_orig.splitlines()

    if not isinstance(ops, list) or not ops:
        return EditApplyResult(ok=False, error="ops must be a non-empty list.", failure_category="parse_error")

    resolved_ops: list[tuple[int, int, str, list[str]]] = []
    for op_item in ops:
        if not isinstance(op_item, dict):
            return EditApplyResult(ok=False, error="Each op must be an object.", failure_category="parse_error")
        kind = str(op_item.get("op") or "").strip().lower()
        if kind not in {"replace", "insert_after", "delete"}:
            return EditApplyResult(
                ok=False,
                error=f"Unknown hashline op {kind!r}; expected replace, insert_after, or delete.",
                failure_category="parse_error",
            )
        start_ln, cat, err = _parse_ref(op_item.get("start_ref", ""), lines)
        if err or start_ln is None:
            return EditApplyResult(ok=False, error=err, failure_category=cat or "parse_error")

        end_ref = op_item.get("end_ref")
        if end_ref:
            end_ln, cat2, err2 = _parse_ref(end_ref, lines)
            if err2 or end_ln is None:
                return EditApplyResult(ok=False, error=err2, failure_category=cat2 or "parse_error")
        else:
            end_ln = start_ln

        if end_ln < start_ln:
            return EditApplyResult(
                ok=False,
                error=f"end_ref line {end_ln} is before start_ref line {start_ln}.",
                failure_category="invalid_edit",
            )

        raw_new = op_item.get("new_lines", [])
        if raw_new is None:
            raw_new = []
        if not isinstance(raw_new, list) or not all(isinstance(x, str) for x in raw_new):
            return EditApplyResult(
                ok=False,
                error="new_lines must be a list of strings.",
                failure_category="parse_error",
            )
        # Strip accidental `LINE:HASH|` prefixes if model echoed them
        cleaned_new = [re.sub(r"^\d+:[0-9a-fA-F]{4}\|", "", ln) for ln in raw_new]
        resolved_ops.append((start_ln, end_ln, kind, cleaned_new))

    # Reject overlapping ranges
    by_start = sorted(resolved_ops, key=lambda x: (x[0], x[1]))
    for idx in range(len(by_start) - 1):
        if by_start[idx][1] >= by_start[idx + 1][0] and by_start[idx][2] != "insert_after":
            return EditApplyResult(
                ok=False,
                error="Overlapping hashline edit ranges.",
                failure_category="invalid_edit",
            )

    # Apply bottom-to-top so line numbers remain exact
    out = list(lines)
    for start_ln, end_ln, kind, new_lines in sorted(resolved_ops, key=lambda x: x[0], reverse=True):
        if kind == "replace":
            out[start_ln - 1 : end_ln] = new_lines
        elif kind == "delete":
            out[start_ln - 1 : end_ln] = []
        elif kind == "insert_after":
            out[end_ln:end_ln] = new_lines

    after = "\n".join(out) + ("\n" if had_trailing_nl else "")
    diff, changed = _make_diff_and_changed_lines(path, norm_orig, after)
    return EditApplyResult(ok=True, new_content=after, diff=diff, changed_line_numbers=changed)
