"""Host-side write scopes derived from the planner's own allocation ("plan_owns" policy).

The planner owns work allocation; the host owns file permissions. Under the `plan_owns` policy each assignment
may modify only the existing repository files that its brief names in its ownership field ("Owns", "What it
owns", ...). New files (for example a worker's own tests) are always allowed. An assignment whose ownership field
names no existing file is unrestricted, so integration and verification owners can repair cross-module problems.
Every scope records where it came from, so an auditor can check the derivation against the verbatim plan.

The `plan_owns_shared` policy derives the same scopes and additionally lists, for every restricted assignment, the
existing non-test files that no restricted assignment owns (`shared_existing`). Those files stay writable for every
worker, so a component the plan did not allocate is never locked out; ownership itself is unchanged. The host limits
sharing to the task's baseline files that no earlier round owned (`shareable`), so a repair round cannot rewrite
work that earlier owners completed, and files workers created stay their creators' work.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from .attribution import is_test_file
from .types import Assignment

SCOPE_NONE = "none"
SCOPE_PLAN_OWNS = "plan_owns"
SCOPE_PLAN_OWNS_SHARED = "plan_owns_shared"
SCOPE_POLICIES = (SCOPE_NONE, SCOPE_PLAN_OWNS, SCOPE_PLAN_OWNS_SHARED)

_OWN_LABEL = re.compile(r"(?i)^\W*(what\s+(it|they|you)\s+owns?|owns?|ownership|owned\s+files?|files?\s+owned)\b")
_FIELD_LABEL = re.compile(r"^\s*(?:[-*]\s*)?(?:\*\*|__)?[A-Z][A-Za-z /&'()-]{1,40}(?:\*\*|__)?\s*[:–-]")
_PATH_TOKEN = re.compile(r"[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+")
# "Files you may change: <value>", or the label alone on its line (bold or as a heading, with or without a colon)
# with the value on the following lines (J40, J51).
_FILES_LINE = re.compile(r"(?im)^[\s>*_`#-]*files\s+you\s+may\s+change[*_`\t ]*(?::[ \t]*(?P<value>.*)|$)")
_NONE_VALUE = re.compile(r"(?i)^\W*(none|no files?|nothing|n/a)\b")


def files_line(brief: str) -> str | None:
    """Return the value of the planner's last 'Files you may change:' line, or None when absent.

    When the label stands alone (e.g. "**Files you may change:**" with the files below it), the value is the
    following non-empty lines up to a blank line, a separator or the next field label (bullets allowed)."""
    matches = list(_FILES_LINE.finditer(brief))
    if not matches:
        return None
    match = matches[-1]
    value = (match.group("value") or "").strip()
    if value.strip("*_` "):
        return value
    collected: list[str] = []
    for line in brief[match.end():].splitlines()[1:]:
        stripped = line.strip()
        if not stripped:
            if collected:
                break
            continue
        if stripped.startswith(("---", "#")) or _FIELD_LABEL.match(line):
            break
        collected.append(stripped.lstrip("-*• ").strip())
        if len(collected) >= 8:
            break
    return ", ".join(collected) if collected else value


@dataclass
class WriteScope:
    assignment_index: int
    heading: str
    policy: str
    allowed_existing: list[str] | None  # None = unrestricted
    source: str  # owns_field | unrestricted_no_owned_files | policy_none
    ownership_text: str = ""
    notes: list[str] = field(default_factory=list)
    # plan_owns_shared only: existing non-test files no restricted assignment owns (writable, never "owned").
    shared_existing: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if not data["shared_existing"]:
            del data["shared_existing"]  # records of the other policies keep their original shape
        return data


def ownership_text(brief: str) -> str:
    """Return the brief's ownership field (label line plus its continuation lines), or ''."""
    lines = brief.splitlines()
    out: list[str] = []
    capturing = False
    for line in lines:
        stripped = line.strip().lstrip("-*• ").strip()
        plain = stripped.replace("**", "").replace("__", "")
        if _OWN_LABEL.match(plain):
            capturing = True
            out.append(line)
            continue
        if capturing:
            if not line.strip():
                if out and out[-1].strip():
                    out.append(line)
                continue
            if _FIELD_LABEL.match(line) and not _OWN_LABEL.match(plain):
                break
            out.append(line)
    return "\n".join(out).strip()


def mentioned_files(text: str, repo_files: Iterable[str]) -> list[str]:
    repo = {path.replace("\\", "/"): path for path in repo_files}
    by_name: dict[str, list[str]] = {}
    for path in repo:
        by_name.setdefault(path.rsplit("/", 1)[-1], []).append(path)
    found: list[str] = []
    for token in _PATH_TOKEN.findall(text.replace("`", " ")):
        norm = token.replace("\\", "/").strip("./")
        candidates = [norm] if norm in repo else by_name.get(norm.rsplit("/", 1)[-1], [])
        for candidate in candidates:
            if candidate not in found:
                found.append(candidate)
    return found


def derive_write_scopes(assignments: list[Assignment], repo_files: Iterable[str], *, policy: str,
                        protected: Iterable[str] = (), shareable: Iterable[str] | None = None) -> dict[int, WriteScope]:
    """Per-assignment write scopes. `shareable` (plan_owns_shared only) limits which files may become shared, for
    example to the task's baseline files that no earlier round owned; None means every repository file."""
    if policy not in SCOPE_POLICIES:
        raise ValueError(f"Unknown scope policy {policy!r}")
    files = [f for f in repo_files]
    protected_set = set(protected)
    scopes: dict[int, WriteScope] = {}
    for assignment in assignments:
        if policy == SCOPE_NONE:
            scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, None, "policy_none")
            continue
        declared = files_line(assignment.brief)
        if declared is not None:
            if _NONE_VALUE.match(declared.replace("*", "").replace("`", "")):
                scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, [],
                                                      "files_line_none", declared,
                                                      ["existing files read-only; new files allowed"])
                continue
            named = [f for f in mentioned_files(declared, files) if f not in protected_set]
            if named:
                scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, sorted(named),
                                                      "files_line", declared)
                continue
            if _PATH_TOKEN.search(declared.replace("`", " ")):
                # Only new (not yet existing) files are declared: existing files stay read-only.
                scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, [],
                                                      "files_line_new_only", declared,
                                                      ["declared files do not exist yet; existing files read-only"])
                continue
            scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, None,
                                                  "files_line_unmapped", declared,
                                                  ["declared value names no file; unrestricted"])
            continue
        owned_text = ownership_text(assignment.brief)
        owned = [f for f in mentioned_files(owned_text, files) if f not in protected_set]
        if owned:
            scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, sorted(owned),
                                                  "owns_field", owned_text)
        else:
            note = "ownership field names no existing repository file" if owned_text else "no ownership field"
            scopes[assignment.index] = WriteScope(assignment.index, assignment.heading, policy, None,
                                                  "unrestricted_no_owned_files", owned_text, [note])
    if policy == SCOPE_PLAN_OWNS_SHARED:
        owned_paths = {path for scope in scopes.values() for path in scope.allowed_existing or []}
        eligible = set(files) if shareable is None else set(shareable) & set(files)
        shared = sorted(f for f in eligible if f not in protected_set and f not in owned_paths and not is_test_file(f))
        for scope in scopes.values():
            if scope.allowed_existing is not None and shared:
                scope.shared_existing = list(shared)
                scope.notes.append("files no assignment owns stay writable (shared)")
    return scopes
