"""Pure analysis of stored Experiment 8 run summaries (no model calls, no file system access).

Keeps the report's questions apart: did the planner answer, was the plan usable, did workers make real surviving
contributions, did integration pass the public tests, and did the sealed evaluator accept the final workspace.
Contributions are only measured against the task's baseline files; without a baseline they are reported as unknown.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from statistics import median
from typing import Any, Callable, Iterable, Mapping

from .evaluator import is_test_path
from .orchestrator import DIRECT_HEADING, FREE_DELEGATION_HEADING, GENERIC_REPAIR_V1, GENERIC_TEAM_V1
from .types import ARM_DIRECT, ARM_GENERIC_TEAM, CATEGORY_DEBUGGING, canonical_json

TaskFilesLookup = Callable[[str], Mapping[str, str]]
# Per file: (added, removed) line multisets.
Edits = dict[str, tuple[Counter[str], Counter[str]]]

RUN_METRICS_KIND = "exp8_run_metrics"
SUBSTANTIVE_MIN_LINES = 5
DEBUGGING_MIN_LINES = 1
DEFAULT_GROUP_KEYS = ("arm", "planner_effort", "worker_model", "task_id")
OUTCOME_FIELDS = ("planner_answered", "plan_usable", "multi_worker_success", "delegated_multi_worker_success",
                  "integration_passed", "sealed_passed")
# Scheduled cells that never started: kept in comparison rows, excluded from "attempted" and the medians.
UNRUN_STATUSES = frozenset({"not_run", "unrun", "skipped", "pending", "planned", "queued"})

ORIGIN_PLANNER = "planner"  # planner-authored assignment (plan, replan or replayed plan) dispatched by the host
ORIGIN_HOST = "host"  # host-defined assignment of the direct and generic arms, including their repair rounds
ORIGIN_DELEGATION_ROOT = "delegation_root"  # free-delegation session that received the whole plan
ORIGIN_DELEGATED = "delegated"  # helper session started by another worker session
HOST_DEFINED_HEADINGS = frozenset({DIRECT_HEADING, GENERIC_REPAIR_V1[0], *(heading for heading, _ in GENERIC_TEAM_V1)})
HOST_ARMS = frozenset({ARM_DIRECT, ARM_GENERIC_TEAM})
PLANNER_ROUND_KINDS = frozenset({"plan", "replan", "replay"})
# Reported as None (unknown) when the task baseline is unavailable.
CONTRIBUTION_FIELDS = (
    "contribution_basis", "contributions", "owner_contributions", "substantive_sessions", "idle_sessions",
    "distinct_substantive_owners", "distinct_planner_assignments_substantive", "distinct_delegated_substantive",
    "multi_worker_success", "delegated_multi_worker_success",
)

HELP_REQUEST_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bneed(?:s|ed)?\s+(?:your\s+|human\s+|some\s+|more\s+)?help\b",
        r"\b(?:could you|can you|would you|please)\s+(?:clarify|confirm|specify|provide|advise|let me know|tell me)\b",
        r"\b(?:cannot|can[’']t|can not|unable to)\s+(?:proceed|continue)\s+without\b",
        r"\b(?:needs? (?:clarification|more information|guidance)|genuinely blocked|"
        r"awaiting your (?:confirmation|input|response)|which approach would you prefer|do you want me to)\b",
        r"\b(?:human|manual|user)\s+(?:intervention|assistance|input)\s+(?:is\s+)?(?:required|needed)\b",
    )
)
_HUNK_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
_NO_VISIBLE_FAILURES = frozenset({"empty_visible_answer", "length_no_visible_answer"})
_TOKEN_TOTAL_KEYS = ("total_tokens", "total")
_TOKEN_PART_KEYS = ("input_tokens", "output_tokens", "prompt_tokens", "completion_tokens",
                    "prompt_eval_count", "eval_count", "input", "output")


@dataclass
class SessionContribution:
    """Line-level attribution of one worker session's own edits against the final repository."""

    session_id: str
    heading: str = ""
    round: int | None = None
    assignment_index: int | None = None
    attempt: int | None = None
    parent_session_id: str | None = None
    status: str | None = None
    changed_files: list[str] = field(default_factory=list)
    # Files changed by the session itself; a delegating parent excludes what its helper sessions changed.
    own_changed_files: list[str] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    test_files: list[str] = field(default_factory=list)
    protected_files: list[str] = field(default_factory=list)
    added_lines: int = 0
    removed_lines: int = 0
    surviving_lines: int = 0
    surviving_removals: int = 0
    test_lines_added: int = 0
    substantive: bool = False
    idle: bool = False
    survival_basis: str = "final_files"

    @property
    def overwritten_lines(self) -> int:
        return self.added_lines - self.surviving_lines

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["overwritten_lines"] = self.overwritten_lines
        return data


