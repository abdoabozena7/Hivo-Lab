"""Tolerant reader for the local planner's natural-language team plans (Experiment 8).

The reader only *locates* sections. It never writes, merges or invents assignments: each brief is the planner's
exact text between its heading line and the next section boundary, with surrounding blank lines stripped.

Recognized assignment headings: ATX (`#`..`####`), bold-only lines (`**Title**`, `__Title__`, optional ':'),
numbered bold lines (`**1. Title**` or the list form `1. **Title**`; the form the plan's headings use is the tier,
lines of the other form are body text) and labelled lines (`Assignment 2: Title`, `Worker B - Title`). An
integration-order or acceptance section owns everything up to the next heading of its own form, so list items in it
never become assignments. The style that yields the assignments is chosen per plan; a single top-level document title
(e.g. `# Plan`) wrapping lower-level headings is not an assignment, and grouping headings (`## Phase 1 ...`) whose
sub-headings are owner-labelled workers are containers. Integration order, acceptance checks and informational
sections (overview, notes, ...) are recognized by heading text. Lines inside fenced code blocks and, unless the whole
plan is quoted, inside block quotes are never headings. A plan without recognizable assignment headings is returned
with `parse_method="failed"` so the host can request a logged clarification.

Dispatch order is changed only by a machine-readable integration order: an ordered list (numbered, bulleted or
`Step N:` lines) or a single arrow chain (`A -> B -> C`) whose every item names exactly one assignment, by its full
heading name or by a label its own heading carries ("Worker A", "Assignment 2"), with no repeats and no other
assignment named only in surrounding prose. `Step N`/`Phase N`/`Stage N` never refer to plan positions. Anything else
keeps plan order with a warning. Unmentioned assignments keep their place right after their plan predecessor; when
the listed order agrees with plan order, plain plan order is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from typing import Any

from .types import Assignment, ParsedPlan, sha256_text

PARSE_ATX = "atx_headings"
PARSE_BOLD = "bold_headings"
PARSE_NUMBERED = "numbered_headings"
PARSE_LABELLED = "labelled_lines"
PARSE_FAILED = "failed"
PARSE_METHODS = (PARSE_ATX, PARSE_BOLD, PARSE_NUMBERED, PARSE_LABELLED, PARSE_FAILED)

ORDER_MENTIONS = "integration_order_mentions"
ORDER_PLAN = "plan_order"

SHORT_BRIEF_CHARS = 40
LONG_PLAN_CHARS = 1200
MAX_ASSIGNMENT_LEVEL = 4

_ATX = "atx"
_NUMBERED_IN = "numbered_in"  # **1. Title**
_NUMBERED_OUT = "numbered_out"  # 1. **Title** (a list item)
_BOLD = "bold"
_LABELLED = "labelled"
_SPECIAL_LINE = "special_line"
_NUMBERED_FORMS = (_NUMBERED_IN, _NUMBERED_OUT)
_TIER_METHOD = {_ATX: PARSE_ATX, _NUMBERED_IN: PARSE_NUMBERED, _NUMBERED_OUT: PARSE_NUMBERED, _BOLD: PARSE_BOLD,
                _LABELLED: PARSE_LABELLED}

_ASSIGN = "assignment"
_INTEGRATION = "integration_order"
_ACCEPTANCE = "acceptance_checks"
_BOTH = "integration_and_acceptance"
_OTHER = "other"


def _phrases(kind: str, *items: str) -> list[tuple[tuple[str, ...], str]]:
    return [(tuple(item.split()), kind) for item in items]


# Heading texts that name a plan-level section instead of an assignment (matched on normalized words; the heading
# must consist only of these phrases plus filler words, so "Order service" stays an assignment).
_PHRASES = sorted(
    _phrases(_INTEGRATION, "integration order", "integration sequence", "integration sequencing",
             "integration ordering", "execution order", "execution sequence", "dispatch order", "dependency order",
             "work order", "worker order", "run order", "assignment order", "implementation order", "merge order",
             "order of work", "order of execution", "order of integration", "order of operations",
             "order of assignments", "order of implementation", "sequencing", "sequence", "ordering", "order")
    + _phrases(_ACCEPTANCE, "acceptance checks", "acceptance check", "acceptance criteria", "acceptance tests",
               "acceptance test", "verification checks", "verification check", "final checks", "final check",
               "definition of done", "success criteria", "done criteria", "completion criteria", "exit criteria",
               "acceptance", "checks")
    + _phrases(_OTHER, "overview", "summary", "goal", "goals", "objective", "objectives", "purpose", "context",
               "background", "assumptions", "assumption", "notes", "note", "team", "roles", "constraints",
               "requirements", "risks", "open questions", "questions", "unknowns", "dependencies",
               "shared contracts", "shared contract", "glossary", "scope", "introduction", "intro", "references",
               "recovery strategy"),
    key=lambda item: -len(item[0]),
)
_FILLER = frozenset({"and", "the", "a", "an", "of", "for", "to", "with", "final", "overall", "global", "suggested",
                     "recommended", "proposed", "plan", "section", "high", "level", "key", "general", "project",
                     "list", "s"})
# Removable only next to an integration/acceptance phrase ("Integration and execution order").
_MODIFIERS = frozenset({"integration", "verification", "validation"})
# Typical sub-section labels inside a brief; headings made only of these are not assignments.
_SUBLABELS = frozenset({
    "goal", "goals", "objective", "objectives", "purpose", "context", "background", "constraints", "scope",
    "inspect", "what to inspect", "inputs", "needs", "what it needs", "dependencies", "depends on", "owns",
    "ownership", "owned files", "files", "responsibilities", "deliverables", "outputs", "handoff", "hand off",
    "handoffs", "what to hand off", "checks", "how to check", "verification", "validation", "tests", "testing",
    "acceptance", "recovery", "recovery strategy", "fallback", "steps", "approach", "notes", "risks",
    "assumptions", "unknowns", "discovery", "brief", "details", "instructions", "requirements", "implementation",
    "edit", "edits", "result", "results", "summary", "overview",
})
# The brief fields the planner prompts ask for. A flat heading (bold or numbered) that only names one of them is a
# sub-section of the preceding assignment, never an assignment of its own, when the same heading form also carries
# real assignment titles (a High replan wrote "**Worker 1 – ...**" followed by "**What it owns**", "**How to check**",
# ... sub-sections; J51). Narrower than _SUBLABELS: titles such as "Tests" or "Verification" stay assignments.
_BRIEF_FIELDS = frozenset({
    "goal", "goals", "constraints", "what to inspect", "what it owns", "what it needs", "what it needs from others",
    "what to hand off", "what it will hand off", "what it hands off", "hand off", "handoff", "how to check",
    "how to check its result", "recovery strategy", "files you may change", "easy to get wrong details",
})
_CONTAINER_WORDS = frozenset({"assignments", "breakdown", "prompt", "roadmap", "workstreams", "allocation"})
_PLAN_CONTAINER_RE = re.compile(r"\bplans?\b\s*(?:$|[-–—:(|]|\b(?:for|to|of|on)\b)", re.IGNORECASE)

_LABEL_WORDS = (r"assignment|worker|agent|sub-?agent|role|owner|workstream|work\s+package|team\s+member|member|"
                r"engineer|developer|task|sub-?task")
_OWN_LABEL_RE = re.compile(rf"(?<![A-Za-z])(?P<word>(?i:{_LABEL_WORDS}))\s*#?\s*(?P<id>\d{{1,3}}|[A-Z])(?![A-Za-z0-9])")
_ATX_RE = re.compile(r"^\s{0,3}(?P<h>#{1,6})(?:[ \t]+(?P<t>.*?))?(?:[ \t]+#+)?[ \t]*$")
_NUM_BOLD_A_RE = re.compile(r"^\s{0,3}(?P<num>\d{1,3})[.)]\s+(?P<d>\*\*|__)(?P<t>(?!\s).+?)(?P=d)\s*[:：\-–—]?\s*$")
_NUM_BOLD_B_RE = re.compile(r"^\s{0,3}(?P<d>\*\*|__)\s*(?P<num>\d{1,3})[.)]\s+(?P<t>.+?)\s*(?P=d)\s*[:：]?\s*$")
_BOLD_RE = re.compile(r"^\s{0,3}(?P<d>\*\*|__)(?P<t>(?!\s).+?)(?P=d)\s*[:：]?\s*$")
_LABELLED_RE = re.compile(
    rf"^\s{{0,3}}(?:(?:[-*+]|\d{{1,3}}[.)])\s+)?(?:\*\*|__)?\s*(?P<word>(?i:{_LABEL_WORDS}))\s*#?\s*"
    rf"(?P<id>\d{{1,3}}|[A-Z])(?![A-Za-z0-9])\s*(?:\*\*|__)?\s*(?:[:.)\-–—]|(?=\()|$)"
)
_LIST_RE = re.compile(r"^\s{0,3}(?:[-*+]|\d{1,3}[.)])\s+")
_SPECIAL_LINE_RE = re.compile(r"^\s{0,3}(?P<t>[^:：\n]{3,60}?)\s*[:：]\s*(?P<tail>.*)$")
_QUOTE_RE = re.compile(r"^\s{0,3}>[ \t]?")
_FENCE_RE = re.compile(r"^\s{0,3}(?P<f>`{3,}|~{3,})")
_LEADING_NUMBER_RE = re.compile(r"^(\d{1,3})[.)]\s")
_WORD_RE = re.compile(r"[a-z0-9]+")

# Dispatch-order references (see module docstring): ordered items and arrow chains only.
_GENERIC_WORDS = frozenset({
    "assignment", "assignments", "worker", "workers", "agent", "agents", "owner", "owners", "task", "tasks", "step",
    "steps", "role", "roles", "team", "member", "engineer", "developer", "implement", "implementation",
    "implementer", "module", "modules", "code", "file", "files", "test", "tests", "testing", "update", "updates",
    "build", "create", "write", "make", "support", "logic", "layer", "final", "check", "checks", "verify",
    "integration", "integrate", "work", "phase", "part", "stage", "order", "first", "then", "after", "before",
    "with", "from", "into", "that", "this", "each", "both", "fixes", "adds", "core", "main", "existing",
    "repository", "changes", "change", "public",
})
_NUM_ITEM_RE = re.compile(r"^(?P<indent>[ \t]*)(?:>[ \t]?)*(?P<num>\d{1,3})[.)][ \t]+(?P<body>\S.*)$")
_BULLET_ITEM_RE = re.compile(r"^(?P<indent>[ \t]*)(?:>[ \t]?)*[-*+][ \t]+(?P<body>\S.*)$")
_STEP_ITEM_RE = re.compile(r"^(?P<indent>[ \t]*)(?:>[ \t]?)*(?i:step|phase|stage)[ \t]+(?P<num>\d{1,3})[ \t]*[:.)\-–—][ \t]*"
                           r"(?P<body>\S.*)$")
_ARROW_SPLIT_RE = re.compile(r"[ \t]*(?:-->|->|=>|→|⇒|➜|⟶|➡)[ \t]*")
_BARE_ID_RE = re.compile(r"^(?:\*\*|__)?#?(?P<id>\d{1,3}|[A-Z])(?:\*\*|__)?[.:)]?$")
_PLURAL_LABEL_RE = re.compile(r"(?i:assignments|workers|agents|tasks|roles|owners|subtasks|subagents)[ \t]+#?(?:\d{1,3}|[A-Z])\b")
_NAME_SPLIT_RE = re.compile(r"[ \t][-–—][ \t]|:[ \t]|[ \t]\(|;[ \t]|,[ \t]|\.[ \t]|\.$")
NOT_MACHINE_READABLE = "integration order not machine-readable; plan order used"
# Grouping headings (`## Phase 1 - Components`) and owner-like assignment names.
_GROUP_RE = re.compile(r"^(?:phase|stage|part|step|milestone|wave|round|sprint|iteration)\b", re.IGNORECASE)
_OWNER_WORDS = frozenset({"owner", "owners", "worker", "agent", "engineer", "developer", "integrator", "reviewer",
                          "tester", "implementer", "verifier", "maintainer"})


@dataclass
class _Line:
    index: int
    start: int
    end: int
    raw: str
    content: str = ""
    quoted: bool = False
    fenced: bool = False

    @property
    def blank(self) -> bool:
        return not self.raw.strip()


@dataclass
class _Head:
    line: int
    style: str
    level: int
    text: str
    kind: str
    label: tuple[str, str] | None = None
    number: int | None = None
    tail: str = ""
    indent: int = 0

    @property
    def norm(self) -> str:
        return " ".join(_strip_numbering(_tokens(self.text)))


@dataclass
class _Tier:
    style: str
    level: int
    assignments: list[_Head]
    titles: list[_Head] = field(default_factory=list)
    groups: list[_Head] = field(default_factory=list)
    quality: int = 2  # 0 good, 1 suspicious (duplicates / mostly sub-labels), 2 unusable
    note: str | None = None


@dataclass
class _Info:
    index: int
    heading: str
    label: tuple[str, str] | None
    number: int | None


def _tokens(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def _strip_numbering(tokens: list[str]) -> list[str]:
    if tokens and tokens[0].isdigit():
        return tokens[1:]
    if len(tokens) >= 2 and tokens[0] in ("step", "section", "part", "phase", "stage") and (
            tokens[1].isdigit() or len(tokens[1]) == 1):
        return tokens[2:]
    return tokens


def _norm_text(text: str) -> str:
    return " ".join(_strip_numbering(_tokens(text)))


def _own_label(text: str) -> tuple[str, str] | None:
    match = _OWN_LABEL_RE.search(text)
    if not match:
        return None
    word = re.sub(r"[\s-]+", " ", match.group("word").lower()).replace("sub ", "sub")
    return word, match.group("id")


def _special_kind(text: str) -> str | None:
    tokens = _strip_numbering(_tokens(text))
    if not tokens:
        return None
    kinds: set[str] = set()
    rest: list[str] = []
    i = 0
    while i < len(tokens):
        for phrase, kind in _PHRASES:
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                kinds.add(kind)
                i += len(phrase)
                break
        else:
            if tokens[i] not in _FILLER:
                rest.append(tokens[i])
            i += 1
    if kinds & {_INTEGRATION, _ACCEPTANCE}:
        rest = [token for token in rest if token not in _MODIFIERS]
    if rest or not kinds:
        return None
    if _INTEGRATION in kinds and _ACCEPTANCE in kinds:
        return _BOTH
    if _INTEGRATION in kinds:
        return _INTEGRATION
    if _ACCEPTANCE in kinds:
        return _ACCEPTANCE
    return _OTHER


def _classify(text: str) -> tuple[str, tuple[str, str] | None, str]:
    """Return (kind, ownership label, inline tail). Explicitly labelled headings are always assignments."""
    label = _own_label(text)
    if label:
        return _ASSIGN, label, ""
    kind = _special_kind(text)
    if kind:
        return kind, None, ""
    normalized = text.replace("：", ":")
    if ":" in normalized:
        head, _, tail = normalized.partition(":")
        kind = _special_kind(head)
        if kind:
            return kind, None, tail.strip()
    return _ASSIGN, None, ""


def _container_like(text: str) -> bool:
    if any(token in _CONTAINER_WORDS for token in _tokens(text)):
        return True
    return bool(_PLAN_CONTAINER_RE.search(text))


def _clean_heading(raw: str) -> str:
    text = raw.strip()
    if len(text) > 4 and text.startswith("__") and text.endswith("__") and "__" not in text[2:-2]:
        text = text[2:-2]
    text = text.replace("**", "").strip()
    return text.rstrip(":：").strip()


def _bad_inner(inner: str, delim: str) -> bool:
    return delim in inner or not inner.strip(" *_")


def _split_lines(text: str) -> list[_Line]:
    lines: list[_Line] = []
    pos = 0
    while pos < len(text):
        newline = text.find("\n", pos)
        stop = len(text) if newline == -1 else newline
        end = stop - 1 if stop > pos and text[stop - 1] == "\r" else stop
        lines.append(_Line(index=len(lines), start=pos, end=end, raw=text[pos:end]))
        pos = stop + 1
    return lines


def _mark(lines: list[_Line]) -> None:
    """Fill `content`, `quoted` and `fenced`; quoted lines count only when the whole plan is a quote."""
    nonblank = [line for line in lines if not line.blank]
    all_quoted = bool(nonblank) and all(_QUOTE_RE.match(line.raw) for line in nonblank)
    fence: str | None = None
    fence_quoted = False
    for line in lines:
        body = line.raw
        is_quoted = bool(_QUOTE_RE.match(body))
        while True:
            match = _QUOTE_RE.match(body)
            if not match:
                break
            body = body[match.end():]
        line.quoted = is_quoted and not all_quoted
        line.content = body if is_quoted else line.raw
        if fence is not None and fence_quoted and not is_quoted and not line.blank:
            fence = None  # a fence opened inside a block quote ends with the quote
        marker = _FENCE_RE.match(body)
        if fence is None:
            if marker:
                fence, fence_quoted = marker.group("f"), is_quoted
                line.fenced = True
            continue
        line.fenced = True
        if marker and marker.group("f")[0] == fence[0] and len(marker.group("f")) >= len(fence) \
                and body.strip() == marker.group("f"):
            fence = None


def _detect(content: str) -> tuple[str, int, str, int | None, str] | None:
    """Return (style, level, heading text, own number, inline tail) for a heading line."""
    match = _ATX_RE.match(content)
    if match:
        text = _clean_heading(match.group("t") or "")
        if not text:
            return None
        number = _LEADING_NUMBER_RE.match(text)
        return _ATX, len(match.group("h")), text, int(number.group(1)) if number else None, ""
    for style, pattern in ((_NUMBERED_OUT, _NUM_BOLD_A_RE), (_NUMBERED_IN, _NUM_BOLD_B_RE)):
        match = pattern.match(content)
        if match and not _bad_inner(match.group("t"), match.group("d")):
            title = _clean_heading(match.group("t"))
            if title:
                return style, 0, f"{match.group('num')}. {title}", int(match.group("num")), ""
    match = _BOLD_RE.match(content)
    if match and not _bad_inner(match.group("t"), match.group("d")):
        title = _clean_heading(match.group("t"))
        if title:
            number = _LEADING_NUMBER_RE.match(title)
            return _BOLD, 0, title, int(number.group(1)) if number else None, ""
    if _LABELLED_RE.match(content):
        text = _LIST_RE.sub("", content, count=1).replace("**", "").replace("__", "").strip()
        return _LABELLED, 0, text.rstrip(":：").strip(), None, ""
    if not _LIST_RE.match(content):
        match = _SPECIAL_LINE_RE.match(content.replace("**", "").replace("__", ""))
        if match:
            return _SPECIAL_LINE, 0, match.group("t").strip(), None, match.group("tail").strip()
    return None


def _find_headings(lines: list[_Line]) -> list[_Head]:
    heads: list[_Head] = []
    for line in lines:
        if line.fenced or line.quoted or line.blank:
            continue
        found = _detect(line.content)
        if found is None:
            continue
        style, level, text, number, tail = found
        if style == _SPECIAL_LINE:
            kind = _special_kind(text)
            if kind not in (_INTEGRATION, _ACCEPTANCE, _BOTH):
                continue
            heads.append(_Head(line.index, style, 0, text, kind, None, None, tail))
            continue
        kind, label, inline = _classify(text)
        if style == _LABELLED and label is None:
            continue
        indent = len(line.content) - len(line.content.lstrip(" \t"))
        heads.append(_Head(line.index, style, level, text, kind, label, number, inline, indent))
    return heads


def _special_regions(heads: list[_Head], n_lines: int) -> list[tuple[_Head, int, int]]:
    """Plan-level integration/acceptance sections: (heading, first line, end line exclusive).

    A section runs until the next heading of its own form (ATX: same or higher level). Only sections at the level of
    a heading form that also carries assignments (or ATX sections) count; bold sub-labels inside briefs do not.
    """
    regions = []
    for pos, head in enumerate(heads):
        if head.kind not in (_INTEGRATION, _ACCEPTANCE, _BOTH) or head.style == _SPECIAL_LINE:
            continue
        if head.style != _ATX and not any(h.style == head.style and h.kind == _ASSIGN and h.line < head.line
                                          for h in heads):
            continue
        end = next((h.line for h in heads[pos + 1:]
                    if h.style == head.style and (head.style != _ATX or h.level <= head.level)), n_lines)
        regions.append((head, head.line, end))
    return regions


def _section_end(head: _Head, heads: list[_Head], n_lines: int) -> int:
    for other in heads:
        if other.line > head.line and other.style == _ATX and other.level <= head.level:
            return other.line
    return n_lines


def _atx_children(head: _Head, heads: list[_Head], n_lines: int) -> list[_Head]:
    """Non-special ATX headings at the shallowest level nested inside `head`'s section."""
    end = _section_end(head, heads, n_lines)
    inner = [h for h in heads if head.line < h.line < end and h.style == _ATX and h.kind == _ASSIGN]
    if not inner:
        return []
    top = min(h.level for h in inner)
    return [h for h in inner if h.level == top]


