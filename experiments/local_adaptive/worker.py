"""Plain-text worker sessions for Experiment 8.

A worker is one fresh session of a small local coding model. It edits a workspace through a plain-text
action protocol (READ / WRITE / RUN_TESTS / DONE, optionally DELEGATE): whole files travel in fenced code
blocks instead of JSON tool arguments, Python writes are syntax-checked before they touch disk, and every
action result is fed back as the next user message. The model is reached only through an injectable
`chat_fn` with the `transport.stream_chat` signature, so tests never touch a real model.

Session statuses: done | turns_exhausted | stagnated | stalled | model_error | protocol_failure | cancelled.
`stagnated` (opt-in via `WorkerSettings.stagnation_limit`) is an outcome like `turns_exhausted`, not a runtime
error. Host feedback versions: f1 (summary + output tail) and f2 (f1 preceded by extracted failure details).
"""

from __future__ import annotations

import ast
import json
import os
import re
import threading
import time
import warnings
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable

from . import transport
from . import workspace as ws
from .attribution import attribute_failures, is_test_file
from .types import (
    ROLE_WORKER,
    Assignment,
    RoleConfig,
    TestRunSummary,
    WorkerSessionResult,
    canonical_json,
    sha256_text,
)

ChatFn = Callable[..., transport.StreamResult]
DelegateFn = Callable[[str, str], dict[str, Any]]

CHARS_PER_TOKEN = 3.5
MAX_WRITE_BYTES = ws.MAX_FILE_BYTES
TEST_EXCERPT_CHARS = 3500
READ_MAX_CHARS = 40_000
HANDOFF_NOTE_CHARS = 2000
ACTION_NOTE_CHARS = 240
COMPACT_BODY_CHARS = 800
COMPACT_HEAD_CHARS = 400
FAILURE_DETAILS_CHARS = 1500
FAILURE_DETAILS_TESTS = 3
ATTRIBUTION_TESTS = 15
FEEDBACK_VERSIONS = ("f1", "f2", "f3", "f4", "f5")
DONE_CHECK_MODES = ("once", "scoped", "public", "given")
GIVEN_TEST_MODES = ("public", "given")  # done-check modes in which only given tests can refuse DONE
SPEC_REVIEW_VERSIONS = ("off", "s1", "s2", "t1")
FOCUSED_DETAILS_TESTS = 5

STATUS_DONE = "done"
STATUS_TURNS_EXHAUSTED = "turns_exhausted"
STATUS_STAGNATED = "stagnated"
STATUS_STALLED = "stalled"
STATUS_MODEL_ERROR = "model_error"
STATUS_PROTOCOL_FAILURE = "protocol_failure"
STATUS_CANCELLED = "cancelled"
STATUS_TOOLING_ERROR = "tooling_error"  # the host test runner failed; not a worker outcome

KIND_READ = "read"
KIND_WRITE = "write"
KIND_RUN_TESTS = "run_tests"
KIND_DONE = "done"
KIND_DELEGATE = "delegate"
KIND_INVALID = "invalid"
KIND_COMPACTION = "compaction"
KIND_STAGNATION_NUDGE = "stagnation_nudge"
KIND_STAGNATION_STOP = "stagnation_stop"
KIND_DONE_CHECK = "done_check"
WRITTEN_TEST_ADVICE = ("Work out each expected value from the user request. If a test contradicts the request, correct or "
                       "delete the test; never change code that follows the request to satisfy it. These tests do not "
                       "block DONE.")
KIND_SPEC_REVIEW = "spec_review"
NOTE_OUTSIDE_WRITE_SCOPE = "outside_write_scope"

DONE_CHECK_ADVICE = (
    "If any failure comes from code you are allowed to change, fix it now. If every remaining failure belongs to "
    "another assignment, reply DONE again and name the responsible assignment in your note."
)

NO_PROGRESS_NOTE = (
    "No progress: your last changes did not change the result. Read the failure details above, change the code "
    "that produces the wrong value, or reply DONE with a note describing what is still failing."
)

FILE_PLACEHOLDER = "[earlier file content omitted]"
OUTPUT_PLACEHOLDER = "[earlier test output omitted]"

# Worker system prompts. A version is immutable once used in a measured run; new behavior gets a new key.
WORKER_PROMPT_W1 = """You are a coding agent working in a small Python repository. You act only through plain-text actions. The host carries out each action and replies with the result.

Reply with exactly one action per message. Start the reply with the action keyword.

READ <path>
Shows the current content of a file.

WRITE <path>
```python
<the complete new content of the file>
```
Creates or replaces the file. The code block must contain the whole file (every import, class and function), never a fragment, a diff or a placeholder such as "rest unchanged". Python files with a syntax error are rejected.

RUN_TESTS
Runs all tests. RUN_TESTS <path> runs one test file.

DONE
<handoff note>
Ends your session. The handoff note says what you changed and what you checked.

Rules:
- Do the work in your assignment. The user request is the source of truth for names and behavior.
- After you write code, run the tests. Fix the failures you are responsible for.
- Never write to protected files; they are read-only.
- Keep public names (modules, classes, functions, methods, parameters) exactly as the request specifies.
- Keep replies short: give the action, not long explanations.
- When your part is finished and checked, reply DONE with a handoff note saying what you changed and what you checked."""

_DELEGATE_ACTION_TEXT = """DELEGATE <short title>
<brief>
Hands a self-contained piece of work to a fresh helper session that has its own memory and works in the same repository. The brief must state the goal, the files involved and how to check the result. The host replies with the helper's status, changed files and handoff note.

"""

DELEGATE_PROMPT_SUFFIX = "_delegate"

# w2 = w1 byte-for-byte plus team rules; evidence: a "discover the layout" worker implemented the whole request.
_TEAM_RULES_TEXT = """Team rules:
- You are one member of a team. The lead planner gave different parts of this request to different workers, who run one after another.
- Do your own assignment only. Do not implement work that belongs to another assignment, even if it is missing; mention it in your handoff note instead.
- If your assignment is to check or test, report the problems you find and fix only what your assignment asks you to fix."""

WORKER_PROMPT_W2 = WORKER_PROMPT_W1 + "\n\n" + _TEAM_RULES_TEXT

# w3 = w2 plus testing rules; evidence: an owner blamed a protected file and stopped with its own test failing.
_TESTING_RULES_TEXT = """Testing rules:
- Protected files are correct and never change; if a test fails, look for the cause in the code you are allowed to change.
- Before DONE, run the tests; if a failure is caused by code you own, fix it first."""

WORKER_PROMPT_W3 = WORKER_PROMPT_W2 + "\n\n" + _TESTING_RULES_TEXT

# w4 = w3 plus a checking rule; evidence: in a fresh High -> Qwen 7B run the public smoke tests passed while 6 of 7
# hidden failures violated checks written in the workers' own briefs, which no worker ever executed.
_CHECKING_RULES_TEXT = """Checking rule:
- Before DONE, turn the checks in your brief, and the examples in the user request about your part, into assertions in a new test file whose name starts with test_ and ends with _checks.py. Run the tests and fix your code until your checks pass.
- The user request is the source of truth: if a check in your brief disagrees with the user request, follow the request and leave that check out."""

WORKER_PROMPT_W4 = WORKER_PROMPT_W3 + "\n\n" + _CHECKING_RULES_TEXT

# Team-aware versions: their team rules are sent only for a real team (two or more assignments), so every arm
# can be configured with the same version.
TEAM_PROMPT_VERSIONS = frozenset({"w2", "w3", "w4"})
# Versions whose initial message states which files the worker may change.
SCOPE_PROMPT_VERSIONS = frozenset({"w3", "w4"})


def _with_delegate(template: str) -> str:
    return template.replace("Rules:\n", _DELEGATE_ACTION_TEXT + "Rules:\n", 1)


WORKER_SYSTEM_PROMPTS: dict[str, str] = {
    "w1": WORKER_PROMPT_W1,
    # Same as w1 plus the DELEGATE action; sent only when delegation is actually available (free delegation arm).
    "w1" + DELEGATE_PROMPT_SUFFIX: _with_delegate(WORKER_PROMPT_W1),
    "w2": WORKER_PROMPT_W2,
    "w2" + DELEGATE_PROMPT_SUFFIX: _with_delegate(WORKER_PROMPT_W2),
    "w3": WORKER_PROMPT_W3,
    "w3" + DELEGATE_PROMPT_SUFFIX: _with_delegate(WORKER_PROMPT_W3),
    "w4": WORKER_PROMPT_W4,
    "w4" + DELEGATE_PROMPT_SUFFIX: _with_delegate(WORKER_PROMPT_W4),
}

# Text that team-aware keys send without a real team: the same prompt minus the team rules.
_SOLO_SYSTEM_PROMPTS: dict[str, str] = {
    "w2": WORKER_PROMPT_W1,
    "w2" + DELEGATE_PROMPT_SUFFIX: WORKER_SYSTEM_PROMPTS["w1" + DELEGATE_PROMPT_SUFFIX],
    "w3": WORKER_PROMPT_W1 + "\n\n" + _TESTING_RULES_TEXT,
    "w3" + DELEGATE_PROMPT_SUFFIX: _with_delegate(WORKER_PROMPT_W1 + "\n\n" + _TESTING_RULES_TEXT),
    "w4": WORKER_PROMPT_W1 + "\n\n" + _TESTING_RULES_TEXT + "\n\n" + _CHECKING_RULES_TEXT,
    "w4" + DELEGATE_PROMPT_SUFFIX: _with_delegate(WORKER_PROMPT_W1 + "\n\n" + _TESTING_RULES_TEXT + "\n\n"
                                                  + _CHECKING_RULES_TEXT),
}

FORMAT_REMINDER = """Reply with exactly one action, in one of these forms:

READ <path>

WRITE <path>
```python
<the complete file content>
```

RUN_TESTS

DONE
<handoff note: what you changed and what you checked>"""

FORMAT_REMINDER_DELEGATE = "\n\nDELEGATE <short title>\n<brief for the helper>"

MSG_NO_ACTION = "Your reply did not contain an action."
MSG_CODE_WITHOUT_WRITE = (
    "Your reply contains a code block but no WRITE line. To save a file, put WRITE <path> on its own line "
    "directly before the code block."
)
MSG_LENGTH_NO_ACTION = "Your reply reached the output limit before any action was complete. Reply with one short action."
MSG_CUT_OFF = "Your reply was cut off before the code block ended; write the complete file again, more concisely."
MSG_UNCLOSED = (
    "Your reply ended before the code block was closed; write the complete file again and close the code "
    "block with ```."
)
MSG_MISSING_BLOCK = "WRITE {path} must be followed by a fenced code block that contains the complete file."
MSG_MISSING_PATH = "{keyword} needs a file path on the same line, for example {keyword} <path>."
MSG_DELEGATE_UNAVAILABLE = (
    "DELEGATE is not available in this session; do the work yourself with READ, WRITE, RUN_TESTS and DONE."
)
MSG_DELEGATE_EMPTY = "DELEGATE needs a short title on the same line and a brief on the following lines."


