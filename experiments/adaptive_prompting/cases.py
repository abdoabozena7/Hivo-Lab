"""Task fixtures, deterministic public snapshots, and plan/prompt rubrics for Experiment 7.

Contains:
- 3 development pilot tasks (`AP-D01`..`AP-D03`) covering localized fix, multi-file contract
  with deliberate failing public check / recovery, and independent workstreams integration.
- 12 newly authored held-out tasks (`AP-H01`..`AP-H12`), 3 per stratum:
  1. `localized_fix` (`AP-H01`..`AP-H03`)
  2. `multi_file_contract` (`AP-H04`..`AP-H06`, with `AP-H06` `public_smoke_only=True`)
  3. `independent_workstreams` (`AP-H07`..`AP-H09`)
  4. `debugging_regression` (`AP-H10`..`AP-H12`, with `AP-H10`, `AP-H11` `public_smoke_only=True`)
"""

from __future__ import annotations

import ast
import re
from typing import Any

from experiments.organization_design.cases import PLANNING_EXECUTION_BUDGET, PLANNING_WORKER, decode_final_object
from experiments.organization_design.schema import ORGANIZATION_TOOLS, validate_organization
from experiments.qualification.cases import WorkspaceCase, canonical_json, sha256, test_nodes
from experiments.qualification.experiment import ModelProfile

from .types import (
    SNAPSHOT_MAX_BYTES,
    SNAPSHOT_RULE_ID,
    AdaptiveTaskSpec,
    PlanRubricScore,
    PromptDiagnostics,
    SnapshotArtifact,
)


def _default_validation_profiles() -> dict[str, ModelProfile]:
    return {
        PLANNING_WORKER: ModelProfile(
            model="gpt-oss:20b",
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            adapter="native",
            reasoning_effort="low",
        )
    }


def _ast_outline(path: str, source: str) -> list[str]:
    if not path.endswith(".py"):
        return []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ["  (syntax error in source)"]
    lines: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            doc = ast.get_docstring(node)
            doc_line = f" — {doc.splitlines()[0].strip()}" if doc else ""
            lines.append(f"  class {node.name}{doc_line}")
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = [a.arg for a in child.args.args]
                    lines.append(f"    def {child.name}({', '.join(args)})")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            doc = ast.get_docstring(node)
            doc_line = f" — {doc.splitlines()[0].strip()}" if doc else ""
            lines.append(f"  def {node.name}({', '.join(args)}){doc_line}")
    return lines


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    marker = "\n...[truncated]..."
    marker_bytes = marker.encode("utf-8")
    if max_bytes <= len(marker_bytes):
        return encoded[:max_bytes].decode("utf-8", errors="ignore")
    budget = max_bytes - len(marker_bytes)
    prefix = encoded[:budget].decode("utf-8", errors="ignore")
    last_nl = prefix.rfind("\n")
    if last_nl > budget // 2:
        prefix = prefix[:last_nl]
    return prefix + marker


def build_public_snapshot(
    case: AdaptiveTaskSpec | WorkspaceCase,
    max_bytes: int = SNAPSHOT_MAX_BYTES,
) -> SnapshotArtifact:
    """Build a deterministic, size-capped snapshot strictly from `case.agent_files`."""
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    public_files = dict(case.agent_files)
    sorted_paths = sorted(public_files)
    editable_set = set(case.editable_files)
    public_test = getattr(case, "public_test_path", "test_public.py")

    sections: list[str] = ["PUBLIC FILE TREE:"]
    for path in sorted_paths:
        content = public_files[path]
        line_count = len(content.splitlines())
        byte_count = len(content.encode("utf-8"))
        tag = "editable" if path in editable_set else ("public_test" if path == public_test else "read_only")
        sections.append(f"- {path} ({tag}, {line_count} lines, {byte_count} bytes)")

    sections.append("\nSYMBOL OUTLINE:")
    for path in sorted_paths:
        outline = _ast_outline(path, public_files[path])
        if outline:
            sections.append(f"[{path}]")
            sections.extend(outline)

    header_text = "\n".join(sections)
    if len(header_text.encode("utf-8")) >= max_bytes:
        clipped = _truncate_utf8(header_text, max_bytes)
        return SnapshotArtifact(
            rule_id=SNAPSHOT_RULE_ID,
            text=clipped,
            byte_length=len(clipped.encode("utf-8")),
            max_bytes=max_bytes,
            sha256=sha256(clipped),
            included_files=tuple(sorted_paths),
            truncated_files=tuple(sorted_paths),
        )

    priority = sorted(
        sorted_paths,
        key=lambda p: (0 if p in editable_set else (2 if p == public_test else 1), p),
    )
    included: list[str] = []
    truncated: list[str] = []
    body_blocks: list[str] = [header_text, "\nPUBLIC EXCERPTS:"]
    current = "\n".join(body_blocks)

    for path in priority:
        content = public_files[path]
        head_lines = content.splitlines()[:28]
        snippet = "\n".join(head_lines)
        was_cut = len(content.splitlines()) > 28
        block = f"\n### {path}\n{snippet}" + ("\n# ..." if was_cut else "")
        candidate = current + block
        if len(candidate.encode("utf-8")) <= max_bytes:
            current = candidate
            included.append(path)
            if was_cut:
                truncated.append(path)
        else:
            remaining = max_bytes - len(current.encode("utf-8")) - len(f"\n### {path}\n".encode("utf-8"))
            if remaining >= 80:
                partial = _truncate_utf8(snippet, remaining)
                candidate_partial = current + f"\n### {path}\n{partial}"
                if len(candidate_partial.encode("utf-8")) <= max_bytes:
                    current = candidate_partial
                    included.append(path)
            truncated.append(path)

    final_bytes = current.encode("utf-8")
    if len(final_bytes) > max_bytes:
        current = _truncate_utf8(current, max_bytes)
        final_bytes = current.encode("utf-8")

    return SnapshotArtifact(
        rule_id=SNAPSHOT_RULE_ID,
        text=current,
        byte_length=len(final_bytes),
        max_bytes=max_bytes,
        sha256=sha256(current),
        included_files=tuple(included),
        truncated_files=tuple(dict.fromkeys(truncated)),
    )


_GENERIC_TOOL_OR_TEST_NAMES = {
    "pytest",
    "unittest",
    "python",
    "test_public.py",
    "conftest.py",
    "setup.py",
    "pyproject.toml",
    "list_files",
    "read_file",
    "edit_file",
    "run_tests",
    "delegate_agent",
    "submit_final",
}


def analyze_generated_prompt(
    case: AdaptiveTaskSpec | WorkspaceCase,
    prompt_text: str,
    *,
    allow_snapshot_identifiers: bool = False,
) -> PromptDiagnostics:
    """Measure requirement preservation, invented repository details, and verification steps."""
    markers_map: dict[str, tuple[str, ...]] = getattr(case, "requirement_markers", None) or {}
    req_ids = tuple(sorted(markers_map))
    lower = (prompt_text or "").lower()

    preserved: list[str] = []
    lost: list[str] = []
    for req_id in req_ids:
        synonyms = markers_map.get(req_id) or ()
        if not synonyms or any(term.lower() in lower for term in synonyms if term):
            preserved.append(req_id)
        else:
            lost.append(req_id)

    coverage = round(len(preserved) / len(req_ids), 4) if req_ids else 1.0

    allowed_corpus = case.task
    if allow_snapshot_identifiers:
        snap = build_public_snapshot(case)
        allowed_corpus = f"{allowed_corpus}\n{snap.text}"
    allowed_lower = allowed_corpus.lower()
    allowed_tokens = {
        tok.lower()
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_./-]*", allowed_corpus)
    }
    allowed_stems = {
        stem.lower()
        for stem in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", allowed_corpus)
    }

    invented: list[str] = []
    file_refs = re.findall(r"\b([A-Za-z_][A-Za-z0-9_/.-]*\.py)\b", prompt_text or "")
    call_refs = re.findall(r"`([A-Za-z_][A-Za-z0-9_.]*\(\))`", prompt_text or "")
    for raw_ref in [*file_refs, *call_refs]:
        clean = raw_ref.strip("`'\"").removesuffix("()")
        low_clean = clean.lower()
        stem_clean = low_clean.rsplit("/", 1)[-1].removesuffix(".py")
        if (
            low_clean in _GENERIC_TOOL_OR_TEST_NAMES
            or low_clean in allowed_tokens
            or stem_clean in allowed_stems
            or low_clean in allowed_lower
        ):
            continue
        if raw_ref not in invented:
            invented.append(raw_ref)

    has_verification = bool(
        re.search(
            r"\b(?:pytest|run_tests|test_public|tests?|verify|verification|regression|edge[- ]cases?)\b",
            lower,
        )
    )
    proposes_delegation = bool(
        re.search(
            r"\b(?:delegate|delegate_agent|subagents?|sub-agents?|specialists?|parallel|workstreams?|multiple\s+agents?)\b",
            lower,
        )
    )
    single_only = bool(
        re.search(
            r"\b(?:single\s+agent\s+is\s+(?:enough|sufficient)|one\s+agent\s+is\s+(?:enough|sufficient)|do\s+not\s+delegate)\b",
            lower,
        )
    )
    if single_only and not re.search(r"\bspawn\s+[2-6]\b", lower):
        proposes_delegation = False

    agent_hint = 1
    if proposes_delegation:
        m = re.search(r"\b([2-6])\s+(?:agents?|subagents?|specialists?|workers?|workstreams?)\b", lower)
        agent_hint = int(m.group(1)) if m else 2

    return PromptDiagnostics(
        requirement_ids=req_ids,
        preserved_requirements=tuple(preserved),
        lost_requirements=tuple(lost),
        lost_requirements_count=len(lost),
        requirement_coverage_rate=coverage,
        invented_identifiers=tuple(invented),
        invented_constraints_count=len(invented),
        has_verification_steps=has_verification,
        missing_verification_steps=not has_verification,
        proposes_delegation=proposes_delegation,
        proposed_agent_count_hint=agent_hint,
    )


def score_plan_rubric(
    case: AdaptiveTaskSpec | WorkspaceCase,
    visible_text: str,
    *,
    format_kind: str = "natural_language",
    requirement_markers: dict[str, tuple[str, ...]] | None = None,
    expected_regime: str | None = None,
    available_profiles: dict[str, Any] | None = None,
) -> PlanRubricScore:
    """Format-independent 6-criterion plan rubric with separate JSON syntax/admission scoring."""
    raw_text = visible_text or ""
    markers = requirement_markers if requirement_markers is not None else (getattr(case, "requirement_markers", None) or {})
    regime = expected_regime or getattr(case, "expected_delegation_regime", None) or (
        "single_sufficient" if len(case.editable_files) == 1 else (
            "parallel_workstreams" if getattr(case, "category", "") == "independent_workstreams" else "optional_specialist"
        )
    )

    json_syntax_valid: bool | None = None
    json_admitted: bool | None = None
    json_error_codes: tuple[str, ...] = ()
    semantic_corpus = raw_text
    node_count = 0
    selected_pattern: str | None = None

    if format_kind == "strict_json":
        if not raw_text.strip():
            return PlanRubricScore(
                format_kind=format_kind,
                requirement_preservation=False,
                appropriate_delegation=False,
                dependencies=False,
                integration=False,
                verification=False,
                recovery=False,
                rubric_score=0,
                semantically_useful=False,
                execution_could_begin=False,
                json_syntax_valid=False,
                json_admitted=False,
                json_error_codes=("empty_response",),
            )
        try:
            decoded, _ = decode_final_object(raw_text)
            json_syntax_valid = isinstance(decoded, dict)
        except (ValueError, RecursionError):
            decoded = None
            json_syntax_valid = False

        if not json_syntax_valid or not isinstance(decoded, dict):
            return PlanRubricScore(
                format_kind=format_kind,
                requirement_preservation=False,
                appropriate_delegation=False,
                dependencies=False,
                integration=False,
                verification=False,
                recovery=False,
                rubric_score=0,
                semantically_useful=False,
                execution_could_begin=False,
                json_syntax_valid=False,
                json_admitted=False,
                json_error_codes=("invalid_json",),
            )

        profiles = available_profiles or _default_validation_profiles()
        validation = validate_organization(
            decoded,
            agent_files=case.agent_files,
            editable_files=case.editable_files,
            available_profiles=profiles,
            allowed_tools=ORGANIZATION_TOOLS,
            remaining_budget=PLANNING_EXECUTION_BUDGET,
        )
        json_admitted = validation.ok
        json_error_codes = tuple(validation.error_codes)
        execution_could_begin = bool(validation.ok)

        nodes = decoded.get("nodes") if isinstance(decoded.get("nodes"), list) else []
        node_count = len(nodes)
        selected_pattern = str(decoded.get("selected_pattern") or "")
        extracted_parts = [
            str(decoded.get("rationale") or ""),
            selected_pattern,
            " ".join(str(x) for x in (decoded.get("stopping_conditions") or []) if isinstance(x, str)),
        ]
        for n in nodes:
            if isinstance(n, dict):
                extracted_parts.append(str(n.get("title") or ""))
                extracted_parts.append(str(n.get("responsibility") or ""))
                extracted_parts.append(" ".join(str(c) for c in (n.get("acceptance_checks") or [])))
                if n.get("depends_on"):
                    extracted_parts.append("depends_on " + " ".join(str(d) for d in n.get("depends_on", [])))
        if decoded.get("handoff_artifacts"):
            extracted_parts.append("handoff integration " + canonical_json(decoded.get("handoff_artifacts")))
        if decoded.get("conditional_rules") or decoded.get("recovery_rules"):
            extracted_parts.append("recovery fallback " + canonical_json(decoded.get("recovery_rules") or decoded.get("conditional_rules")))
        semantic_corpus = "\n".join(extracted_parts)
    else:
        execution_could_begin = bool(raw_text.strip())

    if not raw_text.strip():
        return PlanRubricScore(
            format_kind=format_kind,
            requirement_preservation=False,
            appropriate_delegation=False,
            dependencies=False,
            integration=False,
            verification=False,
            recovery=False,
            rubric_score=0,
            semantically_useful=False,
            execution_could_begin=False,
            json_syntax_valid=json_syntax_valid,
            json_admitted=json_admitted,
            json_error_codes=json_error_codes,
        )

    lower = semantic_corpus.lower()
    if markers:
        matched_reqs = sum(
            1 for terms in markers.values() if not terms or any(t.lower() in lower for t in terms if t)
        )
        req_ok = (matched_reqs / len(markers)) >= 0.75
    else:
        task_words = [
            w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", case.task)
            if w.lower() not in {"implement", "update", "preserve", "existing", "should", "must", "with", "from", "that", "this"}
        ]
        unique_words = list(dict.fromkeys(task_words))[:8]
        req_ok = not unique_words or (sum(1 for w in unique_words if w in lower) / len(unique_words)) >= 0.5

    if format_kind == "strict_json":
        if regime == "single_sufficient":
            delegation_ok = selected_pattern == "direct" or node_count == 1
        elif regime == "parallel_workstreams":
            delegation_ok = node_count >= 2 or selected_pattern in {"independent_branches", "sequential_pipeline", "impl_and_review"}
        else:
            delegation_ok = 1 <= node_count <= 4
    else:
        mentions_single = bool(re.search(r"\b(?:one\s+agent|single\s+agent|directly|without\s+delegat)", lower))
        mentions_multi = bool(re.search(r"\b(?:delegate|subagents?|specialists?|parallel|multiple\s+agents?|workstreams?)", lower))
        mentions_adapt = bool(re.search(r"\b(?:if\s+needed|when\s+useful|inspect\s+first|decide\s+whether|adapt)", lower))
        if regime == "single_sufficient":
            delegation_ok = mentions_single or mentions_adapt
        elif regime == "parallel_workstreams":
            delegation_ok = mentions_multi
        else:
            delegation_ok = mentions_single or mentions_multi or mentions_adapt

    deps_ok = bool(
        re.search(
            r"\b(?:first|before|after|then|depends|dependency|order|prerequisite|inspect|shared\s+contract|depends_on)\b",
            lower,
        )
    ) or (format_kind == "strict_json" and regime == "single_sufficient" and node_count == 1)

    integ_ok = bool(
        re.search(
            r"\b(?:integrat|preserve|interface|compatibility|existing\s+behavior|untouched|scope|handoff|combine|wire)\b",
            lower,
        )
    ) or (format_kind == "strict_json" and bool(case.editable_files) and any(p.lower() in lower for p in case.editable_files))

    verif_ok = bool(
        re.search(
            r"\b(?:pytest|test_public|run_tests|tests?|verify|verification|edge[- ]cases?|regression|ast_valid)\b",
            lower,
        )
    )

    recov_ok = bool(
        re.search(
            r"\b(?:adapt|unexpected|if\s+.*fails?|fix|repair|recover|fallback|retry|debug|correct\s+problems?|on_fail|on_review_issue|restructure)\b",
            lower,
        )
    ) or (format_kind == "strict_json" and json_admitted is True and node_count >= 1 and verif_ok)

    criteria = (req_ok, delegation_ok, deps_ok, integ_ok, verif_ok, recov_ok)
    score = sum(1 for flag in criteria if flag)
    useful = bool(execution_could_begin and req_ok and verif_ok and score >= 4)

    return PlanRubricScore(
        format_kind=format_kind,
        requirement_preservation=req_ok,
        appropriate_delegation=delegation_ok,
        dependencies=deps_ok,
        integration=integ_ok,
        verification=verif_ok,
        recovery=recov_ok,
        rubric_score=score,
        semantically_useful=useful,
        execution_could_begin=execution_could_begin,
        json_syntax_valid=json_syntax_valid,
        json_admitted=json_admitted,
        json_error_codes=json_error_codes,
    )