def _ownerish(head: _Head) -> bool:
    """Owner-labelled or owner-named heading (Worker A, Assignment 2, Parser owner, Integrator, ...)."""
    return head.label is not None or any(token in _OWNER_WORDS for token in _tokens(head.text))


def _grouping(head: _Head) -> bool:
    return bool(_GROUP_RE.match(_LEADING_NUMBER_RE.sub("", head.text.strip(), count=1)))


def _is_group_level(candidates: list[_Head], heads: list[_Head], n_lines: int) -> bool:
    """Phase/Stage/Part-like headings whose nested headings (one common level) are mostly owner-labelled workers."""
    if not candidates or not all(_grouping(h) for h in candidates):
        return False
    children = [_atx_children(h, heads, n_lines) for h in candidates]
    if not all(children):
        return False
    flat = [child for kids in children for child in kids]
    return len({child.level for child in flat}) == 1 and 2 * sum(1 for c in flat if _ownerish(c)) >= len(flat)


def _is_atx_title(head: _Head, heads: list[_Head], n_lines: int) -> bool:
    """A single top-level heading is a document title when it wraps assignment-like lower-level headings."""
    end = _section_end(head, heads, n_lines)
    inner = [h for h in heads if head.line < h.line < end and h.kind == _ASSIGN and h.style != _SPECIAL_LINE]
    inner_atx = [h for h in inner if h.style == _ATX]
    if inner_atx:
        top = min(h.level for h in inner_atx)
        children = [h for h in inner_atx if h.level == top]
    else:
        children = inner
    if not children:
        return False
    distinct = {h.norm for h in children}
    if 2 * sum(1 for text in distinct if text in _SUBLABELS) >= len(distinct):
        return False
    if _container_like(head.text) or any(h.label for h in children):
        return True
    return bool(inner_atx) and head is heads[0]


