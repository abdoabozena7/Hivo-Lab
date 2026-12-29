"""Local planner prompts and calls for Experiment 8.

Prompt versions are immutable once used in a measured run; new behavior gets a new version key so every run
records exactly which text the local planner saw. The planner receives only the user request and the real
worker capabilities, never repository source.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .transport import StreamResult, stream_chat
from .types import RoleConfig, canonical_json, sha256_text

ChatFn = Callable[..., StreamResult]

# Planner prompt v1: copied verbatim from EXPERIMENT_8_COPILOT_PROMPT.md (Track B).
PLANNER_PROMPT_V1 = """You are the lead planner for a local team of small coding agents.
I will give you a software request. Write the actual assignments the team
should execute so the task can be completed without my supervision.

Design the team for this specific problem. Find responsibilities that can
be owned independently, shared contracts and dependencies. For work with
separable components, give each component a distinct owner and assign
integration and verification explicitly. Workers run one after another
and have separate memories. They can inspect files, edit code and run tests.

Give each worker a short, self-contained natural-language brief. Explain
the goal, relevant constraints, what to inspect, what it owns, what it needs
from others, what to hand off, and how to check its result. Include a
recovery strategy if the repository differs from assumptions or tests fail.
Preserve all user requirements. Mark unknown details for discovery.
Do not implement the solution or invent repository facts.

Use a short Markdown heading for each assignment, followed by its brief.
Finish with the integration order and acceptance checks.
Return only the plan.

User request
{task}"""

PLANNER_PROMPTS: dict[str, str] = {"v1": PLANNER_PROMPT_V1}

# Planner prompt v2 = v1 + an explicit, planner-authored write-permission line per brief (enforced by the host).
FILES_LINE_INSTRUCTION = (
    'End each brief with a line "Files you may change: ..." that lists the files this worker may modify,\n'
    'or "none" if it only inspects, tests or reports. The host enforces this line.'
)
PLANNER_PROMPTS["v2"] = PLANNER_PROMPT_V1.replace(
    "Include a\nrecovery strategy", FILES_LINE_INSTRUCTION + "\nInclude a\nrecovery strategy", 1
)
assert PLANNER_PROMPTS["v2"] != PLANNER_PROMPT_V1

# Planner prompt v3 = v2 + ask each brief to name the details small workers tend to get wrong and how to check them
# (evidence: Qwen 7B owners repeatedly missed rounding semantics, rate tables, blank-input and format rules).
PITFALLS_INSTRUCTION = (
    "The workers are small models that follow briefs literally and often miss details. In each brief, name the\n"
    "details that are easy to get wrong in that part (exact formats, rounding and arithmetic, boundary cases,\n"
    "error handling, behavior of the language or library functions involved) and how to check each one."
)
PLANNER_PROMPTS["v3"] = PLANNER_PROMPTS["v2"].replace(
    "Preserve all user requirements. Mark unknown", PITFALLS_INSTRUCTION + "\nPreserve all user requirements. Mark unknown",
    1,
)
assert PLANNER_PROMPTS["v3"] != PLANNER_PROMPTS["v2"]

# Planner prompt v4 = v3 + planner-written executable checks per code-changing assignment (host saves them as a
# protected test file the worker must make pass). Evidence: workers ignored natural-language checks in their briefs
# (6 of 7 hidden failures in a fresh run) and a natural-language "write your checks" rule (w4), but they reliably
# iterate on failing tests.
CHECKS_INSTRUCTION = (
    "For each assignment that changes code, also write one fenced python code block with a few pytest test\n"
    "functions that check that part against the user request. Import only the names the request specifies, use\n"
    "pytest's tmp_path for files, and keep each check small. The host saves these checks as a test file that the\n"
    "worker must make pass. Checks are not the implementation: do not write the solution."
)
PLANNER_PROMPTS["v4"] = PLANNER_PROMPTS["v3"].replace(
    "Preserve all user requirements. Mark unknown", CHECKS_INSTRUCTION + "\nPreserve all user requirements. Mark unknown",
    1,
)
assert PLANNER_PROMPTS["v4"] != PLANNER_PROMPTS["v3"]

# Diagnostic only (arm `forced_team`): same as v1 plus an explicit minimum team size. Always labelled forced.
FORCED_TEAM_LINE = "For this diagnostic run, use at least {min_workers} separate worker assignments."


def _forced(template: str) -> str:
    marker = "Use a short Markdown heading for each assignment"
    return template.replace(marker, FORCED_TEAM_LINE + "\n" + marker, 1)


PLANNER_PROMPTS["v1_forced"] = _forced(PLANNER_PROMPT_V1)
PLANNER_PROMPTS["v2_forced"] = _forced(PLANNER_PROMPTS["v2"])
PLANNER_PROMPTS["v3_forced"] = _forced(PLANNER_PROMPTS["v3"])
PLANNER_PROMPTS["v4_forced"] = _forced(PLANNER_PROMPTS["v4"])

REPLAN_PROMPT_R1 = """You are the lead planner for a local team of small coding agents.
Your earlier plan was executed by the team, but the integrated result does not pass the public checks yet.