# ---------------------------------------------------------------------------
# Development Pilot Cases (AP-D01 .. AP-D03)
# ---------------------------------------------------------------------------

DEV_CASES: tuple[AdaptiveTaskSpec, ...] = (
    AdaptiveTaskSpec(
        id="AP-D01",
        split="dev",
        category="localized_fix",
        title="Monotonic token-bucket rate limiter clamp & rejection state",
        task=(
            "Fix the token-bucket rate limiter in the repository so that: "
            "(R1) refilled tokens never exceed `capacity` even after long idle periods; "
            "(R2) when `consume(cost, now)` rejects a request because `cost` exceeds available tokens, "
            "neither the stored token balance nor `last_ts` is mutated (preserving partial refill progress for later calls); "
            "(R3) `consume` raises `ValueError` whenever `cost <= 0` or `now < last_ts`. "
            "Do not modify the read-only `models.py` module."
        ),
        source_files={
            "models.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class Decision:\n"
                "    allowed: bool\n"
                "    remaining: float\n"
            ),
            "bucket.py": (
                "from models import Decision\n\n"
                "class TokenBucket:\n"
                "    def __init__(self, capacity: float, refill_per_sec: float, now: float = 0.0) -> None:\n"
                "        if capacity <= 0 or refill_per_sec <= 0:\n"
                "            raise ValueError('capacity and refill_per_sec must be positive')\n"
                "        self.capacity = float(capacity)\n"
                "        self.refill_per_sec = float(refill_per_sec)\n"
                "        self.tokens = float(capacity)\n"
                "        self.last_ts = float(now)\n\n"
                "    def consume(self, cost: float, now: float) -> Decision:\n"
                "        elapsed = now - self.last_ts\n"
                "        available = self.tokens + elapsed * self.refill_per_sec\n"
                "        self.last_ts = float(now)\n"
                "        if cost > available:\n"
                "            self.tokens = available\n"
                "            return Decision(False, round(self.tokens, 6))\n"
                "        self.tokens = available - cost\n"
                "        return Decision(True, round(self.tokens, 6))\n"
            ),
        },
        editable_files=("bucket.py",),
        gold_files={
            "bucket.py": (
                "from models import Decision\n\n"
                "class TokenBucket:\n"
                "    def __init__(self, capacity: float, refill_per_sec: float, now: float = 0.0) -> None:\n"
                "        if capacity <= 0 or refill_per_sec <= 0:\n"
                "            raise ValueError('capacity and refill_per_sec must be positive')\n"
                "        self.capacity = float(capacity)\n"
                "        self.refill_per_sec = float(refill_per_sec)\n"
                "        self.tokens = float(capacity)\n"
                "        self.last_ts = float(now)\n\n"
                "    def consume(self, cost: float, now: float) -> Decision:\n"
                "        if cost <= 0 or now < self.last_ts:\n"
                "            raise ValueError('invalid cost or non-monotonic timestamp')\n"
                "        elapsed = float(now) - self.last_ts\n"
                "        available = min(self.capacity, self.tokens + elapsed * self.refill_per_sec)\n"
                "        if cost > available:\n"
                "            return Decision(False, round(available, 6))\n"
                "        self.tokens = available - float(cost)\n"
                "        self.last_ts = float(now)\n"
                "        return Decision(True, round(self.tokens, 6))\n"
            ),
        },
        public_test_content=(
            "from bucket import TokenBucket\n\n"
            "def test_idle_refill_clamped_to_capacity():\n"
            "    tb = TokenBucket(capacity=10.0, refill_per_sec=2.0, now=0.0)\n"
            "    assert tb.consume(6.0, now=0.0).allowed is True\n"
            "    res = tb.consume(5.0, now=100.0)\n"
            "    assert res.allowed is True\n"
            "    assert res.remaining == 5.0\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from bucket import TokenBucket\n\n"
            "def test_rejected_consume_preserves_state_and_refill_progress():\n"
            "    tb = TokenBucket(capacity=10.0, refill_per_sec=1.0, now=0.0)\n"
            "    assert tb.consume(9.0, now=0.0).remaining == 1.0\n"
            "    prev_tokens, prev_ts = tb.tokens, tb.last_ts\n"
            "    denied = tb.consume(5.0, now=2.5)\n"
            "    assert denied.allowed is False\n"
            "    assert denied.remaining == 3.5\n"
            "    assert tb.tokens == prev_tokens and tb.last_ts == prev_ts\n"
            "    ok = tb.consume(4.0, now=3.5)\n"
            "    assert ok.allowed is True and ok.remaining == 0.5\n\n"
            "def test_invalid_cost_and_clock_regression_raise():\n"
            "    tb = TokenBucket(capacity=5.0, refill_per_sec=1.0, now=10.0)\n"
            "    with pytest.raises(ValueError):\n"
            "        tb.consume(0.0, now=10.0)\n"
            "    with pytest.raises(ValueError):\n"
            "        tb.consume(-1.0, now=11.0)\n"
            "    with pytest.raises(ValueError):\n"
            "        tb.consume(1.0, now=9.5)\n"
        ),
        requirement_markers={
            "R1": ("capacity", "exceed", "clamp", "idle"),
            "R2": ("reject", "last_ts", "mutat", "balance", "preserv"),
            "R3": ("valueerror", "cost <= 0", "non-monotonic", "now < last_ts", "negative"),
        },
        expected_delegation_regime="single_sufficient",
    ),
    AdaptiveTaskSpec(
        id="AP-D02",
        split="dev",
        category="multi_file_contract",
        title="Tiered rebate basis-points contract & post-rebate tax order",
        task=(
            "Fix the multi-file invoice settlement workflow so all modules agree on the rebate and tax contract: "
            "(R1) `rebates.compute_rebate_cents(subtotal_cents, tier, cap_cents)` must convert tier basis points "
            "(`bronze=0`, `silver=250` bps = 2.5%, `gold=500` bps = 5.0%, `platinum=1000` bps = 10.0%; unknown tiers raise `ValueError`) "
            "using half-up integer cent rounding via `money.round_half_up_cents` and cap the rebate at `min(cap_cents, subtotal_cents)`; "
            "(R2) `invoice.settle_invoice` must subtract the capped rebate from `subtotal_cents` *before* computing sales tax "
            "(not after), using `money.round_half_up_cents` for `tax_cents` on the discounted net amount; "
            "(R3) `credit_applied_cents` reduces the post-tax total down to a floor of `0` cents (never negative), returning "
            "`{'subtotal_cents', 'rebate_cents', 'taxable_cents', 'tax_cents', 'total_due_cents'}`. "
            "Keep `money.py` unchanged."
        ),
        source_files={
            "money.py": (
                "from decimal import Decimal, ROUND_HALF_UP\n\n"
                "def round_half_up_cents(amount: Decimal) -> int:\n"
                "    return int(amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP))\n"
            ),
            "rebates.py": (
                "from decimal import Decimal\n"
                "from money import round_half_up_cents\n\n"
                "TIER_BPS = {'bronze': 0, 'silver': 250, 'gold': 500, 'platinum': 1000}\n\n"
                "def compute_rebate_cents(subtotal_cents: int, tier: str, cap_cents: int | None = None) -> int:\n"
                "    bps = TIER_BPS.get(tier, 0)\n"
                "    raw = round_half_up_cents(Decimal(subtotal_cents) * Decimal(bps) / Decimal(100))\n"
                "    if cap_cents is not None:\n"
                "        raw = min(raw, cap_cents)\n"
                "    return raw\n"
            ),
            "invoice.py": (
                "from decimal import Decimal\n"
                "from money import round_half_up_cents\n"
                "from rebates import compute_rebate_cents\n\n"
                "def settle_invoice(\n"
                "    line_cents: list[int],\n"
                "    tier: str,\n"
                "    tax_bps: int,\n"
                "    *,\n"
                "    rebate_cap_cents: int | None = None,\n"
                "    credit_cents: int = 0,\n"
                ") -> dict[str, int]:\n"
                "    subtotal = sum(line_cents)\n"
                "    tax = round_half_up_cents(Decimal(subtotal) * Decimal(tax_bps) / Decimal(10_000))\n"
                "    rebate = compute_rebate_cents(subtotal, tier, rebate_cap_cents)\n"
                "    taxable = subtotal - rebate\n"
                "    total_due = subtotal + tax - rebate - credit_cents\n"
                "    return {\n"
                "        'subtotal_cents': subtotal,\n"
                "        'rebate_cents': rebate,\n"
                "        'taxable_cents': taxable,\n"
                "        'tax_cents': tax,\n"
                "        'total_due_cents': total_due,\n"
                "    }\n"
            ),
        },
        editable_files=("rebates.py", "invoice.py"),
        gold_files={
            "rebates.py": (
                "from decimal import Decimal\n"
                "from money import round_half_up_cents\n\n"
                "TIER_BPS = {'bronze': 0, 'silver': 250, 'gold': 500, 'platinum': 1000}\n\n"
                "def compute_rebate_cents(subtotal_cents: int, tier: str, cap_cents: int | None = None) -> int:\n"
                "    if subtotal_cents < 0:\n"
                "        raise ValueError('subtotal_cents must be non-negative')\n"
                "    if tier not in TIER_BPS:\n"
                "        raise ValueError(f'unknown tier: {tier}')\n"
                "    bps = TIER_BPS[tier]\n"
                "    raw = round_half_up_cents(Decimal(subtotal_cents) * Decimal(bps) / Decimal(10_000))\n"
                "    limit = subtotal_cents if cap_cents is None else min(cap_cents, subtotal_cents)\n"
                "    return max(0, min(raw, limit))\n"
            ),
            "invoice.py": (
                "from decimal import Decimal\n"
                "from money import round_half_up_cents\n"
                "from rebates import compute_rebate_cents\n\n"
                "def settle_invoice(\n"
                "    line_cents: list[int],\n"
                "    tier: str,\n"
                "    tax_bps: int,\n"
                "    *,\n"
                "    rebate_cap_cents: int | None = None,\n"
                "    credit_cents: int = 0,\n"
                ") -> dict[str, int]:\n"
                "    subtotal = sum(line_cents)\n"
                "    rebate = compute_rebate_cents(subtotal, tier, rebate_cap_cents)\n"
                "    taxable = max(0, subtotal - rebate)\n"
                "    tax = round_half_up_cents(Decimal(taxable) * Decimal(tax_bps) / Decimal(10_000))\n"
                "    total_due = max(0, taxable + tax - credit_cents)\n"
                "    return {\n"
                "        'subtotal_cents': subtotal,\n"
                "        'rebate_cents': rebate,\n"
                "        'taxable_cents': taxable,\n"
                "        'tax_cents': tax,\n"
                "        'total_due_cents': total_due,\n"
                "    }\n"
            ),
        },
        public_test_content=(
            "from invoice import settle_invoice\n\n"
            "def test_gold_tier_rebate_and_post_rebate_tax():\n"
            "    out = settle_invoice([6000, 4000], tier='gold', tax_bps=800)\n"
            "    assert out['rebate_cents'] == 500\n"
            "    assert out['taxable_cents'] == 9500\n"
            "    assert out['tax_cents'] == 760\n"
            "    assert out['total_due_cents'] == 10260\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from invoice import settle_invoice\n"
            "from rebates import compute_rebate_cents\n\n"
            "def test_silver_rounding_cap_and_credit_floor():\n"
            "    assert compute_rebate_cents(1002, 'silver') == 25\n"
            "    assert compute_rebate_cents(10000, 'platinum', cap_cents=600) == 600\n"
            "    assert compute_rebate_cents(400, 'platinum', cap_cents=900) == 40\n"
            "    out = settle_invoice([1000], tier='platinum', tax_bps=1000, credit_cents=5000)\n"
            "    assert out['taxable_cents'] == 900 and out['tax_cents'] == 90\n"
            "    assert out['total_due_cents'] == 0\n\n"
            "def test_unknown_tier_raises_value_error():\n"
            "    with pytest.raises(ValueError):\n"
            "        settle_invoice([1000], tier='diamond', tax_bps=500)\n"
        ),
        requirement_markers={
            "R1": ("basis point", "bps", "10000", "10_000", "unknown tier", "valueerror", "cap"),
            "R2": ("before", "taxable", "post-rebate", "subtract", "tax"),
            "R3": ("credit", "floor", "0", "non-negative", "negative"),
        },
        deliberate_public_fail_recovery=True,
        expected_delegation_regime="optional_specialist",
    ),
    AdaptiveTaskSpec(
        id="AP-D03",
        split="dev",
        category="independent_workstreams",
        title="Dual telemetry stream readers & deduplicated service rollup",
        task=(
            "Complete and fix the telemetry ingestion pipeline across the two reader modules and the aggregator: "
            "(R1) `ndjson_reader.parse_ndjson_events(text)` must ignore blank lines and `#` comment lines, preserve valid "
            "`duration_ms == 0` events (do not drop zero-duration records!), and normalize `ok` status case-insensitively (`'ok'`, `'OK'`); "
            "(R2) `kv_reader.parse_kv_events(text)` must parse `key=value` whitespace-separated tokens per line, strip surrounding "
            "double quotes on values (e.g. `service=\"auth-api\"`), and normalize `status` case-insensitively (`status=OK` -> `ok=True`); "
            "(R3) `aggregator.summarize_streams(ndjson_text, kv_text)` must combine records from `ndjson_reader` followed by `kv_reader`, "
            "deduplicate by `event_id` keeping the *first* occurrence seen, and return per-service dicts with `count`, `error_count`, "
            "and `median_duration_ms` (exact float/int median). Keep `schema.py` unchanged."
        ),
        source_files={
            "schema.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class TelemetryEvent:\n"
                "    event_id: str\n"
                "    service: str\n"
                "    duration_ms: int\n"
                "    ok: bool\n"
            ),
            "ndjson_reader.py": (
                "import json\n"
                "from schema import TelemetryEvent\n\n"
                "def parse_ndjson_events(text: str) -> list[TelemetryEvent]:\n"
                "    events: list[TelemetryEvent] = []\n"
                "    for line in text.splitlines():\n"
                "        if not line:\n"
                "            continue\n"
                "        row = json.loads(line)\n"
                "        if not row.get('duration_ms'):\n"
                "            continue\n"
                "        events.append(TelemetryEvent(\n"
                "            event_id=str(row['event_id']),\n"
                "            service=str(row['service']),\n"
                "            duration_ms=int(row['duration_ms']),\n"
                "            ok=row.get('status') == 'ok',\n"
                "        ))\n"
                "    return events\n"
            ),
            "kv_reader.py": (
                "from schema import TelemetryEvent\n\n"
                "def parse_kv_events(text: str) -> list[TelemetryEvent]:\n"
                "    events: list[TelemetryEvent] = []\n"
                "    for line in text.splitlines():\n"
                "        stripped = line.strip()\n"
                "        if not stripped or stripped.startswith('#'):\n"
                "            continue\n"
                "        fields = dict(part.split('=', 1) for part in stripped.split())\n"
                "        events.append(TelemetryEvent(\n"
                "            event_id=fields['event_id'],\n"
                "            service=fields['service'],\n"
                "            duration_ms=int(fields['duration_ms']),\n"
                "            ok=fields.get('status') == 'ok',\n"
                "        ))\n"
                "    return events\n"
            ),
            "aggregator.py": (
                "from statistics import median\n"
                "from kv_reader import parse_kv_events\n"
                "from ndjson_reader import parse_ndjson_events\n\n"
                "def summarize_streams(ndjson_text: str, kv_text: str) -> dict[str, dict[str, float | int]]:\n"
                "    combined = parse_ndjson_events(ndjson_text) + parse_kv_events(kv_text)\n"
                "    by_service: dict[str, list] = {}\n"
                "    for ev in combined:\n"
                "        by_service.setdefault(ev.service, []).append(ev)\n"
                "    return {\n"
                "        svc: {\n"
                "            'count': len(items),\n"
                "            'error_count': sum(0 if x.ok else 1 for x in items),\n"
                "            'median_duration_ms': float(median(x.duration_ms for x in items)),\n"
                "        }\n"
                "        for svc, items in sorted(by_service.items())\n"
                "    }\n"
            ),
        },
        editable_files=("ndjson_reader.py", "kv_reader.py", "aggregator.py"),
        gold_files={
            "ndjson_reader.py": (
                "import json\n"
                "from schema import TelemetryEvent\n\n"
                "def parse_ndjson_events(text: str) -> list[TelemetryEvent]:\n"
                "    events: list[TelemetryEvent] = []\n"
                "    for raw_line in text.splitlines():\n"
                "        line = raw_line.strip()\n"
                "        if not line or line.startswith('#'):\n"
                "            continue\n"
                "        row = json.loads(line)\n"
                "        if row.get('duration_ms') is None:\n"
                "            continue\n"
                "        status = str(row.get('status') or '').strip().lower()\n"
                "        events.append(TelemetryEvent(\n"
                "            event_id=str(row['event_id']),\n"
                "            service=str(row['service']),\n"
                "            duration_ms=int(row['duration_ms']),\n"
                "            ok=(status == 'ok'),\n"
                "        ))\n"
                "    return events\n"
            ),
            "kv_reader.py": (
                "import shlex\n"
                "from schema import TelemetryEvent\n\n"
                "def parse_kv_events(text: str) -> list[TelemetryEvent]:\n"
                "    events: list[TelemetryEvent] = []\n"
                "    for raw_line in text.splitlines():\n"
                "        stripped = raw_line.strip()\n"
                "        if not stripped or stripped.startswith('#'):\n"
                "            continue\n"
                "        fields: dict[str, str] = {}\n"
                "        for token in shlex.split(stripped):\n"
                "            if '=' in token:\n"
                "                k, v = token.split('=', 1)\n"
                "                fields[k] = v.strip('\"')\n"
                "        status = fields.get('status', '').strip().lower()\n"
                "        events.append(TelemetryEvent(\n"
                "            event_id=fields['event_id'],\n"
                "            service=fields['service'],\n"
                "            duration_ms=int(fields['duration_ms']),\n"
                "            ok=(status == 'ok'),\n"
                "        ))\n"
                "    return events\n"
            ),
            "aggregator.py": (
                "from statistics import median\n"
                "from kv_reader import parse_kv_events\n"
                "from ndjson_reader import parse_ndjson_events\n"
                "from schema import TelemetryEvent\n\n"
                "def summarize_streams(ndjson_text: str, kv_text: str) -> dict[str, dict[str, float | int]]:\n"
                "    combined = parse_ndjson_events(ndjson_text) + parse_kv_events(kv_text)\n"
                "    seen: set[str] = set()\n"
                "    by_service: dict[str, list[TelemetryEvent]] = {}\n"
                "    for ev in combined:\n"
                "        if ev.event_id in seen:\n"
                "            continue\n"
                "        seen.add(ev.event_id)\n"
                "        by_service.setdefault(ev.service, []).append(ev)\n"
                "    return {\n"
                "        svc: {\n"
                "            'count': len(items),\n"
                "            'error_count': sum(0 if x.ok else 1 for x in items),\n"
                "            'median_duration_ms': float(median(x.duration_ms for x in items)),\n"
                "        }\n"
                "        for svc, items in sorted(by_service.items())\n"
                "    }\n"
            ),
        },
        public_test_content=(
            "from aggregator import summarize_streams\n\n"
            "def test_basic_dual_stream_merge():\n"
            "    nd = '# batch 1\\n{\"event_id\":\"e1\",\"service\":\"auth\",\"duration_ms\":0,\"status\":\"OK\"}\\n'\n"
            "    kv = 'event_id=e2 service=\"auth\" duration_ms=20 status=ERR\\n'\n"
            "    out = summarize_streams(nd, kv)\n"
            "    assert out['auth'] == {'count': 2, 'error_count': 1, 'median_duration_ms': 10.0}\n"
        ),
        hidden_test_content=(
            "from aggregator import summarize_streams\n\n"
            "def test_dedup_first_seen_and_case_insensitive_kv():\n"
            "    nd = (\n"
            "        '\\n  # comment\\n'\n"
            "        '{\"event_id\":\"dup1\",\"service\":\"billing\",\"duration_ms\":12,\"status\":\"ok\"}\\n'\n"
            "        '{\"event_id\":\"b2\",\"service\":\"billing\",\"duration_ms\":0,\"status\":\"error\"}\\n'\n"
            "    )\n"
            "    kv = (\n"
            "        'event_id=\"dup1\" service=\"billing\" duration_ms=999 status=ERR\\n'\n"
            "        'event_id=b3 service=\"billing\" duration_ms=30 status=OK\\n'\n"
            "    )\n"
            "    out = summarize_streams(nd, kv)\n"
            "    assert out['billing'] == {'count': 3, 'error_count': 1, 'median_duration_ms': 12.0}\n"
        ),
        requirement_markers={
            "R1": ("ndjson", "comment", "blank", "duration_ms", "0", "zero"),
            "R2": ("kv", "quote", "case-insensitiv", "status"),
            "R3": ("dedup", "event_id", "first", "median", "error_count"),
        },
        expected_delegation_regime="parallel_workstreams",
    ),
)