def _atx_tier(heads: list[_Head], n_lines: int) -> _Tier | None:
    atx = [h for h in heads if h.style == _ATX]
    if not atx:
        return None
    titles: list[_Head] = []
    groups: list[_Head] = []
    for level in sorted({h.level for h in atx if h.kind == _ASSIGN and h.level <= MAX_ASSIGNMENT_LEVEL}):
        candidates = [h for h in atx if h.level == level and h.kind == _ASSIGN]
        if len(candidates) == 1 and _is_atx_title(candidates[0], heads, n_lines):
            titles.append(candidates[0])
            continue
        if _is_group_level(candidates, heads, n_lines):
            groups.extend(candidates)
            continue
        return _Tier(_ATX, level, candidates, titles, groups)
    return _Tier(_ATX, 0, [], titles, groups)


def _flat_tier(style: str, heads: list[_Head], lines: list[_Line]) -> _Tier:
    # Lines inside another form's integration/acceptance section are that section's text, never assignments.
    regions = [(start, end) for head, start, end in _special_regions(heads, len(lines)) if head.style != style]
    candidates = [h for h in heads if h.style == style and h.kind == _ASSIGN
                  and not any(start < h.line < end for start, end in regions)]
    if style == _NUMBERED_OUT and candidates:  # list items: only the outermost level can be headings
        outer = min(h.indent for h in candidates)
        candidates = [h for h in candidates if h.indent == outer]
    fields = [h for h in candidates if h.norm in _BRIEF_FIELDS]
    if fields and len(fields) < len(candidates):  # brief sub-sections belong to the assignment above them
        candidates = [h for h in candidates if h.norm not in _BRIEF_FIELDS]
    titles: list[_Head] = []
    if style == _LABELLED and candidates:
        counts: dict[str, int] = {}
        for head in candidates:
            counts[head.label[0]] = counts.get(head.label[0], 0) + 1  # type: ignore[index]
        best = max(counts.values())
        word = next(h.label[0] for h in candidates if counts[h.label[0]] == best)  # type: ignore[index]
        candidates = [h for h in candidates if h.label[0] == word]  # type: ignore[index]
    if style == _BOLD and len(candidates) >= 2:
        first = candidates[0]
        first_nonblank = next((line.index for line in lines if not line.blank), None)
        if first.line == first_nonblank and first.label is None:
            following = [h for h in heads if h.line > first.line]
            stop = following[0].line if following else len(lines)
            own_empty = all(lines[i].blank for i in range(first.line + 1, stop))
            if _container_like(first.text) or own_empty:
                titles.append(first)
                candidates = candidates[1:]
    return _Tier(style, 0, candidates, titles)