@dataclass
class OwnerContribution:
    """Surviving work of one owner: every attempt of one dispatched assignment, or one delegated helper task."""

    origin: str
    round: int | None
    assignment_index: int | None
    heading: str
    session_ids: list[str] = field(default_factory=list)
    surviving_lines: int = 0
    surviving_removals: int = 0
    substantive: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, (list, tuple)) else []


def _split_glued(line: str) -> tuple[str, str] | None:
    """Split "old+new" at the '+' whose two halves look most alike (an unchanged line scores highest)."""
    best: tuple[float, int] | None = None
    for index, char in enumerate(line):
        if char == "+":
            left, right = line[:index], line[index + 1:]
            score = 2.0 if left == right else SequenceMatcher(None, left, right).ratio()
            if best is None or score > best[0]:
                best = (score, index)
    return None if best is None else (line[: best[1]], line[best[1] + 1:])


def parse_unified_diff(text: str) -> tuple[list[str], list[str]]:
    """Added and removed line texts of one file's unified diff (headers and context excluded)."""
    added: list[str] = []
    removed: list[str] = []
    old_left = new_left = 0
    glued: int | None = None

    def repair() -> None:
        # `workspace.unified_diffs` writes no "\ No newline at end of file" marker, so a removed last line that
        # lacks a newline swallows the next added line ("-old+new"); the hunk then ends one addition short.
        if new_left == 1 and glued is not None:
            parts = _split_glued(removed[glued])
            if parts is not None:
                removed[glued], extra = parts
                added.append(extra)

    for line in text.splitlines():
        header = _HUNK_RE.match(line)
        if header:
            repair()
            old_left, new_left, glued = int(header.group(1) or 1), int(header.group(2) or 1), None
            continue
        if old_left <= 0 and new_left <= 0:
            continue
        tag, body = line[:1], line[1:]
        if tag == "+":
            added.append(body)
            new_left -= 1
        elif tag == "-":
            removed.append(body)
            old_left -= 1
            glued = len(removed) - 1 if old_left == 0 else None
        elif tag != "\\":
            old_left -= 1
            new_left -= 1
            glued = None
    repair()
    return added, removed


def _significant(lines: Counter[str]) -> Counter[str]:
    """Stripped non-blank, non-comment lines, keeping multiplicity."""
    out: Counter[str] = Counter()
    for line, count in lines.items():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            out[stripped] += count
    return out


def _file_lines(text: str) -> Counter[str]:
    return _significant(Counter(text.splitlines()))


def _file_kind(path: str, protected: frozenset[str]) -> str:
    if path in protected:
        return "protected"
    if is_test_path(path):
        return "test"
    return "source" if path.endswith(".py") else "other"


def _str_list(value: Any) -> list[str]:
    return [str(item) for item in value] if isinstance(value, (list, tuple)) else []


def _raw_edits(session: dict[str, Any]) -> Edits:
    diffs = session.get("diffs") if isinstance(session.get("diffs"), dict) else {}
    edits: Edits = {}
    for path, diff in diffs.items():
        added, removed = parse_unified_diff(str(diff or ""))
        edits[str(path)] = (Counter(added), Counter(removed))
    return edits


def _children_by_parent(sessions: list[dict[str, Any]], ids: list[str]) -> dict[int, list[int]]:
    """Helper sessions per parent position, from each child's `parent_session_id` and each parent's `children`."""
    position = {session_id: index for index, session_id in enumerate(ids)}
    children: dict[int, set[int]] = {}
    for index, session in enumerate(sessions):
        parent = position.get(str(session.get("parent_session_id") or ""))
        if parent is not None and parent != index:
            children.setdefault(parent, set()).add(index)
        for child_id in _str_list(session.get("children")):
            child = position.get(child_id)
            if child is not None and child != index:
                children.setdefault(index, set()).add(child)
    return {parent: sorted(kids) for parent, kids in children.items()}


