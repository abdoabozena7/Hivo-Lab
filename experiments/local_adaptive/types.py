"""Shared Experiment 8 contracts: paths, role configs, task fixtures, plans, worker sessions and evaluations.

Every module in this package builds against these types. Planner and worker identities are separate
`RoleConfig` objects all the way down to the wire request; nothing here talks to a model.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

EXPERIMENT_ID = "local_adaptive_exp8"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = PROJECT_ROOT / "results" / "local_adaptive"
DB_PATH = RESULTS_DIR / "exp8.db"
RAW_DIR = RESULTS_DIR / "raw"
# Evaluated workspaces live outside the checkout so local agents can never reach fixtures or hidden tests.
SANDBOX_ROOT = PROJECT_ROOT.parent / "_hivo_exp8_sandbox"

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

ROLE_PLANNER = "planner"
ROLE_REPLANNER = "replanner"
ROLE_CLARIFIER = "clarifier"
ROLE_WORKER = "worker"
ROLE_CHECK_WRITER = "check_writer"  # writes executable checks for one assignment (same local model as the planner)
ROLE_DECIDER = "decider"  # works out the value a failing worker-written test should expect (decider.py)
ROLE_REQUEST_TESTER = "request_tester"  # writes tests from the request alone (request_tests.py)
ROLE_DIAGNOSER = "diagnoser"  # names the faulty line behind a failing given test, in words (diagnosis.py)
ROLES = (ROLE_PLANNER, ROLE_REPLANNER, ROLE_CLARIFIER, ROLE_WORKER, ROLE_CHECK_WRITER, ROLE_DECIDER,
         ROLE_REQUEST_TESTER, ROLE_DIAGNOSER)

SPLIT_DEV = "dev"
SPLIT_HELDOUT = "heldout"
CATEGORY_DECOMPOSABLE = "decomposable"
CATEGORY_DEBUGGING = "debugging"
CATEGORY_CONTROL = "control"
CATEGORIES = (CATEGORY_DECOMPOSABLE, CATEGORY_DEBUGGING, CATEGORY_CONTROL)

ARM_ADAPTIVE = "adaptive"  # local GPT-OSS plan -> host dispatch to worker sessions
ARM_DIRECT = "direct"  # one worker session receives the original request alone
ARM_GENERIC_TEAM = "generic_team"  # fixed generic team instructions, no planner
ARM_FORCED_TEAM = "forced_team"  # diagnostic: planner is required to produce >= N assignments (labelled forced)
ARM_PLAN_REPLAY = "plan_replay"  # a saved plan replayed with a different worker (diagnostic, never pooled)
ARM_FREE_DELEGATION = "free_delegation"  # one worker receives the whole plan and may delegate on its own
ARMS = (ARM_ADAPTIVE, ARM_DIRECT, ARM_GENERIC_TEAM, ARM_FORCED_TEAM, ARM_PLAN_REPLAY, ARM_FREE_DELEGATION)


class HostedInferenceForbidden(RuntimeError):
    """Raised when any model request targets a non-loopback endpoint."""


def sha256_text(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def assert_local_url(base_url: str) -> str:
    """Return the normalized base URL, refusing anything that is not a loopback HTTP endpoint."""
    parsed = urlparse(base_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in LOCAL_HOSTS:
        raise HostedInferenceForbidden(f"Experiment 8 permits local inference only; refused endpoint {base_url!r}")
    return base_url.rstrip("/")


def assert_local_model(model: str) -> str:
    """Refuse Ollama cloud tags, which are served through the loopback API but run remotely."""
    tag = model.lower()
    if "cloud" in tag.split(":", 1)[-1] or tag.endswith("-cloud") or ":cloud" in tag:
        raise HostedInferenceForbidden(f"Experiment 8 permits local weights only; refused cloud model tag {model!r}")
    return model


@dataclass(frozen=True)
class SamplingConfig:
    """Sampling options. `None` means the option is omitted so the runtime or Modelfile default applies."""

    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    min_p: float | None = None
    repeat_penalty: float | None = None
    seed: int | None = None

    def options(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}


@dataclass(frozen=True)
class RoleConfig:
    """Complete identity and request settings for one model role; serialized into every request record."""

    role: str
    model: str
    base_url: str = DEFAULT_OLLAMA_URL
    # gpt-oss accepts "low" | "medium" | "high"; Qwen3.5 accepts True/False; Qwen2.5-Coder has no thinking control (None).
    think: str | bool | None = None
    num_ctx: int = 8192
    num_predict: int = 4096
    sampling: SamplingConfig = field(default_factory=SamplingConfig)
    # Load-affecting placement options passed to Ollama (e.g. {"num_gpu": 10, "use_mmap": True}); {} = runtime auto.
    placement: dict[str, Any] = field(default_factory=dict)
    # A call is declared stalled when the stream produces nothing for this long (healthy long generations continue).
    stall_timeout_s: float = 600.0
    # Absolute safety ceiling for one call; None lets the transport derive it from num_predict and a floor rate.
    hard_ceiling_s: float | None = None
    keep_alive: str | int = "60m"
    label: str = ""

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"Unknown role {self.role!r}")
        assert_local_url(self.base_url)
        assert_local_model(self.model)
        if self.num_predict <= 0 or self.num_ctx <= 0:
            raise ValueError("num_ctx and num_predict must be positive")

    def ollama_options(self) -> dict[str, Any]:
        """Options sent on the wire; only explicitly configured values are included."""
        return {**self.placement, **self.sampling.options(), "num_ctx": self.num_ctx, "num_predict": self.num_predict}

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["ollama_options"] = self.ollama_options()
        return data

    @staticmethod
    def from_dict(data: dict[str, Any]) -> "RoleConfig":
        payload = {k: v for k, v in data.items() if k != "ollama_options"}
        payload["sampling"] = SamplingConfig(**(payload.get("sampling") or {}))
        return RoleConfig(**payload)


@dataclass(frozen=True)
class TaskFixture:
    """A small repository task. Only `request`, `files` and public tests ever reach a model or workspace."""

    id: str
    split: str
    category: str
    title: str
    request: str
    # Baseline repository, including public tests. Paths are POSIX-style and relative.
    files: dict[str, str]
    public_test_paths: tuple[str, ...]
    # Additional files that must stay byte-identical (public tests are always protected too).
    protected_paths: tuple[str, ...] = ()
    # Sealed acceptance tests; never written into a worker workspace or prompt.
    hidden_tests: dict[str, str] = field(default_factory=dict)
    # Reference solution: full replacement contents for changed or new files.
    reference_files: dict[str, str] = field(default_factory=dict)
    # Analysis-only metadata (never shown to models): independent components and the shared contract.
    component_files: tuple[str, ...] = ()
    integration_files: tuple[str, ...] = ()
    notes: str = ""

    def __post_init__(self) -> None:
        if self.split not in (SPLIT_DEV, SPLIT_HELDOUT):
            raise ValueError(f"Unknown split {self.split!r}")
        if self.category not in CATEGORIES:
            raise ValueError(f"Unknown category {self.category!r}")
        for path in (*self.public_test_paths, *self.protected_paths):
            if path not in self.files:
                raise ValueError(f"{self.id}: protected/public path {path!r} missing from files")
        overlap = set(self.hidden_tests) & set(self.files)
        if overlap:
            raise ValueError(f"{self.id}: hidden tests must not appear in public files: {sorted(overlap)}")

    @property
    def all_protected(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.public_test_paths) | set(self.protected_paths)))

    def public_view(self) -> dict[str, Any]:
        """Everything a model-facing component may see about the task."""
        return {"id": self.id, "title": self.title, "request": self.request, "files": dict(self.files)}

    def fingerprint(self) -> str:
        return sha256_text(canonical_json(asdict(self)))


@dataclass
class Assignment:
    """One plan section that becomes one fresh worker session. `brief` is the planner's verbatim text."""

    index: int
    heading: str
    brief: str
    source_line: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ParsedPlan:
    plan_text: str
    plan_sha256: str
    assignments: list[Assignment]
    integration_order: str | None = None
    acceptance_checks: str | None = None
    other_sections: list[dict[str, Any]] = field(default_factory=list)
    # Execution order as a list of assignment indexes, with the method used to derive it.
    dispatch_order: list[int] = field(default_factory=list)
    dispatch_order_method: str = "plan_order"
    parse_method: str = "failed"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["assignment_count"] = len(self.assignments)
        return data