def _rate(tier: _Tier) -> None:
    if not tier.assignments:
        tier.quality = 2
        return
    norms = [h.norm for h in tier.assignments]
    distinct = set(norms)
    sub = sorted(text for text in distinct if text in _SUBLABELS)
    if len(sub) == len(distinct):
        tier.quality = 2
        tier.note = f"{_TIER_METHOD[tier.style]}: only generic sub-section headings {sub}; not treated as assignments"
    elif len(distinct) < len(norms) or 2 * len(sub) > len(distinct):
        tier.quality = 1
        tier.note = f"{_TIER_METHOD[tier.style]}: assignment headings look like repeated brief sub-sections"
    else:
        tier.quality = 0


def _choose_tier(heads: list[_Head], lines: list[_Line]) -> tuple[_Tier | None, list[str]]:
    atx = _atx_tier(heads, len(lines))
    flats = [_flat_tier(s, heads, lines) for s in (_NUMBERED_IN, _NUMBERED_OUT, _BOLD, _LABELLED)]
    tiers = ([atx] if atx is not None else []) + flats
    for tier in tiers:
        _rate(tier)
    if atx is not None and atx.quality == 0:
        return atx, []
    usable = [t for t in tiers if t.quality < 2]
    if not usable:
        return None, [t.note for t in tiers if t.note]
    # The plan's heading form decides between "**1. Title**" and "1. **Title**": the form that starts first wins.
    starts = {t.style: t.assignments[0].line for t in flats if t.style in _NUMBERED_FORMS and t.assignments}
    numbered = sorted(starts, key=lambda s: (starts[s], _NUMBERED_FORMS.index(s))) + \
        [s for s in _NUMBERED_FORMS if s not in starts]
    order = [_ATX, *numbered, _BOLD, _LABELLED]
    usable.sort(key=lambda t: (t.quality, 0 if len(t.assignments) >= 2 else 1, order.index(t.style)))
    best = usable[0]
    return best, [best.note] if best.note else []