@dataclass
class WorkerSettings:
    """Per-session limits and protocol options (recorded in the transcript header)."""

    max_turns: int = 30
    max_invalid_streak: int = 3
    test_timeout_s: float = 180.0
    compaction_trigger_ratio: float = 0.70  # of cfg.num_ctx, using estimated tokens = chars / 3.5
    keep_recent_exchanges: int = 3
    max_file_chars_in_context: int = 12000
    system_prompt_version: str = "w1"
    allow_delegate: bool = False
    max_delegations: int = 4
    # Opt-in host features; the defaults reproduce the original behavior exactly.
    feedback_version: str = "f1"  # "f2": failure details first; "f3": f2 + which files each failing test uses;
    # "f4": for scoped workers, details only for failing tests that use the worker's files (others listed by owner);
    # "f5": f4 + the values the program had at the line where it stopped (J83)
    stagnation_limit: int = 0  # > 0: nudge after this many no-progress turns, stop ("stagnated") at twice as many
    # Also count a WRITE that restores any content this file already had in the session (oscillation) as no progress.
    stagnation_revisits: bool = False
    # Also count a test run whose outcome (failing ids, timeout, all passed) was already seen earlier in the session
    # as no progress, even when the code text changed (behavioral oscillation).
    stagnation_outcome_revisits: bool = False
    # End the session ("stagnated") at the first reply whose every WRITE re-sends content this worker already sent. In the
    # 146 recorded 14B sessions that did this, 6 ever passed more tests afterwards, for 78 more hours (J84). The next
    # attempt starts without the repeated code in its context and samples at the escalation temperature.
    stop_on_repeat: bool = False
    # End the session as done once a run of all tests shows every given test passing (fix rounds for given tests).
    finish_on_given: bool = False
    done_check: bool = False  # refuse the first DONE once while the latest test result fails or is out of date
    # "once": the check above; "scoped": refuse DONE only while failing tests use files this worker may change
    # (or the result is out of date), at most `done_check_max_refusals` times per session; "public": like "scoped",
    # but only given (protected) tests can refuse DONE. A test written during the run can be wrong, and a worker
    # blocked by its own wrong test changed correct code to satisfy it (J72). "given": like "public", but the host runs
    # all tests itself when the worker's last run is missing, out of date or left tests out (J83: a worker that ran only its own
    # test file finished with a given test failing), and the result names given tests left failing (unfinished_tests).
    done_check_mode: str = "once"
    done_check_max_refusals: int = 2
    # Once per session, at the first otherwise-accepted DONE of a worker that wrote code, quote request paragraphs
    # and ask for a requirement-by-requirement comparison. "s1": paragraphs mentioning the worker's names;
    # "s2": paragraphs defining its API (qualified `module.name`, else s1's), naming the files it may change;
    # "t1": a worker that wrote code but no test file is asked to write one from its brief's checks and the request
    # (quoting s2's paragraphs) and to make it pass; the file joins the team tests (journal J58).
    spec_review: str = "off"
    # Sampling escalation (needs stagnation_limit > 0): while the no-progress streak is at least `escalation_after`,
    # model calls use `escalation_temperature` instead of the configured temperature (a stuck worker at low
    # temperature re-sends byte-identical code, J32). None keeps the configured sampling for every call.
    escalation_temperature: float | None = None
    escalation_after: int = 2
    # With escalation, also replace top_p: the runtime applies top-p before temperature, so at top_p 0.9 a confident
    # model keeps a single candidate token and stays deterministic at any temperature (J34). None keeps top_p.
    escalation_top_p: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ParsedAction:
    """One action found in a model reply. `kind` is read | write | run_tests | done | delegate | invalid."""

    kind: str
    path: str | None = None  # READ/WRITE path or RUN_TESTS target
    content: str | None = None  # WRITE: complete file content
    note: str | None = None  # DONE: handoff note; DELEGATE: brief
    title: str | None = None  # DELEGATE: short title
    error: str | None = None  # invalid: message for the model
    reason: str | None = None  # invalid: machine-readable cause


def system_prompt_key(settings: WorkerSettings, *, delegation_enabled: bool) -> str:
    """Prompt version actually sent: the configured version, switched to its DELEGATE variant only when delegation is live."""
    base = _base_version(settings.system_prompt_version)
    key = base + DELEGATE_PROMPT_SUFFIX if delegation_enabled else base
    if key not in WORKER_SYSTEM_PROMPTS:
        raise KeyError(f"Unknown worker system prompt version {key!r}")
    return key


def _base_version(version: str) -> str:
    return version[: -len(DELEGATE_PROMPT_SUFFIX)] if version.endswith(DELEGATE_PROMPT_SUFFIX) else version


def _has_team(team: list[dict[str, Any]] | None) -> bool:
    return bool(team) and len(team or []) >= 2


def system_prompt_text(key: str, *, team: list[dict[str, Any]] | None = None) -> str:
    """Text actually sent for a prompt key; team-aware keys (w2, w3 and their _delegate forms) drop the team rules
    without a real team (fewer than two assignments)."""
    if key in _SOLO_SYSTEM_PROMPTS and not _has_team(team):
        return _SOLO_SYSTEM_PROMPTS[key]
    return WORKER_SYSTEM_PROMPTS[key]


def estimate_tokens(messages: Iterable[dict[str, Any]]) -> int:
    """Context estimate used for compaction: all message characters / 3.5."""
    return int(sum(len(str(m.get("content") or "")) for m in messages) / CHARS_PER_TOKEN)


# --------------------------------------------------------------------------------------------- formatting

_LANGS = {".py": "python", ".md": "markdown", ".json": "json", ".toml": "toml", ".txt": "text", ".cfg": "ini",
          ".ini": "ini", ".yaml": "yaml", ".yml": "yaml", ".sh": "bash", ".csv": "csv"}


def _lang_for(path: str) -> str:
    return _LANGS.get(PurePosixPath(path).suffix.lower(), "")


def _fence(content: str, lang: str = "") -> str:
    """Fence `content`, using a fence longer than any backtick run inside it."""
    longest = max((len(m.group(0)) for m in re.finditer(r"`{3,}", content)), default=0)
    fence = "`" * max(3, longest + 1)
    body = content if not content or content.endswith("\n") else content + "\n"
    return f"{fence}{lang}\n{body}{fence}"


def _line_count(text: str) -> int:
    return len(text.splitlines())


def _bounded(text: str, limit: int, marker: str = " [truncated]") -> str:
    return text if len(text) <= limit else text[:limit].rstrip() + marker


def _normalize_paths(paths: Iterable[str]) -> list[str]:
    return sorted({ws.safe_relpath(p) for p in paths})


# --------------------------------------------------------------------------------------- initial message

def _handoff_section(handoffs: list[dict[str, Any]]) -> str:
    if not handoffs:
        return "# Notes from earlier workers\nNone, you are the first worker."
    blocks = ["# Notes from earlier workers"]
    for number, item in enumerate(handoffs, 1):
        heading = str(item.get("heading") or f"Worker {number}").strip().lstrip("#").strip()
        changed = [str(p) for p in item.get("changed_files") or []]
        changed_text = ", ".join(changed[:30]) + (f" (and {len(changed) - 30} more)" if len(changed) > 30 else "")
        note = str(item.get("note") or "").strip()
        blocks.append("\n".join([
            f"## {number}. {heading}",
            f"Status: {item.get('status') or 'unknown'}",
            f"Changed files: {changed_text or 'none'}",
            f"Note: {_bounded(note, HANDOFF_NOTE_CHARS) if note else '(no note)'}",
        ]))
    return "\n\n".join(blocks)


def _repository_section(repo_files: dict[str, str], protected_folded: set[str], limit: int) -> str:
    if not repo_files:
        return "# Repository files\nThe repository has no files yet."
    listing: list[str] = []
    shown: list[str] = []
    for rel in sorted(repo_files):
        content = repo_files[rel]
        protected = rel.casefold() in protected_folded
        tags = [f"{_line_count(content)} lines" if content else "empty"]
        if protected:
            tags.append("protected, read-only")
        if len(content) > limit:
            tags.append(f"not shown here; use READ {rel}")
        else:
            title = f"## {rel}" + (" (protected, read-only)" if protected else "")
            shown.append(f"{title}\n{_fence(content, _lang_for(rel)) if content else '(empty file)'}")
        listing.append(f"- {rel} ({', '.join(tags)})")
    return "\n\n".join(["# Repository files", "\n".join(listing), *shown])


def _how_to_act(settings: WorkerSettings) -> str:
    lines = [
        "# How to act",
        "Reply with exactly one action per message:",
        "- READ <path> shows a file.",
        "- WRITE <path> followed by a fenced code block saves a file. A WRITE replaces the whole file, so the "
        "block must contain the complete file.",
        "- RUN_TESTS runs the tests (RUN_TESTS <path> runs one test file).",
        "- DONE followed by your handoff note ends your session.",
    ]
    if settings.allow_delegate:
        times = "time" if settings.max_delegations == 1 else "times"
        lines.append(f"- DELEGATE <short title> followed by a brief hands a self-contained piece of work to a fresh "
                     f"helper session (at most {settings.max_delegations} {times}).")
    lines.append("Protected files are read-only. Run the tests after you write code.")
    return "\n".join(lines)


def _team_state(item: dict[str, Any]) -> str:
    state = str(item.get("state") or "pending")
    if state == "current":
        return "this is you"
    if state == "pending":
        return "later"
    if state != "done":
        return state
    status = item.get("status")
    label = "done" if status in (None, "", "done") else f"ended with status {status}"
    changed = [str(p) for p in item.get("changed_files") or []]
    if not changed:
        return f"{label} (no files changed)"
    files = ", ".join(changed[:8]) + (f" and {len(changed) - 8} more" if len(changed) > 8 else "")
    return f"{label} (changed: {files})"


def _team_section(team: list[dict[str, Any]] | None) -> str | None:
    """The run order of all assignments with this worker marked; omitted for a one-member team."""
    if team is None or not _has_team(team):
        return None
    lines = ["# Team", f"The lead planner split this request into {len(team)} assignments, run in this order:"]
    for number, item in enumerate(team, 1):
        heading = str(item.get("heading") or f"Assignment {item.get('index', number)}").strip().lstrip("#").strip()
        lines.append(f"{number}. {heading} — {_team_state(item)}")
    return "\n".join(lines)


def _unique_paths(paths: Iterable[str]) -> list[str]:
    """Normalized paths in their given order, without duplicates (case-insensitive); invalid paths are skipped."""
    seen: set[str] = set()
    out: list[str] = []
    for path in paths:
        try:
            rel = ws.safe_relpath(path)
        except ws.WorkspacePathError:
            continue
        if rel.casefold() not in seen:
            seen.add(rel.casefold())
            out.append(rel)
    return out


def _scope_line(write_scope: list[str] | None, protected_folded: set[str], shared: list[str] | None = None) -> str:
    if write_scope is None:
        return "Files you may change: any file except protected ones"
    files = [p for p in _unique_paths(write_scope) if p.casefold() not in protected_folded]
    if not files:
        line = "Files you may change: no existing files (only new files you create)"
    else:
        line = f"Files you may change: {', '.join(files)} (and new files you create)"
    own = {p.casefold() for p in files}
    extra = [p for p in _unique_paths(shared or []) if p.casefold() not in protected_folded and p.casefold() not in own]
    if extra:
        line += ("\nFiles no assignment owns (you may also change them when the cause of a failure is there): "
                 + ", ".join(extra))
    return line


def build_initial_user_message(
    *,
    request: str,
    assignment: Assignment,
    handoffs: list[dict[str, Any]],
    repo_files: dict[str, str],
    protected_paths: set[str],
    settings: WorkerSettings,
    team: list[dict[str, Any]] | None = None,
    write_scope: list[str] | None = None,
    shared_files: list[str] | None = None,
) -> str:
    """First user message: request, (w2+) team, assignment, earlier handoffs, repository context and the action reminder.

    `team` is rendered only for team-aware prompt versions (w2, w3) and the write scope only for w3 (with the
    files no assignment owns, when the host shares them); w1 messages are unchanged byte-for-byte.
    """
    protected_folded = {p.casefold() for p in _normalize_paths(protected_paths)}
    heading = assignment.heading.strip().lstrip("#").strip() or f"Assignment {assignment.index}"
    version = _base_version(settings.system_prompt_version)
    team_text = _team_section(team) if version in TEAM_PROMPT_VERSIONS else None
    assignment_text = f"# Your assignment\n## {heading}\n{assignment.brief}"
    if version in SCOPE_PROMPT_VERSIONS:
        assignment_text += "\n\n" + _scope_line(write_scope, protected_folded, shared_files)
    sections = [
        f"# User request\n{request}",
        *([team_text] if team_text else []),
        assignment_text,
        _handoff_section(handoffs),
        _repository_section(repo_files, protected_folded, settings.max_file_chars_in_context),
        _how_to_act(settings),
    ]
    return "\n\n".join(sections)


# ------------------------------------------------------------------------------------------------ parser

_FENCE_RE = re.compile(r"^(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_LABEL_RE = re.compile(
    r"^(?:\*\*|__)?(?:next\s+action|action|next\s+step|step(?:\s*\d+)?)(?:\*\*|__)?\s*[:\-–—]\s*(?:\*\*|__)?\s*",
    re.IGNORECASE,
)
_KEYWORD_RE = re.compile(
    r"^(?P<open>\*\*|__|`{1,3}|\*)?(?P<kw>run[ _-]?tests?|read|write|done|delegate)(?P<close>\*\*|__|`{1,3}|\*)?"
    r"(?=$|[\s:.,;!?()<>\[\]\"'`*\-–—])",
    re.IGNORECASE,
)
_PATH_PREFIX_RE = re.compile(r"^(?:\s|[:\-–—=]|\*+(?=[\s:]|$)|__(?=[\s:]|$))+")
_NOTE_PREFIX_RE = re.compile(r"^(?:\s|[:.,;!\-–—]|\*+(?=[\s:.,;!\-–—]|$)|__(?=[\s:.,;!\-–—]|$))+")
_PATH_RE = re.compile(r"[\w.\-/\\]+")
_TARGET_RE = re.compile(r"[\w.\-/\\]+(?:::[\w.\-\[\]]+)*")
_QUOTED_RE = re.compile(r"`([^`\s]+)`|\"([^\"\s]+)\"|'([^'\s]+)'")
_TOKEN_STRIP = "`'\"*<>[](){}"