def _without_children(edits: Edits, children: list[Edits]) -> Edits:
    """A delegating session's own edits: its diffs include its helpers' changes, so remove those (multiset)."""
    own: Edits = {}
    for path, (added, removed) in edits.items():
        added, removed = Counter(added), Counter(removed)
        for child in children:
            if path in child:
                added -= child[path][0]
                removed -= child[path][1]
        own[path] = (added, removed)
    return own


def _consume(pool: Counter[str], lines: Counter[str]) -> int:
    matched = 0
    for line, count in lines.items():
        taken = min(count, pool[line])
        if taken > 0:
            pool[line] -= taken
            matched += taken
    return matched


def _replay(baseline: dict[str, Counter[str]], edits: list[Edits]) -> dict[str, Counter[str]]:
    """Final line multisets reconstructed by applying every session's own removals and additions in order."""
    state = {path: Counter(counts) for path, counts in baseline.items()}
    for per_file in edits:
        for path, (added, removed) in per_file.items():
            state[path] = (state.get(path, Counter()) - removed) + added
    return state


def _is_substantive(surviving_lines: int, surviving_removals: int, debugging: bool) -> bool:
    if debugging:
        return surviving_lines + surviving_removals >= DEBUGGING_MIN_LINES
    return surviving_lines >= SUBSTANTIVE_MIN_LINES


def contribution_attribution(
    task_files: Mapping[str, str],
    sessions: list[dict[str, Any]],
    final_files: Mapping[str, str] | None,
    *,
    protected: Iterable[str] = (),
    category: str | None = None,
) -> list[dict[str, Any]]:
    """Attribute each session's own source edits against the task baseline and count which survive.

    `task_files` is the fixture baseline and is required. Only non-blank, non-comment lines of non-test, non-protected
    `.py` files count. A delegating parent is credited only with lines its helper sessions (`parent_session_id` /
    `children`) did not add or remove. Surviving lines are matched as a multiset of stripped lines against what the
    final files hold beyond the baseline (so moves and re-indents earn nothing), consumed latest session first, so
    overwritten or duplicated work is credited once. With `final_files=None` the final state is replayed from the own
    edits. Substantive: >= 5 surviving added lines, or for debugging tasks >= 1 surviving added or removed line.
    """
    if task_files is None:
        raise ValueError("contribution attribution needs the task's baseline files")
    protected_set = frozenset(protected)
    debugging = category == CATEGORY_DEBUGGING
    ids = [str(session.get("session_id") or f"session-{index}") for index, session in enumerate(sessions)]
    raw = [_raw_edits(session) for session in sessions]
    kids = _children_by_parent(sessions, ids)
    records: list[SessionContribution] = []
    source_edits: list[Edits] = []
    for index, session in enumerate(sessions):
        children = kids.get(index, [])
        own = _without_children(raw[index], [raw[child] for child in children])
        listed = set(_str_list(session.get("changed_files"))) | set(raw[index])
        delegated = set().union(*(set(_str_list(sessions[c].get("changed_files"))) | set(raw[c]) for c in children))
        own_changed = sorted({path for path, (added, removed) in own.items() if added or removed}
                             | {path for path in listed - set(raw[index]) if path not in delegated})
        kinds = {path: _file_kind(path, protected_set) for path in own_changed}
        record = SessionContribution(
            session_id=ids[index],
            heading=str(session.get("heading") or ""),
            round=session.get("round"),
            assignment_index=session.get("assignment_index"),
            attempt=session.get("attempt"),
            parent_session_id=session.get("parent_session_id"),
            status=session.get("status"),
            changed_files=sorted(listed),
            own_changed_files=own_changed,
            source_files=[path for path in own_changed if kinds[path] == "source"],
            test_files=[path for path in own_changed if kinds[path] == "test"],
            protected_files=[path for path in own_changed if kinds[path] == "protected"],
            idle=not own_changed,
            survival_basis="final_files" if final_files is not None else "replayed_diffs",
        )
        per_file: Edits = {}
        for path in own_changed:
            if path not in own or kinds[path] not in ("source", "test"):
                continue
            added, removed = _significant(own[path][0]), _significant(own[path][1])
            if kinds[path] == "test":
                record.test_lines_added += sum(added.values())
                continue
            per_file[path] = (added, removed)
            record.added_lines += sum(added.values())
            record.removed_lines += sum(removed.values())
        records.append(record)
        source_edits.append(per_file)

    baseline = {path: _file_lines(text) for path, text in task_files.items()}
    if final_files is not None:
        final = {path: _file_lines(text) for path, text in final_files.items()}
    else:
        final = _replay(baseline, source_edits)
    gained: dict[str, Counter[str]] = {}
    lost: dict[str, Counter[str]] = {}
    for path in {path for per_file in source_edits for path in per_file}:
        before, after = baseline.get(path, Counter()), final.get(path, Counter())
        gained[path], lost[path] = after - before, before - after
    for record, per_file in zip(reversed(records), reversed(source_edits)):
        for path, (added, removed) in per_file.items():
            record.surviving_lines += _consume(gained[path], added)
            record.surviving_removals += _consume(lost[path], removed)
    for record in records:
        record.substantive = _is_substantive(record.surviving_lines, record.surviving_removals, debugging)
    return [record.to_dict() for record in records]