def _boundaries(tier: _Tier, heads: list[_Head]) -> list[_Head]:
    """Section boundaries for the chosen tier (see module docstring)."""
    first, last = tier.assignments[0].line, tier.assignments[-1].line
    chosen: set[int] = {h.line for h in heads if h.line < first}
    chosen |= {h.line for h in tier.assignments + tier.titles + tier.groups}
    if tier.style == _ATX:
        chosen |= {h.line for h in heads if h.style == _ATX and h.level <= tier.level}
    if tier.style in _NUMBERED_FORMS:
        # Numbered plan-level sections ("**9. Integration order**") are siblings of the assignments.
        outer = min(h.indent for h in tier.assignments)
        chosen |= {h.line for h in heads if h.style == tier.style and h.kind != _ASSIGN and h.indent == outer}

    def same_style(a: _Head, b: _Head) -> bool:
        return a.style == b.style and a.level == b.level

    def repeated(head: _Head) -> bool:
        return any(same_style(h, head) and h.norm == head.norm and first < h.line < last for h in heads)

    def preceded(head: _Head) -> bool:
        return any(same_style(h, head) and last < h.line < head.line and h.kind in (_OTHER, _ACCEPTANCE)
                   for h in heads)

    # Trailing plan-level sections written in a weaker style ("Finish with the integration order and acceptance
    # checks") end the last brief, unless the same heading is a per-assignment sub-section.
    started = False
    for head in heads:
        if head.line <= last or head.line in chosen:
            continue
        if started:
            if head.kind != _ASSIGN:
                chosen.add(head.line)
            continue
        if tier.style == _ATX and head.style == _ATX:
            continue
        if head.kind in (_INTEGRATION, _BOTH) and not repeated(head):
            chosen.add(head.line)
            started = True
        elif head.kind == _ACCEPTANCE and len(tier.assignments) >= 2 and not repeated(head) and not preceded(head):
            chosen.add(head.line)
            started = True
    return [h for h in heads if h.line in chosen]