Write revised assignments for the work that remains. Keep completed work that is correct; do not ask a
worker to redo it unless the evidence shows it is wrong. Workers run one after another, have separate
memories, and can inspect files, edit code and run tests. Give each worker a short, self-contained
natural-language brief: the goal, what to inspect, what it owns, what it needs from others, what to hand
off, how to check its result, and a recovery strategy. Preserve all user requirements. Do not implement
the solution yourself or invent repository facts.

Use a short Markdown heading for each assignment, followed by its brief.
Finish with the integration order and acceptance checks.
Return only the plan.

User request
{task}

Previous plan
{plan}

What the team did
{outcomes}

Public check results
{evidence}"""

REPLAN_PROMPTS: dict[str, str] = {"r1": REPLAN_PROMPT_R1}
# r2 = r1 + the same host-enforced "Files you may change" line used by planner prompt v2.
REPLAN_PROMPTS["r2"] = REPLAN_PROMPT_R1.replace(
    "Preserve all user requirements. Do not implement",
    FILES_LINE_INSTRUCTION.replace("\n", " ") + "\nPreserve all user requirements. Do not implement",
    1,
)
assert REPLAN_PROMPTS["r2"] != REPLAN_PROMPT_R1

# r3 = r2 + a diagnosis of each failing check for its responsible worker + the v3 pitfalls instruction.
DIAGNOSIS_INSTRUCTION = (
    "For each failing check, work out the likely cause from the evidence and tell the responsible worker, in words,\n"
    "what is wrong and what to change."
)
REPLAN_PROMPTS["r3"] = REPLAN_PROMPTS["r2"].replace(
    "Preserve all user requirements. Do not implement",
    DIAGNOSIS_INSTRUCTION + "\n" + PITFALLS_INSTRUCTION + "\nPreserve all user requirements. Do not implement",
    1,
)
assert REPLAN_PROMPTS["r3"] != REPLAN_PROMPTS["r2"]

# r4 = r3 + the v4 executable-checks instruction (checks of a revised assignment replace the earlier ones).
REPLAN_PROMPTS["r4"] = REPLAN_PROMPTS["r3"].replace(
    "Preserve all user requirements. Do not implement",
    CHECKS_INSTRUCTION + "\nPreserve all user requirements. Do not implement",
    1,
)
assert REPLAN_PROMPTS["r4"] != REPLAN_PROMPTS["r3"]

# r5 = r3 with the diagnosis left to the worker who can read the code, and no inspection-only assignments (measured on
# the replan bench, J49-J53; not used by any candidate: it was not reliably shorter than r3).
REPLAN_R5_DIAGNOSIS = (
    "For each failing check, name the responsible worker and say in one or two sentences what behaviour is wrong\n"
    "and what to change. Do not trace or rewrite the code yourself; the worker reads the code and debugs it."
)
REPLAN_R5_NO_INSPECTION = (
    "Every assignment must change at least one file. Workers inspect files themselves, so do not create review-only\n"
    "or inspection-only assignments."
)
REPLAN_PROMPTS["r5"] = REPLAN_PROMPTS["r3"].replace(
    DIAGNOSIS_INSTRUCTION, REPLAN_R5_DIAGNOSIS + "\n" + REPLAN_R5_NO_INSPECTION, 1)
assert REPLAN_PROMPTS["r5"] != REPLAN_PROMPTS["r3"]

CLARIFY_PROMPT_C1 = """Restate the plan below so that every worker assignment starts with its own short Markdown
heading (for example "## Assignment 1: ...") followed by its brief. Copy the wording of each brief.
Do not add, remove, merge or change assignments or requirements. Keep the integration order and
acceptance checks at the end under their own headings. Return only the restated plan.