@dataclass
class _Hit:
    kind: str
    rest: str
    strong: bool


def _open_fence(line: str) -> tuple[str, int, str] | None:
    """(fence, indent, info) when `line` opens a fenced block."""
    match = _FENCE_RE.match(line)
    if match is None:
        return None
    fence, info = match.group("fence"), match.group("info").strip()
    if fence[0] == "`" and "`" in info:
        return None  # inline code such as ```x``` on one line
    return fence, len(match.group("indent")), info


def _find_close(lines: list[str], start: int, fence: str) -> int | None:
    for index in range(start, len(lines)):
        stripped = lines[index].strip()
        if len(stripped) >= len(fence) and set(stripped) == {fence[0]}:
            return index
    return None


def _block_content(inner: list[str], indent: int) -> str:
    out: list[str] = []
    for line in inner:
        cut = 0
        while cut < indent and cut < len(line) and line[cut] == " ":
            cut += 1
        out.append(line[cut:])
    return "\n".join(out) + "\n" if out else ""


def _clean_token(token: str) -> str:
    previous = None
    while token and token != previous:
        previous = token
        token = token.strip(_TOKEN_STRIP).rstrip(",;:!?")
        if token.endswith(".") and not token.endswith(".."):
            token = token[:-1]
    return token


def _looks_like_path(token: str) -> bool:
    return (bool(token) and _PATH_RE.fullmatch(token) is not None
            and any(ch in token for ch in "./\\") and any(ch.isalnum() for ch in token))


def _extract_path(rest: str, *, strict: bool) -> str | None:
    text = _PATH_PREFIX_RE.sub("", rest).strip()
    if not text:
        return None
    tokens = text.split()
    first = _clean_token(tokens[0])
    if _looks_like_path(first):
        return first
    if strict:
        return None
    quoted = _QUOTED_RE.search(text)
    if quoted:
        candidate = _clean_token(next(group for group in quoted.groups() if group))
        if _looks_like_path(candidate):
            return candidate
    for token in tokens[1:4]:
        candidate = _clean_token(token)
        if _looks_like_path(candidate):
            return candidate
    return first or None


def _extract_target(rest: str) -> str | None:
    tokens = _NOTE_PREFIX_RE.sub("", rest).strip().split()
    if not tokens:
        return None
    first = _clean_token(tokens[0])
    if not first or _TARGET_RE.fullmatch(first) is None:
        return None
    if len(tokens) == 1 or any(ch in first for ch in "./\\") or "::" in first:
        return first
    return None


def _weak_line_is_action(kind: str, rest: str) -> bool:
    """Lower/title-case keywords without markup count only when the line cannot be ordinary prose."""
    if kind in (KIND_READ, KIND_WRITE):
        tokens = _PATH_PREFIX_RE.sub("", rest).split()
        return bool(tokens) and _looks_like_path(_clean_token(tokens[0]))
    if kind == KIND_RUN_TESTS:
        tokens = _NOTE_PREFIX_RE.sub("", rest).strip().rstrip(".!").split()
        return not tokens or (len(tokens) == 1 and _extract_target(tokens[0]) is not None
                              and any(ch in tokens[0] for ch in "./\\:"))
    stripped = rest.strip()
    if kind == KIND_DONE:
        return stripped.rstrip(".!").strip() == "" or stripped[:1] in (":", "-", "–", "—")
    return stripped[:1] in (":", "-", "–", "—")  # DELEGATE


def _classify_line(line: str) -> _Hit | None:
    """Return the action keyword at the start of `line` (after Markdown decoration), or None."""
    text = line.strip()
    if not text:
        return None
    labelled = False
    for _ in range(4):
        before = text
        text = re.sub(r"^>+\s*", "", text)
        text = re.sub(r"^#{1,6}\s*", "", text)
        text = re.sub(r"^(?:[-+•]|\*(?=\s)|\d{1,3}[.)])\s+", "", text)
        label = _LABEL_RE.match(text)
        if label:
            text = text[label.end():]
            labelled = True
        if text == before:
            break
    match = _KEYWORD_RE.match(text)
    if match is None:
        return None
    raw = match.group("kw")
    word = re.sub(r"[ _-]", "", raw.lower())
    kind = KIND_RUN_TESTS if word.startswith("runtest") else word
    rest = text[match.end():]
    strong = labelled or bool(match.group("open")) or raw.isupper() or "_" in raw
    if not strong and not _weak_line_is_action(kind, rest):
        return None
    return _Hit(kind, rest, strong)


def _build_action(hit: _Hit, lines: list[str], anchor: int, allow_delegate: bool) -> tuple[ParsedAction | None, int, bool]:
    """Turn a keyword hit into an action. Returns (action, next line index, stop parsing)."""
    total = len(lines)
    if hit.kind == KIND_READ:
        path = _extract_path(hit.rest, strict=not hit.strong)
        if path is None:
            return ParsedAction(KIND_INVALID, error=MSG_MISSING_PATH.format(keyword="READ"), reason="missing_path"), anchor + 1, False
        return ParsedAction(KIND_READ, path=path), anchor + 1, False
    if hit.kind == KIND_RUN_TESTS:
        return ParsedAction(KIND_RUN_TESTS, path=_extract_target(hit.rest)), anchor + 1, False
    if hit.kind == KIND_DONE:
        first = _NOTE_PREFIX_RE.sub("", hit.rest).strip()
        note = "\n".join([first, *lines[anchor + 1:]]).strip()
        return ParsedAction(KIND_DONE, note=note), total, True
    if hit.kind == KIND_DELEGATE:
        if not allow_delegate:
            return ParsedAction(KIND_INVALID, error=MSG_DELEGATE_UNAVAILABLE, reason="delegate_unavailable"), total, True
        title = _NOTE_PREFIX_RE.sub("", hit.rest).strip().strip("*`").strip()
        brief = "\n".join(lines[anchor + 1:]).strip()
        if not title and not brief:
            return ParsedAction(KIND_INVALID, error=MSG_DELEGATE_EMPTY, reason="delegate_empty"), total, True
        title = title or brief.splitlines()[0][:80]
        return ParsedAction(KIND_DELEGATE, title=title, note=brief or title), total, True
    # WRITE: the code block is the first fenced block after the WRITE line, before any other action line.
    path = _extract_path(hit.rest, strict=not hit.strong)
    block_start: int | None = None
    for index in range(anchor + 1, total):
        if _open_fence(lines[index]) is not None:
            block_start = index
            break
        if _classify_line(lines[index]) is not None:
            break
    if block_start is None:
        if path is None:
            return ParsedAction(KIND_INVALID, error=MSG_MISSING_PATH.format(keyword="WRITE"), reason="missing_path"), anchor + 1, False
        return ParsedAction(KIND_INVALID, path=path, error=MSG_MISSING_BLOCK.format(path=path), reason="missing_block"), anchor + 1, False
    fence, indent, _info = _open_fence(lines[block_start])  # type: ignore[misc]
    close = _find_close(lines, block_start + 1, fence)
    if close is None:
        return ParsedAction(KIND_INVALID, path=path, error=MSG_CUT_OFF, reason="unterminated_block"), total, True
    if path is None:
        return ParsedAction(KIND_INVALID, error=MSG_MISSING_PATH.format(keyword="WRITE"), reason="missing_path"), close + 1, False
    return ParsedAction(KIND_WRITE, path=path, content=_block_content(lines[block_start + 1:close], indent)), close + 1, False