def _slice(text: str, lines: list[_Line], start: int, stop: int) -> str:
    """Exact plan substring covering lines[start:stop] without surrounding blank lines."""
    body = [line for line in lines[start:stop] if not line.blank]
    if not body:
        return ""
    return text[body[0].start:body[-1].end]


def _phrase_pattern(tokens: list[str]) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9])" + r"[^A-Za-z0-9]+".join(re.escape(t) for t in tokens) + r"(?![A-Za-z0-9])",
                      re.IGNORECASE)


def _label_pattern(word: str, ident: str) -> re.Pattern[str]:
    word_re = r"\s+".join(re.escape(part) for part in word.split())
    tail = rf"{ident}(?![0-9])" if ident.isdigit() else rf"{re.escape(ident)}(?![A-Za-z0-9])"
    return re.compile(rf"(?<![A-Za-z0-9])(?i:{word_re}s?)[^A-Za-z0-9\n]{{0,3}}#?{tail}")


def _label_free(heading: str) -> str:
    return _OWN_LABEL_RE.sub(" ", heading, count=1)


def _name_patterns(tokens: list[str]) -> list[re.Pattern[str]]:
    """A heading's full name written as a bold or list-item name ("**Tests**", "6. Tests"), generic words included."""
    body = r"[^A-Za-z0-9\n]+".join(re.escape(t) for t in tokens)
    return [
        re.compile(rf"(?:\*\*|__)[ \t]*(?:\d{{1,3}}[.)][ \t]*)?{body}[ \t]*[:：]?[ \t]*(?:\*\*|__)", re.IGNORECASE),
        re.compile(rf"(?m)^[ \t>]*(?:[-*+]|\d{{1,3}}[.)])[ \t]+(?:\*\*|__)?{body}(?![A-Za-z0-9])", re.IGNORECASE),
    ]


@dataclass
class _Ref:
    """How an integration-order item may name one assignment."""

    index: int
    names: set[str]  # normalized full name, label-free name and own label
    patterns: list[re.Pattern[str]]
    label_id: str | None
    number: int | None