Plan
{plan}"""


def render_planner_prompt(request: str, version: str = "v1", *, min_workers: int | None = None) -> str:
    if version not in PLANNER_PROMPTS:
        raise KeyError(f"Unknown planner prompt version {version!r}")
    text = PLANNER_PROMPTS[version]
    if "{min_workers}" in text:
        if min_workers is None or min_workers < 2:
            raise ValueError(f"Prompt {version!r} requires min_workers >= 2")
        text = text.replace("{min_workers}", str(min_workers))
    return text.replace("{task}", request)


def render_replan_prompt(request: str, plan: str, outcomes: str, evidence: str, version: str = "r1") -> str:
    if version not in REPLAN_PROMPTS:
        raise KeyError(f"Unknown replan prompt version {version!r}")
    return (REPLAN_PROMPTS[version].replace("{task}", request).replace("{plan}", plan)
            .replace("{outcomes}", outcomes).replace("{evidence}", evidence))


def render_clarify_prompt(plan: str) -> str:
    return CLARIFY_PROMPT_C1.replace("{plan}", plan)


# Check writer (role "check_writer"): after the High plan, one narrow call per code-changing assignment turns its
# brief into executable pytest checks. Evidence: asking High to write checks inside the plan (v4) made it reason
# past 20k tokens without a visible answer, while workers ignore natural-language checks but iterate on tests.
CHECK_WRITER_PROMPT_K1 = """You write acceptance checks for one assignment of a software team's plan. A small coding
model will implement the assignment and must make your checks pass.

Write one fenced python code block with a few pytest test functions (at most 8) that check this assignment's part
against the user request. Use only names and behavior that the user request states, and import them from the
modules the request names. Use pytest's tmp_path for files. Work out every expected value from the rules in the
user request; if the assignment brief gives an example that disagrees with the request, follow the request.
Do not write the implementation. Return only the code block.

User request
{task}

Assignment: {heading}
{brief}"""

CHECK_WRITER_PROMPTS: dict[str, str] = {"k1": CHECK_WRITER_PROMPT_K1}

# k2: evidence from k1 (medium): it copied a plan example that contradicted the request's rounding rule and wrote a
# currency check contradicting its own other check. The brief now only scopes the part; the request is the only
# source of rules and expected values, and every check must be satisfiable together with the others.
CHECK_WRITER_PROMPT_K2 = """You write acceptance checks for one assignment of a software team's plan. A small coding
model will implement the assignment and must make your checks pass.

Use the assignment below only to know which part of the user request to check. Take every rule, name and expected
value from the user request itself, not from examples in the assignment. Work out each expected value from the
request's rules before you write it. All checks must be satisfiable together and agree with every example in the
user request; leave out any check you are not sure about.

Write one fenced python code block with a few pytest test functions (at most 8) for this part. Import names from
the modules the request names. Use pytest's tmp_path for files. Do not write the implementation. Return only the
code block.

User request
{task}

Assignment: {heading}
{brief}"""
CHECK_WRITER_PROMPTS["k2"] = CHECK_WRITER_PROMPT_K2

# k3: evidence from k2 (J30, J34-J36): at medium it still miscomputed expected values (a document-frequency count)
# and asserted a behavior the request contradicts; at High it reasoned up to 30k tokens on one brief, verifying
# computed values, and sometimes never answered. k3 restricts every expected value to what the request states (or one
# obvious step from a stated rule), asks for the request words behind each assert, and says a wrong check is worse
# than a missing one.
CHECK_WRITER_PROMPT_K3 = """You write acceptance checks for one assignment of a software team's plan. A small coding
model will implement the assignment and must make your checks pass, so a wrong check is worse than a missing one.

Use the assignment below only to know which part of the user request to check. Check only behavior that the user
request states for that part, and take every name, rule and expected value from the request, not from the
assignment. Prefer the request's own examples. Every expected value must be written in the request or follow from
one stated rule in a single obvious step; leave out anything that needs a longer calculation. Above each assert,
quote in a comment the words of the request it checks.

Write one fenced python code block with a few pytest test functions (at most 8) for this part. Import names from
the modules the request names. Use pytest's tmp_path for files. Do not write the implementation. Return only the
code block.

User request
{task}