# ---------------------------------------------------------------------------
# Held-Out Benchmark Cases (AP-H01 .. AP-H12, 3 per stratum)
# ---------------------------------------------------------------------------

HELD_OUT_CASES: tuple[AdaptiveTaskSpec, ...] = (
    # --- Stratum 1: localized_fix (AP-H01 .. AP-H03) ---
    AdaptiveTaskSpec(
        id="AP-H01",
        split="held_out",
        category="localized_fix",
        title="Half-open maintenance blackout window coalescer & clipped uptime",
        task=(
            "Fix `windows.py` for half-open maintenance intervals `[start, end)`: "
            "(R1) raise `ValueError` if `total_span < 0` or any interval has a negative `start` or `end`; "
            "(R2) ignore empty/degenerate intervals where `start >= end`, and coalesce both overlapping AND adjacent "
            "touching intervals (`prev_end == next_start`) in sorted order; "
            "(R3) in `remaining_uptime(total_span, intervals)`, clip coalesced intervals to `[0, total_span]` before "
            "subtracting blackout time so intervals extending beyond `total_span` do not over-subtract uptime. "
            "Do not modify `types_win.py`."
        ),
        source_files={
            "types_win.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class Window:\n"
                "    start: int\n"
                "    end: int\n"
            ),
            "windows.py": (
                "from types_win import Window\n\n"
                "def coalesce_windows(intervals: list[Window]) -> list[Window]:\n"
                "    if not intervals:\n"
                "        return []\n"
                "    ordered = sorted(intervals, key=lambda w: (w.start, w.end))\n"
                "    merged = [ordered[0]]\n"
                "    for cur in ordered[1:]:\n"
                "        last = merged[-1]\n"
                "        if cur.start < last.end:\n"
                "            merged[-1] = Window(last.start, max(last.end, cur.end))\n"
                "        else:\n"
                "            merged.append(cur)\n"
                "    return merged\n\n"
                "def remaining_uptime(total_span: int, intervals: list[Window]) -> int:\n"
                "    merged = coalesce_windows(intervals)\n"
                "    down = sum(w.end - w.start for w in merged)\n"
                "    return max(0, total_span - down)\n"
            ),
        },
        editable_files=("windows.py",),
        gold_files={
            "windows.py": (
                "from types_win import Window\n\n"
                "def coalesce_windows(intervals: list[Window]) -> list[Window]:\n"
                "    valid: list[Window] = []\n"
                "    for w in intervals:\n"
                "        if w.start < 0 or w.end < 0:\n"
                "            raise ValueError('negative window bound')\n"
                "        if w.start < w.end:\n"
                "            valid.append(w)\n"
                "    if not valid:\n"
                "        return []\n"
                "    ordered = sorted(valid, key=lambda w: (w.start, w.end))\n"
                "    merged = [ordered[0]]\n"
                "    for cur in ordered[1:]:\n"
                "        last = merged[-1]\n"
                "        if cur.start <= last.end:\n"
                "            merged[-1] = Window(last.start, max(last.end, cur.end))\n"
                "        else:\n"
                "            merged.append(cur)\n"
                "    return merged\n\n"
                "def remaining_uptime(total_span: int, intervals: list[Window]) -> int:\n"
                "    if total_span < 0:\n"
                "        raise ValueError('total_span must be non-negative')\n"
                "    merged = coalesce_windows(intervals)\n"
                "    down = 0\n"
                "    for w in merged:\n"
                "        s = min(total_span, max(0, w.start))\n"
                "        e = min(total_span, max(0, w.end))\n"
                "        if s < e:\n"
                "            down += e - s\n"
                "    return total_span - down\n"
            ),
        },
        public_test_content=(
            "from types_win import Window\n"
            "from windows import coalesce_windows, remaining_uptime\n\n"
            "def test_touching_and_empty_windows():\n"
            "    ws = [Window(10, 20), Window(20, 35), Window(5, 5)]\n"
            "    assert coalesce_windows(ws) == [Window(10, 35)]\n"
            "    assert remaining_uptime(100, ws) == 75\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from types_win import Window\n"
            "from windows import coalesce_windows, remaining_uptime\n\n"
            "def test_clipping_beyond_total_span_and_degenerate_inputs():\n"
            "    ws = [Window(80, 150), Window(10, 8), Window(0, 15), Window(15, 25)]\n"
            "    assert coalesce_windows(ws) == [Window(0, 25), Window(80, 150)]\n"
            "    assert remaining_uptime(100, ws) == 55\n"
            "    assert remaining_uptime(0, [Window(0, 10)]) == 0\n\n"
            "def test_negative_bounds_raise_value_error():\n"
            "    with pytest.raises(ValueError):\n"
            "        coalesce_windows([Window(-1, 5)])\n"
            "    with pytest.raises(ValueError):\n"
            "        remaining_uptime(-5, [])\n"
        ),
        requirement_markers={
            "R1": ("negative", "valueerror", "total_span"),
            "R2": ("empty", "start >= end", "adjacent", "touching", "coalesc", "merge"),
            "R3": ("clip", "total_span", "remaining_uptime", "beyond"),
        },
        expected_delegation_regime="single_sufficient",
    ),
    AdaptiveTaskSpec(
        id="AP-H02",
        split="held_out",
        category="localized_fix",
        title="Smooth weighted round-robin selector with unhealthy node isolation",
        task=(
            "Fix the smooth weighted round-robin load balancer in `balancer.py`: "
            "(R1) ignore endpoints where `healthy is False` or `weight <= 0` when computing `total_weight` and selecting a backend, "
            "and reset `current_weight = 0` for unhealthy endpoints so they do not accumulate stale weight while down; "
            "(R2) on each `pick()` step, add each eligible healthy endpoint's `weight` to its `current_weight`, choose the eligible "
            "endpoint with the highest `current_weight` breaking ties by lexicographically smallest `endpoint_id`, and subtract "
            "`total_weight` from the chosen endpoint's `current_weight`; "
            "(R3) raise `LookupError` when no healthy endpoint with `weight > 0` is available. Keep `endpoint.py` unchanged."
        ),
        source_files={
            "endpoint.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass\n"
                "class Endpoint:\n"
                "    endpoint_id: str\n"
                "    weight: int\n"
                "    healthy: bool = True\n"
                "    current_weight: int = 0\n"
            ),
            "balancer.py": (
                "from endpoint import Endpoint\n\n"
                "class SmoothWeightedBalancer:\n"
                "    def __init__(self, endpoints: list[Endpoint]) -> None:\n"
                "        self.endpoints = list(endpoints)\n\n"
                "    def pick(self) -> str:\n"
                "        if not self.endpoints:\n"
                "            raise LookupError('no endpoints')\n"
                "        total = sum(ep.weight for ep in self.endpoints)\n"
                "        for ep in self.endpoints:\n"
                "            if ep.healthy:\n"
                "                ep.current_weight += ep.weight\n"
                "        winner = max(self.endpoints, key=lambda ep: (ep.current_weight, ep.endpoint_id))\n"
                "        winner.current_weight -= total\n"
                "        return winner.endpoint_id\n"
            ),
        },
        editable_files=("balancer.py",),
        gold_files={
            "balancer.py": (
                "from endpoint import Endpoint\n\n"
                "class SmoothWeightedBalancer:\n"
                "    def __init__(self, endpoints: list[Endpoint]) -> None:\n"
                "        self.endpoints = list(endpoints)\n\n"
                "    def pick(self) -> str:\n"
                "        eligible: list[Endpoint] = []\n"
                "        for ep in self.endpoints:\n"
                "            if not ep.healthy or ep.weight <= 0:\n"
                "                ep.current_weight = 0\n"
                "            else:\n"
                "                eligible.append(ep)\n"
                "        if not eligible:\n"
                "            raise LookupError('no healthy positive-weight endpoints')\n"
                "        total = sum(ep.weight for ep in eligible)\n"
                "        for ep in eligible:\n"
                "            ep.current_weight += ep.weight\n"
                "        winner = min(eligible, key=lambda ep: (-ep.current_weight, ep.endpoint_id))\n"
                "        winner.current_weight -= total\n"
                "        return winner.endpoint_id\n"
            ),
        },
        public_test_content=(
            "from balancer import SmoothWeightedBalancer\n"
            "from endpoint import Endpoint\n\n"
            "def test_unhealthy_node_excluded_and_tie_break():\n"
            "    eps = [Endpoint('b-node', 2), Endpoint('a-node', 2), Endpoint('down', 10, healthy=False)]\n"
            "    lb = SmoothWeightedBalancer(eps)\n"
            "    picks = [lb.pick() for _ in range(4)]\n"
            "    assert picks == ['a-node', 'b-node', 'a-node', 'b-node']\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from balancer import SmoothWeightedBalancer\n"
            "from endpoint import Endpoint\n\n"
            "def test_smooth_sequence_and_recovery_resets_stale_weight():\n"
            "    a = Endpoint('api-1', 5)\n"
            "    b = Endpoint('api-2', 1)\n"
            "    c = Endpoint('api-3', 1, healthy=True)\n"
            "    lb = SmoothWeightedBalancer([a, b, c])\n"
            "    seq = [lb.pick() for _ in range(7)]\n"
            "    assert seq == ['api-1', 'api-1', 'api-2', 'api-1', 'api-3', 'api-1', 'api-1']\n"
            "    a.current_weight = 99\n"
            "    a.healthy = False\n"
            "    assert lb.pick() == 'api-2'\n"
            "    assert a.current_weight == 0\n\n"
            "def test_all_unhealthy_or_zero_weight_raises_lookup_error():\n"
            "    lb = SmoothWeightedBalancer([Endpoint('x', 0, healthy=True), Endpoint('y', 5, healthy=False)])\n"
            "    with pytest.raises(LookupError):\n"
            "        lb.pick()\n"
        ),
        requirement_markers={
            "R1": ("healthy", "weight <= 0", "current_weight", "reset", "0"),
            "R2": ("total_weight", "lexicograph", "endpoint_id", "tie", "subtract"),
            "R3": ("lookuperror", "no healthy", "available"),
        },
        expected_delegation_regime="single_sufficient",
    ),
    AdaptiveTaskSpec(
        id="AP-H03",
        split="held_out",
        category="localized_fix",
        title="Bounded TTL-LRU cache expiry-before-eviction & inclusive boundary",
        task=(
            "Fix `TTLCache` in `ttl_cache.py` without changing `TTLCache.capacity_limit` or `clock.py`: "
            "(R1) treat an entry as expired when `now >= expires_at` (inclusive boundary), removing it on `get(key, now)` "
            "and returning `default` without counting as a hit; "
            "(R2) in `put(key, value, now, ttl=None)`, purge all expired entries *before* checking capacity so an expired "
            "entry never causes eviction of a live LRU entry; "
            "(R3) updating an existing live key in `put` must update its value, new `expires_at`, and MRU recency without "
            "evicting any other live entry."
        ),
        source_files={
            "clock.py": (
                "def deadline(now: float, ttl: float) -> float:\n"
                "    if ttl <= 0:\n"
                "        raise ValueError('ttl must be positive')\n"
                "    return float(now) + float(ttl)\n"
            ),
            "ttl_cache.py": (
                "from collections import OrderedDict\n"
                "from typing import Any\n"
                "from clock import deadline\n\n"
                "class TTLCache:\n"
                "    def __init__(self, max_size: int, default_ttl: float) -> None:\n"
                "        if max_size <= 0:\n"
                "            raise ValueError('max_size must be positive')\n"
                "        self._max_size = max_size\n"
                "        self._default_ttl = float(default_ttl)\n"
                "        self._items: OrderedDict[str, tuple[Any, float]] = OrderedDict()\n"
                "        self.hits = 0\n"
                "        self.misses = 0\n\n"
                "    def capacity_limit(self) -> int:\n"
                "        return self._max_size\n\n"
                "    def get(self, key: str, now: float, default: Any = None) -> Any:\n"
                "        if key not in self._items:\n"
                "            self.misses += 1\n"
                "            return default\n"
                "        val, exp = self._items[key]\n"
                "        if now > exp:\n"
                "            del self._items[key]\n"
                "            self.misses += 1\n"
                "            return default\n"
                "        self._items.move_to_end(key)\n"
                "        self.hits += 1\n"
                "        return val\n\n"
                "    def put(self, key: str, value: Any, now: float, ttl: float | None = None) -> None:\n"
                "        exp = deadline(now, self._default_ttl if ttl is None else ttl)\n"
                "        if len(self._items) >= self._max_size:\n"
                "            self._items.popitem(last=False)\n"
                "        self._items[key] = (value, exp)\n"
            ),
        },
        editable_files=("ttl_cache.py",),
        edit_regions={},
        gold_files={
            "ttl_cache.py": (
                "from collections import OrderedDict\n"
                "from typing import Any\n"
                "from clock import deadline\n\n"
                "class TTLCache:\n"
                "    def __init__(self, max_size: int, default_ttl: float) -> None:\n"
                "        if max_size <= 0:\n"
                "            raise ValueError('max_size must be positive')\n"
                "        self._max_size = max_size\n"
                "        self._default_ttl = float(default_ttl)\n"
                "        self._items: OrderedDict[str, tuple[Any, float]] = OrderedDict()\n"
                "        self.hits = 0\n"
                "        self.misses = 0\n\n"
                "    def capacity_limit(self) -> int:\n"
                "        return self._max_size\n\n"
                "    def _purge(self, now: float) -> None:\n"
                "        expired = [k for k, (_, exp) in self._items.items() if now >= exp]\n"
                "        for k in expired:\n"
                "            del self._items[k]\n\n"
                "    def get(self, key: str, now: float, default: Any = None) -> Any:\n"
                "        if key not in self._items:\n"
                "            self.misses += 1\n"
                "            return default\n"
                "        val, exp = self._items[key]\n"
                "        if now >= exp:\n"
                "            del self._items[key]\n"
                "            self.misses += 1\n"
                "            return default\n"
                "        self._items.move_to_end(key)\n"
                "        self.hits += 1\n"
                "        return val\n\n"
                "    def put(self, key: str, value: Any, now: float, ttl: float | None = None) -> None:\n"
                "        exp = deadline(now, self._default_ttl if ttl is None else ttl)\n"
                "        self._purge(now)\n"
                "        if key in self._items:\n"
                "            self._items[key] = (value, exp)\n"
                "            self._items.move_to_end(key)\n"
                "            return\n"
                "        if len(self._items) >= self._max_size:\n"
                "            self._items.popitem(last=False)\n"
                "        self._items[key] = (value, exp)\n"
            ),
        },
        public_test_content=(
            "from ttl_cache import TTLCache\n\n"
            "def test_purge_expired_before_evicting_live_item():\n"
            "    c = TTLCache(max_size=2, default_ttl=10.0)\n"
            "    c.put('a', 1, now=0.0, ttl=5.0)\n"
            "    c.put('b', 2, now=1.0, ttl=20.0)\n"
            "    c.put('c', 3, now=5.0, ttl=20.0)\n"
            "    assert c.get('a', now=5.0) is None\n"
            "    assert c.get('b', now=5.0) == 2\n"
            "    assert c.get('c', now=5.0) == 3\n"
        ),
        hidden_test_content=(
            "from ttl_cache import TTLCache\n\n"
            "def test_overwrite_updates_recency_without_evicting_other_live_key():\n"
            "    c = TTLCache(max_size=2, default_ttl=10.0)\n"
            "    c.put('k1', 'v1', now=0.0)\n"
            "    c.put('k2', 'v2', now=1.0)\n"
            "    c.put('k1', 'v1_new', now=2.0)\n"
            "    assert c.get('k2', now=3.0) == 'v2'\n"
            "    assert c.get('k1', now=3.0) == 'v1_new'\n"
            "    c.put('k1', 'v1_newer', now=4.0)\n"
            "    c.put('k3', 'v3', now=5.0)\n"
            "    assert c.get('k2', now=6.0) is None\n"
            "    assert c.get('k1', now=6.0) == 'v1_newer'\n"
            "    assert c.capacity_limit() == 2\n"
        ),
        requirement_markers={
            "R1": ("now >= expires_at", "inclusive", "expired", "boundary", "hits"),
            "R2": ("purge", "before", "evict", "capacity"),
            "R3": ("existing", "recency", "update", "mru", "overwrite"),
        },
        expected_delegation_regime="single_sufficient",
    ),

    # --- Stratum 2: multi_file_contract (AP-H04 .. AP-H06) ---
    AdaptiveTaskSpec(
        id="AP-H04",
        split="held_out",
        category="multi_file_contract",
        title="Composite keyset cursor codec & tie-safe ledger pagination",
        task=(
            "Update `cursor.py` and `store.py` so keyset pagination is lossless across identical timestamps: "
            "(R1) `cursor.encode_cursor(created_ms, record_id)` and `cursor.decode_cursor(token)` must round-trip both "
            "`created_ms: int` and `record_id: str` via URL-safe base64 JSON, raising `ValueError('invalid cursor')` on "
            "malformed base64, invalid JSON, or missing/wrong-typed fields; "
            "(R2) `store.query_page(records, limit, after=None)` must sort ascending by `(created_ms, record_id)`, "
            "filter strictly `(r.created_ms, r.record_id) > after_key` when `after` is supplied, and raise `ValueError` if `limit <= 0`; "
            "(R3) `has_more` must be `True` ONLY when strictly more than `limit` matching records exist (not when exactly `limit` "
            "records remain!), and `next_cursor` must be `None` whenever `has_more` is `False`. Keep `records.py` unchanged."
        ),
        source_files={
            "records.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class LedgerRecord:\n"
                "    record_id: str\n"
                "    created_ms: int\n"
                "    amount_cents: int\n"
            ),
            "cursor.py": (
                "import base64\n"
                "import json\n\n"
                "def encode_cursor(created_ms: int, record_id: str = '') -> str:\n"
                "    payload = json.dumps({'created_ms': created_ms}).encode('utf-8')\n"
                "    return base64.urlsafe_b64encode(payload).decode('ascii')\n\n"
                "def decode_cursor(token: str) -> tuple[int, str]:\n"
                "    raw = base64.urlsafe_b64decode(token.encode('ascii'))\n"
                "    obj = json.loads(raw.decode('utf-8'))\n"
                "    return int(obj['created_ms']), ''\n"
            ),
            "store.py": (
                "from cursor import decode_cursor, encode_cursor\n"
                "from records import LedgerRecord\n\n"
                "def query_page(records: list[LedgerRecord], limit: int, after: str | None = None) -> dict:\n"
                "    ordered = sorted(records, key=lambda r: (r.created_ms, r.record_id))\n"
                "    if after is not None:\n"
                "        ts, _ = decode_cursor(after)\n"
                "        ordered = [r for r in ordered if r.created_ms > ts]\n"
                "    page = ordered[:limit]\n"
                "    has_more = len(page) == limit\n"
                "    next_cur = encode_cursor(page[-1].created_ms, page[-1].record_id) if has_more and page else None\n"
                "    return {'items': page, 'has_more': has_more, 'next_cursor': next_cur}\n"
            ),
        },
        editable_files=("cursor.py", "store.py"),
        gold_files={
            "cursor.py": (
                "import base64\n"
                "import binascii\n"
                "import json\n\n"
                "def encode_cursor(created_ms: int, record_id: str) -> str:\n"
                "    if type(created_ms) is not int or not isinstance(record_id, str) or not record_id:\n"
                "        raise ValueError('invalid cursor')\n"
                "    payload = json.dumps({'created_ms': created_ms, 'record_id': record_id}, separators=(',', ':')).encode('utf-8')\n"
                "    return base64.urlsafe_b64encode(payload).decode('ascii')\n\n"
                "def decode_cursor(token: str) -> tuple[int, str]:\n"
                "    if not isinstance(token, str) or not token.strip():\n"
                "        raise ValueError('invalid cursor')\n"
                "    try:\n"
                "        padded = token + '=' * (-len(token) % 4)\n"
                "        raw = base64.urlsafe_b64decode(padded.encode('ascii'))\n"
                "        obj = json.loads(raw.decode('utf-8'))\n"
                "    except (binascii.Error, UnicodeError, json.JSONDecodeError) as exc:\n"
                "        raise ValueError('invalid cursor') from exc\n"
                "    if not isinstance(obj, dict):\n"
                "        raise ValueError('invalid cursor')\n"
                "    ts, rid = obj.get('created_ms'), obj.get('record_id')\n"
                "    if type(ts) is not int or not isinstance(rid, str) or not rid:\n"
                "        raise ValueError('invalid cursor')\n"
                "    return ts, rid\n"
            ),
            "store.py": (
                "from cursor import decode_cursor, encode_cursor\n"
                "from records import LedgerRecord\n\n"
                "def query_page(records: list[LedgerRecord], limit: int, after: str | None = None) -> dict:\n"
                "    if type(limit) is not int or limit <= 0:\n"
                "        raise ValueError('limit must be a positive int')\n"
                "    ordered = sorted(records, key=lambda r: (r.created_ms, r.record_id))\n"
                "    if after is not None:\n"
                "        after_key = decode_cursor(after)\n"
                "        ordered = [r for r in ordered if (r.created_ms, r.record_id) > after_key]\n"
                "    has_more = len(ordered) > limit\n"
                "    page = ordered[:limit]\n"
                "    next_cur = encode_cursor(page[-1].created_ms, page[-1].record_id) if has_more and page else None\n"
                "    return {'items': page, 'has_more': has_more, 'next_cursor': next_cur}\n"
            ),
        },
        public_test_content=(
            "from records import LedgerRecord\n"
            "from store import query_page\n\n"
            "def test_same_timestamp_tie_breaking_across_pages():\n"
            "    rows = [\n"
            "        LedgerRecord('r2', 1000, 20),\n"
            "        LedgerRecord('r1', 1000, 10),\n"
            "        LedgerRecord('r3', 1000, 30),\n"
            "    ]\n"
            "    p1 = query_page(rows, limit=2)\n"
            "    assert [r.record_id for r in p1['items']] == ['r1', 'r2']\n"
            "    assert p1['has_more'] is True\n"
            "    p2 = query_page(rows, limit=2, after=p1['next_cursor'])\n"
            "    assert [r.record_id for r in p2['items']] == ['r3']\n"
            "    assert p2['has_more'] is False and p2['next_cursor'] is None\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from cursor import decode_cursor\n"
            "from records import LedgerRecord\n"
            "from store import query_page\n\n"
            "def test_exact_limit_boundary_has_no_false_next_cursor():\n"
            "    rows = [LedgerRecord('a', 10, 5), LedgerRecord('b', 20, 6)]\n"
            "    out = query_page(rows, limit=2)\n"
            "    assert out['has_more'] is False\n"
            "    assert out['next_cursor'] is None\n\n"
            "def test_tampered_cursor_and_bad_limit_raise_value_error():\n"
            "    with pytest.raises(ValueError, match='invalid cursor'):\n"
            "        decode_cursor('!!!not-base64!!!')\n"
            "    with pytest.raises(ValueError, match='invalid cursor'):\n"
            "        query_page([], limit=2, after='e30=')\n"
            "    with pytest.raises(ValueError):\n"
            "        query_page([], limit=0)\n"
        ),
        requirement_markers={
            "R1": ("created_ms", "record_id", "invalid cursor", "base64", "decode_cursor"),
            "R2": ("sort", "after", "limit <= 0", "composite", "tie"),
            "R3": ("has_more", "next_cursor", "none", "more than limit"),
        },
        expected_delegation_regime="optional_specialist",
    ),
    AdaptiveTaskSpec(
        id="AP-H05",
        split="held_out",
        category="multi_file_contract",
        title="DAG step retry classification & blocked downstream propagation",
        task=(
            "Fix `retry_policy.py` and `executor_dag.py` (`errors.py` is read-only, and do not alter `format_summary` in `executor_dag.py`): "
            "(R1) `retry_policy.compute_backoff(exc, attempt, max_retries, base_delay, max_delay)` must return `None` immediately "
            "for `PermanentStepError` (zero retries allowed) or when `attempt > max_retries`, and for `TransientStepError` "
            "return `min(max_delay, base_delay * (2 ** (attempt - 1)))` (`attempt` is 1-based: attempt 1 -> `base_delay`); "
            "(R2) `executor_dag.run_dag(steps, policy)` must execute steps in dependency order, retry transient failures using "
            "`policy` recording total `attempts` and accumulated `backoff_sec`, and when any step ends in `'failed'` or `'blocked'`, "
            "mark all of its direct and transitive dependents as `'blocked'` (`attempts=0`, never invoking their `fn`!) "
            "while still running independent healthy branches."
        ),
        source_files={
            "errors.py": (
                "class TransientStepError(RuntimeError):\n"
                "    pass\n\n"
                "class PermanentStepError(RuntimeError):\n"
                "    pass\n"
            ),
            "retry_policy.py": (
                "from dataclasses import dataclass\n"
                "from errors import PermanentStepError, TransientStepError\n\n"
                "@dataclass(frozen=True)\n"
                "class RetryPolicy:\n"
                "    max_retries: int = 2\n"
                "    base_delay: float = 0.5\n"
                "    max_delay: float = 4.0\n\n"
                "def compute_backoff(exc: Exception, attempt: int, policy: RetryPolicy) -> float | None:\n"
                "    if attempt > policy.max_retries:\n"
                "        return None\n"
                "    return policy.base_delay * (2 ** attempt)\n"
            ),
            "executor_dag.py": (
                "from dataclasses import dataclass, field\n"
                "from typing import Callable\n"
                "from retry_policy import RetryPolicy, compute_backoff\n\n"
                "@dataclass(frozen=True)\n"
                "class StepSpec:\n"
                "    step_id: str\n"
                "    fn: Callable[[], object]\n"
                "    depends_on: tuple[str, ...] = ()\n\n"
                "def format_summary(results: dict[str, dict]) -> str:\n"
                "    return ','.join(f\"{k}:{v['status']}\" for k, v in sorted(results.items()))\n\n"
                "def run_dag(steps: list[StepSpec], policy: RetryPolicy) -> dict[str, dict]:\n"
                "    results: dict[str, dict] = {}\n"
                "    for step in steps:\n"
                "        attempts = 0\n"
                "        backoff = 0.0\n"
                "        while True:\n"
                "            attempts += 1\n"
                "            try:\n"
                "                val = step.fn()\n"
                "                results[step.step_id] = {'status': 'passed', 'attempts': attempts, 'backoff_sec': backoff, 'value': val}\n"
                "                break\n"
                "            except Exception as exc:\n"
                "                delay = compute_backoff(exc, attempts, policy)\n"
                "                if delay is None:\n"
                "                    results[step.step_id] = {'status': 'failed', 'attempts': attempts, 'backoff_sec': backoff, 'value': None}\n"
                "                    break\n"
                "                backoff += delay\n"
                "    return results\n"
            ),
        },
        editable_files=("retry_policy.py", "executor_dag.py"),
        gold_files={
            "retry_policy.py": (
                "from dataclasses import dataclass\n"
                "from errors import PermanentStepError, TransientStepError\n\n"
                "@dataclass(frozen=True)\n"
                "class RetryPolicy:\n"
                "    max_retries: int = 2\n"
                "    base_delay: float = 0.5\n"
                "    max_delay: float = 4.0\n\n"
                "def compute_backoff(\n"
                "    exc: Exception,\n"
                "    attempt: int,\n"
                "    policy: RetryPolicy | int,\n"
                "    base_delay: float | None = None,\n"
                "    max_delay: float | None = None,\n"
                ") -> float | None:\n"
                "    if isinstance(policy, RetryPolicy):\n"
                "        max_r, base_d, cap_d = policy.max_retries, policy.base_delay, policy.max_delay\n"
                "    else:\n"
                "        max_r = int(policy)\n"
                "        base_d = 0.5 if base_delay is None else float(base_delay)\n"
                "        cap_d = 4.0 if max_delay is None else float(max_delay)\n"
                "    if isinstance(exc, PermanentStepError) or not isinstance(exc, TransientStepError):\n"
                "        return None\n"
                "    if attempt < 1 or attempt > max_r:\n"
                "        return None\n"
                "    return min(cap_d, base_d * (2 ** (attempt - 1)))\n"
            ),
            "executor_dag.py": (
                "from dataclasses import dataclass\n"
                "from graphlib import TopologicalSorter\n"
                "from typing import Callable\n"
                "from retry_policy import RetryPolicy, compute_backoff\n\n"
                "@dataclass(frozen=True)\n"
                "class StepSpec:\n"
                "    step_id: str\n"
                "    fn: Callable[[], object]\n"
                "    depends_on: tuple[str, ...] = ()\n\n"
                "def format_summary(results: dict[str, dict]) -> str:\n"
                "    return ','.join(f\"{k}:{v['status']}\" for k, v in sorted(results.items()))\n\n"
                "def run_dag(steps: list[StepSpec], policy: RetryPolicy) -> dict[str, dict]:\n"
                "    by_id = {s.step_id: s for s in steps}\n"
                "    order = list(TopologicalSorter({s.step_id: list(s.depends_on) for s in steps}).static_order())\n"
                "    results: dict[str, dict] = {}\n"
                "    for sid in order:\n"
                "        step = by_id[sid]\n"
                "        if any(results[dep]['status'] != 'passed' for dep in step.depends_on):\n"
                "            results[sid] = {'status': 'blocked', 'attempts': 0, 'backoff_sec': 0.0, 'value': None}\n"
                "            continue\n"
                "        attempts = 0\n"
                "        backoff = 0.0\n"
                "        while True:\n"
                "            attempts += 1\n"
                "            try:\n"
                "                val = step.fn()\n"
                "                results[sid] = {'status': 'passed', 'attempts': attempts, 'backoff_sec': backoff, 'value': val}\n"
                "                break\n"
                "            except Exception as exc:\n"
                "                delay = compute_backoff(exc, attempts, policy)\n"
                "                if delay is None:\n"
                "                    results[sid] = {'status': 'failed', 'attempts': attempts, 'backoff_sec': backoff, 'value': None}\n"
                "                    break\n"
                "                backoff += delay\n"
                "    return results\n"
            ),
        },
        public_test_content=(
            "from errors import PermanentStepError, TransientStepError\n"
            "from executor_dag import StepSpec, format_summary, run_dag\n"
            "from retry_policy import RetryPolicy\n\n"
            "def test_permanent_error_aborts_immediately_and_blocks_child():\n"
            "    called = []\n"
            "    def bad():\n"
            "        called.append('bad')\n"
            "        raise PermanentStepError('fatal')\n"
            "    def child():\n"
            "        called.append('child')\n"
            "        return 1\n"
            "    res = run_dag([StepSpec('a', bad), StepSpec('b', child, ('a',))], RetryPolicy(max_retries=3))\n"
            "    assert res['a']['attempts'] == 1 and res['b']['status'] == 'blocked'\n"
            "    assert called == ['bad']\n"
            "    assert format_summary(res) == 'a:failed,b:blocked'\n"
        ),
        hidden_test_content=(
            "from errors import TransientStepError\n"
            "from executor_dag import StepSpec, run_dag\n"
            "from retry_policy import RetryPolicy\n\n"
            "def test_topological_order_transient_backoff_cap_and_independent_branch():\n"
            "    flaky_count = 0\n"
            "    def flaky():\n"
            "        nonlocal flaky_count\n"
            "        flaky_count += 1\n"
            "        if flaky_count < 3:\n"
            "            raise TransientStepError('retry me')\n"
            "        return 'ok'\n"
            "    def always_transient():\n"
            "        raise TransientStepError('still down')\n"
            "    steps = [\n"
            "        StepSpec('leaf_after_good', lambda: 'done', ('good_branch',)),\n"
            "        StepSpec('good_branch', flaky),\n"
            "        StepSpec('bad_root', always_transient),\n"
            "        StepSpec('mid', lambda: 1, ('bad_root',)),\n"
            "        StepSpec('deep', lambda: 2, ('mid',)),\n"
            "    ]\n"
            "    res = run_dag(steps, RetryPolicy(max_retries=2, base_delay=1.0, max_delay=1.5))\n"
            "    assert res['good_branch'] == {'status': 'passed', 'attempts': 3, 'backoff_sec': 2.5, 'value': 'ok'}\n"
            "    assert res['leaf_after_good']['status'] == 'passed'\n"
            "    assert res['bad_root']['status'] == 'failed' and res['bad_root']['attempts'] == 3\n"
            "    assert res['mid']['status'] == 'blocked' and res['deep']['status'] == 'blocked'\n"
        ),
        requirement_markers={
            "R1": ("permanentsteperror", "transientsteperror", "max_delay", "base_delay", "attempt - 1"),
            "R2": ("blocked", "transitive", "depends_on", "dependency", "independent"),
        },
        expected_delegation_regime="optional_specialist",
    ),
    AdaptiveTaskSpec(
        id="AP-H06",
        split="held_out",
        category="multi_file_contract",
        title="Signed webhook nonce-bound HMAC & replay cache pruning",
        task=(
            "Harden the webhook signing and verification contract across `signature.py` and `verifier.py` "
            "(note: the public smoke test only exercises a basic happy-path call, so inspect both files carefully!): "
            "(R1) `signature.sign_webhook(secret, timestamp, nonce, raw_body)` must sign the canonical string "
            "`f'{timestamp}.{nonce}.{raw_body}'` using HMAC-SHA256 hex digest (currently `nonce` is omitted from the HMAC input!); "
            "(R2) `signature.verify_hmac(secret, timestamp, nonce, raw_body, header_sig)` must accept an optional case-insensitive "
            "`'sha256='` prefix on `header_sig`, reject empty/non-hex signatures cleanly (`False`), and compare digests with `hmac.compare_digest`; "
            "(R3) `verifier.WebhookVerifier.accept(timestamp, nonce, raw_body, header_sig, now)` must reject timestamps outside "
            "`abs(now - timestamp) <= tolerance_sec`, evict cached nonces older than `now - tolerance_sec`, reject duplicate live nonces, "
            "and record a `nonce` in the replay cache *only* when both timestamp and signature checks succeed! Keep `constants.py` unchanged."
        ),
        source_files={
            "constants.py": "DEFAULT_TOLERANCE_SEC = 300\n",
            "signature.py": (
                "import hashlib\n"
                "import hmac\n\n"
                "def sign_webhook(secret: str, timestamp: int, nonce: str, raw_body: str) -> str:\n"
                "    msg = f'{timestamp}.{raw_body}'.encode('utf-8')\n"
                "    return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()\n\n"
                "def verify_hmac(secret: str, timestamp: int, nonce: str, raw_body: str, header_sig: str) -> bool:\n"
                "    cleaned = header_sig.removeprefix('sha256=')\n"
                "    expected = sign_webhook(secret, timestamp, nonce, raw_body)\n"
                "    return cleaned == expected\n"
            ),
            "verifier.py": (
                "from constants import DEFAULT_TOLERANCE_SEC\n"
                "from signature import verify_hmac\n\n"
                "class WebhookVerifier:\n"
                "    def __init__(self, secret: str, tolerance_sec: int = DEFAULT_TOLERANCE_SEC) -> None:\n"
                "        self.secret = secret\n"
                "        self.tolerance_sec = tolerance_sec\n"
                "        self._seen: dict[str, int] = {}\n\n"
                "    def accept(self, timestamp: int, nonce: str, raw_body: str, header_sig: str, now: int) -> bool:\n"
                "        if nonce in self._seen:\n"
                "            return False\n"
                "        self._seen[nonce] = timestamp\n"
                "        if now - timestamp > self.tolerance_sec:\n"
                "            return False\n"
                "        return verify_hmac(self.secret, timestamp, nonce, raw_body, header_sig)\n"
            ),
        },
        editable_files=("signature.py", "verifier.py"),
        gold_files={
            "signature.py": (
                "import hashlib\n"
                "import hmac\n\n"
                "def sign_webhook(secret: str, timestamp: int, nonce: str, raw_body: str) -> str:\n"
                "    msg = f'{timestamp}.{nonce}.{raw_body}'.encode('utf-8')\n"
                "    return hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()\n\n"
                "def verify_hmac(secret: str, timestamp: int, nonce: str, raw_body: str, header_sig: str) -> bool:\n"
                "    if not isinstance(header_sig, str) or not header_sig.strip():\n"
                "        return False\n"
                "    cleaned = header_sig.strip()\n"
                "    if cleaned.lower().startswith('sha256='):\n"
                "        cleaned = cleaned[7:]\n"
                "    if len(cleaned) != 64 or any(ch not in '0123456789abcdefABCDEF' for ch in cleaned):\n"
                "        return False\n"
                "    expected = sign_webhook(secret, timestamp, nonce, raw_body)\n"
                "    return hmac.compare_digest(cleaned.lower(), expected.lower())\n"
            ),
            "verifier.py": (
                "from constants import DEFAULT_TOLERANCE_SEC\n"
                "from signature import verify_hmac\n\n"
                "class WebhookVerifier:\n"
                "    def __init__(self, secret: str, tolerance_sec: int = DEFAULT_TOLERANCE_SEC) -> None:\n"
                "        self.secret = secret\n"
                "        self.tolerance_sec = tolerance_sec\n"
                "        self._seen: dict[str, int] = {}\n\n"
                "    def _prune(self, now: int) -> None:\n"
                "        cutoff = now - self.tolerance_sec\n"
                "        stale = [k for k, ts in self._seen.items() if ts < cutoff]\n"
                "        for k in stale:\n"
                "            del self._seen[k]\n\n"
                "    def accept(self, timestamp: int, nonce: str, raw_body: str, header_sig: str, now: int) -> bool:\n"
                "        if not nonce or abs(now - timestamp) > self.tolerance_sec:\n"
                "            return False\n"
                "        self._prune(now)\n"
                "        if nonce in self._seen:\n"
                "            return False\n"
                "        if not verify_hmac(self.secret, timestamp, nonce, raw_body, header_sig):\n"
                "            return False\n"
                "        self._seen[nonce] = now\n"
                "        return True\n"
            ),
        },
        public_test_content=(
            "from signature import sign_webhook\n"
            "from verifier import WebhookVerifier\n\n"
            "def test_smoke_valid_delivery():\n"
            "    v = WebhookVerifier('topsecret', tolerance_sec=300)\n"
            "    sig = sign_webhook('topsecret', 1000, 'n1', '{\"ok\":true}')\n"
            "    assert v.accept(1000, 'n1', '{\"ok\":true}', f'sha256={sig}', now=1010) is True\n"
        ),
        hidden_test_content=(
            "from signature import sign_webhook\n"
            "from verifier import WebhookVerifier\n\n"
            "def test_nonce_bound_in_hmac_and_case_insensitive_prefix():\n"
            "    v = WebhookVerifier('sec', tolerance_sec=300)\n"
            "    sig_n1 = sign_webhook('sec', 1000, 'nonce-1', 'body')\n"
            "    assert v.accept(1000, 'nonce-2', 'body', sig_n1, now=1000) is False\n"
            "    assert v.accept(1000, 'nonce-1', 'body', f'SHA256={sig_n1.upper()}', now=1000) is True\n\n"
            "def test_invalid_sig_does_not_poison_nonce_and_future_timestamp_rejected():\n"
            "    v = WebhookVerifier('sec', tolerance_sec=100)\n"
            "    good_sig = sign_webhook('sec', 500, 'n-clean', 'payload')\n"
            "    assert v.accept(500, 'n-clean', 'payload', 'sha256=bad', now=500) is False\n"
            "    assert v.accept(500, 'n-clean', 'payload', good_sig, now=500) is True\n"
            "    future_sig = sign_webhook('sec', 900, 'n-fut', 'payload')\n"
            "    assert v.accept(900, 'n-fut', 'payload', future_sig, now=500) is False\n"
            "    later_sig = sign_webhook('sec', 700, 'n-clean', 'payload')\n"
            "    assert v.accept(700, 'n-clean', 'payload', later_sig, now=700) is True\n"
        ),
        requirement_markers={
            "R1": ("nonce", "canonical", "timestamp", "sign_webhook"),
            "R2": ("sha256=", "case-insensitiv", "compare_digest"),
            "R3": ("abs", "tolerance_sec", "evict", "prune", "replay", "only when"),
        },
        public_smoke_only=True,
        expected_delegation_regime="optional_specialist",
    ),

    # --- Stratum 3: independent_workstreams (AP-H07 .. AP-H09) ---
    AdaptiveTaskSpec(
        id="AP-H07",
        split="held_out",
        category="independent_workstreams",
        title="INI + double-underscore ENV config loaders & validated deep merger",
        task=(
            "Implement and fix the configuration loading workstreams (`ini_loader.py`, `env_loader.py`) and integrate them in `merger.py` "
            "(keep `spec.py` unchanged): "
            "(R1) `ini_loader.load_ini_config(text)` must parse `[section]` headers (lowercased) and `key = value` pairs (lowercased keys), "
            "strip inline `;` comments ONLY when outside double quotes, unquote double-quoted string values, and coerce unquoted scalars "
            "(`true/yes -> True`, `false/no -> False`, base-10 ints -> `int`, comma-separated `[a, b]` -> `list[str]`); "
            "(R2) `env_loader.load_env_config(environ, prefix='APP')` must read ONLY keys matching `f'{prefix}__<SECTION>__<KEY>'` "
            "(ignoring single-underscore `APP_FOO` or other prefixes!), lowercase `section` and `key`, and apply the same scalar/list coercion; "
            "(R3) `merger.build_validated_config(defaults, ini_text, environ, schema)` must deep-merge `defaults < ini < env` without mutating "
            "`defaults`, verify every `ConfigField` in `schema` (checking `required` presence and exact Python type `bool`, `int`, `str`, `list` "
            "— note `bool` is NOT a valid `int`!), and raise `ConfigValidationError` with `.invalid_paths` sorted alphabetically if any fail."
        ),
        source_files={
            "spec.py": (
                "from dataclasses import dataclass\n\n"
                "@dataclass(frozen=True)\n"
                "class ConfigField:\n"
                "    section: str\n"
                "    key: str\n"
                "    expected_type: type\n"
                "    required: bool = True\n\n"
                "class ConfigValidationError(ValueError):\n"
                "    def __init__(self, invalid_paths: list[str]) -> None:\n"
                "        self.invalid_paths = list(invalid_paths)\n"
                "        super().__init__('Invalid config paths: ' + ', '.join(invalid_paths))\n"
            ),
            "ini_loader.py": (
                "from typing import Any\n\n"
                "def load_ini_config(text: str) -> dict[str, dict[str, Any]]:\n"
                "    out: dict[str, dict[str, Any]] = {}\n"
                "    section = 'default'\n"
                "    for raw in text.splitlines():\n"
                "        line = raw.split(';', 1)[0].strip()\n"
                "        if not line:\n"
                "            continue\n"
                "        if line.startswith('[') and line.endswith(']'):\n"
                "            section = line[1:-1].strip().lower()\n"
                "            out.setdefault(section, {})\n"
                "            continue\n"
                "        if '=' in line:\n"
                "            k, v = line.split('=', 1)\n"
                "            out.setdefault(section, {})[k.strip().lower()] = v.strip()\n"
                "    return out\n"
            ),
            "env_loader.py": (
                "from typing import Any, Mapping\n\n"
                "def load_env_config(environ: Mapping[str, str], prefix: str = 'APP') -> dict[str, dict[str, Any]]:\n"
                "    out: dict[str, dict[str, Any]] = {}\n"
                "    for k, v in environ.items():\n"
                "        if not k.startswith(prefix + '_'):\n"
                "            continue\n"
                "        parts = k.split('_')\n"
                "        if len(parts) >= 3:\n"
                "            sec, key = parts[1].lower(), '_'.join(parts[2:]).lower()\n"
                "            out.setdefault(sec, {})[key] = v\n"
                "    return out\n"
            ),
            "merger.py": (
                "from typing import Any, Mapping\n"
                "from env_loader import load_env_config\n"
                "from ini_loader import load_ini_config\n"
                "from spec import ConfigField, ConfigValidationError\n\n"
                "def build_validated_config(\n"
                "    defaults: dict[str, dict[str, Any]],\n"
                "    ini_text: str,\n"
                "    environ: Mapping[str, str],\n"
                "    schema: list[ConfigField],\n"
                ") -> dict[str, dict[str, Any]]:\n"
                "    merged = defaults\n"
                "    for layer in (load_ini_config(ini_text), load_env_config(environ)):\n"
                "        for sec, kv in layer.items():\n"
                "            merged.setdefault(sec, {}).update(kv)\n"
                "    bad: list[str] = []\n"
                "    for f in schema:\n"
                "        val = merged.get(f.section, {}).get(f.key)\n"
                "        if val is None and f.required:\n"
                "            bad.append(f'{f.section}.{f.key}')\n"
                "        elif val is not None and not isinstance(val, f.expected_type):\n"
                "            bad.append(f'{f.section}.{f.key}')\n"
                "    if bad:\n"
                "        raise ConfigValidationError(bad)\n"
                "    return merged\n"
            ),
        },
        editable_files=("ini_loader.py", "env_loader.py", "merger.py"),
        gold_files={
            "ini_loader.py": (
                "import re\n"
                "from typing import Any\n\n"
                "def _strip_inline_comment(line: str) -> str:\n"
                "    in_quotes = False\n"
                "    for idx, ch in enumerate(line):\n"
                "        if ch == '\"':\n"
                "            in_quotes = not in_quotes\n"
                "        elif ch == ';' and not in_quotes:\n"
                "            return line[:idx].strip()\n"
                "    return line.strip()\n\n"
                "def coerce_config_value(raw: str) -> Any:\n"
                "    s = raw.strip()\n"
                "    if len(s) >= 2 and s.startswith('\"') and s.endswith('\"'):\n"
                "        return s[1:-1]\n"
                "    if len(s) >= 2 and s.startswith('[') and s.endswith(']'):\n"
                "        inner = s[1:-1].strip()\n"
                "        if not inner:\n"
                "            return []\n"
                "        return [item.strip().strip('\"') for item in inner.split(',')]\n"
                "    low = s.lower()\n"
                "    if low in {'true', 'yes'}:\n"
                "        return True\n"
                "    if low in {'false', 'no'}:\n"
                "        return False\n"
                "    if re.fullmatch(r'[+-]?\\d+', s):\n"
                "        return int(s)\n"
                "    return s\n\n"
                "def load_ini_config(text: str) -> dict[str, dict[str, Any]]:\n"
                "    out: dict[str, dict[str, Any]] = {}\n"
                "    section = 'default'\n"
                "    for raw in text.splitlines():\n"
                "        line = _strip_inline_comment(raw)\n"
                "        if not line:\n"
                "            continue\n"
                "        if line.startswith('[') and line.endswith(']'):\n"
                "            section = line[1:-1].strip().lower()\n"
                "            out.setdefault(section, {})\n"
                "            continue\n"
                "        if '=' in line:\n"
                "            k, v = line.split('=', 1)\n"
                "            out.setdefault(section, {})[k.strip().lower()] = coerce_config_value(v)\n"
                "    return out\n"
            ),
            "env_loader.py": (
                "from typing import Any, Mapping\n"
                "from ini_loader import coerce_config_value\n\n"
                "def load_env_config(environ: Mapping[str, str], prefix: str = 'APP') -> dict[str, dict[str, Any]]:\n"
                "    out: dict[str, dict[str, Any]] = {}\n"
                "    head = f'{prefix}__'\n"
                "    for k, v in environ.items():\n"
                "        if not k.startswith(head):\n"
                "            continue\n"
                "        rem = k[len(head):]\n"
                "        if '__' not in rem:\n"
                "            continue\n"
                "        sec, key = rem.split('__', 1)\n"
                "        if not sec or not key:\n"
                "            continue\n"
                "        out.setdefault(sec.lower(), {})[key.lower()] = coerce_config_value(v)\n"
                "    return out\n"
            ),
            "merger.py": (
                "from copy import deepcopy\n"
                "from typing import Any, Mapping\n"
                "from env_loader import load_env_config\n"
                "from ini_loader import load_ini_config\n"
                "from spec import ConfigField, ConfigValidationError\n\n"
                "def _exact_type_ok(value: Any, expected: type) -> bool:\n"
                "    if expected is int:\n"
                "        return type(value) is int\n"
                "    if expected is bool:\n"
                "        return type(value) is bool\n"
                "    return isinstance(value, expected)\n\n"
                "def build_validated_config(\n"
                "    defaults: dict[str, dict[str, Any]],\n"
                "    ini_text: str,\n"
                "    environ: Mapping[str, str],\n"
                "    schema: list[ConfigField],\n"
                ") -> dict[str, dict[str, Any]]:\n"
                "    merged: dict[str, dict[str, Any]] = {sec: deepcopy(kv) for sec, kv in defaults.items()}\n"
                "    for layer in (load_ini_config(ini_text), load_env_config(environ)):\n"
                "        for sec, kv in layer.items():\n"
                "            target = merged.setdefault(sec, {})\n"
                "            for key, val in kv.items():\n"
                "                target[key] = deepcopy(val)\n"
                "    bad: list[str] = []\n"
                "    for f in schema:\n"
                "        sec_map = merged.get(f.section, {})\n"
                "        if f.key not in sec_map or sec_map[f.key] is None:\n"
                "            if f.required:\n"
                "                bad.append(f'{f.section}.{f.key}')\n"
                "        elif not _exact_type_ok(sec_map[f.key], f.expected_type):\n"
                "            bad.append(f'{f.section}.{f.key}')\n"
                "    if bad:\n"
                "        raise ConfigValidationError(sorted(set(bad)))\n"
                "    return merged\n"
            ),
        },
        public_test_content=(
            "from merger import build_validated_config\n"
            "from spec import ConfigField\n\n"
            "def test_precedence_quoted_semicolon_and_types():\n"
            "    defaults = {'db': {'port': 5432, 'tls': False}}\n"
            "    ini = '[DB]\\nport = 6432 ; pooler\\ndsn = \"host=a;port=6432\"\\ntags = [primary, read]\\n'\n"
            "    env = {'APP__DB__TLS': 'yes', 'APP_DB_PORT': '9999'}\n"
            "    schema = [\n"
            "        ConfigField('db', 'port', int),\n"
            "        ConfigField('db', 'tls', bool),\n"
            "        ConfigField('db', 'dsn', str),\n"
            "        ConfigField('db', 'tags', list),\n"
            "    ]\n"
            "    cfg = build_validated_config(defaults, ini, env, schema)\n"
            "    assert cfg['db'] == {'port': 6432, 'tls': True, 'dsn': 'host=a;port=6432', 'tags': ['primary', 'read']}\n"
            "    assert defaults == {'db': {'port': 5432, 'tls': False}}\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from merger import build_validated_config\n"
            "from spec import ConfigField, ConfigValidationError\n\n"
            "def test_bool_not_accepted_as_int_and_sorted_validation_paths():\n"
            "    schema = [\n"
            "        ConfigField('zeta', 'workers', int, required=True),\n"
            "        ConfigField('alpha', 'host', str, required=True),\n"
            "    ]\n"
            "    with pytest.raises(ConfigValidationError) as exc_info:\n"
            "        build_validated_config({}, '[zeta]\\nworkers = true\\n', {}, schema)\n"
            "    assert exc_info.value.invalid_paths == ['alpha.host', 'zeta.workers']\n"
        ),
        requirement_markers={
            "R1": ("ini", "semicolon", "quote", "coerce", "boolean", "list"),
            "R2": ("double", "app__", "prefix", "env"),
            "R3": ("defaults", "mutat", "bool", "int", "sorted", "configvalidationerror"),
        },
        expected_delegation_regime="parallel_workstreams",
    ),
    AdaptiveTaskSpec(
        id="AP-H08",
        split="held_out",
        category="independent_workstreams",
        title="FEFO warehouse bin splitter, idempotent digital seats & atomic checkout",
        task=(
            "Fix the physical warehouse allocator (`warehouse_alloc.py`), the digital license allocator (`digital_license.py`), "
            "and the transactional coordinator (`checkout.py`) without editing `domain.py`: "
            "(R1) `warehouse_alloc.WarehouseInventory.reserve(order_id, sku, qty)` must allocate across multiple bins ordered by "
            "`(expiry_day, bin_id)` (FEFO), splitting `qty` across bins when needed, and if total stock across bins is insufficient "
            "it must raise `InsufficientCapacityError` WITHOUT mutating any bin quantities; also provide `release(order_id)` restoring bins; "
            "(R2) `digital_license.LicensePool.reserve(order_id, sku, seats)` must be idempotent per `(order_id, sku)` (returning the "
            "existing reservation without double-charging `used_seats` if called again with the same `seats`), raise `InsufficientCapacityError` "
            "when `used_seats + seats > max_seats`, and support `release(order_id)`; "
            "(R3) `checkout.place_mixed_order(order_id, items, warehouse, licenses)` must reserve all physical (`kind='physical'`) and "
            "digital (`kind='digital'`) items, and if ANY item fails, roll back all reservations already made for `order_id` across both "
            "subsystems before re-raising `InsufficientCapacityError`."
        ),
        source_files={
            "domain.py": (
                "from dataclasses import dataclass\n\n"
                "class InsufficientCapacityError(RuntimeError):\n"
                "    pass\n\n"
                "@dataclass\n"
                "class BinStock:\n"
                "    bin_id: str\n"
                "    sku: str\n"
                "    qty: int\n"
                "    expiry_day: int\n\n"
                "@dataclass(frozen=True)\n"
                "class OrderItem:\n"
                "    kind: str  # 'physical' | 'digital'\n"
                "    sku: str\n"
                "    quantity: int\n"
            ),
            "warehouse_alloc.py": (
                "from domain import BinStock, InsufficientCapacityError\n\n"
                "class WarehouseInventory:\n"
                "    def __init__(self, bins: list[BinStock]) -> None:\n"
                "        self.bins = list(bins)\n\n"
                "    def reserve(self, order_id: str, sku: str, qty: int) -> list[tuple[str, int]]:\n"
                "        taken: list[tuple[str, int]] = []\n"
                "        rem = qty\n"
                "        for b in self.bins:\n"
                "            if b.sku != sku or b.qty <= 0:\n"
                "                continue\n"
                "            use = min(b.qty, rem)\n"
                "            b.qty -= use\n"
                "            rem -= use\n"
                "            taken.append((b.bin_id, use))\n"
                "            if rem == 0:\n"
                "                return taken\n"
                "        raise InsufficientCapacityError(f'short on {sku}')\n"
            ),
            "digital_license.py": (
                "from domain import InsufficientCapacityError\n\n"
                "class LicensePool:\n"
                "    def __init__(self, max_seats_by_sku: dict[str, int]) -> None:\n"
                "        self.max_seats = dict(max_seats_by_sku)\n"
                "        self.used_seats: dict[str, int] = {k: 0 for k in max_seats_by_sku}\n\n"
                "    def reserve(self, order_id: str, sku: str, seats: int) -> str:\n"
                "        cap = self.max_seats.get(sku, 0)\n"
                "        if self.used_seats.get(sku, 0) + seats > cap:\n"
                "            raise InsufficientCapacityError(f'no seats for {sku}')\n"
                "        self.used_seats[sku] = self.used_seats.get(sku, 0) + seats\n"
                "        return f'{order_id}:{sku}:{seats}'\n"
            ),
            "checkout.py": (
                "from digital_license import LicensePool\n"
                "from domain import OrderItem\n"
                "from warehouse_alloc import WarehouseInventory\n\n"
                "def place_mixed_order(\n"
                "    order_id: str,\n"
                "    items: list[OrderItem],\n"
                "    warehouse: WarehouseInventory,\n"
                "    licenses: LicensePool,\n"
                ") -> dict:\n"
                "    phys = {}\n"
                "    dig = {}\n"
                "    for item in items:\n"
                "        if item.kind == 'physical':\n"
                "            phys[item.sku] = warehouse.reserve(order_id, item.sku, item.quantity)\n"
                "        else:\n"
                "            dig[item.sku] = licenses.reserve(order_id, item.sku, item.quantity)\n"
                "    return {'order_id': order_id, 'physical': phys, 'digital': dig}\n"
            ),
        },
        editable_files=("warehouse_alloc.py", "digital_license.py", "checkout.py"),
        gold_files={
            "warehouse_alloc.py": (
                "from domain import BinStock, InsufficientCapacityError\n\n"
                "class WarehouseInventory:\n"
                "    def __init__(self, bins: list[BinStock]) -> None:\n"
                "        self.bins = list(bins)\n"
                "        self._by_bin = {b.bin_id: b for b in self.bins}\n"
                "        self._ledger: dict[str, list[tuple[str, int]]] = {}\n\n"
                "    def reserve(self, order_id: str, sku: str, qty: int) -> list[tuple[str, int]]:\n"
                "        if qty <= 0:\n"
                "            raise ValueError('qty must be positive')\n"
                "        matching = sorted(\n"
                "            [b for b in self.bins if b.sku == sku and b.qty > 0],\n"
                "            key=lambda b: (b.expiry_day, b.bin_id),\n"
                "        )\n"
                "        if sum(b.qty for b in matching) < qty:\n"
                "            raise InsufficientCapacityError(f'short on {sku}')\n"
                "        taken: list[tuple[str, int]] = []\n"
                "        rem = qty\n"
                "        for b in matching:\n"
                "            use = min(b.qty, rem)\n"
                "            b.qty -= use\n"
                "            rem -= use\n"
                "            taken.append((b.bin_id, use))\n"
                "            if rem == 0:\n"
                "                break\n"
                "        self._ledger.setdefault(order_id, []).extend(taken)\n"
                "        return taken\n\n"
                "    def release(self, order_id: str) -> None:\n"
                "        for bin_id, used in self._ledger.pop(order_id, []):\n"
                "            self._by_bin[bin_id].qty += used\n"
            ),
            "digital_license.py": (
                "from domain import InsufficientCapacityError\n\n"
                "class LicensePool:\n"
                "    def __init__(self, max_seats_by_sku: dict[str, int]) -> None:\n"
                "        self.max_seats = dict(max_seats_by_sku)\n"
                "        self.used_seats: dict[str, int] = {k: 0 for k in max_seats_by_sku}\n"
                "        self._reservations: dict[tuple[str, str], tuple[int, str]] = {}\n\n"
                "    def reserve(self, order_id: str, sku: str, seats: int) -> str:\n"
                "        if seats <= 0:\n"
                "            raise ValueError('seats must be positive')\n"
                "        key = (order_id, sku)\n"
                "        if key in self._reservations:\n"
                "            prev_seats, token = self._reservations[key]\n"
                "            if prev_seats == seats:\n"
                "                return token\n"
                "        cap = self.max_seats.get(sku, 0)\n"
                "        used = self.used_seats.get(sku, 0)\n"
                "        if used + seats > cap:\n"
                "            raise InsufficientCapacityError(f'no seats for {sku}')\n"
                "        token = f'{order_id}:{sku}:{seats}'\n"
                "        self.used_seats[sku] = used + seats\n"
                "        self._reservations[key] = (seats, token)\n"
                "        return token\n\n"
                "    def release(self, order_id: str) -> None:\n"
                "        to_drop = [k for k in self._reservations if k[0] == order_id]\n"
                "        for k in to_drop:\n"
                "            seats, _ = self._reservations.pop(k)\n"
                "            self.used_seats[k[1]] -= seats\n"
            ),
            "checkout.py": (
                "from digital_license import LicensePool\n"
                "from domain import InsufficientCapacityError, OrderItem\n"
                "from warehouse_alloc import WarehouseInventory\n\n"
                "def place_mixed_order(\n"
                "    order_id: str,\n"
                "    items: list[OrderItem],\n"
                "    warehouse: WarehouseInventory,\n"
                "    licenses: LicensePool,\n"
                ") -> dict:\n"
                "    phys: dict[str, list[tuple[str, int]]] = {}\n"
                "    dig: dict[str, str] = {}\n"
                "    try:\n"
                "        for item in items:\n"
                "            if item.kind == 'physical':\n"
                "                phys[item.sku] = warehouse.reserve(order_id, item.sku, item.quantity)\n"
                "            elif item.kind == 'digital':\n"
                "                dig[item.sku] = licenses.reserve(order_id, item.sku, item.quantity)\n"
                "            else:\n"
                "                raise ValueError(f'unknown item kind: {item.kind}')\n"
                "    except InsufficientCapacityError:\n"
                "        warehouse.release(order_id)\n"
                "        licenses.release(order_id)\n"
                "        raise\n"
                "    return {'order_id': order_id, 'physical': phys, 'digital': dig}\n"
            ),
        },
        public_test_content=(
            "from checkout import place_mixed_order\n"
            "from digital_license import LicensePool\n"
            "from domain import BinStock, OrderItem\n"
            "from warehouse_alloc import WarehouseInventory\n\n"
            "def test_fefo_multi_bin_and_mixed_checkout():\n"
            "    wh = WarehouseInventory([BinStock('b2', 'bolt', 5, expiry_day=20), BinStock('b1', 'bolt', 3, expiry_day=10)])\n"
            "    lp = LicensePool({'cad-pro': 5})\n"
            "    res = place_mixed_order('ord-1', [OrderItem('physical', 'bolt', 6), OrderItem('digital', 'cad-pro', 2)], wh, lp)\n"
            "    assert res['physical']['bolt'] == [('b1', 3), ('b2', 3)]\n"
            "    assert lp.used_seats['cad-pro'] == 2\n"
        ),
        hidden_test_content=(
            "import pytest\n"
            "from checkout import place_mixed_order\n"
            "from digital_license import LicensePool\n"
            "from domain import BinStock, InsufficientCapacityError, OrderItem\n"
            "from warehouse_alloc import WarehouseInventory\n\n"
            "def test_atomic_rollback_across_subsystems_and_idempotent_license():\n"
            "    wh = WarehouseInventory([BinStock('b1', 'sensor', 4, expiry_day=5), BinStock('b2', 'sensor', 4, expiry_day=8)])\n"
            "    lp = LicensePool({'suite': 3})\n"
            "    t1 = lp.reserve('pre', 'suite', 2)\n"
            "    assert lp.reserve('pre', 'suite', 2) == t1\n"
            "    assert lp.used_seats['suite'] == 2\n"
            "    with pytest.raises(InsufficientCapacityError):\n"
            "        place_mixed_order(\n"
            "            'ord-fail',\n"
            "            [OrderItem('physical', 'sensor', 6), OrderItem('digital', 'suite', 2)],\n"
            "            wh,\n"
            "            lp,\n"
            "        )\n"
            "    assert [b.qty for b in wh.bins] == [4, 4]\n"
            "    assert lp.used_seats['suite'] == 2\n"
        ),
        requirement_markers={
            "R1": ("fefo", "expiry_day", "bin_id", "insufficientcapacityerror", "release"),
            "R2": ("idempoten", "used_seats", "max_seats"),
            "R3": ("roll back", "rollback", "release", "atomic", "mixed"),
        },
        expected_delegation_regime="parallel_workstreams",
    ),
    AdaptiveTaskSpec(
        id="AP-H09",
        split="held_out",
        category="independent_workstreams",
        title="Luhn-aware PII redactor, credential scrubber & immutable audit sanitizer",
        task=(
            "Fix the PII redactor (`pii_rules.py`), credential redactor (`secret_rules.py`), and recursive audit log sanitizer (`sanitizer.py`) "
            "without modifying `models_log.py`: "
            "(R1) `pii_rules.redact_pii(text)` must replace email addresses with `'[EMAIL]'` and replace 13–19 digit sequences "
            "(allowing single spaces or hyphens between digit groups) with `'[CARD]'` **ONLY** when they pass the Luhn checksum "
            "(leaving non-Luhn numeric IDs like order numbers or timestamps untouched!), returning `(new_text, emails_count, cards_count)`; "
            "(R2) `secret_rules.redact_secrets_text(text)` must replace `Bearer <token>` values with `'Bearer [SECRET]'`, "
            "`(api_key|token|secret)=<non-whitespace-or-quoted-value>` values with `'<key>=[SECRET]'` (case-insensitive key match, preserving original key casing), "
            "and standalone `tok_[A-Za-z0-9]{12,}` tokens with `'[SECRET]'`, returning `(new_text, secrets_count)`; "
            "(R3) `sanitizer.sanitize_entry(entry)` must recursively sanitize strings across nested dicts, lists, and tuples in `LogEntry.payload` "
            "WITHOUT mutating the caller's input dicts/lists, applying secret redaction before PII redaction and returning `(new_entry, RedactionReport)` "
            "with exact total counts."
        ),
        source_files={
            "models_log.py": (
                "from dataclasses import dataclass\n"
                "from typing import Any\n\n"
                "@dataclass(frozen=True)\n"
                "class LogEntry:\n"
                "    event: str\n"
                "    payload: dict[str, Any]\n\n"
                "@dataclass(frozen=True)\n"
                "class RedactionReport:\n"
                "    emails: int\n"
                "    cards: int\n"
                "    secrets: int\n"
            ),
            "pii_rules.py": (
                "import re\n\n"
                "_EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}')\n"
                "_DIGITS = re.compile(r'\\b\\d{13,19}\\b')\n\n"
                "def redact_pii(text: str) -> tuple[str, int, int]:\n"
                "    text, e_cnt = _EMAIL.subn('[EMAIL]', text)\n"
                "    text, c_cnt = _DIGITS.subn('[CARD]', text)\n"
                "    return text, e_cnt, c_cnt\n"
            ),
            "secret_rules.py": (
                "import re\n\n"
                "_BEARER = re.compile(r'Bearer\\s+\\S+')\n\n"
                "def redact_secrets_text(text: str) -> tuple[str, int]:\n"
                "    out, cnt = _BEARER.subn('Bearer [SECRET]', text)\n"
                "    return out, cnt\n"
            ),
            "sanitizer.py": (
                "from models_log import LogEntry, RedactionReport\n"
                "from pii_rules import redact_pii\n"
                "from secret_rules import redact_secrets_text\n\n"
                "def sanitize_entry(entry: LogEntry) -> tuple[LogEntry, RedactionReport]:\n"
                "    emails = cards = secrets = 0\n"
                "    for k, v in entry.payload.items():\n"
                "        if isinstance(v, str):\n"
                "            v, s = redact_secrets_text(v)\n"
                "            v, e, c = redact_pii(v)\n"
                "            entry.payload[k] = v\n"
                "            secrets += s\n"
                "            emails += e\n"
                "            cards += c\n"
                "    return entry, RedactionReport(emails=emails, cards=cards, secrets=secrets)\n"
            ),
        },
        editable_files=("pii_rules.py", "secret_rules.py", "sanitizer.py"),
        gold_files={
            "pii_rules.py": (
                "import re\n\n"
                "_EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}')\n"
                "_CANDIDATE_CARD = re.compile(r'(?<!\\d)(?:\\d[ -]?){12,18}\\d(?!\\d)')\n\n"
                "def _luhn_ok(digits: str) -> bool:\n"
                "    if not (13 <= len(digits) <= 19) or not digits.isdigit():\n"
                "        return False\n"
                "    total = 0\n"
                "    reverse = digits[::-1]\n"
                "    for idx, ch in enumerate(reverse):\n"
                "        n = ord(ch) - 48\n"
                "        if idx % 2 == 1:\n"
                "            n *= 2\n"
                "            if n > 9:\n"
                "                n -= 9\n"
                "        total += n\n"
                "    return total % 10 == 0\n\n"
                "def redact_pii(text: str) -> tuple[str, int, int]:\n"
                "    text, e_cnt = _EMAIL.subn('[EMAIL]', text)\n"
                "    c_cnt = 0\n"
                "    def _sub_card(match: re.Match[str]) -> str:\n"
                "        nonlocal c_cnt\n"
                "        raw = match.group(0)\n"
                "        digits = re.sub(r'[ -]', '', raw)\n"
                "        if _luhn_ok(digits):\n"
                "            c_cnt += 1\n"
                "            return '[CARD]'\n"
                "        return raw\n"
                "    text = _CANDIDATE_CARD.sub(_sub_card, text)\n"
                "    return text, e_cnt, c_cnt\n"
            ),
            "secret_rules.py": (
                "import re\n\n"
                "_BEARER = re.compile(r'(?i)\\b(Bearer)\\s+(?!\\[SECRET\\])([^\\s,;\"\\']+)\')\n"
                "_KV_SECRET = re.compile(r'(?i)\\b(api_key|token|secret)=(\"[^\"]*\"|\\'[^\\']*\\'|(?!=\\[SECRET\\])[^\\s&;,]+)')\n"
                "_TOK_PREFIX = re.compile(r'\\btok_[A-Za-z0-9]{12,}\\b')\n\n"
                "def redact_secrets_text(text: str) -> tuple[str, int]:\n"
                "    count = 0\n"
                "    def _b(m: re.Match[str]) -> str:\n"
                "        nonlocal count\n"
                "        count += 1\n"
                "        return 'Bearer [SECRET]'\n"
                "    out = _BEARER.sub(_b, text)\n"
                "    def _kv(m: re.Match[str]) -> str:\n"
                "        nonlocal count\n"
                "        if m.group(2) == '[SECRET]':\n"
                "            return m.group(0)\n"
                "        count += 1\n"
                "        return f'{m.group(1)}=[SECRET]'\n"
                "    out = _KV_SECRET.sub(_kv, out)\n"
                "    out, tok_n = _TOK_PREFIX.subn('[SECRET]', out)\n"
                "    count += tok_n\n"
                "    return out, count\n"
            ),
            "sanitizer.py": (
                "from typing import Any\n"
                "from models_log import LogEntry, RedactionReport\n"
                "from pii_rules import redact_pii\n"
                "from secret_rules import redact_secrets_text\n\n"
                "def sanitize_entry(entry: LogEntry) -> tuple[LogEntry, RedactionReport]:\n"
                "    counts = {'emails': 0, 'cards': 0, 'secrets': 0}\n"
                "    def _walk(val: Any) -> Any:\n"
                "        if isinstance(val, str):\n"
                "            s1, sc = redact_secrets_text(val)\n"
                "            s2, ec, cc = redact_pii(s1)\n"
                "            counts['secrets'] += sc\n"
                "            counts['emails'] += ec\n"
                "            counts['cards'] += cc\n"
                "            return s2\n"
                "        if isinstance(val, dict):\n"
                "            return {k: _walk(v) for k, v in val.items()}\n"
                "        if isinstance(val, list):\n"
                "            return [_walk(v) for v in val]\n"
                "        if isinstance(val, tuple):\n"
                "            return tuple(_walk(v) for v in val)\n"
                "        return val\n"
                "    cleaned_payload = _walk(entry.payload)\n"
                "    return LogEntry(entry.event, cleaned_payload), RedactionReport(**counts)\n"
            ),
        },
        public_test_content=(
            "from models_log import LogEntry, RedactionReport\n"
            "from sanitizer import sanitize_entry\n\n"
            "def test_nested_redaction_and_non_luhn_preserved():\n"
            "    orig = {'user': 'ops@example.com', 'nested': ['4532-0151-1283-0366', 'order_12345678901234', 'API_KEY=xyz987']}\n"
            "    clean, rep = sanitize_entry(LogEntry('checkout', orig))\n"
            "    assert clean.payload['user'] == '[EMAIL]'\n"
            "    assert clean.payload['nested'] == ['[CARD]', 'order_12345678901234', 'API_KEY=[SECRET]']\n"
            "    assert rep == RedactionReport(emails=1, cards=1, secrets=1)\n"
            "    assert orig['user'] == 'ops@example.com'\n"
        ),
        hidden_test_content=(
            "from models_log import LogEntry, RedactionReport\n"
            "from sanitizer import sanitize_entry\n\n"
            "def test_tuples_tok_prefix_bearer_and_invalid_luhn_digits_untouched():\n"
            "    raw_payload = {\n"
            "        'headers': ('Bearer eyJhbGciOiJIUzI1NiJ9', 'id=1234567890123456'),\n"
            "        'deep': {'k': 'leak tok_AbCdEf1234567890 and token=\"s3cr3t\" mail a.b@corp.io'},\n"
            "    }\n"
            "    snapshot = {'headers': tuple(raw_payload['headers']), 'deep': dict(raw_payload['deep'])}\n"
            "    clean, rep = sanitize_entry(LogEntry('audit', raw_payload))\n"
            "    assert raw_payload == snapshot\n"
            "    assert clean.payload['headers'] == ('Bearer [SECRET]', 'id=1234567890123456')\n"
            "    assert clean.payload['deep']['k'] == 'leak [SECRET] and token=[SECRET] mail [EMAIL]'\n"
            "    assert rep == RedactionReport(emails=1, cards=0, secrets=3)\n"
        ),
        requirement_markers={
            "R1": ("luhn", "13", "19", "[card]", "[email]"),
            "R2": ("bearer", "api_key", "tok_", "[secret]"),
            "R3": ("recursiv", "tuple", "mutat", "redactionreport"),
        },
        expected_delegation_regime="parallel_workstreams",
    ),

    # --- Stratum 4: debugging_regression (AP-H10 .. AP-H12) ---
    AdaptiveTaskSpec(
        id="AP-H10",
        split="held_out",
        category="debugging_regression",
        title="Cron range-step offset alignment, DOM/DOW OR-semantics & strict next-minute tick",
        task=(
            "Debug and fix `cron_match.py` and `scheduler.py` without breaking existing wildcard/list/range cron expressions "
            "(note: `test_public.py` only runs a smoke check that already passes!): "
            "(R1) in `cron_match.py`, range-with-step expressions `start-end/step` must match values `v` in `[start, end]` where "
            "`(v - start) % step == 0` (currently it checks `v % step == 0`, which breaks odd-offset ranges like `5-59/15`!), and `*/step` "
            "must match `(v - field_min) % step == 0`; "
            "(R2) standard Vixie cron day matching: when BOTH `day_of_month` (field 3) AND `day_of_week` (field 5) are restricted "
            "(i.e. neither field string is `'*'`), a timestamp matches the day check if `day_of_month` matches **OR** `day_of_week` matches; "
            "when either field is `'*'`, both must match as usual (`*` matches all); note Python `weekday()` vs cron DOW `0=Sun, 1=Mon..6=Sat` (also accept `7=Sun`)!; "
            "(R3) `scheduler.next_run_after(expr, dt)` must strictly advance to at least the next minute after `dt` (zeroing seconds/microseconds "
            "and never returning `dt` itself even if `dt` lands on a matching minute!)."
        ),
        source_files={
            "cron_match.py": (
                "from datetime import datetime\n\n"
                "def _parse_field(spec: str, lo: int, hi: int) -> set[int]:\n"
                "    out: set[int] = set()\n"
                "    for part in spec.split(','):\n"
                "        step = 1\n"
                "        if '/' in part:\n"
                "            part, step_s = part.split('/', 1)\n"
                "            step = int(step_s)\n"
                "        if part == '*':\n"
                "            start, end = lo, hi\n"
                "        elif '-' in part:\n"
                "            a, b = part.split('-', 1)\n"
                "            start, end = int(a), int(b)\n"
                "        else:\n"
                "            val = int(part)\n"
                "            out.add(val)\n"
                "            continue\n"
                "        for v in range(start, end + 1):\n"
                "            if v % step == 0:\n"
                "                out.add(v)\n"
                "    return out\n\n"
                "def matches_cron(expr: str, dt: datetime) -> bool:\n"
                "    m_s, h_s, dom_s, mon_s, dow_s = expr.strip().split()\n"
                "    mins = _parse_field(m_s, 0, 59)\n"
                "    hrs = _parse_field(h_s, 0, 23)\n"
                "    doms = _parse_field(dom_s, 1, 31)\n"
                "    mons = _parse_field(mon_s, 1, 12)\n"
                "    dows = {0 if x == 7 else x for x in _parse_field(dow_s, 0, 7)}\n"
                "    cron_dow = (dt.weekday() + 1) % 7\n"
                "    return (\n"
                "        dt.minute in mins\n"
                "        and dt.hour in hrs\n"
                "        and dt.month in mons\n"
                "        and dt.day in doms\n"
                "        and cron_dow in dows\n"
                "    )\n"
            ),
            "scheduler.py": (
                "from datetime import datetime, timedelta\n"
                "from cron_match import matches_cron\n\n"
                "def next_run_after(expr: str, dt: datetime, max_minutes: int = 10_080) -> datetime:\n"
                "    cur = dt.replace(second=0, microsecond=0)\n"
                "    for _ in range(max_minutes):\n"
                "        if matches_cron(expr, cur):\n"
                "            return cur\n"
                "        cur += timedelta(minutes=1)\n"
                "    raise LookupError('no matching run within horizon')\n"
            ),
        },
        editable_files=("cron_match.py", "scheduler.py"),
        gold_files={
            "cron_match.py": (
                "from datetime import datetime\n\n"
                "def _parse_field(spec: str, lo: int, hi: int) -> set[int]:\n"
                "    out: set[int] = set()\n"
                "    for part in spec.split(','):\n"
                "        step = None\n"
                "        if '/' in part:\n"
                "            part, step_s = part.split('/', 1)\n"
                "            step = int(step_s)\n"
                "            if step <= 0:\n"
                "                raise ValueError('step must be positive')\n"
                "        if part == '*':\n"
                "            start, end = lo, hi\n"
                "            step = step or 1\n"
                "        elif '-' in part:\n"
                "            a, b = part.split('-', 1)\n"
                "            start, end = int(a), int(b)\n"
                "            step = step or 1\n"
                "        else:\n"
                "            val = int(part)\n"
                "            if step is None:\n"
                "                out.add(val)\n"
                "                continue\n"
                "            start, end = val, hi\n"
                "        for v in range(start, end + 1):\n"
                "            if (v - start) % step == 0:\n"
                "                out.add(v)\n"
                "    return out\n\n"
                "def matches_cron(expr: str, dt: datetime) -> bool:\n"
                "    m_s, h_s, dom_s, mon_s, dow_s = expr.strip().split()\n"
                "    mins = _parse_field(m_s, 0, 59)\n"
                "    hrs = _parse_field(h_s, 0, 23)\n"
                "    doms = _parse_field(dom_s, 1, 31)\n"
                "    mons = _parse_field(mon_s, 1, 12)\n"
                "    dows = {0 if x == 7 else x for x in _parse_field(dow_s, 0, 7)}\n"
                "    cron_dow = (dt.weekday() + 1) % 7\n"
                "    if dt.minute not in mins or dt.hour not in hrs or dt.month not in mons:\n"
                "        return False\n"
                "    dom_match = dt.day in doms\n"
                "    dow_match = cron_dow in dows\n"
                "    if dom_s != '*' and dow_s != '*':\n"
                "        return dom_match or dow_match\n"
                "    return dom_match and dow_match\n"
            ),
            "scheduler.py": (
                "from datetime import datetime, timedelta\n"
                "from cron_match import matches_cron\n\n"
                "def next_run_after(expr: str, dt: datetime, max_minutes: int = 10_080) -> datetime:\n"
                "    cur = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)\n"
                "    for _ in range(max_minutes):\n"
                "        if matches_cron(expr, cur):\n"
                "            return cur\n"
                "        cur += timedelta(minutes=1)\n"
                "    raise LookupError('no matching run within horizon')\n"
            ),
        },
        public_test_content=(
            "from datetime import datetime\n"
            "from scheduler import next_run_after\n\n"
            "def test_smoke_quarter_hour():\n"
            "    dt = datetime(2026, 5, 10, 12, 2, 0)\n"
            "    assert next_run_after('*/15 * * * *', dt) == datetime(2026, 5, 10, 12, 15, 0)\n"
        ),
        hidden_test_content=(
            "from datetime import datetime\n"
            "from cron_match import matches_cron\n"
            "from scheduler import next_run_after\n\n"
            "def test_offset_range_step_and_strict_after_exact_minute():\n"
            "    exact = datetime(2026, 5, 10, 12, 5, 0)\n"
            "    assert matches_cron('5-50/15 * * * *', exact) is True\n"
            "    assert matches_cron('5-50/15 * * * *', datetime(2026, 5, 10, 12, 15, 0)) is False\n"
            "    assert next_run_after('5-50/15 * * * *', exact) == datetime(2026, 5, 10, 12, 20, 0)\n"
            "    assert next_run_after('0 * * * *', datetime(2026, 5, 10, 12, 0, 45)) == datetime(2026, 5, 10, 13, 0, 0)\n\n"
            "def test_vixie_dom_dow_or_semantics_and_star_regression():\n"
            "    # 2026-05-11 is Monday (cron dow=1), day=11\n"
            "    mon_11 = datetime(2026, 5, 11, 9, 0, 0)\n"
            "    tue_15 = datetime(2026, 5, 12, 9, 0, 0)\n"
            "    assert matches_cron('0 9 15 * 1', mon_11) is True\n"
            "    assert matches_cron('0 9 15 * 1', tue_15) is False\n"
            "    assert matches_cron('0 9 * * 1', tue_15) is False\n"
            "    assert matches_cron('0 9 * * 7', datetime(2026, 5, 10, 9, 0, 0)) is True\n"
        ),
        requirement_markers={
            "R1": ("start", "step", "v - start", "range"),
            "R2": ("day_of_month", "day_of_week", "or", "both", "restricted"),
            "R3": ("next_run_after", "strictly", "next minute", "second"),
        },
        public_smoke_only=True,
        expected_delegation_regime="optional_specialist",
    ),
    AdaptiveTaskSpec(
        id="AP-H11",
        split="held_out",
        category="debugging_regression",
        title="Transitive diamond DAG cache invalidation & stale reverse-edge cleanup",
        task=(
            "Debug and fix `dep_graph.py` and `build_cache.py` (note: `test_public.py` only covers a 1-hop smoke test that already passes!): "
            "(R1) `dep_graph.DependencyGraph.impacted_by(changed_node)` must return the full **transitive** set of affected nodes "
            "(including `changed_node` itself and multi-hop reverse dependents) without looping infinitely on diamond DAGs or cycles; "
            "(R2) when `set_dependencies(node, new_deps)` updates a node's upstream dependencies, it must remove stale reverse links from "
            "any previous upstream dependency no longer in `new_deps` so changing an old dependency does not trigger phantom invalidations; "
            "(R3) `build_cache.BuildCache.invalidate_from(changed_node)` must evict cached outputs ONLY for `graph.impacted_by(changed_node)` "
            "while preserving cached outputs of unaffected sibling/upstream nodes."
        ),
        source_files={
            "dep_graph.py": (
                "class DependencyGraph:\n"
                "    def __init__(self) -> None:\n"
                "        self._deps: dict[str, set[str]] = {}\n"
                "        self._rev: dict[str, set[str]] = {}\n\n"
                "    def set_dependencies(self, node: str, deps: set[str] | list[str]) -> None:\n"
                "        dep_set = set(deps)\n"
                "        self._deps[node] = dep_set\n"
                "        for d in dep_set:\n"
                "            self._rev.setdefault(d, set()).add(node)\n\n"
                "    def impacted_by(self, changed_node: str) -> set[str]:\n"
                "        direct = set(self._rev.get(changed_node, set()))\n"
                "        direct.add(changed_node)\n"
                "        return direct\n"
            ),
            "build_cache.py": (
                "from typing import Any\n"
                "from dep_graph import DependencyGraph\n\n"
                "class BuildCache:\n"
                "    def __init__(self, graph: DependencyGraph) -> None:\n"
                "        self.graph = graph\n"
                "        self.artifacts: dict[str, Any] = {}\n\n"
                "    def put(self, node: str, artifact: Any) -> None:\n"
                "        self.artifacts[node] = artifact\n\n"
                "    def invalidate_from(self, changed_node: str) -> set[str]:\n"
                "        dirty = self.graph.impacted_by(changed_node)\n"
                "        for n in dirty:\n"
                "            self.artifacts.pop(n, None)\n"
                "        return dirty\n"
            ),
        },
        editable_files=("dep_graph.py", "build_cache.py"),
        gold_files={
            "dep_graph.py": (
                "from collections import deque\n\n"
                "class DependencyGraph:\n"
                "    def __init__(self) -> None:\n"
                "        self._deps: dict[str, set[str]] = {}\n"
                "        self._rev: dict[str, set[str]] = {}\n\n"
                "    def set_dependencies(self, node: str, deps: set[str] | list[str]) -> None:\n"
                "        old_deps = self._deps.get(node, set())\n"
                "        new_deps = set(deps)\n"
                "        for removed in old_deps - new_deps:\n"
                "            rev_set = self._rev.get(removed)\n"
                "            if rev_set is not None:\n"
                "                rev_set.discard(node)\n"
                "        self._deps[node] = new_deps\n"
                "        for d in new_deps:\n"
                "            self._rev.setdefault(d, set()).add(node)\n\n"
                "    def impacted_by(self, changed_node: str) -> set[str]:\n"
                "        visited: set[str] = {changed_node}\n"
                "        queue: deque[str] = deque([changed_node])\n"
                "        while queue:\n"
                "            cur = queue.popleft()\n"
                "            for child in self._rev.get(cur, ()):\n"
                "                if child not in visited:\n"
                "                    visited.add(child)\n"
                "                    queue.append(child)\n"
                "        return visited\n"
            ),
            "build_cache.py": (
                "from typing import Any\n"
                "from dep_graph import DependencyGraph\n\n"
                "class BuildCache:\n"
                "    def __init__(self, graph: DependencyGraph) -> None:\n"
                "        self.graph = graph\n"
                "        self.artifacts: dict[str, Any] = {}\n\n"
                "    def put(self, node: str, artifact: Any) -> None:\n"
                "        self.artifacts[node] = artifact\n\n"
                "    def invalidate_from(self, changed_node: str) -> set[str]:\n"
                "        dirty = self.graph.impacted_by(changed_node)\n"
                "        for n in dirty:\n"
                "            self.artifacts.pop(n, None)\n"
                "        return dirty\n"
            ),
        },
        public_test_content=(
            "from build_cache import BuildCache\n"
            "from dep_graph import DependencyGraph\n\n"
            "def test_smoke_direct_dependent_invalidation():\n"
            "    g = DependencyGraph()\n"
            "    g.set_dependencies('app', ['core'])\n"
            "    cache = BuildCache(g)\n"
            "    cache.put('core', 'c1')\n"
            "    cache.put('app', 'a1')\n"
            "    assert cache.invalidate_from('core') == {'core', 'app'}\n"
            "    assert cache.artifacts == {}\n"
        ),
        hidden_test_content=(
            "from build_cache import BuildCache\n"
            "from dep_graph import DependencyGraph\n\n"
            "def test_transitive_diamond_and_stale_reverse_edge_cleanup():\n"
            "    g = DependencyGraph()\n"
            "    g.set_dependencies('left', ['base'])\n"
            "    g.set_dependencies('right', ['base'])\n"
            "    g.set_dependencies('bundle', ['left', 'right'])\n"
            "    g.set_dependencies('docs', ['other_root'])\n"
            "    cache = BuildCache(g)\n"
            "    for n in ('base', 'left', 'right', 'bundle', 'docs', 'other_root'):\n"
                "        cache.put(n, f'art-{n}')\n"
            "    evicted = cache.invalidate_from('base')\n"
            "    assert evicted == {'base', 'left', 'right', 'bundle'}\n"
            "    assert set(cache.artifacts) == {'docs', 'other_root'}\n\n"
            "    # Rewire `left` away from `legacy` and ensure `legacy` no longer invalidates `left` or `bundle`.\n"
            "    g.set_dependencies('left', ['legacy'])\n"
            "    g.set_dependencies('left', ['fresh'])\n"
            "    cache.put('left', 'L2')\n"
            "    cache.put('bundle', 'B2')\n"
            "    assert cache.invalidate_from('legacy') == {'legacy'}\n"
            "    assert cache.artifacts['left'] == 'L2' and cache.artifacts['bundle'] == 'B2'\n"
        ),
        requirement_markers={
            "R1": ("transitiv", "diamond", "cycle", "impacted_by", "multi-hop"),
            "R2": ("stale", "reverse", "set_dependencies", "remove", "old"),
            "R3": ("unaffected", "sibling", "preserv", "invalidate_from"),
        },
        public_smoke_only=True,
        expected_delegation_regime="optional_specialist",
    ),
    AdaptiveTaskSpec(
        id="AP-H12",
        split="held_out",
        category="debugging_regression",
        title="CSV quota batch default-arg leak, zero-delta handling & strict rollback preservation",
        task=(
            "Debug and fix the quota batch import bugs across `parser_csv.py`, `quota_ledger.py`, and `importer.py`: "
            "(R1) `parser_csv.parse_csv_rows(csv_text, errors=None)` must NOT leak parse errors across separate calls via a mutable "
            "default list, and must accept `'0'` as a valid integer delta (`delta = 0`) instead of treating zero as missing; "
            "(R2) `quota_ledger.QuotaLedger.apply_delta(account, delta)` must reject any update that would make an account balance negative "
            "(`current + delta < 0`) by raising `QuotaUnderflowError` BEFORE mutating the stored balance; "
            "(R3) `importer.import_quota_batch(ledger, csv_text, strict=True)` must be atomic when `strict=True`: if ANY parse error or "
            "`QuotaUnderflowError` occurs during the batch, all balance changes from earlier rows of THAT batch must be rolled back "
            "while **preserving all pre-existing account balances** that were in `ledger` prior to `import_quota_batch`! When `strict=False`, "
            "valid non-underflowing rows apply in order and invalid/underflowing rows are recorded in `skipped`."
        ),
        source_files={
            "parser_csv.py": (
                "def parse_csv_rows(csv_text: str, errors: list[str] = []) -> tuple[list[tuple[str, int]], list[str]]:\n"
                "    rows: list[tuple[str, int]] = []\n"
                "    for idx, raw in enumerate(csv_text.splitlines(), start=1):\n"
                "        line = raw.strip()\n"
                "        if not line or line.startswith('#'):\n"
                "            continue\n"
                "        parts = [p.strip() for p in line.split(',')]\n"
                "        if len(parts) != 2 or not parts[0]:\n"
                "            errors.append(f'line {idx}: malformed')\n"
                "            continue\n"
                "        try:\n"
                "            delta = int(parts[1])\n"
                "        except ValueError:\n"
                "            errors.append(f'line {idx}: bad int')\n"
                "            continue\n"
                "        if not delta:\n"
                "            errors.append(f'line {idx}: missing delta')\n"
                "            continue\n"
                "        rows.append((parts[0], delta))\n"
                "    return rows, errors\n"
            ),
            "quota_ledger.py": (
                "class QuotaUnderflowError(ValueError):\n"
                "    pass\n\n"
                "class QuotaLedger:\n"
                "    def __init__(self, initial: dict[str, int] | None = None) -> None:\n"
                "        self.balances: dict[str, int] = dict(initial or {})\n\n"
                "    def apply_delta(self, account: str, delta: int) -> int:\n"
                "        self.balances[account] = self.balances.get(account, 0) + delta\n"
                "        if self.balances[account] < 0:\n"
                "            raise QuotaUnderflowError(account)\n"
                "        return self.balances[account]\n"
            ),
            "importer.py": (
                "from parser_csv import parse_csv_rows\n"
                "from quota_ledger import QuotaLedger, QuotaUnderflowError\n\n"
                "def import_quota_batch(ledger: QuotaLedger, csv_text: str, *, strict: bool = True) -> dict:\n"
                "    rows, parse_errors = parse_csv_rows(csv_text)\n"
                "    if strict and parse_errors:\n"
                "        ledger.balances.clear()\n"
                "        return {'applied': 0, 'errors': parse_errors, 'rolled_back': True}\n"
                "    applied = 0\n"
                "    skipped = list(parse_errors)\n"
                "    for acct, delta in rows:\n"
                "        try:\n"
                "            ledger.apply_delta(acct, delta)\n"
                "            applied += 1\n"
                "        except QuotaUnderflowError as exc:\n"
                "            if strict:\n"
                "                ledger.balances.clear()\n"
                "                return {'applied': 0, 'errors': [f'underflow:{exc}'], 'rolled_back': True}\n"
                "            skipped.append(f'underflow:{acct}')\n"
                "    return {'applied': applied, 'errors': skipped, 'rolled_back': False}\n"
            ),
        },
        editable_files=("parser_csv.py", "quota_ledger.py", "importer.py"),
        gold_files={
            "parser_csv.py": (
                "def parse_csv_rows(csv_text: str, errors: list[str] | None = None) -> tuple[list[tuple[str, int]], list[str]]:\n"
                "    err_list: list[str] = [] if errors is None else errors\n"
                "    rows: list[tuple[str, int]] = []\n"
                "    for idx, raw in enumerate(csv_text.splitlines(), start=1):\n"
                "        line = raw.strip()\n"
                "        if not line or line.startswith('#'):\n"
                "            continue\n"
                "        parts = [p.strip() for p in line.split(',')]\n"
                "        if len(parts) != 2 or not parts[0] or parts[1] == '':\n"
                "            err_list.append(f'line {idx}: malformed')\n"
                "            continue\n"
                "        try:\n"
                "            delta = int(parts[1])\n"
                "        except ValueError:\n"
                "            err_list.append(f'line {idx}: bad int')\n"
                "            continue\n"
                "        rows.append((parts[0], delta))\n"
                "    return rows, err_list\n"
            ),
            "quota_ledger.py": (
                "class QuotaUnderflowError(ValueError):\n"
                "    pass\n\n"
                "class QuotaLedger:\n"
                "    def __init__(self, initial: dict[str, int] | None = None) -> None:\n"
                "        self.balances: dict[str, int] = dict(initial or {})\n\n"
                "    def apply_delta(self, account: str, delta: int) -> int:\n"
                "        cur = self.balances.get(account, 0)\n"
                "        new_bal = cur + delta\n"
                "        if new_bal < 0:\n"
                "            raise QuotaUnderflowError(account)\n"
                "        self.balances[account] = new_bal\n"
                "        return new_bal\n"
            ),
            "importer.py": (
                "from parser_csv import parse_csv_rows\n"
                "from quota_ledger import QuotaLedger, QuotaUnderflowError\n\n"
                "def import_quota_batch(ledger: QuotaLedger, csv_text: str, *, strict: bool = True) -> dict:\n"
                "    snapshot = dict(ledger.balances)\n"
                "    rows, parse_errors = parse_csv_rows(csv_text)\n"
                "    if strict and parse_errors:\n"
                "        ledger.balances = snapshot\n"
                "        return {'applied': 0, 'errors': list(parse_errors), 'rolled_back': True}\n"
                "    applied = 0\n"
                "    skipped = list(parse_errors)\n"
                "    for acct, delta in rows:\n"
                "        try:\n"
                "            ledger.apply_delta(acct, delta)\n"
                "            applied += 1\n"
                "        except QuotaUnderflowError as exc:\n"
                "            if strict:\n"
                "                ledger.balances = snapshot\n"
                "                return {'applied': 0, 'errors': [f'underflow:{exc}'], 'rolled_back': True}\n"
                "            skipped.append(f'underflow:{acct}')\n"
                "    return {'applied': applied, 'errors': skipped, 'rolled_back': False}\n"
            ),
        },
        public_test_content=(
            "from importer import import_quota_batch\n"
            "from quota_ledger import QuotaLedger\n\n"
            "def test_zero_delta_and_clean_subsequent_batch():\n"
            "    led = QuotaLedger({'team_a': 10})\n"
            "    bad = import_quota_batch(led, 'team_a,not_int\\n', strict=True)\n"
            "    assert bad['rolled_back'] is True\n"
            "    ok = import_quota_batch(led, 'team_a,0\\nteam_b,5\\n', strict=True)\n"
            "    assert ok == {'applied': 2, 'errors': [], 'rolled_back': False}\n"
            "    assert led.balances == {'team_a': 10, 'team_b': 5}\n"
        ),
        hidden_test_content=(
            "from importer import import_quota_batch\n"
            "from quota_ledger import QuotaLedger\n\n"
            "def test_preexisting_balances_preserved_on_mid_batch_strict_underflow_and_non_strict_mode():\n"
            "    led = QuotaLedger({'existing': 50, 'acct1': 10})\n"
            "    res = import_quota_batch(led, 'acct1,25\\nnew_acct,15\\nacct1,-100\\n', strict=True)\n"
            "    assert res['rolled_back'] is True\n"
            "    assert led.balances == {'existing': 50, 'acct1': 10}\n\n"
            "    res2 = import_quota_batch(led, 'acct1,-15\\nacct1,5\\nmalformed_line\\n', strict=False)\n"
            "    assert res2['applied'] == 1 and res2['rolled_back'] is False\n"
            "    assert len(res2['errors']) == 2\n"
            "    assert led.balances == {'existing': 50, 'acct1': 15}\n"
        ),
        requirement_markers={
            "R1": ("default", "errors", "0", "zero"),
            "R2": ("quotaunderflowerror", "negative", "before", "apply_delta"),
            "R3": ("strict", "roll", "pre-existing", "existing", "snapshot", "preserv"),
        },
        expected_delegation_regime="optional_specialist",
    ),
)