def _refs(infos: list[_Info]) -> list[_Ref]:
    refs = []
    for info in infos:
        full = _strip_numbering(_tokens(info.heading))
        bare = _strip_numbering(_tokens(_label_free(info.heading))) if info.label else []
        names = {" ".join(words) for words in (full, bare) if words}
        patterns: list[re.Pattern[str]] = []
        for words in (full, bare):
            if len(words) >= 2 or (len(words) == 1 and len(words[0]) >= 4 and words[0] not in _GENERIC_WORDS):
                patterns.append(_phrase_pattern(words))
            if words:
                patterns.extend(_name_patterns(words))
        if info.label:
            names.add(f"{info.label[0]} {info.label[1].lower()}")
            patterns.append(_label_pattern(*info.label))
        refs.append(_Ref(info.index, names, patterns, info.label[1] if info.label else None, info.number))
    return refs


def _name_segment(text: str) -> str:
    """The item's leading name: its opening bold span, else the text before the first separator."""
    match = re.match(r"^(\*\*|__)(.+?)\1", text)
    if match:
        return match.group(2)
    return _NAME_SPLIT_RE.split(text, maxsplit=1)[0]


def _item_names(text: str, refs: list[_Ref]) -> set[int] | None:
    """Assignments named by one ordered item; None when the item is ambiguous by construction."""
    text = text.strip()
    if _PLURAL_LABEL_RE.search(text):
        return None  # "Workers A and B"
    bare = _BARE_ID_RE.match(text)
    if bare:
        ident = bare.group("id")
        return {r.index for r in refs if r.label_id == ident or (r.number is not None and str(r.number) == ident)}
    segment = _norm_text(_name_segment(text))
    exact = {r.index for r in refs if segment and segment in r.names}
    if len(exact) == 1:
        return exact
    return {r.index for r in refs if any(p.search(text) for p in r.patterns)}


def _ordered_items(lines: list[str]) -> tuple[list[str], set[int]]:
    """First ordered list block (numbered, bulleted or `Step N:` lines): top-level item texts and the lines used."""
    items: list[str] = []
    used: set[int] = set()
    kind: str | None = None
    indent = 0
    for number, line in enumerate(lines):
        if not line.strip():
            continue
        found = None
        for name, pattern in (("step", _STEP_ITEM_RE), ("num", _NUM_ITEM_RE), ("bullet", _BULLET_ITEM_RE)):
            match = pattern.match(line)
            if match:
                found = (name, len(match.group("indent").expandtabs(4)), match.group("body"))
                break
        width = len(line) - len(line.lstrip(" \t>"))
        if kind is None:
            if found:
                kind, indent = found[0], found[1]
                items.append(found[2])
                used.add(number)
            continue
        if found and found[0] == kind and found[1] == indent:
            items.append(found[2])
            used.add(number)
        elif width > indent:
            used.add(number)  # continuation line or nested detail of the current item
        else:
            break
    return items, used