@dataclass
class WorkerSessionResult:
    """Observed outcome of one fresh worker session."""

    session_id: str
    assignment_index: int | None
    heading: str
    model: str
    model_digest: str | None
    status: str  # done | turns_exhausted | stagnated | stalled | model_error | protocol_failure | cancelled
    turns_used: int
    max_turns: int
    actions: list[dict[str, Any]] = field(default_factory=list)
    files_written: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    diffs: dict[str, str] = field(default_factory=dict)
    tests_run: int = 0
    last_test_result: dict[str, Any] | None = None
    handoff_note: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    wall_s: float = 0.0
    errors: list[str] = field(default_factory=list)
    system_prompt_version: str | None = None
    # Done-check "given": given tests that use only this worker's files and still failed when its DONE was accepted.
    unfinished_tests: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TestRunSummary:
    __test__ = False  # not a pytest test class

    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    collected: int = 0
    exit_code: int | None = None
    timed_out: bool = False
    failing_tests: list[str] = field(default_factory=list)
    output_excerpt: str = ""
    # Set when the host test runner itself could not start (e.g. pytest not importable): a tooling failure that
    # says nothing about the code under test.
    runner_error: str | None = None

    @property
    def all_passed(self) -> bool:
        return (self.exit_code == 0 and self.failed == 0 and self.errors == 0 and self.collected > 0
                and not self.timed_out and not self.runner_error)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["all_passed"] = self.all_passed
        return data


@dataclass
class SealedEvaluation:
    task_id: str
    passed: bool
    public: dict[str, Any]
    hidden: dict[str, Any]
    protected_ok: bool
    protected_violations: list[str] = field(default_factory=list)
    changed_files: list[str] = field(default_factory=list)
    created_files: list[str] = field(default_factory=list)
    deleted_files: list[str] = field(default_factory=list)
    syntax_errors: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