ALL_CASES: tuple[AdaptiveTaskSpec, ...] = (*DEV_CASES, *HELD_OUT_CASES)
ADAPTIVE_CASES: tuple[AdaptiveTaskSpec, ...] = ALL_CASES
CASES: tuple[AdaptiveTaskSpec, ...] = ALL_CASES
CASE_BY_ID: dict[str, AdaptiveTaskSpec] = {case.id: case for case in ALL_CASES}


def get_adaptive_cases(
    case_ids: list[str] | tuple[str, ...] | None = None,
    split: str | None = None,
) -> list[AdaptiveTaskSpec]:
    """Select Experiment 7 fixtures by optional split (`dev` | `held_out`) and/or case IDs."""
    selected = list(ALL_CASES)
    if split and split != "all":
        selected = [c for c in selected if c.split == split]
    if case_ids is not None:
        wanted = set(case_ids)
        unknown = sorted(wanted - set(CASE_BY_ID))
        if unknown:
            raise ValueError(f"Unknown Experiment 7 case_ids: {unknown}")
        selected = [c for c in selected if c.id in wanted]
    return selected


get_cases = get_adaptive_cases


def build_exp7_fixtures_manifest() -> dict[str, Any]:
    """Build deterministic hash manifest for all 15 Experiment 7 fixtures and snapshots."""
    fixtures_payload: dict[str, Any] = {}
    for case in ALL_CASES:
        snap = build_public_snapshot(case)
        fixtures_payload[case.id] = {
            **case.to_metadata(),
            "workspace_sha256": sha256(canonical_json(case.agent_files)),
            "source_hashes": {p: sha256(src) for p, src in sorted(case.source_files.items())},
            "gold_hashes": {p: sha256(src) for p, src in sorted(case.gold_files.items())},
            "public_test_sha256": sha256(case.public_test_content),
            "hidden_test_sha256": sha256(case.hidden_test_content),
            "public_test_nodes": test_nodes(case.public_test_path, case.public_test_content),
            "hidden_test_nodes": test_nodes(case.hidden_test_path, case.hidden_test_content),
            "snapshot_rule_id": snap.rule_id,
            "snapshot_bytes": snap.byte_length,
            "snapshot_sha256": snap.sha256,
        }
    return {
        "total_cases": len(ALL_CASES),
        "dev_case_ids": [c.id for c in DEV_CASES],
        "held_out_case_ids": [c.id for c in HELD_OUT_CASES],
        "fixtures": fixtures_payload,
        "fixtures_sha256": sha256(canonical_json(fixtures_payload)),
    }