Assignment: {heading}
{brief}"""
CHECK_WRITER_PROMPTS["k3"] = CHECK_WRITER_PROMPT_K3

# k4: bench evidence for k3 at medium (J36): the slips are arithmetic (a weight computed with the wrong document
# frequency) and over-reach (a behavior asserted for inputs the request does not cover), even when told to use one
# obvious step. k4 forbids computing expected values: only the request's own examples and output formats, and
# otherwise properties stated by the request (exceptions, empty results, order and ties, direction of a change).
CHECK_WRITER_PROMPT_K4 = """You write acceptance checks for one assignment of a software team's plan. A small coding
model will implement the assignment and must make your checks pass, so a wrong check is worse than a missing one.

Use the assignment below only to know which part of the user request to check. Check only behavior that the user
request states for that part, with the names it uses. Never calculate an expected value yourself. An expected value
must be an example written in the request, or the request's own output format filled in with your test's inputs.
For rules that compute numbers or dates, check only properties the request states directly: the exception it names
for invalid input, an empty result, the order of results and how ties are broken, that equal inputs give equal
results, or that a change the request describes moves the result in the direction it describes. Above each assert,
quote in a comment the words of the request it checks.

Write one fenced python code block with a few pytest test functions (at most 8) for this part. Import names from
the modules the request names. Use pytest's tmp_path for files. Do not write the implementation. Return only the
code block.

User request
{task}

Assignment: {heading}
{brief}"""
CHECK_WRITER_PROMPTS["k4"] = CHECK_WRITER_PROMPT_K4


def render_check_writer_prompt(request: str, heading: str, brief: str, version: str = "k1") -> str:
    if version not in CHECK_WRITER_PROMPTS:
        raise KeyError(f"Unknown check writer prompt version {version!r}")
    return (CHECK_WRITER_PROMPTS[version].replace("{task}", request).replace("{heading}", heading)
            .replace("{brief}", brief))


@dataclass
class PlannerOutcome:
    kind: str  # plan | replan | clarify
    prompt_version: str
    role_config: dict[str, Any]
    messages: list[dict[str, Any]]
    messages_sha256: str
    stream: dict[str, Any]
    plan_text: str
    usable: bool
    failure: str | None = None
    started_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_planner_result(result: StreamResult) -> tuple[bool, str | None]:
    """A plan is usable only when the call stopped naturally and returned visible text."""
    if not result.ok:
        return False, result.stop_class
    if result.stop_class == "length":
        return False, "length_truncated" if result.visible else "length_no_visible_answer"
    if not result.visible:
        return False, "empty_visible_answer"
    return True, None


def _call(kind: str, version: str, cfg: RoleConfig, prompt: str, chat_fn: ChatFn,
          cancel_event: threading.Event | None) -> PlannerOutcome:
    messages = [{"role": "user", "content": prompt}]
    result = chat_fn(cfg, messages, cancel_event=cancel_event)
    usable, failure = classify_planner_result(result)
    return PlannerOutcome(
        kind=kind,
        prompt_version=version,
        role_config=cfg.to_dict(),
        messages=messages,
        messages_sha256=sha256_text(canonical_json(messages)),
        stream=result.to_dict(),
        plan_text=result.content,
        usable=usable,
        failure=failure,
    )


def run_planner(cfg: RoleConfig, request: str, *, version: str = "v1", chat_fn: ChatFn = stream_chat,
                cancel_event: threading.Event | None = None, min_workers: int | None = None) -> PlannerOutcome:
    prompt = render_planner_prompt(request, version, min_workers=min_workers)
    return _call("plan", version, cfg, prompt, chat_fn, cancel_event)


def run_replanner(cfg: RoleConfig, request: str, plan: str, outcomes: str, evidence: str, *, version: str = "r1",
                  chat_fn: ChatFn = stream_chat, cancel_event: threading.Event | None = None) -> PlannerOutcome:
    prompt = render_replan_prompt(request, plan, outcomes, evidence, version)
    return _call("replan", version, cfg, prompt, chat_fn, cancel_event)


def run_clarifier(cfg: RoleConfig, plan: str, *, chat_fn: ChatFn = stream_chat,
                  cancel_event: threading.Event | None = None) -> PlannerOutcome:
    return _call("clarify", "c1", cfg, render_clarify_prompt(plan), chat_fn, cancel_event)


def run_check_writer(cfg: RoleConfig, request: str, heading: str, brief: str, *, version: str = "k1",
                     chat_fn: ChatFn = stream_chat, cancel_event: threading.Event | None = None) -> PlannerOutcome:
    return _call("checks", version, cfg, render_check_writer_prompt(request, heading, brief, version), chat_fn,
                 cancel_event)