def parse_actions(reply: str, *, allow_delegate: bool = False) -> list[ParsedAction]:
    """Find the actions in a model reply, in order. Pure and tolerant of Markdown decoration.

    Keywords are case-insensitive and may be wrapped in `**`, `__` or backticks, follow a heading `#`, a list
    bullet, or an "Action:" / "Next action:" label. Lower-case keywords without markup count only when the
    line cannot be ordinary prose (e.g. "Read models.py", "Done: ..."). Text inside fenced blocks is never an
    action, except a block whose only line is an action. DONE and DELEGATE consume the rest of the reply.
    Prose without any action yields an empty list.
    """
    lines = (reply or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    actions: list[ParsedAction] = []
    index = 0
    while index < len(lines):
        anchor = index
        fence = _open_fence(lines[index])
        if fence is not None:
            close = _find_close(lines, index + 1, fence[0])
            if close is None:
                break  # an unterminated block that no WRITE claimed: nothing after it is an action
            inner = [line for line in lines[index + 1:close] if line.strip()]
            hit = _classify_line(inner[0]) if len(inner) == 1 else None
            if hit is None:
                index = close + 1
                continue
            anchor = close
        else:
            hit = _classify_line(lines[index])
            if hit is None:
                index += 1
                continue
        action, index, stop = _build_action(hit, lines, anchor, allow_delegate)
        if action is not None:
            actions.append(action)
        if stop:
            break
    return actions


def _has_fenced_block(text: str) -> bool:
    return any(_open_fence(line) is not None for line in (text or "").splitlines())


_LEADING_THINK_RE = re.compile(r"^\s*<think>.*?(?:</think>|\Z)\s*", re.DOTALL | re.IGNORECASE)


def _strip_leaked_reasoning(content: str) -> tuple[str, int]:
    """Drop a leading `<think>` block that leaked into visible content; reasoning text is never kept."""
    match = _LEADING_THINK_RE.match(content or "")
    if match is None:
        return content, 0
    return content[match.end():], match.end()


# -------------------------------------------------------------------------------------------- compaction

def _replace_blocks(text: str) -> str:
    lines = text.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        fence = _open_fence(lines[index])
        if fence is None:
            out.append(lines[index])
            index += 1
            continue
        close = _find_close(lines, index + 1, fence[0])
        out.append(OUTPUT_PLACEHOLDER if fence[2].lower() == "text" else FILE_PLACEHOLDER)
        index = close + 1 if close is not None else len(lines)
    return "\n".join(out)


def _compact_message(role: str, text: str) -> str:
    out = _replace_blocks(text)
    if len(out) > COMPACT_BODY_CHARS:
        marker = "[rest of earlier observation omitted]" if role == "user" else "[rest of earlier reply omitted]"
        out = out[:COMPACT_HEAD_CHARS].rstrip() + "\n" + marker
    return out


def compact_history(messages: list[dict[str, Any]], keep_recent_exchanges: int) -> list[dict[str, Any]]:
    """Copy of `messages` with older exchanges shortened.

    The system message and the first user message are never touched, and the last `keep_recent_exchanges`
    assistant/user exchanges stay intact. Older messages lose fenced blocks and long bodies.
    """
    head = [dict(m) for m in messages[:2]]
    body = messages[2:]
    cut = max(0, len(body) - 2 * max(0, keep_recent_exchanges))
    older = [{**m, "content": _compact_message(str(m.get("role")), str(m.get("content") or ""))} for m in body[:cut]]
    return head + older + [dict(m) for m in body[cut:]]


# ------------------------------------------------------------------------------------------- test output

def _summary_line(summary: TestRunSummary) -> str:
    text = f"{summary.passed} passed, {summary.failed} failed, {summary.errors} errors"
    return text + (f", {summary.skipped} skipped" if summary.skipped else "")


def _test_signature(result: dict[str, Any]) -> tuple[frozenset[str], bool, bool]:
    """What "the same test result" means for stagnation: failing ids, timeout and all-passed."""
    return (frozenset(str(t) for t in result.get("failing_tests") or []), bool(result.get("timed_out")),
            bool(result.get("all_passed")))


def _test_excerpt(text: str, limit: int = TEST_EXCERPT_CHARS) -> str:
    lines = [line for line in (text or "").replace("\r\n", "\n").split("\n")
             if not line.strip(" -").startswith("generated xml file")]
    cleaned = "\n".join(lines).strip("\n")
    if len(cleaned) <= limit:
        return cleaned
    tail = cleaned[-limit:]
    newline = tail.find("\n")
    if 0 <= newline < 200:
        tail = tail[newline + 1:]
    return "[...]\n" + tail


def _format_tests(summary: TestRunSummary, label: str, timeout_s: float) -> str:
    head = f"{label}: {_summary_line(summary)}."
    if summary.all_passed:
        return head + " All tests passed."
    parts = [head]
    if summary.timed_out:
        parts.append(f"The test run timed out after {timeout_s:.0f} s.")
    elif summary.collected == 0:
        parts.append("No tests ran; see the output below.")
    if summary.failing_tests:
        extra = len(summary.failing_tests) - 15
        parts.append("Failing tests: " + ", ".join(summary.failing_tests[:15]) + (f" (and {extra} more)" if extra > 0 else ""))
    excerpt = _test_excerpt(summary.output_excerpt)
    if excerpt:
        parts.append("Output (last part):\n" + _fence(excerpt, "text"))
    return "\n".join(parts)


_SECTION_RE = re.compile(r"^_{3,} (?P<name>.+?) _{3,}$")
_BANNER_RE = re.compile(r"^(?:={3,}|!{3,}).*(?:={3,}|!{3,})$")
_FRAME_RE = re.compile(r"^(?P<path>\S.*?):(?P<line>\d+): in (?P<func>\S.*)$")
_LOCATION_RE = re.compile(r"^(?P<path>\S.*?):(?P<line>\d+): (?P<error>[A-Za-z_][\w.]*)$")
_SUMMARY_ID_RE = re.compile(r"^(?:FAILED|ERROR) (?P<nodeid>\S+)")
_E_NOISE_RE = re.compile(r"use -v+ to|Omitting \d+ identical items", re.IGNORECASE)
_DETAIL_LINE_CHARS = 240
_DETAIL_E_LINES = 12


def _is_absolute(path: str) -> bool:
    return path.startswith(("/", "\\")) or bool(re.match(r"^[A-Za-z]:[\\/]", path))


def _strip_root(text: str, root: Path | str | None) -> str:
    if root is None:
        return text
    bases = {str(root).rstrip("\\/")}
    try:
        bases.add(str(Path(root).resolve()).rstrip("\\/"))
    except OSError:
        pass
    for base in sorted(bases | {b.replace("\\", "/") for b in bases}, key=len, reverse=True):
        if base:
            text = re.sub(re.escape(base) + r"[\\/]", "", text, flags=re.IGNORECASE)
    return text


def _section_test_id(name: str, summary_ids: list[str], failing_tests: list[str]) -> str:
    """Map a pytest section title (e.g. "TestGroup.test_list") to the most useful test id."""
    if name.startswith("ERROR collecting "):
        return name[len("ERROR collecting "):].replace("\\", "/") + " (collection error)"
    match = re.match(r"ERROR at (setup|teardown) of (.+)$", name)
    base, suffix = (match.group(2), f" ({match.group(1)} error)") if match else (name, "")
    head, bracket, params = base.partition("[")
    tail = "::" + head.replace(".", "::") + bracket + params
    for nodeid in summary_ids:
        if nodeid.endswith(tail):
            return nodeid + suffix
    dotted = "." + base
    for test in failing_tests:
        if test.replace("::", ".").endswith(dotted):
            return test + suffix
    return base + suffix


def _section_entry(name: str, body: list[str], summary_ids: list[str], failing_tests: list[str]) -> list[str]:
    """Lines for one failing test: id, failing source line(s) and the E lines; empty when nothing useful."""
    errors = [line.rstrip() for line in body if line.startswith("E ")]
    errors = [line[:_DETAIL_LINE_CHARS] for line in errors if line[1:].strip() and not _E_NOISE_RE.search(line)]
    arrows = [line[1:].strip() for line in body if line.startswith(">") and line[1:].strip()]
    sources: list[str] = []
    if arrows:  # long-format tracebacks mark the failing line with ">" and end each frame with "path:line: Error"
        places = [m.group("path").replace("\\", "/") + ":" + m.group("line")
                  for m in (_LOCATION_RE.match(line) for line in body) if m]
        pairs = [f"{place}: {code}" for place, code in zip(places, arrows)] if len(places) == len(arrows) else arrows
        sources = [pairs[0]] + ([pairs[-1]] if pairs[-1] != pairs[0] else [])
    else:  # --tb=short: "path:line: in func" followed by the indented source line
        frames: list[tuple[str, str, str]] = []
        for index, line in enumerate(body):
            match = _FRAME_RE.match(line)
            if match is None:
                continue
            following = body[index + 1] if index + 1 < len(body) else ""
            source = following.strip() if following.startswith("    ") and set(following.strip()) - set("^~ ") else ""
            path = match.group("path")
            frames.append((path if _is_absolute(path) else path.replace("\\", "/"), match.group("line"), source))
        local = [frame for frame in frames if not _is_absolute(frame[0])] or frames
        chosen = ([local[0]] + ([local[-1]] if len(local) > 1 and local[-1] != local[0] else [])) if local else []
        sources = [f"{path}:{line}: {source}" if source else f"{path}:{line}" for path, line, source in chosen]
    if not errors and not sources:
        return []
    test_id = _section_test_id(name, summary_ids, failing_tests)
    return [test_id] + [line[:_DETAIL_LINE_CHARS] for line in sources] + errors[:_DETAIL_E_LINES]


def _test_key(test_id: str) -> str:
    """Test function name (with parameters) used to match junit ids, node ids and section titles."""
    base = test_id.split(" (", 1)[0].strip().replace(".py::", "::").rsplit("::", 1)[-1]
    name, bracket, params = base.partition("[")
    return name.rsplit(".", 1)[-1] + bracket + params


def extract_failure_details(
    output: str,
    *,
    failing_tests: Iterable[str] = (),
    root: Path | str | None = None,
    max_tests: int = FAILURE_DETAILS_TESTS,
    limit: int = FAILURE_DETAILS_CHARS,
    only: Iterable[str] | None = None,
) -> str:
    """Compact "Failure details" block from pytest output (--tb=short or long), or "" when nothing is found.

    For up to `max_tests` failing tests: the test id, the failing source line(s) and the `E` lines (assertion
    message, differing items), bounded to about `limit` characters. Deterministic; absolute workspace paths
    are shortened to repository paths. `only` keeps the tests whose function name matches one of these ids.
    """
    lines = _strip_root(output or "", root).replace("\r\n", "\n").split("\n")
    failing = [str(test) for test in failing_tests]
    summary_ids = [m.group("nodeid") for m in (_SUMMARY_ID_RE.match(line) for line in lines) if m]
    sections: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for line in lines:
        header = _SECTION_RE.match(line)
        if header is not None:
            current = []
            sections.append((header.group("name").strip(), current))
        elif _BANNER_RE.match(line) or line.strip(" -").startswith("generated xml file"):
            current = None
        elif current is not None:
            current.append(line)
    entries = [entry for entry in (_section_entry(name, body, summary_ids, failing) for name, body in sections) if entry]
    if only is not None:
        wanted = {_test_key(test) for test in only}
        entries = [entry for entry in entries if _test_key(entry[0]) in wanted]
    elif not entries:
        loose = [line.rstrip()[:_DETAIL_LINE_CHARS] for line in lines
                 if line.startswith("E ") and line[1:].strip() and not _E_NOISE_RE.search(line)]
        entries = [["(test not identified)", *loose[:_DETAIL_E_LINES]]] if loose else []
    if not entries:
        return ""
    out = ["Failure details:"]
    used = len(out[0])
    for number, entry in enumerate(entries[:max_tests], 1):
        for position, line in enumerate(entry):
            text = f"{number}. {line}" if position == 0 else f"   {line}"
            if used + len(text) + 1 > limit:
                out.append("[more failure details omitted]")
                return "\n".join(out)
            out.append(text)
            used += len(text) + 1
    if len(entries) > max_tests:
        extra = len(entries) - max_tests
        out.append(f"({extra} more failing {'test is' if extra == 1 else 'tests are'} not detailed here)")
    return "\n".join(out)


# ----------------------------------------------------------------------------------------- write checks

SPEC_REVIEW_CHARS = 4000


def relevant_paragraphs(request: str, names: Iterable[str], *, limit: int = SPEC_REVIEW_CHARS) -> list[str]:
    """Request paragraphs (blank-line separated) that mention any of `names` as a whole word, in request order."""
    patterns = [re.compile(rf"(?<!\w){re.escape(name)}(?!\w)") for name in names if name]
    if not patterns:
        return []
    found: list[str] = []
    used = 0
    for paragraph in re.split(r"\n\s*\n", request or ""):
        text = paragraph.strip()
        if text and any(pattern.search(text) for pattern in patterns):
            if used + len(text) > limit:
                break
            found.append(text)
            used += len(text)
    return found

_PLACEHOLDER_RE = re.compile(
    r"^\s*#\s*(?:\.\.\.|…)|^\s*#.*\b(?:rest of (?:the )?(?:code|file|module|class|implementation)"
    r"|(?:existing|previous|other) (?:code|methods|functions) (?:here|unchanged|remains?|omitted)|same as before)\b",
    re.IGNORECASE,
)


def _definitions(source: str) -> set[str] | None:
    """Top-level functions/classes and methods of top-level classes, or None if unparsable."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        if isinstance(node, ast.ClassDef):
            names.update(f"{node.name}.{item.name}" for item in node.body
                         if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return names


def _write_warnings(rel: str, old: str | None, new: str) -> list[str]:
    notes: list[str] = []
    if rel.endswith(".py") and old:
        before, after = _definitions(old), _definitions(new)
        if before and after is not None:
            removed = sorted(before - after)
            if removed:
                shown = ", ".join(removed[:12]) + (" ..." if len(removed) > 12 else "")
                notes.append(f"Warning: these definitions existed before and are gone now: {shown}. A WRITE replaces "
                             "the whole file; if you removed them by accident, write the complete file again.")
    previous_lines = set(old.splitlines()) if old else set()
    placeholders = [line.strip() for line in new.splitlines()
                    if line not in previous_lines and _PLACEHOLDER_RE.search(line)]
    if placeholders:
        notes.append(f"Warning: the file contains a placeholder comment ({placeholders[0][:80]}). The file is saved "
                     "exactly as written; nothing is filled in for you.")
    return notes


# --------------------------------------------------------------------------------------------- session

class _WorkerSession:
    def __init__(
        self,
        *,
        session_id: str,
        cfg: RoleConfig,
        workspace: Path,
        request: str,
        assignment: Assignment,
        handoffs: list[dict[str, Any]],
        protected_paths: Iterable[str],
        settings: WorkerSettings,
        chat_fn: ChatFn,
        transcript_path: Path | None,
        delegate_fn: DelegateFn | None,
        cancel_event: threading.Event | None,
        model_digest: str | None,
        team: list[dict[str, Any]] | None = None,
        write_scope: list[str] | None = None,
        owner_map: dict[str, str] | None = None,
        shared_files: list[str] | None = None,
    ) -> None:
        self.session_id = session_id
        self.cfg = cfg
        self.workspace = workspace
        self.request = request
        self.assignment = assignment
        self.handoffs = list(handoffs or [])
        self.team = [dict(item) for item in team] if team else None
        self.protected = _normalize_paths(protected_paths)
        self.protected_folded = {p.casefold() for p in self.protected}
        # None = no write restriction; otherwise existing files outside this list are another assignment's.
        self.write_scope = _unique_paths(write_scope) if write_scope is not None else None
        # Existing files no assignment owns (scope policy plan_owns_shared): writable, but never counted as "yours".
        self.shared_files = _unique_paths(shared_files) if shared_files and self.write_scope is not None else []
        self.owner_map = self._normalize_owner_map(owner_map)
        self.delegation_enabled = bool(settings.allow_delegate and delegate_fn is not None)
        # The model is told about DELEGATE only when it can actually be executed.
        self.settings = settings if self.delegation_enabled or not settings.allow_delegate else replace(settings, allow_delegate=False)
        self.prompt_key = system_prompt_key(settings, delegation_enabled=self.delegation_enabled)
        self.chat_fn = chat_fn
        self.transcript_path = Path(transcript_path) if transcript_path is not None else None
        self.delegate_fn = delegate_fn
        self.cancel_event = cancel_event
        self.model_digest = model_digest

        self.messages: list[dict[str, str]] = []
        self.actions: list[dict[str, Any]] = []
        self.files_written: list[str] = []
        self.tests_run = 0
        self.last_test: dict[str, Any] | None = None
        self.handoff_note: str | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.errors: list[str] = []
        self.status: str | None = None
        self.turn = 0
        self.invalid_streak = 0
        self.delegations = 0
        # Stagnation tracking (only acted on when settings.stagnation_limit > 0).
        self.no_progress_streak = 0
        self._last_test_signature: tuple[frozenset[str], bool, bool] | None = None
        self._changed_since_tests = False  # a file changed after the latest test run (or with no run at all)
        self._last_run_full = False  # the latest test run had no target, so it covered every test
        self._last_values: dict[str, dict[str, Any]] = {}  # f5: values of the latest test run
        self._done_check_used = False
        self._done_refusals = 0
        self._spec_review_used = False
        self._seen_versions: dict[str, set[str]] = {}  # path -> content hashes the file has had in this session
        self._sent_versions: set[tuple[str, str]] = set()  # (path, content hash) of every accepted WRITE of this worker
        self._seen_signatures: set[tuple[frozenset[str], bool, bool]] = set()  # test outcomes seen in this session
        self.before_snapshot: dict[str, str] = {}
        self.before_tree: dict[str, str] = {}
        self._recorded_actions = 0  # actions already written to the transcript
        if write_scope is not None and self.write_scope is not None:
            dropped = [str(p) for p in write_scope if not _unique_paths([p])]
            if dropped:
                self.errors.append(f"write_scope: ignored invalid paths {dropped}")

    # ---------------------------------------------------------------- lifecycle

    @staticmethod
    def _normalize_owner_map(owner_map: dict[str, str] | None) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for path, owner in (owner_map or {}).items():
            try:
                normalized[ws.safe_relpath(path).casefold()] = str(owner).strip().lstrip("#").strip()
            except ws.WorkspacePathError:
                continue
        return normalized

    def _first_user_message(self, repo_files: dict[str, str]) -> str:
        return build_initial_user_message(
            request=self.request, assignment=self.assignment, handoffs=self.handoffs, repo_files=repo_files,
            protected_paths=set(self.protected), settings=self.settings, team=self.team, write_scope=self.write_scope,
            shared_files=self.shared_files,
        )

    def _start(self) -> None:
        self.before_snapshot = ws.snapshot(self.workspace)
        self.before_tree = ws.read_tree(self.workspace)
        self._seen_versions = {rel: {sha256_text(text)} for rel, text in self.before_tree.items()}
        system_prompt = system_prompt_text(self.prompt_key, team=self.team)
        first = self._first_user_message(self.before_tree)
        self.messages = [{"role": "system", "content": system_prompt}, {"role": "user", "content": first}]
        self._record({
            "turn": 0,
            "kind": "session_start",
            "session_id": self.session_id,
            "assignment": self.assignment.to_dict(),
            "model": self.cfg.model,
            "model_digest": self.model_digest,
            "role_config": self.cfg.to_dict(),
            "settings": self.settings.to_dict(),
            "system_prompt_version": self.prompt_key,
            "system_prompt_sha256": sha256_text(system_prompt),  # of the text actually sent
            "first_user_message": first,
            "team": self.team,
            "write_scope": self.write_scope,
            **({"shared_files": self.shared_files} if self.shared_files else {}),
            "owner_map": self.owner_map,
            "protected_paths": self.protected,
            "baseline_snapshot": self.before_snapshot,
            "baseline_files": self.before_tree,
        })

    def _restored_system_prompt(self, header: dict[str, Any] | None) -> str:
        """The exact system text of the original session, located by the sha256 recorded in its header."""
        text = system_prompt_text(self.prompt_key, team=self.team)
        expected = (header or {}).get("system_prompt_sha256")
        if not expected or sha256_text(text) == expected:
            return text
        known = [*WORKER_SYSTEM_PROMPTS.values(), *_SOLO_SYSTEM_PROMPTS.values()]
        match = next((t for t in known if sha256_text(t) == expected), None)
        if match is not None:
            return match
        self.errors.append("resume: the system prompt recorded in the transcript header is unknown; sent the current text")
        return text

    def _restore(self, records: list[dict[str, Any]]) -> None:
        header = next((r for r in records if isinstance(r, dict) and r.get("kind") == "session_start"), None)
        turns = sorted(
            (r for r in records if isinstance(r, dict) and r.get("kind", "turn") == "turn" and int(r.get("turn") or 0) > 0),
            key=lambda r: int(r["turn"]),
        )
        first: str | None = None
        if header is not None:
            if header.get("system_prompt_version") in WORKER_SYSTEM_PROMPTS:
                self.prompt_key = str(header["system_prompt_version"])
            if "team" in header:
                self.team = [dict(item) for item in header["team"]] if header["team"] else None
            if "write_scope" in header:
                self.write_scope = list(header["write_scope"]) if header["write_scope"] is not None else None
            if header.get("shared_files"):
                self.shared_files = list(header["shared_files"])
            if header.get("owner_map"):
                self.owner_map = self._normalize_owner_map(header["owner_map"])
            first = header.get("first_user_message")
            self.before_snapshot = dict(header.get("baseline_snapshot") or {})
            self.before_tree = dict(header.get("baseline_files") or {})
        if header is None or "baseline_snapshot" not in header:
            self.before_snapshot = ws.snapshot(self.workspace)
            self.before_tree = ws.read_tree(self.workspace)
            self.errors.append("resume: no session_start baseline; changed_files and diffs cover only changes after the resume")
        self._seen_versions = {rel: {sha256_text(text)} for rel, text in self.before_tree.items()}
        self.messages = [
            {"role": "system", "content": self._restored_system_prompt(header)},
            {"role": "user", "content": first or self._first_user_message(self.before_tree)},
        ]
        for record in turns:
            response = record.get("response") or {}
            self.input_tokens += int(response.get("prompt_eval_count") or 0)
            self.output_tokens += int(response.get("eval_count") or 0)
            if record.get("completed") is False:
                continue  # a failed call produced no reply; its turn is retried
            self.turn = int(record["turn"])
            self.messages.append({"role": "assistant", "content": str(response.get("content") or "")})
            self.messages.append({"role": "user", "content": str(record.get("observation") or "")})
            for action in record.get("actions") or []:
                self.actions.append(dict(action))
                kind, ok, path = action.get("kind"), bool(action.get("ok")), action.get("path")
                if kind == KIND_WRITE and ok and path:
                    if path not in self.files_written:
                        self.files_written.append(path)
                    if action.get("content_sha256"):
                        self._seen_versions.setdefault(path, set()).add(str(action["content_sha256"]))
                        self._sent_versions.add((path, str(action["content_sha256"])))
                elif kind == KIND_RUN_TESTS and ok:
                    self.tests_run += 1
                    self._last_run_full = path is None
                elif kind == KIND_DELEGATE:
                    self.delegations += 1
                elif kind == KIND_DONE and ok:
                    self.status = STATUS_DONE
                elif kind == KIND_DONE_CHECK:
                    self._done_check_used = True
                    self._done_refusals += 1
                elif kind == KIND_SPEC_REVIEW:
                    self._spec_review_used = True
            if record.get("test_result") is not None:
                self.last_test = record["test_result"]
                self._last_test_signature = _test_signature(record["test_result"])
                self._seen_signatures.add(self._last_test_signature)
            if record.get("status") == STATUS_DONE and record.get("handoff_note") is not None:
                self.handoff_note = record["handoff_note"]
            if "no_progress_streak" in record:
                self.no_progress_streak = int(record["no_progress_streak"] or 0)
            if "changed_since_tests" in record:
                self._changed_since_tests = bool(record["changed_since_tests"])
            self.invalid_streak = self.invalid_streak + 1 if record.get("invalid") else 0
        self._recorded_actions = len(self.actions)
        if self.status is None and self.turn > 0:
            history = self.messages[:-1]
            observation, compacted = self._maybe_compact(self.turn, self.messages[-1]["content"], history)
            if compacted:
                self.messages = [*history, {"role": "user", "content": observation}]

    def run(self, resume_transcript: list[dict[str, Any]] | None) -> WorkerSessionResult:
        started = time.monotonic()
        if resume_transcript:
            self._restore(resume_transcript)
        else:
            self._start()
        while self.status is None:
            if self.cancel_event is not None and self.cancel_event.is_set():
                self.status = STATUS_CANCELLED
                break
            if self.turn >= self.settings.max_turns:
                self.status = STATUS_TURNS_EXHAUSTED
                break
            self._run_turn(self.turn + 1)
        return self._result(time.monotonic() - started)

    # ---------------------------------------------------------------- one turn

    def _turn_cfg(self) -> RoleConfig:
        """The configured RoleConfig, or a copy with escalated sampling while the session makes no progress."""
        temperature = self.settings.escalation_temperature
        if temperature is None or self.no_progress_streak < self.settings.escalation_after:
            return self.cfg
        sampling = replace(self.cfg.sampling, temperature=temperature)
        if self.settings.escalation_top_p is not None:
            sampling = replace(sampling, top_p=self.settings.escalation_top_p)
        return replace(self.cfg, sampling=sampling)

    def _call_model(self, messages: list[dict[str, str]],
                    cfg: RoleConfig | None = None) -> tuple[transport.StreamResult, int]:
        cfg = cfg or self.cfg
        attempts = 0
        while True:
            attempts += 1
            result = self.chat_fn(cfg, [dict(m) for m in messages], cancel_event=self.cancel_event)
            self.input_tokens += int(result.prompt_eval_count or 0)
            self.output_tokens += int(result.eval_count or 0)
            cancelled = self.cancel_event is not None and self.cancel_event.is_set()
            if result.stop_class == "connection_error" and attempts == 1 and not cancelled:
                self.errors.append(f"turn {self.turn + 1}: connection_error, retrying once: {result.error or 'no detail'}")
                continue
            return result, attempts

    def _failure_status(self, result: transport.StreamResult) -> str | None:
        if result.stop_class == "cancelled" or (self.cancel_event is not None and self.cancel_event.is_set()):
            return STATUS_CANCELLED
        if result.stop_class in ("stop", "length"):
            return None
        if result.stop_class in ("stall", "ceiling"):
            return STATUS_STALLED
        return STATUS_MODEL_ERROR

    def _run_turn(self, turn: int) -> None:
        request_messages = [dict(m) for m in self.messages]
        request_info: dict[str, Any] = {
            "message_count": len(request_messages),
            "messages_sha256": sha256_text(canonical_json(request_messages)),
        }
        cfg = self._turn_cfg()
        if cfg is not self.cfg:
            request_info["escalated_temperature"] = cfg.sampling.temperature
            if self.settings.escalation_top_p is not None:
                request_info["escalated_top_p"] = cfg.sampling.top_p
        result, attempts = self._call_model(request_messages, cfg)
        request_info["effective_request"] = result.effective_request
        content, leaked = _strip_leaked_reasoning(result.content)
        response: dict[str, Any] = {
            "content": content,
            "stop_class": result.stop_class,
            "prompt_eval_count": result.prompt_eval_count,
            "eval_count": result.eval_count,
            "wall_ms": result.wall_ms,
        }
        if leaked:
            response["leaked_reasoning_chars_removed"] = leaked
        failure = self._failure_status(result)
        if failure is not None:
            self.status = failure
            self.errors.append(f"turn {turn}: {result.stop_class}: {result.error or 'no detail'}")
            self._record({"turn": turn, "kind": "turn", "completed": False, "request": request_info,
                          "response": response, "attempts": attempts, "actions": self._unrecorded_actions(),
                          "observation": "", "compacted": False, "error": result.error, "status": self.status})
            return
        self.turn = turn
        observation, invalid, test_result = self._execute(turn, content, result.stop_class)
        self.messages.append({"role": "assistant", "content": content})
        if self.status is None:
            observation, _ = self._maybe_compact(turn, observation, self.messages)
        self.messages.append({"role": "user", "content": observation})
        actions = self._unrecorded_actions()
        record: dict[str, Any] = {
            "turn": turn, "kind": "turn", "completed": True, "request": request_info, "response": response,
            "attempts": attempts, "actions": actions, "observation": observation,
            "compacted": any(a["kind"] == KIND_COMPACTION for a in actions), "invalid": invalid,
            "status": self.status or "running",
        }
        if test_result is not None:
            record["test_result"] = test_result
        if self.settings.stagnation_limit > 0:
            record["no_progress_streak"] = self.no_progress_streak
        if self.settings.stagnation_limit > 0 or self.settings.done_check:
            record["changed_since_tests"] = self._changed_since_tests
        if self.status in (STATUS_DONE, STATUS_STAGNATED):
            record["handoff_note"] = self.handoff_note
        self._record(record)

    def _unrecorded_actions(self) -> list[dict[str, Any]]:
        actions = self.actions[self._recorded_actions:]
        self._recorded_actions = len(self.actions)
        return actions

    def _log(self, turn: int, kind: str, path: str | None, ok: bool, note: str) -> None:
        self.actions.append({"turn": turn, "kind": kind, "path": path, "ok": ok,
                             "note": _bounded(note, ACTION_NOTE_CHARS, " ...")})

    def _execute(self, turn: int, reply: str, stop_class: str) -> tuple[str, bool, dict[str, Any] | None]:
        """Run the reply's actions in order. Returns (observation, reply was invalid, test result if tests ran)."""
        parsed = parse_actions(reply, allow_delegate=self.delegation_enabled)
        results: list[str] = []
        valid = 0
        blocker: str | None = None  # why a DONE later in the same reply cannot be accepted yet
        test_result: dict[str, Any] | None = None
        progress = False  # a file changed or a test run produced a new result
        repeats: list[str] = []  # no-progress events of this turn
        saved = resent = 0  # accepted WRITEs, and those with content this worker had already sent for the same file
        for action in parsed:
            if self.status is not None:
                break
            if action.kind == KIND_INVALID:
                error = action.error or MSG_NO_ACTION
                if action.reason == "unterminated_block" and stop_class != "length":
                    error = MSG_UNCLOSED
                results.append(error)
                self._log(turn, KIND_INVALID, action.path, False, action.reason or "invalid")
                blocker = blocker or "an action in this reply was not valid"
                continue
            valid += 1
            if action.kind == KIND_READ:
                ok, text, note, path = self._do_read(action.path or "")
            elif action.kind == KIND_WRITE:
                ok, text, note, path, effect = self._do_write(action.path or "", action.content or "")
                write_digest = sha256_text(action.content or "")
                if not ok:
                    blocker = blocker or f"the WRITE of {path} was rejected"
                elif effect == "identical":
                    repeats.append(f"WRITE {path} left the file byte-identical")
                elif self.settings.stagnation_revisits and write_digest in self._seen_versions.get(path, set()):
                    repeats.append(f"WRITE {path} restored an earlier version of the file")
                    self._changed_since_tests = True
                else:
                    # With outcome revisits, only a new test outcome counts as progress; a changed file is neutral.
                    progress = progress or not self.settings.stagnation_outcome_revisits
                    self._changed_since_tests = True
                if ok:
                    saved += 1
                    resent += (path, write_digest) in self._sent_versions
                    self._sent_versions.add((path, write_digest))
                    self._seen_versions.setdefault(path, set()).add(write_digest)
            elif action.kind == KIND_RUN_TESTS:
                ok, text, note, summary = self._do_run_tests(turn, action.path)
                path = action.path
                if summary is not None:
                    test_result = dict(self.last_test or summary.to_dict())
                    signature = _test_signature(test_result)
                    seen_before = signature in self._seen_signatures
                    if self.settings.stagnation_outcome_revisits and seen_before \
                            and signature != self._last_test_signature:
                        repeats.append("RUN_TESTS returned a result already seen earlier in this session")
                    elif signature != self._last_test_signature:
                        progress = True
                    elif not self._changed_since_tests:
                        repeats.append("RUN_TESTS repeated the previous result with no file change in between")
                    self._seen_signatures.add(signature)
                    self._last_test_signature = signature
                    self._changed_since_tests = False
                if summary is None or not summary.all_passed:
                    blocker = blocker or "the tests in this reply did not all pass"
            elif action.kind == KIND_DELEGATE:
                ok, text, note, helper_changed = self._do_delegate(turn, action.title or "", action.note or "")
                path = None
                if helper_changed:
                    progress = True
                    self._changed_since_tests = True
            else:  # DONE
                host_run = self._tests_before_done(turn)
                if host_run is not None:
                    if self.status is not None:  # the test runner is unavailable
                        results.append(host_run)
                        continue
                    test_result = dict(self.last_test or {})
                    signature = _test_signature(test_result)
                    progress = progress or signature not in self._seen_signatures
                    self._seen_signatures.add(signature)
                    self._last_test_signature, self._changed_since_tests = signature, False
                refusal = self._done_check(host_run)
                if refusal is not None:  # opt-in gate, once per session, checked before the same-reply deferral
                    message, check_note = refusal
                    results.append(message)
                    self._log(turn, KIND_DONE_CHECK, None, False, check_note)
                elif blocker is not None:
                    results.append(f"DONE was not accepted: {blocker}, and you had not seen those results yet. Read the "
                                   "results above; fix what you are responsible for, or reply DONE again with your "
                                   "handoff note if your part is finished.")
                    self._log(turn, KIND_DONE, None, False, f"deferred: {blocker}")
                elif (review := self._spec_review()) is not None:
                    message, review_note = review
                    results.append(message)
                    self._log(turn, KIND_SPEC_REVIEW, None, False, review_note)
                else:
                    self.status = STATUS_DONE
                    self.handoff_note = action.note or None
                    results.append("DONE accepted.")
                    self._log(turn, KIND_DONE, None, True, action.note or "")
                continue
            results.append(text)
            self._log(turn, action.kind, path, ok, note)
            if action.kind == KIND_WRITE and ok:
                self.actions[-1]["content_sha256"] = write_digest
        invalid = valid == 0
        if invalid:
            if not parsed:
                if stop_class == "length":
                    message, reason = MSG_LENGTH_NO_ACTION, "length_no_action"
                elif _has_fenced_block(reply):
                    message, reason = MSG_CODE_WITHOUT_WRITE, "code_without_write"
                else:
                    message, reason = MSG_NO_ACTION, "no_action"
                results.append(message)
                self._log(turn, KIND_INVALID, None, False, reason)
            results.append(FORMAT_REMINDER + (FORMAT_REMINDER_DELEGATE if self.delegation_enabled else ""))
            self.invalid_streak += 1
            if self.invalid_streak >= self.settings.max_invalid_streak and self.status is None:
                self.status = STATUS_PROTOCOL_FAILURE
                self.errors.append(f"turn {turn}: {self.invalid_streak} consecutive replies without a valid action")
        else:
            self.invalid_streak = 0
        if self.settings.finish_on_given and self.status is None and self._given_tests_pass():
            self.status = STATUS_DONE
            self.handoff_note = "[host note] All given tests pass; the host ended this fix session."
            self._log(turn, KIND_DONE, None, True, "by the host: all given tests pass")
            results.append("All given tests pass. The host ended the session.")
        if self.settings.stop_on_repeat and self.status is None and saved and resent == saved \
                and not (self.last_test or {}).get("all_passed"):
            self.status = STATUS_STAGNATED
            self.handoff_note = self._stagnation_handoff("it sent only code that it had already sent")
            self._log(turn, KIND_STAGNATION_STOP, None, True, f"stopped at the first repeat ({'; '.join(repeats)})")
            results.append("Session stopped by the host: the reply only repeated code from earlier in the session.")
        if self.settings.stagnation_limit > 0 and self.status is None:
            note = self._track_progress(turn, progress, repeats)
            if note:
                results.append(note)
        return "\n\n".join(results), invalid, test_result

    def _tests_before_done(self, turn: int) -> str | None:
        """"given" mode: the host runs all tests for a DONE that rests on no result, or an outdated or partial one."""
        if not self.settings.done_check or self.settings.done_check_mode != "given":
            return None
        if not self._changed_since_tests and self._last_run_full:
            return None
        ok, text, note, _ = self._do_run_tests(turn, None)
        self._log(turn, KIND_RUN_TESTS, None, ok, f"by the host before DONE: {note}")
        return text

    def _done_check(self, host_run: str | None = None) -> tuple[str, str] | None:
        """(message, log note) when the opt-in check refuses this DONE ("once": at most once per session)."""
        if not self.settings.done_check:
            return None
        if self.settings.done_check_mode != "once":
            return self._scoped_done_check(host_run)
        if self._done_check_used:
            return None
        if self._changed_since_tests:
            message = ("You changed files after the last test run, so its result is out of date: run the tests "
                       "before DONE. " + DONE_CHECK_ADVICE)
            note = "files changed after the last test run"
        elif self.last_test is not None and not self.last_test.get("all_passed"):
            failing = [str(t) for t in self.last_test.get("failing_tests") or []]
            ids = (", ".join(failing[:10]) + (f" and {len(failing) - 10} more" if len(failing) > 10 else "")
                   if failing else "no test ids were reported (see the last test output)")
            message = f"The last test run still fails: {ids}. " + DONE_CHECK_ADVICE
            note = f"last test run failed: {ids}"
        else:
            return None
        self._done_check_used = True
        return message, note

    def _scoped_done_check(self, host_run: str | None = None) -> tuple[str, str] | None:
        """Refuse DONE while the test result is out of date or failing tests use this worker's files. `host_run` is the
        feedback of a run the host started for this DONE: its failures are shown once, whoever wrote the tests."""
        if self._done_refusals >= self.settings.done_check_max_refusals:
            return None
        if self._changed_since_tests:
            message = "DONE was not accepted: you changed files after the last test run. Run the tests before DONE."
            note = "files changed after the last test run"
        elif self.last_test is not None and not self.last_test.get("all_passed"):
            own = self._own_failures()
            seen = own
            if self.settings.done_check_mode in GIVEN_TEST_MODES:
                own = [test for test in own if self._given_test(test)]
            if not own and host_run is not None and seen:
                self._done_refusals += 1
                return ("DONE was not accepted yet: you had not seen this result of all tests. Correct what is wrong, or "
                        "reply DONE again if your part is finished.\n\n" + host_run, "unseen failures of written tests")
            if not own:
                return None
            shown = ", ".join(own[:10]) + (f" and {len(own) - 10} more" if len(own) > 10 else "")
            message = (f"DONE was not accepted: these failing tests use files you may change: {shown}. Fix them "
                       "before DONE; the failure details are in the last test result.")
            if host_run is not None:
                message = (f"DONE was not accepted: the host ran all tests, and these failing tests use files you may "
                           f"change: {shown}. Fix them before DONE.\n\n{host_run}")
            note = f"own failing tests: {shown}"
        else:
            return None
        self._done_refusals += 1
        return message, note

    def _own_identifiers(self) -> tuple[list[str], list[str], list[str]]:
        """(files, qualified names `module.name`, plain names) for the non-test Python files this worker wrote."""
        files: list[str] = []
        qualified: list[str] = []
        plain: list[str] = []
        for rel in self.files_written:
            if not rel.endswith(".py") or is_test_file(rel):
                continue
            try:
                source = (self.workspace / rel).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            files.append(rel)
            module = rel[:-3].replace("/", ".")
            defined = sorted(n for n in (_definitions(source) or set()) if "." not in n)
            for name in [module.rsplit(".", 1)[-1], *defined]:
                if len(name) >= 3 and name not in plain:
                    plain.append(name)
            qualified.extend(f"{module}.{name}" for name in defined if f"{module}.{name}" not in qualified)
        return files, qualified, plain

    def _spec_review(self) -> tuple[str, str] | None:
        """Once per session: quote the request paragraphs about this worker's code before accepting DONE."""
        version = self.settings.spec_review
        if version == "off" or self._spec_review_used:
            return None
        files, qualified, plain = self._own_identifiers()
        if version == "t1":
            return self._test_review(files, qualified, plain)
        if version == "s1":
            paragraphs = relevant_paragraphs(self.request, plain)
        else:
            paragraphs = relevant_paragraphs(self.request, qualified) or relevant_paragraphs(self.request, plain)
        if not paragraphs:
            return None
        self._spec_review_used = True
        if version == "s1":
            message = ("Before DONE, check your code against the parts of the user request that mention it:\n\n"
                       + "\n\n".join(paragraphs)
                       + "\n\nGo through these requirements one by one (names, values, formats, rounding, errors and "
                         "edge cases) and compare each with your code. If anything differs, fix it and run the tests. "
                         "If everything matches, reply DONE again with your handoff note.")
            return message, f"spec review: {len(paragraphs)} request paragraph(s)"
        shown = ", ".join(files)
        message = (f"Before DONE, check {shown} against the parts of the user request that define it:\n\n"
                   + "\n\n".join(paragraphs)
                   + "\n\nGo through these requirements one by one (names, values, formats, rounding, errors and edge "
                     f"cases) and compare each with your code. Change only {shown}: if anything differs, fix it and "
                     "run the tests. If everything matches, reply DONE again with your handoff note.")
        return message, f"spec review: {len(paragraphs)} request paragraph(s) for {shown}"

    def _test_review(self, files: list[str], qualified: list[str], plain: list[str]) -> tuple[str, str] | None:
        """t1: a worker that wrote code but no test file writes one from its brief and the request before DONE."""
        if not files or any(is_test_file(rel) for rel in self.files_written):
            return None
        self._spec_review_used = True
        stem = files[0].rsplit("/", 1)[-1][:-3]
        target = f"tests/test_{stem}_checks.py"
        paragraphs = relevant_paragraphs(self.request, qualified) or relevant_paragraphs(self.request, plain)
        quoted = ("The parts of the user request that define your code:\n\n" + "\n\n".join(paragraphs) + "\n\n"
                  if paragraphs else "")
        message = (f"Before DONE, write a new test file {target} with pytest assertions for {', '.join(files)}: one "
                   "for every check in your brief and every example, value, format, rounding rule, error and edge "
                   "case the user request states about your part. " + quoted
                   + "The user request is the source of truth: where your brief disagrees with it, follow the request. "
                     "Run the tests and fix your code until your checks pass; then reply DONE again with your "
                     "handoff note.")
        return message, f"test review: asked for {target} ({len(paragraphs)} request paragraph(s))"

    def _track_progress(self, turn: int, progress: bool, repeats: list[str]) -> str | None:
        """Update the no-progress streak; READ-only, invalid and rejected-write turns leave it unchanged."""
        if progress:
            self.no_progress_streak = 0
            return None
        if not repeats:
            return None
        self.no_progress_streak += 1
        limit = self.settings.stagnation_limit
        detail = f"{self.no_progress_streak} turns without progress ({'; '.join(repeats)})"
        if self.no_progress_streak >= 2 * limit:
            self.status = STATUS_STAGNATED
            self.handoff_note = self._stagnation_handoff()
            self._log(turn, KIND_STAGNATION_STOP, None, True, f"stopped after {detail}")
            return f"Session stopped by the host: {self.no_progress_streak} turns without progress."
        if self.no_progress_streak == limit:
            self._log(turn, KIND_STAGNATION_NUDGE, None, True, detail)
            return NO_PROGRESS_NOTE
        return None

    def _given_tests_pass(self) -> bool:
        """The latest result covers all tests and the current files, and no given test fails in it."""
        test = self.last_test
        return (test is not None and self._last_run_full and not self._changed_since_tests and bool(self.files_written)
                and bool(test.get("passed")) and not test.get("timed_out")
                and not any(self._given_test(str(t)) for t in test.get("failing_tests") or []))

    def _stagnation_handoff(self, reason: str | None = None) -> str:
        """Host-written (not model) handoff note for a stagnated session."""
        if self.last_test is None:
            tests = "The tests were not run in this session."
        elif self.last_test.get("all_passed"):
            tests = "All tests passed at the last test run."
        else:
            failing = list(self.last_test.get("failing_tests") or [])
            tests = f"Still failing at the last test run: {', '.join(failing) if failing else 'see the test output'}."
        files = ", ".join(self.files_written) or "none"
        why = (f"because {reason}" if reason else f"after {self.no_progress_streak} turns without progress (identical rewrites "
               "or repeated identical test results)")
        return f"[host note] This worker was stopped {why}. {tests} Files written by this worker: {files}."

    # ---------------------------------------------------------------- actions

    def _listing(self) -> list[str]:
        return sorted(ws.snapshot(self.workspace))

    def _may_write(self, rel: str, target: Path) -> bool:
        """Write-scope rule: new files (absent at session start), files in the scope and shared (unowned) files;
        everything when unscoped."""
        if self.write_scope is None:
            return True
        if rel.casefold() in {p.casefold() for p in self.write_scope} or self._is_shared(rel):
            return True
        existed_at_start = rel.casefold() in {p.casefold() for p in self.before_snapshot}
        return not (existed_at_start and target.is_file())

    def _is_shared(self, rel: str) -> bool:
        folded = rel.casefold()
        return folded not in self.protected_folded and folded in {p.casefold() for p in self.shared_files}

    def _is_protected(self, rel: str, target: Path) -> bool:
        if rel.casefold() in self.protected_folded:
            return True
        if target.exists():
            for protected in self.protected:
                other = self.workspace / protected
                try:
                    if other.exists() and os.path.samefile(target, other):
                        return True
                except OSError:
                    continue
        return False

    def _do_read(self, path: str) -> tuple[bool, str, str, str]:
        try:
            rel = ws.safe_relpath(path)
            target = ws.resolve_in(self.workspace, rel)
        except ws.WorkspacePathError as exc:
            return False, f"READ {path}: Rejected: {exc}.", str(exc), path
        if target.is_dir():
            inside = [p for p in self._listing() if p.startswith(rel + "/")]
            return True, f"READ {rel}: this is a directory. Files: {', '.join(inside) or 'none'}", "directory", rel
        if not target.is_file():
            files = self._listing()
            shown = ", ".join(files[:60]) + (" ..." if len(files) > 60 else "")
            return False, f"READ {rel}: File not found. Existing files: {shown or 'none'}", "not found", rel
        if target.stat().st_size > MAX_WRITE_BYTES:
            return False, f"READ {rel}: the file is larger than 256 KB and cannot be shown.", "too large", rel
        try:
            text = target.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return False, f"READ {rel}: this is not a UTF-8 text file.", "binary", rel
        label = ", protected, read-only" if self._is_protected(rel, target) else ""
        if not text:
            return True, f"READ {rel}: the file is empty{label}.", "empty", rel
        lines = _line_count(text)
        limit = min(READ_MAX_CHARS, max(2000, int(self.cfg.num_ctx * CHARS_PER_TOKEN * 0.5)))
        shown, tail = text, ""
        if len(text) > limit:
            shown = text[:limit]
            shown = shown[: shown.rfind("\n") + 1] or shown
            tail = f"\n[Only the first {_line_count(shown)} of {lines} lines are shown.]"
        return True, f"READ {rel}: {lines} lines{label}.\n{_fence(shown, _lang_for(rel))}{tail}", f"{lines} lines", rel

    def _do_write(self, path: str, content: str) -> tuple[bool, str, str, str, str]:
        """Returns (ok, observation, note, path, effect) with effect "changed" | "identical" | "rejected"."""
        unchanged = "The file was not changed."

        def rejected(text: str, note: str, shown_path: str) -> tuple[bool, str, str, str, str]:
            return False, text, note, shown_path, "rejected"

        try:
            rel = ws.safe_relpath(path)
            target = ws.resolve_in(self.workspace, rel)
        except ws.WorkspacePathError as exc:
            return rejected(f"WRITE {path}: Rejected: {path} is not an allowed workspace path ({exc}). {unchanged}", str(exc), path)
        if self._is_protected(rel, target):
            return rejected(f"WRITE {rel}: Rejected: {rel} is protected and read-only.", "protected", rel)
        if target.is_dir():
            return rejected(f"WRITE {rel}: Rejected: {rel} is a directory. {unchanged}", "directory", rel)
        if not self._may_write(rel, target):
            owner = self.owner_map.get(rel.casefold())
            return rejected(f"WRITE {rel}: Rejected: {rel} belongs to another assignment{f' ({owner})' if owner else ''}. "
                            "Do not change it; describe the needed change in your handoff note.",
                            NOTE_OUTSIDE_WRITE_SCOPE, rel)
        name = PurePosixPath(rel).name
        if not target.exists() and not PurePosixPath(rel).suffix and not name.startswith("."):
            return rejected(f"WRITE {rel}: Rejected: {rel} has no file extension; use the full file name, for example "
                            f"{rel}.py. {unchanged}", "no extension", rel)
        if len(content.encode("utf-8")) > MAX_WRITE_BYTES:
            return rejected(f"WRITE {rel}: Rejected: the content is larger than 256 KB. {unchanged}", "too large", rel)
        if rel.endswith(".py"):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    ast.parse(content, filename=rel)
            except SyntaxError as exc:
                line_no = exc.lineno or 0
                text = f"WRITE {rel}: Rejected: SyntaxError at line {line_no}: {exc.msg}. {unchanged}"
                if exc.text and exc.text.strip():
                    text += f"\nLine {line_no}: {exc.text.strip()}"
                return rejected(text, f"SyntaxError at line {line_no}: {exc.msg}", rel)
            except ValueError as exc:
                return rejected(f"WRITE {rel}: Rejected: {exc}. {unchanged}", str(exc), rel)
        created = not target.exists()
        old: str | None = None
        if not created:
            try:
                old = target.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                old = None
        if old != content:
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", newline="\n")
            except OSError as exc:
                return rejected(f"WRITE {rel}: Rejected: could not write the file ({exc}). {unchanged}", str(exc), rel)
        if rel not in self.files_written:
            self.files_written.append(rel)
        lines = _line_count(content)
        if old == content:
            text, note = f"WRITE {rel}: saved, but the content is identical to the previous version ({lines} lines).", "unchanged"
        else:
            text, note = f"WRITE {rel}: saved ({lines} lines{', new file' if created else ''}).", f"{lines} lines"
        extra = _write_warnings(rel, old, content)
        if extra:
            text += "\n" + "\n".join(extra)
            note += "; warning"
        return True, text, note, rel, "identical" if old == content else "changed"

    def _do_run_tests(self, turn: int, target: str | None) -> tuple[bool, str, str, TestRunSummary | None]:
        targets: list[str] | None = None
        prefix = ""
        label = "RUN_TESTS"
        if target:
            path_part, sep, node = target.partition("::")
            try:
                rel = ws.safe_relpath(path_part)
                exists = ws.resolve_in(self.workspace, rel).exists()
            except ws.WorkspacePathError:
                rel, exists = path_part, False
            if exists:
                targets = [rel + (sep + node if sep else "")]
                label = f"RUN_TESTS {targets[0]}"
            else:
                prefix = f"Test target {target} was not found, so all tests were run.\n"
        try:
            self._last_values = {}
            wanted = {"values": self._last_values} if self.settings.feedback_version == "f5" else {}
            summary = ws.run_pytest(self.workspace, targets, timeout_s=self.settings.test_timeout_s, **wanted)
        except Exception as exc:  # noqa: BLE001 - a host failure must reach the model as an observation
            self.errors.append(f"turn {turn}: run_pytest failed: {type(exc).__name__}: {exc}")
            return False, f"{label}: the test run could not start ({type(exc).__name__}: {exc}).", "could not start", None
        if summary.runner_error:
            # Host tooling failure: stop the session (resumable) instead of letting the model work without tests.
            self.errors.append(f"turn {turn}: test runner unavailable: {summary.runner_error}")
            self.status = STATUS_TOOLING_ERROR
            return (False, f"{label}: the host test runner is unavailable, so no tests ran. The host paused this "
                    "session; when it resumes, run the tests again.", "test runner unavailable", None)
        self.tests_run += 1
        self._last_run_full = targets is None
        self.last_test = summary.to_dict()
        text = prefix + _format_tests(summary, label, self.settings.test_timeout_s)
        feedback = self.settings.feedback_version
        if feedback in ("f2", "f3", "f4", "f5") and not summary.all_passed:
            if feedback in ("f3", "f4", "f5") or self.settings.done_check_mode != "once":
                self.last_test["attribution"] = attribute_failures(self.workspace, summary.failing_tests,
                                                                   summary.output_excerpt)
            if feedback in ("f4", "f5") and self.write_scope is not None and summary.failing_tests:
                return True, prefix + self._focused_tests_text(summary, label), _summary_line(summary), summary
            details = extract_failure_details(summary.output_excerpt, failing_tests=summary.failing_tests,
                                              root=self.workspace)
            if feedback == "f3":
                details = "\n\n".join(part for part in (details, self._attribution_text()) if part)
            details = "\n".join(part for part in (details, ws.values_text(self._last_values)) if part)
            if details:
                text = details + "\n\n" + text
        return True, text, _summary_line(summary), summary

    def _focused_tests_text(self, summary: TestRunSummary, label: str) -> str:
        """f4 for scoped workers: details only for failing tests that use files this worker may change."""
        attribution = (self.last_test or {}).get("attribution") or {}
        own = self._own_failures()
        parts = [f"{label}: {_summary_line(summary)}."]
        if summary.timed_out:
            parts.append(f"The test run timed out after {self.settings.test_timeout_s:.0f} s.")
        written = ([test for test in own if not self._given_test(test)]
                   if self.settings.done_check_mode in GIVEN_TEST_MODES else [])
        given = [test for test in own if test not in written]
        if own:
            if given:
                parts.append("Failing tests that use files you may change (fix these): "
                             + ", ".join(given[:ATTRIBUTION_TESTS]))
            if written:
                parts.append("Failing tests that were written during this run and can be wrong themselves: "
                             + ", ".join(written[:ATTRIBUTION_TESTS]) + "\n" + WRITTEN_TEST_ADVICE)
            details = extract_failure_details(summary.output_excerpt, failing_tests=summary.failing_tests,
                                              root=self.workspace, only=own, max_tests=FOCUSED_DETAILS_TESTS)
            excerpt = _test_excerpt(summary.output_excerpt)
            parts.append(details or ("Output (last part):\n" + _fence(excerpt, "text") if excerpt else ""))
            parts.append(ws.values_text(self._last_values, own))
        else:
            parts.append("None of the failing tests use files you may change.")
        others = [test for test in summary.failing_tests if test not in own]
        unowned = [test for test in others if self._uses_only_shared(attribution.get(test) or [])]
        if unowned:
            lines = ["Failing tests that use only files no assignment owns (you may change those files when the "
                     "cause is there):"]
            for test in unowned[:ATTRIBUTION_TESTS]:
                lines.append(f"- {test}: {', '.join(self._file_label(f) for f in attribution.get(test) or [])}")
            parts.append("\n".join(lines))
        others = [test for test in others if test not in unowned]
        if others:
            lines = ["Other failing tests use only files of other assignments or protected files; they are not "
                     "yours to fix:" if not self.shared_files else
                     "Other failing tests use files of other assignments; they are not yours to fix:"]
            for test in others[:ATTRIBUTION_TESTS]:
                lines.append(f"- {test}: {', '.join(self._file_label(f) for f in attribution.get(test) or [])}")
            parts.append("\n".join(lines))
        return "\n".join(part for part in parts if part)

    def _uses_only_shared(self, files: list[str]) -> bool:
        """True when a failing test's files are shared (unowned) or protected, with at least one shared file."""
        return (any(self._is_shared(rel) for rel in files)
                and all(self._is_shared(rel) or rel.casefold() in self.protected_folded for rel in files))

    def _owns(self, rel: str) -> bool:
        """Files this worker may change: unprotected files when unscoped, else its scope plus files new this session."""
        folded = rel.casefold()
        if folded in self.protected_folded:
            return False
        if self.write_scope is None:
            return True
        return (folded in {p.casefold() for p in self.write_scope}
                or folded not in {p.casefold() for p in self.before_snapshot})

    def _file_label(self, rel: str) -> str:
        if rel.casefold() in self.protected_folded:
            return f"{rel} (protected, correct)"
        if self._owns(rel):
            return f"{rel} (yours)"
        if self._is_shared(rel):
            return f"{rel} (no assignment owns it; you may change it)"
        owner = self.owner_map.get(rel.casefold())
        return f'{rel} (assignment "{owner}")' if owner else f"{rel} (another assignment)"

    def _own_failures(self) -> list[str]:
        """Failing tests that use a file this worker may change; tests whose files could not be determined count too."""
        attribution = (self.last_test or {}).get("attribution") or {}
        return [test for test in (self.last_test or {}).get("failing_tests") or []
                if not attribution.get(test) or any(self._owns(rel) for rel in attribution.get(test) or [])]

    def _unfinished_tests(self) -> list[str]:
        """"given" mode: given tests that use only this worker's files and still fail at an accepted DONE."""
        if self.status != STATUS_DONE or self.settings.done_check_mode != "given":
            return []
        attribution = (self.last_test or {}).get("attribution") or {}
        return [test for test in self._own_failures() if self._given_test(test) and attribution.get(test)
                and all(self._owns(rel) or rel.casefold() in self.protected_folded for rel in attribution[test])]

    def _given_test(self, test_id: str) -> bool:
        """True unless the failing test comes from a test file that is not protected (written during the run)."""
        head = test_id.split("::", 1)[0].removesuffix(".py").replace("/", ".")
        parts = head.split(".")
        for size in range(len(parts), 0, -1):  # a test class can follow the module name
            rel = "/".join(parts[:size]) + ".py"
            if rel.casefold() in self.protected_folded:
                return True
            if (self.workspace / rel).is_file():
                return False
        return True

    def _attribution_text(self) -> str:
        attribution = (self.last_test or {}).get("attribution") or {}
        if not attribution:
            return ""
        lines = ["Files used by each failing test (found by the host in the test code and traceback):"]
        for test, files in list(attribution.items())[:ATTRIBUTION_TESTS]:
            lines.append(f"- {test}: {', '.join(self._file_label(f) for f in files) if files else 'not determined'}")
        own = self._own_failures()
        lines.append(f"Failing tests that use files you may change: {', '.join(own)}. Start with these."
                     if own else "None of the failing tests use files you may change.")
        return "\n".join(lines)

    def _do_delegate(self, turn: int, title: str, brief: str) -> tuple[bool, str, str, list[str]]:
        """Returns (ok, observation, note, files the helper reported as changed)."""
        if self.delegate_fn is None or self.delegations >= self.settings.max_delegations:
            return (False, f"DELEGATE {title}: Rejected: the delegation limit ({self.settings.max_delegations}) is "
                    "reached; do the remaining work yourself.", "limit reached", [])
        self.delegations += 1
        try:
            outcome = self.delegate_fn(title, brief) or {}
        except Exception as exc:  # noqa: BLE001 - reported to the model and in errors
            self.errors.append(f"turn {turn}: delegate_fn failed: {type(exc).__name__}: {exc}")
            return False, f"DELEGATE {title}: the helper session failed ({type(exc).__name__}: {exc}).", "helper failed", []
        status = str(outcome.get("status") or "unknown")
        changed = [str(p) for p in outcome.get("changed_files") or []]
        note = str(outcome.get("handoff_note") or "").strip()
        text = "\n".join([
            f"DELEGATE {title}: helper session {outcome.get('session_id')} finished with status {status}.",
            f"Changed files: {', '.join(changed) or 'none'}",
            f"Handoff note: {_bounded(note, HANDOFF_NOTE_CHARS) if note else '(no note)'}",
            "The repository may have changed; READ a file again before you edit it.",
        ])
        return status == STATUS_DONE, text, f"session {outcome.get('session_id')}: {status}", changed

    # ---------------------------------------------------------------- context management

    def _current_state(self) -> str:
        budget = min(self.settings.max_file_chars_in_context * 2, max(1500, int(self.cfg.num_ctx * CHARS_PER_TOKEN * 0.25)))
        parts = ["# Current state", "Earlier messages were shortened. Current content of the files you wrote in this session:"]
        if not self.files_written:
            parts.append("You have not written any files yet.")
        for rel in self.files_written:
            target = self.workspace / rel
            if not target.is_file():
                parts.append(f"## {rel}\n(the file no longer exists)")
                continue
            try:
                text = target.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                parts.append(f"## {rel}\n(not readable as text)")
                continue
            block = f"## {rel}\n{_fence(text, _lang_for(rel)) if text else '(empty file)'}"
            if len(block) <= budget:
                parts.append(block)
                budget -= len(block)
            else:
                parts.append(f"## {rel}\n({_line_count(text)} lines, not shown; READ {rel} to see it)")
        if self.last_test is not None:
            last = self.last_test
            parts.append(f"Last test run: {last.get('passed', 0)} passed, {last.get('failed', 0)} failed, "
                         f"{last.get('errors', 0)} errors.")
        return "\n\n".join(parts)

    def _maybe_compact(self, turn: int, observation: str, history: list[dict[str, str]]) -> tuple[str, bool]:
        """Compact `history` + the pending observation when above the trigger; append Current state if so."""
        pending = [*history, {"role": "user", "content": observation}]
        trigger = self.settings.compaction_trigger_ratio * self.cfg.num_ctx
        before = estimate_tokens(pending)
        if before <= trigger:
            return observation, False
        keep = max(1, self.settings.keep_recent_exchanges)  # the newest observation is never shortened
        compacted = compact_history(pending, keep)
        if [m["content"] for m in compacted] == [m["content"] for m in pending]:
            return observation, False
        history[:] = compacted[:-1]
        observation = compacted[-1]["content"] + "\n\n" + self._current_state()
        after = estimate_tokens([*history, {"role": "user", "content": observation}])
        self._log(turn, KIND_COMPACTION, None, True,
                  f"estimated tokens {before} -> {after} (trigger {trigger:.0f}); kept the last {keep} exchanges")
        return observation, True

    # ---------------------------------------------------------------- records

    def _record(self, entry: dict[str, Any]) -> None:
        if self.transcript_path is None:
            return
        self.transcript_path.parent.mkdir(parents=True, exist_ok=True)
        with self.transcript_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")

    def _result(self, elapsed_s: float) -> WorkerSessionResult:
        after_snapshot = ws.snapshot(self.workspace)
        changed = sorted(p for p in set(self.before_snapshot) | set(after_snapshot)
                         if self.before_snapshot.get(p) != after_snapshot.get(p))
        return WorkerSessionResult(
            session_id=self.session_id,
            assignment_index=self.assignment.index,
            heading=self.assignment.heading,
            model=self.cfg.model,
            model_digest=self.model_digest,
            status=self.status or STATUS_TURNS_EXHAUSTED,
            turns_used=self.turn,
            max_turns=self.settings.max_turns,
            actions=self.actions,
            files_written=self.files_written,
            changed_files=changed,
            diffs=ws.unified_diffs(self.before_tree, ws.read_tree(self.workspace)),
            tests_run=self.tests_run,
            last_test_result=self.last_test,
            handoff_note=self.handoff_note,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            wall_s=round(elapsed_s, 3),
            errors=self.errors,
            system_prompt_version=self.prompt_key,
            unfinished_tests=self._unfinished_tests(),
        )


def run_worker_session(
    *,
    session_id: str,
    cfg: RoleConfig,
    workspace: Path,
    request: str,
    assignment: Assignment,
    handoffs: list[dict[str, Any]],
    protected_paths: Iterable[str],
    settings: WorkerSettings | None = None,
    chat_fn: ChatFn = transport.stream_chat,
    transcript_path: Path | None = None,
    resume_transcript: list[dict[str, Any]] | None = None,
    delegate_fn: DelegateFn | None = None,
    cancel_event: threading.Event | None = None,
    model_digest: str | None = None,
    team: list[dict[str, Any]] | None = None,
    write_scope: list[str] | None = None,
    owner_map: dict[str, str] | None = None,
    shared_files: list[str] | None = None,
) -> WorkerSessionResult:
    """Run one fresh worker session (or resume one from its transcript records) and return what it did.

    The model is called only as `chat_fn(cfg, messages, cancel_event=cancel_event)` with `cfg` passed through
    unchanged (with `settings.escalation_temperature`, a copy that differs only in temperature while the session
    makes no progress; the turn record notes it). With `transcript_path`, a `session_start` record (turn 0: config,
    prompt version, team, first user message, baseline files) is written once, then one JSON line per model call.
    `resume_transcript` takes those records and continues after the last completed turn; `wall_s` then covers only
    the resumed run.
    `team` items ({"index", "heading", "state": done|current|pending, "status", "changed_files"}) are shown to
    the worker only under team-aware prompt versions (w2, w3) and only for teams of two or more.
    `write_scope` (opt-in): existing files outside it are rejected as another assignment's (named via `owner_map`,
    path -> owner heading); new files stay allowed. w3 also tells the worker which files it may change.
    `shared_files` (with a write scope): existing files no assignment owns; they stay writable and are labelled as
    unowned in test feedback, but never count as the worker's own files (f4 focus, scoped done-check).
    Statuses: done | turns_exhausted | stagnated | stalled | model_error | protocol_failure | cancelled |
    tooling_error; with `settings.stagnation_limit` > 0 a session that makes no progress ends as "stagnated" with a
    host-written note.
    """
    if cfg.role != ROLE_WORKER:
        raise ValueError(f"worker sessions need a worker RoleConfig, got role {cfg.role!r}")
    settings = settings or WorkerSettings()
    if settings.feedback_version not in FEEDBACK_VERSIONS:
        raise ValueError(f"Unknown worker feedback version {settings.feedback_version!r}")
    if settings.done_check_mode not in DONE_CHECK_MODES:
        raise ValueError(f"Unknown done-check mode {settings.done_check_mode!r}")
    if isinstance(settings.spec_review, bool):  # configs recorded before versioning: True meant s1
        settings = replace(settings, spec_review="s1" if settings.spec_review else "off")
    if settings.spec_review not in SPEC_REVIEW_VERSIONS:
        raise ValueError(f"Unknown spec review version {settings.spec_review!r}")
    if settings.stagnation_limit < 0:
        raise ValueError("stagnation_limit must be >= 0 (0 disables stagnation detection)")
    if settings.escalation_temperature is not None and (settings.stagnation_limit == 0 or settings.escalation_after < 0):
        raise ValueError("sampling escalation needs stagnation_limit > 0 and escalation_after >= 0")
    if settings.escalation_top_p is not None and settings.escalation_temperature is None:
        raise ValueError("escalation_top_p needs escalation_temperature (sampling escalation)")
    root = Path(workspace)
    if not root.is_dir():
        raise ValueError(f"workspace does not exist: {root}")
    session = _WorkerSession(
        session_id=session_id, cfg=cfg, workspace=root, request=request, assignment=assignment,
        handoffs=handoffs, protected_paths=protected_paths, settings=settings,
        chat_fn=chat_fn, transcript_path=transcript_path, delegate_fn=delegate_fn, cancel_event=cancel_event,
        model_digest=model_digest, team=team, write_scope=write_scope, owner_map=owner_map,
        shared_files=shared_files,
    )
    return session.run(resume_transcript)