def _ordered_sequence(text: str, infos: list[_Info]) -> list[int] | None:
    """Assignment indexes in the planner's explicit order, or None when the order is not machine-readable."""
    refs = _refs(infos)
    lines = text.split("\n")
    items, used = _ordered_items(lines)
    if len(items) < 2:
        chains = [(i, [part for part in _ARROW_SPLIT_RE.split(line) if part.strip()])
                  for i, line in enumerate(lines) if _ARROW_SPLIT_RE.search(line)]
        chains = [(i, parts) for i, parts in chains if len(parts) >= 2]
        if len(chains) == 1:
            line_no, parts = chains[0]
            first = re.sub(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+", "", parts[0])
            parts[0] = first.rsplit(": ", 1)[-1] if ": " in first else first
            items, used = parts, {line_no}
        elif chains or not items:
            return None
    sequence: list[int] = []
    for item in items:
        names = _item_names(item, refs)
        if names is None or len(names) != 1:
            return None
        index = next(iter(names))
        if index in sequence:
            return None
        sequence.append(index)
    prose = "\n".join(line for i, line in enumerate(lines) if i not in used and line.strip())
    named_in_prose = {r.index for r in refs if any(p.search(prose) for p in r.patterns)}
    if named_in_prose - set(sequence):
        return None  # prose orders an assignment the list leaves out
    return sequence


def _dispatch_order(infos: list[_Info], integration_text: str | None) -> tuple[list[int], str, list[str]]:
    """Plan order unless a machine-readable integration order says otherwise (see module docstring).

    Unmentioned assignments keep their place right after their plan predecessor (stable merge, never moved to the
    end). When the listed assignments already appear in plan order, plain plan order is used.
    """
    plan_order = [info.index for info in infos]
    if not integration_text or not infos:
        return plan_order, ORDER_PLAN, []
    mentioned = _ordered_sequence(integration_text, infos)
    if mentioned is None:
        return plan_order, ORDER_PLAN, [NOT_MACHINE_READABLE]
    unmentioned = [index for index in plan_order if index not in mentioned]
    warnings = []
    if unmentioned:
        warnings.append(f"assignments {unmentioned} are not mentioned in the integration order; each keeps its place "
                        "right after its plan predecessor")
    if mentioned == sorted(mentioned):
        return plan_order, ORDER_PLAN, warnings
    order = list(mentioned)
    for index in unmentioned:
        position = plan_order.index(index)
        at = 0 if position == 0 else order.index(plan_order[position - 1]) + 1
        order.insert(at, index)
    return order, ORDER_MENTIONS, warnings


def parse_plan(plan_text: str) -> ParsedPlan:
    """Locate the planner's assignments, plan-level sections and dispatch order without rewriting any text."""
    text = plan_text if isinstance(plan_text, str) else ""
    plan = ParsedPlan(plan_text=text, plan_sha256=sha256_text(text), assignments=[])
    if not text.strip():
        plan.warnings.append("empty plan text")
        return plan
    lines = _split_lines(text)
    _mark(lines)
    heads = _find_headings(lines)
    tier, notes = _choose_tier(heads, lines)
    plan.warnings.extend(notes)
    if tier is None:
        plan.warnings.append("no recognizable assignment headings (Markdown '#', bold, numbered bold or "
                             "'Assignment N:' lines)")
        return plan

    bounds = _boundaries(tier, heads)
    assigned = {h.line for h in tier.assignments}
    titles = {h.line for h in tier.titles}
    groups = {h.line for h in tier.groups}
    integration: list[str] = []
    acceptance: list[str] = []
    preamble = _slice(text, lines, 0, bounds[0].line)
    if preamble:
        plan.other_sections.append({"heading": "", "kind": "preamble", "text": preamble, "source_line": 1})
    for pos, head in enumerate(bounds):
        stop = bounds[pos + 1].line if pos + 1 < len(bounds) else len(lines)
        body = _slice(text, lines, head.line + 1, stop)
        if head.line in assigned:
            plan.assignments.append(Assignment(index=len(plan.assignments), heading=head.text, brief=body,
                                               source_line=head.line + 1))
            continue
        section = "\n".join(part for part in (head.tail, body) if part)
        if head.kind in (_INTEGRATION, _BOTH) and section:
            integration.append(section)
        if head.kind in (_ACCEPTANCE, _BOTH) and section:
            acceptance.append(section)
        if head.kind in (_INTEGRATION, _ACCEPTANCE, _BOTH):
            continue
        kind = ("title" if head.line in titles else "group" if head.line in groups
                else "other" if head.kind == _OTHER else "section")
        plan.other_sections.append({"heading": head.text, "kind": kind, "text": section, "source_line": head.line + 1})
    plan.integration_order = "\n\n".join(integration) or None
    plan.acceptance_checks = "\n\n".join(acceptance) or None
    plan.parse_method = _TIER_METHOD[tier.style]

    for head in tier.titles:
        plan.warnings.append(f"treated '{head.text}' (line {head.line + 1}) as a document title, not an assignment")
    for head in tier.groups:
        plan.warnings.append(f"treated '{head.text}' (line {head.line + 1}) as a grouping heading; its owner-labelled "
                             "sub-headings are the assignments")
    norms = [_norm_text(a.heading) for a in plan.assignments]
    duplicates = sorted({n for n in norms if norms.count(n) > 1})
    if duplicates:
        plan.warnings.append(f"duplicate assignment headings: {duplicates}")
    for assignment in plan.assignments:
        size = len(assignment.brief.strip())
        if size == 0:
            plan.warnings.append(f"assignment {assignment.index} '{assignment.heading}' has an empty brief")
        elif size < SHORT_BRIEF_CHARS:
            plan.warnings.append(f"assignment {assignment.index} '{assignment.heading}' has a very short brief "
                                 f"({size} chars)")
    if len(plan.assignments) == 1 and len(text) >= LONG_PLAN_CHARS:
        plan.warnings.append(f"only one assignment in a long plan ({len(text)} chars)")
    for assignment, head in zip(plan.assignments, tier.assignments):
        stop = next((b.line for b in bounds if b.line > head.line), len(lines))
        nested = list(dict.fromkeys(h.text for h in heads
                                    if head.line < h.line < stop and h.kind == _ASSIGN and _ownerish(h)))
        if nested:
            plan.warnings.append(f"assignment {assignment.index} '{assignment.heading}' contains sub-headings that "
                                 f"look like assignments {nested}: possible merged workers")
    if len(plan.assignments) >= 2 and plan.integration_order is None:
        plan.warnings.append("no integration order section; dispatching in plan order")

    infos = [_Info(a.index, a.heading, h.label, h.number) for a, h in zip(plan.assignments, tier.assignments)]
    order, method, order_warnings = _dispatch_order(infos, plan.integration_order)
    plan.dispatch_order = order
    plan.dispatch_order_method = method
    plan.warnings.extend(order_warnings)
    return plan


def parsed_plan_from_dict(data: dict[str, Any]) -> ParsedPlan:
    """Rebuild a `ParsedPlan` from `ParsedPlan.to_dict()` output (extra keys such as `assignment_count` ignored)."""
    names = {f.name for f in fields(ParsedPlan)}
    assignment_names = {f.name for f in fields(Assignment)}
    payload = {key: value for key, value in data.items() if key in names}
    payload["assignments"] = [
        item if isinstance(item, Assignment) else Assignment(**{k: v for k, v in item.items() if k in assignment_names})
        for item in data.get("assignments") or []
    ]
    payload["other_sections"] = [dict(item) for item in payload.get("other_sections") or []]
    payload["dispatch_order"] = [int(i) for i in payload.get("dispatch_order") or []]
    payload["warnings"] = list(payload.get("warnings") or [])
    return ParsedPlan(**payload)