def _origin(session: dict[str, Any], round_info: dict[str, Any] | None, arm: Any) -> str:
    """Who authored the session's assignment; host-defined headings never count as planner-authored."""
    heading = str(session.get("heading") or "")
    if session.get("parent_session_id"):
        return ORIGIN_DELEGATED
    if (round_info or {}).get("free_delegation") or heading == FREE_DELEGATION_HEADING:
        return ORIGIN_DELEGATION_ROOT
    if heading in HOST_DEFINED_HEADINGS or arm in HOST_ARMS:
        return ORIGIN_HOST
    kind = (round_info or {}).get("kind")
    return ORIGIN_PLANNER if kind is None or kind in PLANNER_ROUND_KINDS else ORIGIN_HOST


def _normalized(text: Any) -> str:
    return " ".join(str(text or "").split()).lower()


def owner_contributions(
    sessions: list[dict[str, Any]],
    contributions: list[dict[str, Any]],
    *,
    rounds: list[dict[str, Any]] | None = None,
    arm: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """Group session contributions by owner and judge each owner's combined surviving work.

    Dispatched assignments are keyed by (round, assignment_index), so host retries of one assignment count once;
    delegated helpers by (round, task title); a free-delegation root once per round.
    """
    rounds_by_number = {info.get("round"): info for info in rounds or [] if isinstance(info, dict)}
    owners: dict[tuple[Any, ...], OwnerContribution] = {}
    for session, contribution in zip(sessions, contributions):
        origin = _origin(session, rounds_by_number.get(session.get("round")), arm)
        index = session.get("assignment_index")
        dispatched = origin in (ORIGIN_PLANNER, ORIGIN_HOST)
        if origin == ORIGIN_DELEGATION_ROOT:
            identity: Any = "root"
        elif dispatched and index is not None:
            identity = index
        else:
            identity = _normalized(session.get("heading")) or contribution["session_id"]
        key = (origin, session.get("round"), identity)
        owner = owners.get(key)
        if owner is None:
            owner = owners[key] = OwnerContribution(origin=origin, round=session.get("round"),
                                                    assignment_index=index if dispatched else None,
                                                    heading=str(session.get("heading") or ""))
        owner.session_ids.append(contribution["session_id"])
        owner.surviving_lines += int(contribution.get("surviving_lines") or 0)
        owner.surviving_removals += int(contribution.get("surviving_removals") or 0)
    debugging = category == CATEGORY_DEBUGGING
    for owner in owners.values():
        owner.substantive = _is_substantive(owner.surviving_lines, owner.surviving_removals, debugging)
    return [owner.to_dict() for owner in owners.values()]


def asks_for_help(note: Any) -> bool:
    """True when a worker handoff note asks a human for help or clarification."""
    return isinstance(note, str) and any(pattern.search(note) for pattern in HELP_REQUEST_PATTERNS)


def _planner_answered(planner: dict[str, Any] | None, rounds: list[dict[str, Any]]) -> bool | None:
    """Visible-answer evidence from the planner record; None without a planner or without evidence."""
    if planner is None:
        return None
    stream = planner.get("stream") if isinstance(planner.get("stream"), dict) else {}
    for source in (planner, stream):
        for key in ("answered", "visible"):
            if isinstance(source.get(key), bool):
                return source[key]
    for source in (planner, stream):
        for key in ("plan_text", "visible_text", "content"):
            if isinstance(source.get(key), str):
                return bool(source[key].strip())
    if planner.get("failure") in _NO_VISIBLE_FAILURES:
        return False
    if planner.get("usable") is True or (rounds and rounds[0].get("assignments")):
        return True
    return None


def _plan_usable(planner: dict[str, Any] | None, answered: bool | None, assignment_count: int) -> bool | None:
    if planner is None:
        return None
    flag = planner.get("usable", planner.get("plan_usable"))
    return (flag if isinstance(flag, bool) else answered is True) and assignment_count > 0


def _planner_effort(summary: dict[str, Any], planner: dict[str, Any] | None) -> str | None:
    value = summary.get("planner_effort")
    if value is None and planner is not None:
        value = planner.get("effort", planner.get("think"))
    if value is None:
        return None
    if isinstance(value, bool):
        return "think" if value else "no_think"
    return str(value)


def _token_total(value: Any) -> float | None:
    if _is_number(value):
        return value
    if not isinstance(value, dict):
        return None
    for key in _TOKEN_TOTAL_KEYS:
        if _is_number(value.get(key)):
            return value[key]
    parts = [value[key] for key in _TOKEN_PART_KEYS if _is_number(value.get(key))]
    return sum(parts) if parts else None


def _tokens_by_role(summary: dict[str, Any], sessions: list[dict[str, Any]]) -> dict[str, Any]:
    recorded = summary.get("tokens_by_role")
    if isinstance(recorded, dict) and recorded:
        return dict(recorded)
    inputs = [s["input_tokens"] for s in sessions if _is_number(s.get("input_tokens"))]
    outputs = [s["output_tokens"] for s in sessions if _is_number(s.get("output_tokens"))]
    if not inputs and not outputs:
        return {}
    return {"worker": {"input_tokens": sum(inputs), "output_tokens": sum(outputs)}}


def _wall_total(summary: dict[str, Any], phases: dict[str, Any]) -> float | None:
    for value in (summary.get("wall_s"), summary.get("total_wall_s"), phases.get("total")):
        if _is_number(value):
            return float(value)
    numbers = [float(value) for value in phases.values() if _is_number(value)]
    return round(sum(numbers), 3) if numbers else None


def _suite_passed(sealed: dict[str, Any] | None, suite: str) -> bool | None:
    run = sealed.get(suite) if sealed is not None else None
    return bool(run.get("all_passed")) if isinstance(run, dict) else None


def _baseline_files(summary: dict[str, Any], task_files: Mapping[str, str] | None,
                    lookup: TaskFilesLookup | None) -> Mapping[str, str] | None:
    if task_files is not None:
        return task_files
    task_id = summary.get("task_id")
    if lookup is None or task_id is None:
        return None
    try:
        return lookup(str(task_id))
    except (LookupError, ValueError):
        return None


def _contribution_metrics(summary: dict[str, Any], sessions: list[dict[str, Any]], rounds: list[dict[str, Any]],
                          baseline: Mapping[str, str] | None, final_files: Mapping[str, str] | None,
                          protected: tuple[str, ...], category: str | None,
                          sealed_passed: bool | None) -> dict[str, Any]:
    metrics: dict[str, Any] = dict.fromkeys(CONTRIBUTION_FIELDS)
    if baseline is None:
        return metrics
    contributions = contribution_attribution(baseline, sessions, final_files, protected=protected, category=category)
    owners = owner_contributions(sessions, contributions, rounds=rounds, arm=summary.get("arm"), category=category)
    planner_owned = sum(1 for o in owners if o["substantive"] and o["origin"] == ORIGIN_PLANNER)
    delegated = sum(1 for o in owners if o["substantive"] and o["origin"] in (ORIGIN_DELEGATION_ROOT, ORIGIN_DELEGATED))
    metrics.update({
        "contribution_basis": "final_files" if final_files is not None else "replayed_diffs",
        "contributions": contributions,
        "owner_contributions": owners,
        "substantive_sessions": sum(1 for c in contributions if c["substantive"]),
        "idle_sessions": sum(1 for c in contributions if c["idle"]),
        "distinct_substantive_owners": sum(1 for o in owners if o["substantive"]),
        "distinct_planner_assignments_substantive": planner_owned,
        "distinct_delegated_substantive": delegated,
        "multi_worker_success": planner_owned >= 2 and sealed_passed is True,
        "delegated_multi_worker_success": delegated >= 2 and sealed_passed is True,
    })
    return metrics


def summarize_run(
    summary: dict[str, Any],
    task_files: Mapping[str, str] | None = None,
    final_files: Mapping[str, str] | None = None,
    *,
    task_files_lookup: TaskFilesLookup | None = None,
    category: str | None = None,
    protected: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Per-run metrics keeping planner answer, plan usability, contributions, integration and acceptance apart.

    Contributions need the task baseline: `task_files`, or `task_files_lookup(task_id)`; without one every field in
    CONTRIBUTION_FIELDS is None (unknown). Final files default to `summary["final_files"]`; without them survival is
    replayed from the session diffs. `multi_worker_success` needs >= 2 distinct planner-authored assignments with
    substantive surviving work (retries count once; direct/generic host assignments never count) and a sealed pass;
    `delegated_multi_worker_success` is the free-delegation counterpart (root plus helper sessions).
    """
    planner = summary.get("planner") if isinstance(summary.get("planner"), dict) else None
    rounds = _dicts(summary.get("rounds"))
    sessions = _dicts(summary.get("sessions"))
    integration = _dicts(summary.get("integration"))
    sealed = summary.get("sealed") if isinstance(summary.get("sealed"), dict) else None
    switches = _dicts(summary.get("switches"))
    phases = summary.get("phase_wall_s") if isinstance(summary.get("phase_wall_s"), dict) else {}
    category = category or summary.get("category")
    protected_paths = tuple(protected) if protected is not None else tuple(_str_list(summary.get("protected_paths")))
    if final_files is None and isinstance(summary.get("final_files"), dict):
        final_files = summary["final_files"]

    assignments_by_round = [len(r.get("assignments") or []) for r in rounds]
    assignment_count = assignments_by_round[0] if assignments_by_round else 0
    answered = summary.get("planner_answered")
    if not isinstance(answered, bool):
        answered = _planner_answered(planner, rounds)
    usable = summary.get("plan_usable")
    if not isinstance(usable, bool):
        usable = _plan_usable(planner, answered, assignment_count)
    sealed_passed = bool(sealed.get("passed")) if sealed is not None else None
    tokens_by_role = _tokens_by_role(summary, sessions)
    role_totals = [total for total in map(_token_total, tokens_by_role.values()) if total is not None]
    tokens_total = summary.get("tokens_total") if _is_number(summary.get("tokens_total")) else (
        sum(role_totals) if role_totals else None)
    switch_ms = [float(s["ms"]) for s in switches if _is_number(s.get("ms"))]
    help_sessions = [str(s.get("session_id") or f"session-{i}")
                     for i, s in enumerate(sessions) if asks_for_help(s.get("handoff_note"))]
    interventions = summary.get("human_interventions")
    replans = summary.get("replans_used")
    contribution = _contribution_metrics(summary, sessions, rounds,
                                         _baseline_files(summary, task_files, task_files_lookup), final_files,
                                         protected_paths, category, sealed_passed)
    return {
        "kind": RUN_METRICS_KIND,
        "run_id": summary.get("run_id"),
        "arm": summary.get("arm"),
        "task_id": summary.get("task_id"),
        "category": category,
        "status": summary.get("status") or "unknown",
        "planner_model": planner.get("model") if planner is not None else None,
        "planner_effort": _planner_effort(summary, planner),
        "worker_model": summary.get("worker_model"),
        "planner_answered": answered,
        "plan_usable": usable,
        "assignment_count": assignment_count,
        "assignments_by_round": assignments_by_round,
        "sessions_run": len(sessions),
        "sessions_done": sum(1 for s in sessions if s.get("status") == "done"),
        "integration_passed": any(r.get("all_passed") is True for r in integration),
        "integration_gate_passed": any(r.get("gate_passed", r.get("all_passed")) is True for r in integration),
        "integration_rounds": len(integration),
        "sealed_passed": sealed_passed,
        "sealed_public_passed": _suite_passed(sealed, "public"),
        "sealed_hidden_passed": _suite_passed(sealed, "hidden"),
        "protected_ok": sealed.get("protected_ok") if sealed is not None else None,
        "protected_violations": list(sealed.get("protected_violations") or []) if sealed is not None else [],
        "replans_used": int(replans) if _is_number(replans) else 0,
        "switches": {"count": len(switches), "total_ms": round(sum(switch_ms), 1),
                     "failed": sum(1 for s in switches if s.get("ok") is False)},
        "tokens_by_role": tokens_by_role,
        "tokens_total": tokens_total,
        "wall_s_by_phase": dict(phases),
        "wall_s_total": _wall_total(summary, phases),
        "help_requests": len(help_sessions),
        "help_request_sessions": help_sessions,
        "human_interventions": int(interventions) if _is_number(interventions) else 0,
        **contribution,
    }


def _group_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return canonical_json(value)


def _median(values: Iterable[Any]) -> float | None:
    numbers = [float(value) for value in values if _is_number(value)]
    return round(float(median(numbers)), 3) if numbers else None


def comparison_rows(
    summaries: list[dict[str, Any]],
    group_keys: tuple[str, ...] = DEFAULT_GROUP_KEYS,
    *,
    task_files: Mapping[str, Mapping[str, str]] | None = None,
    task_files_lookup: TaskFilesLookup | None = None,
) -> list[dict[str, Any]]:
    """One row per group with outcome counts, status counts and medians; failed and unrun cells are kept.

    Accepts raw run summaries (baselines from `task_files[task_id]` or `task_files_lookup(task_id)`; runs without a
    baseline get unknown contributions) or `summarize_run` outputs. Outcome columns count runs where the flag is True;
    `contributions_known` counts runs whose contributions were measured; medians cover attempted runs.
    """
    lookup = task_files_lookup
    if lookup is None and task_files is not None:
        lookup = task_files.__getitem__
    metrics = [s if s.get("kind") == RUN_METRICS_KIND else summarize_run(s, task_files_lookup=lookup)
               for s in summaries]
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for item in metrics:
        groups.setdefault(tuple(_group_value(item.get(name)) for name in group_keys), []).append(item)
    rows: list[dict[str, Any]] = []
    for key in sorted(groups, key=lambda k: tuple((value is None, str(value)) for value in k)):
        members = groups[key]
        statuses = [str(m.get("status") or "unknown") for m in members]
        attempted = [m for m, status in zip(members, statuses) if status not in UNRUN_STATUSES]
        row: dict[str, Any] = dict(zip(group_keys, key))
        row.update({
            "cells": len(members),
            "attempted": len(attempted),
            "status_counts": dict(sorted(Counter(statuses).items())),
            "planner_runs": sum(1 for m in members if m.get("planner_answered") is not None),
            "contributions_known": sum(1 for m in members if m.get("contribution_basis") is not None),
            **{name: sum(1 for m in members if m.get(name) is True) for name in OUTCOME_FIELDS},
            "sealed_evaluated": sum(1 for m in members if m.get("sealed_passed") is not None),
            "median_wall_s": _median(m.get("wall_s_total") for m in attempted),
            "median_tokens": _median(m.get("tokens_total") for m in attempted),
        })
        rows.append(row)
    return rows


def _format_value(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.2f}".rstrip("0").rstrip(".")
    if isinstance(value, dict):
        return ", ".join(f"{key}={_format_value(item)}" for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(_format_value(item) for item in value)
    return str(value)


def _cell(value: Any) -> str:
    return " ".join(_format_value(value).splitlines()).replace("|", "\\|")


def markdown_table(rows: list[dict[str, Any]], columns: list[str]) -> str:
    """GitHub Markdown table; missing values render as "-", booleans as yes/no, floats with <= 2 decimals."""
    lines = [
        "| " + " | ".join(_cell(column) for column in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    lines.extend("| " + " | ".join(_cell(row.get(column)) for column in columns) + " |" for row in rows)
    return "\n".join(lines)
