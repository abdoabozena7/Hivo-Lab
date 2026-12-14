"""Case-scoped execution of admitted public organization graphs."""

from __future__ import annotations

from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher, unified_diff
from http.client import HTTPException
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from typing import Any, Callable
from urllib import error as urlerror, request as urlrequest

from core.models import ModelConfig, ModelResponse, _DeadlineTransport, _before_deadline, call_model
from core.runner import EventRecorder
from core.runtime import RuntimeRequestError, SEQUENTIAL_COORDINATOR
from core.tools import TOOL_SPECS, ToolResult, execute_tool, materialize_files, validate_tool_arguments
from experiments.qualification.cases import WorkspaceCase, canonical_json, sha256
from experiments.qualification.experiment import (
    Action, BudgetLedger, ModelFunction, ModelProfile, TokenCounter,
    _model_error, _native_tools, _relative_path, _tracked_file, decode_action, inspect_workspace, run_fixture_pytest,
)

from .cases import FinalOnlyToolCall, PlanningCase, decode_final_object
from .schema import (
    EDITING_ROLES, ORGANIZATION_TOOLS, ConditionalRule, OrganizationSpec, OrgNodeSpec, ValidationResult,
    validate_organization,
)

OPTIONAL_CALL_SECONDS = 20
RESTRUCTURE_MIN_TOKENS = 1800
RESTRUCTURE_MIN_SECONDS = 45
WORKER_TOKEN_CAP = 1024
DESIGNER_TOKEN_CAP = 1536
PLANNING_CALL_TIMEOUT_SECONDS = 150.0
PLANNING_TIMEOUT_HEADROOM_SECONDS = 60.0
_PLANNING_ROLES = {"designer", "planner"}
FINAL_ONLY_INSTRUCTION = "All workspace files are shown verbatim above; do not call workspace tools. Return ONLY one JSON object."
FINAL_ONLY_CORRECTION = "Workspace tools are disabled in this role; emit ONLY the JSON object."
OUT_OF_SCOPE_PATH = "<out_of_scope_path>"
WORKER_SYSTEM = (
    "Work only on the stated task and writable paths. Preserve existing interfaces and unrelated bytes. "
    "Use one action per turn. Copy exact verbatim anchors for edits. Never edit tests."
)
CALL_GRAMMAR = 'Use CALL <tool> <JSON object> for one tool action, or FINAL {"success":true} to finish after editing.'
NATIVE_GRAMMAR = "Send one declared function call at a time; when done, submit the requested JSON result."
ARTIFACT_INSTRUCTIONS = {
    "code_patch": 'Report completion with {"success":true}; only host-observed edits constitute a patch.',
    "hypothesis_matrix": (
        'Return {"hypotheses":[{"id":"h1","claim":"..."},{"id":"h2","claim":"..."}],'
        '"evidence":[{"path":"public file path","observation":"..."}],"confirmed":"h1"} '
        "with at least two competing hypotheses and at least one concrete public evidence reference. "
        "Use null for confirmed if the evidence does not distinguish them."
    ),
    "diagnostic_report": 'Return {"findings":["concrete observations from the public workspace"]}.',
    "interface_contract": 'Return {"contract":{"interface":"name","inputs":"...","outputs":"...","invariants":["..."]}}.',
    "review_verdict": (
        'Return {"approved":true,"issues":[],"target_files":[]} or a rejection with approved:false, '
        "concrete unmet public requirements in issues, and exact editable paths in target_files. "
        "A passing public smoke test alone is not enough."
    ),
}
_COST_FIELDS = {
    "input_tokens": "input_tokens", "output_tokens": "output_tokens", "reasoning_tokens": "reasoning_tokens",
    "latency_ms": "latency_ms", "load_ms": "load_duration_ms",
}
_LINE_PREFIX = re.compile(r"^\d+:[ \t]?")
_DISABLED_ACTION = re.compile(
    r"(?:^|[\n`])\s*CALL(?:\s|$)|\b(?:repo_browser\.\w+|apply_patch|container\.exec)\s*(?:[:(]|$)", re.I
)


def new_trace(arm: str, *, worker_model: str | None = None, designer_model: str | None = None,
              designer_effort: str | None = None) -> dict[str, Any]:
    return {
        "arm": arm, "designer_model": designer_model, "designer_reasoning_effort": designer_effort,
        "worker_model": worker_model, "initial_organization": None, "rejected_organizations": [],
        "final_organization": None, "executed_nodes": [], "conditional_decisions": [], "handoff_artifacts": [],
        "handoff_failures": [], "candidate_evaluations": [], "selected_candidate_id": None,
        "restructuring_events": [], "role_cost_breakdown": {}, "model_switches": [],
        "logical_parallel_branches": 0, "physical_execution_mode": "sequential", "chose_direct": False,
    }


def render_source(path: str, source: str, *, span: tuple[int, int] | None = None) -> str:
    suffix = f" ({path}:{span[0]}-{span[1]})" if span else ""
    if source and not source.endswith("\n"):
        suffix += " (no terminal newline)"
    # A longer fence also preserves source containing triple backticks verbatim.
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", source)), default=0))
    lang = "python" if path.endswith(".py") else "text"
    return f"### FILE: {path}{suffix}\n{fence}{lang}\n{source}" + ("" if source.endswith("\n") else "\n") + fence


def render_sources(files: dict[str, str]) -> str:
    return "\n\n".join(render_source(path, content) for path, content in sorted(files.items()))


def reserve_input_tokens(config: ModelConfig, messages: list[dict[str, Any]],
                         tools: list[dict[str, Any]] | None) -> int:
    raw = canonical_json(messages) + (canonical_json(tools) if tools else "")
    return len(raw.encode("utf-8")) // 3 + 96


def _bounded(value: str, maximum: int = 1000) -> str:
    raw = value.encode("utf-8")
    return value if len(raw) <= maximum else "[excerpt limited]\n" + raw[-maximum:].decode("utf-8", errors="ignore")


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" \t"))]


def _without_line_prefixes(value: str) -> str | None:
    lines = value.splitlines(keepends=True)
    if not any(_LINE_PREFIX.match(line) for line in lines):
        return None
    if any(line.strip() and not _LINE_PREFIX.match(line) for line in lines):
        return None
    return "".join(_LINE_PREFIX.sub("", line) for line in lines)


def _matches(source: str, needle: str) -> list[int]:
    first = source.find(needle) if needle else -1
    if first < 0:
        return []
    second = source.find(needle, first + 1)
    return [first] if second < 0 else [first, second]


def repair_edit_anchor(source: str, old: str, new: str) -> tuple[str, str] | None:
    """Conservatively recover only uniquely identified, uniformly shifted line blocks."""
    stripped = _without_line_prefixes(old)
    if stripped is not None:
        old = stripped
        clean_new = _without_line_prefixes(new)
        if clean_new is not None:
            new = clean_new
        if exact := _matches(source, old):
            return (old, new) if len(exact) == 1 else None
    wanted = old.splitlines(keepends=True)
    present = source.splitlines(keepends=True)
    if len(wanted) < 2 or not any(line.strip() for line in wanted):
        return None
    matches = []
    for offset in range(len(present) - len(wanted) + 1):
        window = present[offset:offset + len(wanted)]
        if not wanted[-1].endswith("\n"):
            window[-1] = window[-1].removesuffix("\n")
        if [line.lstrip(" \t") for line in wanted] != [line.lstrip(" \t") for line in window]:
            continue
        indents = [(_indent(a), _indent(b)) for a, b in zip(wanted, window) if a.strip()]
        given, actual = min(indents, key=lambda pair: len(pair[0]))
        if any(not a.startswith(given) or b != actual + a[len(given):] for a, b in indents):
            continue
        matches.append(("".join(window), given, actual))
        if len(matches) > 1:
            return None
    if not matches:
        return None
    anchor, given, actual = matches[0]
    replacement = new.splitlines(keepends=True)
    if any(line.strip() and not line.startswith(given) for line in replacement):
        return None
    return anchor, "".join(actual + line[len(given):] if line.strip() else line for line in replacement)


def _role_cost(calls: list[dict[str, Any]]) -> dict[str, Any]:
    total = {"calls": len(calls)}
    for metric, field_name in _COST_FIELDS.items():
        values = [call.get(field_name) for call in calls]
        total[metric] = sum(values) if values and all(value is not None for value in values) else None
    return total


class PinnedTransport:
    """Use the shared sequential lock without letting role changes re-plan placement."""

    def __init__(self) -> None:
        self.observation: dict[str, Any] = {}

    @staticmethod
    def _api(base: str, route: str, deadline: float, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Online deadline expired during runtime preparation")
        transport_deadline = time.perf_counter() + remaining
        url = f"{base.rstrip('/')}/api/{route}"
        request = urlrequest.Request(url, data=canonical_json(payload).encode("utf-8") if payload is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            opener = urlrequest.build_opener(_DeadlineTransport(transport_deadline))
            with opener.open(request, timeout=transport_deadline - _before_deadline(transport_deadline)) as response:
                body = response.read()
            _before_deadline(transport_deadline)
            parsed = json.loads(body)
        except urlerror.HTTPError as error:
            error.close()
            raise RuntimeRequestError(f"HTTP {error.code} during /api/{route}", status=error.code) from error
        except TimeoutError:
            raise
        except (OSError, HTTPException, ValueError) as error:
            if isinstance(getattr(error, "reason", None), TimeoutError):
                raise TimeoutError(f"Timed out during /api/{route}") from error
            raise RuntimeRequestError(f"Request to /api/{route} failed: {error}") from error
        if not isinstance(parsed, dict) or parsed.get("error"):
            error = parsed.get("error") if isinstance(parsed, dict) else "Non-object response"
            raise RuntimeRequestError(f"Request to /api/{route} failed: {error}")
        return parsed

    @classmethod
    def _resident(cls, config: ModelConfig, deadline: float) -> list[str]:
        return [
            str(name) for entry in (cls._api(config.base_url, "ps", deadline).get("models") or [])
            if isinstance(entry, dict) and (name := entry.get("name") or entry.get("model"))
        ]

    @classmethod
    def _place(cls, config: ModelConfig, deadline: float) -> dict[str, Any]:
        started = time.monotonic()
        wanted = {config.model, config.model if ":" in config.model else config.model + ":latest"}
        before = cls._resident(config, deadline)
        foreign = set(before) - wanted
        for model in sorted(foreign):
            cls._api(config.base_url, "chat", deadline, {"model": model, "keep_alive": 0})
        resident = before
        while foreign.intersection(resident):
            resident = cls._resident(config, deadline)
            if foreign.intersection(resident):
                time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        return {"resident_before": before, "resident_after_eviction": resident,
                "eviction_duration_ms": round((time.monotonic() - started) * 1000, 2) if foreign else 0.0}

    def warm(self, config: ModelConfig, seconds: float) -> dict[str, Any]:
        deadline = time.monotonic() + seconds
        lock = SEQUENTIAL_COORDINATOR._lock
        if seconds <= 0 or not lock.acquire(timeout=seconds):
            raise TimeoutError("Timed out waiting for the sequential runtime")
        try:
            placement = self._place(config, deadline)
            loaded = self._api(config.base_url, "chat", deadline, {
                "model": config.model, "messages": [], "stream": False,
                "options": {**(config.extra_options or {}), "num_ctx": config.num_ctx},
            })
            resident = self._resident(config, deadline)
            warm = config.model in resident or f"{config.model}:latest" in resident
            return {**placement, "resident_after": resident, "warm": warm,
                    "load_duration_ms": loaded["load_duration"] / 1e6 if "load_duration" in loaded else None}
        finally:
            lock.release()

    def __call__(self, config: ModelConfig, messages: list[dict[str, Any]], *,
                 tools: list[dict[str, Any]] | None = None) -> ModelResponse:
        self.observation = {}
        if config.provider != "ollama":
            return call_model(config, messages, tools=tools)
        deadline = time.monotonic() + config.timeout_seconds
        lock = SEQUENTIAL_COORDINATOR._lock
        if not lock.acquire(timeout=max(0.0, config.timeout_seconds)):
            return ModelResponse(False, config.provider, config.model, error="Sequential runtime busy", error_type="timeout")
        try:
            self.observation = self._place(config, deadline)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Online deadline expired before inference")
            response = call_model(replace(config, timeout_seconds=remaining), messages, tools=tools)
            evicted = set(self.observation["resident_before"]) - set(self.observation["resident_after_eviction"])
            if evicted and deadline - time.monotonic() > 0.1:
                try:
                    self.observation["resident_after"] = self._resident(config, min(deadline, time.monotonic() + 0.2))
                except (RuntimeRequestError, TimeoutError):
                    self.observation["resident_after"] = None
            return response
        except (RuntimeRequestError, TimeoutError) as exc:
            timed_out = isinstance(exc, TimeoutError) or time.monotonic() >= deadline or "timed out" in str(exc).lower()
            return ModelResponse(False, config.provider, config.model, error=str(exc),
                                 error_type="timeout" if timed_out else "runtime_error",
                                 http_status=getattr(exc, "status", None))
        finally:
            lock.release()


@dataclass
class _Terminal:
    trigger: str
    artifacts: dict[str, dict[str, Any]] = field(default_factory=dict)
    changes: dict[str, str] = field(default_factory=dict)
    before_hashes: dict[str, str] = field(default_factory=dict)
    evidence: dict[str, Any] = field(default_factory=dict)
    attempted: bool = True
    candidate_base: dict[str, str] | None = None
    candidate_patch: dict[str, str] | None = None


@dataclass
class _Graph:
    validation: ValidationResult
    outcomes: dict[str, _Terminal] = field(default_factory=dict)
    candidate_base: dict[str, dict[str, str]] = field(default_factory=dict)
    candidate_workspaces: dict[str, Path] = field(default_factory=dict)
    candidate_paths: dict[str, tuple[str, ...]] = field(default_factory=dict)
    failure: tuple[str, str | None, dict[str, Any]] | None = None


class OrganizationExecutor:
    """One ledger and public workspace for all planning, graph and recovery actions."""

    def __init__(
        self, case: WorkspaceCase | PlanningCase, workspace: Path | None, *, budget: BudgetLedger,
        profiles: dict[str, ModelProfile], recorder: EventRecorder, arm: str = "single_agent_v2",
        worker_profile_id: str = "worker", contexts: dict[str, int] | None = None,
        seed: int = 42, temperature: float = 0.0, api_key: str | None = None,
        model_fn: ModelFunction | None = None, input_token_counter: TokenCounter | None = None,
        allowed_tools: tuple[str, ...] = ORGANIZATION_TOOLS, monitor: Any = None,
    ) -> None:
        self.case, self.workspace, self.budget = case, workspace.resolve() if workspace is not None else None, budget
        self.profiles, self.recorder, self.monitor = profiles, recorder, monitor
        self.worker_profile_id = worker_profile_id
        self.contexts = contexts or {}
        self.seed, self.temperature, self.api_key = seed, temperature, api_key
        self.model_fn = model_fn if model_fn is not None else PinnedTransport()
        self.input_token_counter = input_token_counter or reserve_input_tokens
        self.exact_counter = input_token_counter is not None
        self.allowed_tools = tuple(allowed_tools)
        self.trace = new_trace(arm, worker_model=profiles[worker_profile_id].model)
        self.calls: list[dict[str, Any]] = []
        self.syntax_seen = False
        self.tool_outcomes: list[bool] = []
        self.claimed_success: bool | None = None
        self.missing_reason: str | None = None
        self.last_error: str | None = None
        self.corrections = 0
        self.repair_passes = 0
        self.last_model: str | None = None
        self.final_reply: dict[str, Any] | None = None
        self.online_checks: list[dict[str, Any]] = []
        self._public_cache: dict[str, dict[str, Any]] = {}
        self._observed_spent = 0
        self._input_reserve_adjustments: dict[tuple[str, bool], int] = {}
        self.root_event = recorder.emit("input", "Task and public workspace", data={
            "prompt": case.task, "files": sorted(case.agent_files), "editable_files": list(case.editable_files),
            "budget": budget.spec.to_dict(),
        })["event_id"]

    def snapshot(self) -> dict[str, Any]:
        return {**self.budget.snapshot(), "observed_tokens": self._observed_spent,
                "charged_tokens": self.budget.spent,
                "charged_unmeasured_tokens": self.budget.spent - self._observed_spent}

    def remaining(self) -> dict[str, int | None]:
        cap = self.budget.spec.tokens
        return {"tokens": max(0, cap - self.budget.spent) if cap is not None else None,
                "requests": max(0, self.budget.spec.max_requests - self.budget.requests)}

    def _config(self, profile: ModelProfile, effort: str | None) -> ModelConfig:
        context = 8192 if profile.model == "gpt-oss:20b" else self.contexts.get(profile.model, 4096)
        return replace(profile.config(api_key=self.api_key, num_ctx=context, seed=self.seed,
                                      temperature=self.temperature), reasoning_effort=effort,
                       extra_options=dict(profile.extra_options) or None)

    def _phase(self, phase: str) -> None:
        if self.monitor is not None:
            self.monitor.set_phase(phase)

    def prepare_residency(self, *, mixed: bool = False) -> None:
        key = "mixed_worker_preparation" if mixed else "worker_preparation"
        if not isinstance(self.model_fn, PinnedTransport):
            self.trace[key] = {"warm": None, "reason": "scripted_transport"}
            return
        profile = self.profiles[self.worker_profile_id]
        if profile.provider != "ollama":
            return
        start = time.monotonic()
        result: dict[str, Any] = {}
        self._phase("model_load")
        try:
            result = self.model_fn.warm(self._config(profile, profile.reasoning_effort), self.budget.time_left())
            if not result["warm"]:
                self.missing_reason = "runtime_incompatibility"
            else:
                self.last_model = profile.model
        except (RuntimeRequestError, TimeoutError) as exc:
            result["error"] = str(exc)
            observed = ModelResponse(False, profile.provider, profile.model, error=str(exc),
                                     error_type="timeout" if isinstance(exc, TimeoutError) or self.budget.time_left() <= 0 else None)
            self.missing_reason = _model_error(observed)
            if self.monitor is not None and self.missing_reason == "resource_exhaustion":
                self.monitor.mark_oom()
        result["duration_ms"] = round((time.monotonic() - start) * 1000, 2)
        self.trace[key] = result
        self.recorder.emit("validation", "Preload worker and confirm exclusive residency",
                           parent_event_id=self.root_event, ok=self.missing_reason is None, data=result)

    def _reserve(self, config: ModelConfig, messages: list[dict[str, Any]],
                 tools: list[dict[str, Any]] | None) -> int:
        estimate = self.input_token_counter(config, messages, tools)
        if type(estimate) is not int or estimate < 0:
            raise ValueError("Invalid input token counter")
        return estimate + self._input_reserve_adjustments.get((config.model, bool(tools)), 0)

    def _request(
        self, base: list[dict[str, Any]], history: list[list[dict[str, Any]]], *, profile: ModelProfile,
        effort: str | None, tools: list[dict[str, Any]] | None, role: str, parent: str, generation_cap: int,
        tokens_left: int | None = None, optional: bool = False, limit_planning_time: bool = False,
    ) -> tuple[ModelResponse | None, str]:
        self.recorder.check_cancelled()
        ledger, remaining = self.budget, self.remaining()
        if self.missing_reason:
            return None, parent
        if not remaining["requests"]:
            ledger.stop_reason = "request_limit"
            return None, parent
        if ledger.time_left() <= 0 or optional and ledger.time_left() < OPTIONAL_CALL_SECONDS:
            ledger.stop_reason = "optional_time_floor" if optional else "online_deadline"
            self.recorder.emit("validation", f"Skipped {role} request", parent_event_id=parent, agent_id=role,
                               outcome="skipped", data={"reason": ledger.stop_reason, "seconds_left": ledger.time_left()})
            return None, parent
        config = self._config(profile, effort)
        total_left = min(value for value in (remaining["tokens"], tokens_left, float("inf")) if value is not None)
        recent = list(history)
        omitted = []
        while True:
            messages = base + [msg for turn in recent for msg in turn]
            try:
                reserved = self._reserve(config, messages, tools)
            except ValueError:
                self.missing_reason = "runtime_incompatibility"
                ledger.stop_reason = "invalid_token_counter"
                return None, parent
            allowance = min((config.num_ctx or 4096) - reserved, total_left - reserved, generation_cap)
            if allowance > 0:
                break
            if len(recent) <= 1:
                ledger.stop_reason = "context_capacity" if reserved >= (config.num_ctx or 4096) else "token_limit"
                self.recorder.emit("validation", f"Skipped {role} request", parent_event_id=parent, agent_id=role,
                                   outcome="skipped", data={"reason": ledger.stop_reason, "reserved_input_tokens": reserved})
                return None, parent
            omitted.append(sha256(canonical_json(recent.pop(0))))
        seconds = ledger.time_left()
        if seconds <= 0 or optional and seconds < OPTIONAL_CALL_SECONDS:
            ledger.stop_reason = "optional_time_floor" if optional else "online_deadline"
            return None, parent
        timeout = min(seconds, PLANNING_CALL_TIMEOUT_SECONDS) if limit_planning_time else seconds
        config = replace(config, max_tokens=int(allowance), timeout_seconds=timeout)
        self._phase("inference")
        request = self.recorder.emit(
            "model_request", f"{role} request", parent_event_id=parent, agent_id=role, model_id=config.model,
            data={"role": role, "messages": [{key: value for key, value in message.items() if key != "thinking"}
                                            for message in messages], "tools": tools, "config": config.to_dict(),
                  "adapter": profile.adapter, "reserved_input_tokens": reserved,
                  "input_accounting": "exact_counter" if self.exact_counter else "bytes_per_3_plus_96",
                  "omitted_turn_hashes": omitted},
        )
        seconds = ledger.time_left()
        if seconds <= 0 or optional and seconds < OPTIONAL_CALL_SECONDS:
            ledger.stop_reason = "optional_time_floor" if optional else "online_deadline"
            return None, request["event_id"]
        config = replace(config, timeout_seconds=min(seconds, config.timeout_seconds))
        ledger.requests += 1
        start = time.monotonic()
        try:
            response = self.model_fn(config, messages, tools=tools)
        except (OSError, HTTPException) as exc:
            response = ModelResponse(False, config.provider, config.model, error=str(exc),
                                     error_type="timeout" if isinstance(exc, TimeoutError) else "connection_error")
        elapsed = time.monotonic() - start
        wall_ms = round(elapsed * 1000, 2)
        online_left = ledger.time_left()
        before_deadline = online_left > 0
        planning_timed_out = limit_planning_time and (
            response.error_type == "timeout" or elapsed >= config.timeout_seconds
        )
        local_planning_timeout = planning_timed_out and online_left >= PLANNING_TIMEOUT_HEADROOM_SECONDS
        record = {key: value for key, value in response.to_dict().items()
                  if key not in {"raw_request", "raw_response", "thinking_content"}}
        record.update(role=role, request_event_id=request["event_id"], artifact_digest=profile.artifact_digest,
                      reasoning_effort=effort, wall_duration_ms=wall_ms)
        if planning_timed_out:
            record.update(ok=False, error_type="timeout", error=response.error or "Planning call deadline exceeded.",
                          error_code="planning_timeout" if local_planning_timeout else "timeout",
                          online_seconds_remaining=online_left)
        self.calls.append(record)
        self.trace["role_cost_breakdown"][role] = _role_cost([call for call in self.calls if call["role"] == role])
        placement = self.model_fn.observation if isinstance(self.model_fn, PinnedTransport) else {}
        if self.last_model is not None and self.last_model != config.model:
            self.trace["model_switches"].append({
                "from_model": self.last_model, "to_model": config.model, "load_duration_ms": response.load_duration_ms,
                "duration_ms": wall_ms, **placement,
            })
        self.last_model = config.model
        event = self.recorder.emit(
            "model_response", f"{role} response", parent_event_id=request["event_id"], agent_id=role,
            model_id=config.model, ok=response.ok and before_deadline and not planning_timed_out,
            duration_ms=wall_ms, data=record,
        )
        measured_in = response.input_tokens if type(response.input_tokens) is int and response.input_tokens >= 0 else None
        measured_out = response.output_tokens if type(response.output_tokens) is int and response.output_tokens >= 0 else None
        known = measured_in is not None and measured_out is not None
        self._observed_spent += (measured_in or 0) + (measured_out or 0)
        ledger.spent += ((reserved if measured_in is None else measured_in)
                         + (config.max_tokens if measured_out is None else measured_out))
        ledger.usage_complete &= known
        if measured_in is not None and not self.exact_counter:
            key = (config.model, bool(tools))
            self._input_reserve_adjustments[key] = (
                self._input_reserve_adjustments.get(key, 0) + max(0, measured_in - reserved)
            )
        self.recorder.check_cancelled()
        protocol_error = bool(not response.ok and response.http_status == 500
                              and "error parsing tool call" in (response.error or "").lower())
        if not before_deadline:
            self.missing_reason = "timeout"
            ledger.stop_reason = "late_response"
        elif local_planning_timeout:
            ledger.stop_reason = "planning_timeout"
            return None, event["event_id"]
        elif planning_timed_out:
            self.missing_reason = "timeout"
            ledger.stop_reason = "model_error"
        elif not response.ok and not protocol_error:
            self.missing_reason = _model_error(response)
            if self.monitor is not None and self.missing_reason == "resource_exhaustion":
                self.monitor.mark_oom()
            ledger.stop_reason = "model_error"
        elif response.ok and (not known or self.exact_counter and measured_in != reserved
                              or measured_out > config.max_tokens or response.context_truncated is True):
            self.missing_reason = "runtime_incompatibility"
            ledger.stop_reason = "unverified_token_accounting"
        elif measured_in is not None and measured_in + config.max_tokens > (config.num_ctx or 4096):
            self.missing_reason = "runtime_incompatibility"
            ledger.stop_reason = "context_capacity"
        elif (ledger.spec.tokens is not None and ledger.spent > ledger.spec.tokens
              or tokens_left is not None and measured_in is not None and measured_out is not None
              and measured_in + measured_out > tokens_left):
            ledger.stop_reason = "token_limit"
            return None, event["event_id"]
        return (None if self.missing_reason else response), event["event_id"]

    def request_final(
        self, instruction: str, *, role: str, profile: ModelProfile, effort: str | None,
        files: dict[str, str] | None = None, parent: str | None = None, cap: int = DESIGNER_TOKEN_CAP,
        request_limit: int = 2, optional: bool = False, proposal_only: bool = False,
        tokens_left: int | None = None, required_fields: tuple[str, ...] = (),
    ) -> tuple[dict[str, Any] | None, str | None]:
        parent = parent or self.root_event
        sources = render_sources(self.case.agent_files if files is None else files)
        prompt = "\n\n".join((instruction, sources, FINAL_ONLY_INSTRUCTION))
        base = [{"role": "user", "content": prompt}]
        before = self.budget.spent
        error = None
        # Standalone qualification has its own one-proposal window (up to 240 seconds).
        execution_planning = role in _PLANNING_ROLES and not proposal_only
        if execution_planning:
            cap = min(cap, DESIGNER_TOKEN_CAP)
        for attempt in range(min(request_limit, 2)):
            remaining = self.remaining()["tokens"]
            maximum = min(cap, remaining // 2) if role == "designer" and execution_planning and remaining is not None else cap
            response, event = self._request(
                base, [], role=role, profile=profile, effort=effort, tools=None, parent=parent, generation_cap=maximum,
                optional=optional or attempt > 0, limit_planning_time=execution_planning,
                tokens_left=None if tokens_left is None else tokens_left - (self.budget.spent - before),
            )
            if response is None:
                if execution_planning and self.budget.stop_reason == "planning_timeout":
                    self.last_error = error = "planning_timeout"
                break
            protocol_error = (not response.ok or bool(response.tool_calls)
                              or bool(_DISABLED_ACTION.search(response.content.partition("{")[0])))
            try:
                if protocol_error:
                    raise ValueError("Workspace tools are disabled in this role.")
                obj, tolerated = decode_final_object(response.content)
                self.syntax_seen = True
                self.recorder.emit("validation", "Final-only JSON decoded", parent_event_id=event, agent_id=role,
                                   data={"decoder_tolerance": tolerated, "role": role,
                                         "stop_reason": response.stop_reason})
                return obj, None
            except (ValueError, RecursionError) as exc:
                protocol_error |= isinstance(exc, FinalOnlyToolCall)
                error = ("tool_syntax_failure" if protocol_error or role not in _PLANNING_ROLES
                         else "planning_truncated" if response.stop_reason == "length" else "invalid_json")
                self.last_error = error
                self.recorder.emit("validation", "Rejected final-only response", ok=False, parent_event_id=event,
                                   agent_id=role, data={"error_code": error, "error": str(exc),
                                                       "stop_reason": response.stop_reason,
                                                       "retryable": protocol_error, "required_fields": list(required_fields)})
                if not protocol_error:
                    break
                if attempt + 1 < request_limit:
                    self.corrections += 1
                    base = [{"role": "user", "content": prompt + "\n\n" + FINAL_ONLY_CORRECTION}]
        return None, error

    def _public_files(self, workspace: Path, scope: set[str]) -> dict[str, str]:
        files = {}
        for path in sorted(scope & self.case.agent_files.keys()):
            if not _tracked_file(workspace, path):
                raise ValueError(f"{path} is no longer a tracked, link-free public file.")
            files[path] = (workspace / path).read_bytes().decode("utf-8")
        return files

    def _public_check(self, workspace: Path, parent: str, *, optional: bool = True,
                      reuse: bool = True) -> dict[str, Any] | None:
        self.recorder.check_cancelled()
        case = self.case
        if not isinstance(case, WorkspaceCase) or not case.public_test_content:
            return None
        checks, _ = inspect_workspace(case, workspace)
        inventory_hash = checks["final_inventory"]["inventory_hash"]
        if reuse and inventory_hash in self._public_cache:
            return self._public_cache[inventory_hash]
        if self.budget.tools >= self.budget.spec.max_tools or self.budget.time_left() <= 0:
            return None
        if optional and self.budget.time_left() < OPTIONAL_CALL_SECONDS:
            return None
        self.budget.tools += 1
        self._phase("verification")
        start = time.monotonic()
        if not checks["untouched_files_ok"]:
            parsed = {"passed": False, "error_code": "scope_violation", "target": case.public_test_path, "output": ""}
        else:
            parsed = run_fixture_pytest(workspace, case, timeout=self.budget.time_left())
        result = {**parsed, "output": _bounded(parsed.get("output") or ""), "inventory_hash": inventory_hash}
        self.online_checks.append(result)
        self.recorder.emit("testing", "Host public test", parent_event_id=parent, ok=result.get("passed") is True,
                           duration_ms=round((time.monotonic() - start) * 1000, 2), data=result)
        if not result.get("error_code") and result.get("collection_ok"):
            self._public_cache[inventory_hash] = result
        self.recorder.check_cancelled()
        return result

    def _apply_edit(self, workspace: Path, path: str, args: dict[str, Any]) -> ToolResult:
        name = "edit_file"
        before = (workspace / path).read_bytes()
        old, new = (args[key].replace("\r\n", "\n") for key in ("old_text", "new_text"))
        if not old or old == new:
            return ToolResult(False, name, error="Supply a nonempty anchor and a different replacement.",
                              error_code="invalid_edit", evidence={"path": path})
        source = before.decode("utf-8").replace("\r\n", "\n")
        exact = _matches(source, old)
        if len(exact) > 1:
            return ToolResult(False, name, error="The anchor has more than one exact match.",
                              error_code="ambiguous_match", evidence={"path": path})
        repaired = False
        if not exact:
            fix = repair_edit_anchor(source, old, new)
            if fix:
                old, new = fix
                repaired = True
        if old == new:
            return ToolResult(False, name, error="The normalized edit makes no changes.", error_code="invalid_edit",
                              evidence={"path": path})
        result = execute_tool(workspace, name, {"path": path, "old_text": old, "new_text": new})
        if result.ok and self.budget.time_left() <= 0:
            (workspace / path).write_bytes(before)
            return ToolResult(False, name, error="Late edit rolled back.", error_code="timeout", evidence={"path": path})
        if result.ok and repaired:
            result.evidence["anchor_repaired"] = True
        return result

    def _tool(
        self, workspace: Path, action: Action, node: OrgNodeSpec, parent: str,
    ) -> ToolResult:
        name, args = action.name or "", action.arguments
        if name not in TOOL_SPECS or name not in node.allowed_tools:
            return ToolResult(False, name, error="Tool is not declared for this node.", error_code="unknown_tool")
        if error := validate_tool_arguments(TOOL_SPECS[name], args):
            return ToolResult(False, name, error=error, error_code="invalid_arguments")
        scope = set(node.read_scope) | set(node.write_scope)
        if name == "run_tests":
            target = args.get("target") or self.case.public_test_path
            if _relative_path(target) != self.case.public_test_path:
                return ToolResult(False, name, error="Only the frozen public target may run.", error_code="scope_violation")
            report = self._public_check(workspace, parent, optional=False, reuse=False)
            if report is None:
                return ToolResult(False, name, error="No public check is available within the budget.", error_code="test_unavailable")
            problem = report.get("error_code") or ("scope_violation" if report.get("isolation_violations") else None)
            return ToolResult(problem is None, name, output=report["output"], error=problem,
                              error_code=problem, evidence={key: value for key, value in report.items() if key != "output"})
        if name == "list_files":
            folder = _relative_path(args.get("path") or ".")
            if folder is None:
                return ToolResult(False, name, error="Directory is out of scope.", error_code="scope_violation")
            paths = [path for path in sorted(scope) if (folder == "." or path.startswith(folder + "/"))
                     and _tracked_file(workspace, path)]
            return ToolResult(True, name, output="\n".join(paths), evidence={"files": paths, "count": len(paths)})
        path = _relative_path(args["path"])
        if path is None or path not in (node.write_scope if name == "edit_file" else scope) or not _tracked_file(workspace, path):
            return ToolResult(False, name, error="Path is outside this node's tracked scope.", error_code="scope_violation")
        if name == "edit_file":
            return self._apply_edit(workspace, path, args)
        raw = (workspace / path).read_bytes().decode("utf-8")
        span = None
        lines = raw.splitlines(keepends=True)
        if path not in node.write_scope and (args.get("start_line") is not None or args.get("end_line") is not None):
            first, last = args.get("start_line", 1), min(args.get("end_line", len(lines)), len(lines))
            if not 1 <= first <= last:
                return ToolResult(False, name, error="Invalid inclusive line range.", error_code="invalid_arguments")
            raw, span = "".join(lines[first - 1:last]), (first, last)
        return ToolResult(True, name, output=render_source(path, raw, span=span),
                          evidence={"path": path, "total_lines": len(lines), "requested_excerpt": span is not None})

    @staticmethod
    def _tool_schemas(node: OrgNodeSpec, profile: ModelProfile) -> list[dict[str, Any]] | None:
        if profile.adapter != "native":
            return None
        return [tool for tool in _native_tools() if tool["function"]["name"] in node.allowed_tools] or None

    def _tool_loop(
        self, workspace: Path, node: OrgNodeSpec, prompt: str, parent: str, *, optional: bool,
        writes_before: dict[str, str], tokens_left: Callable[[], int | None],
    ) -> dict[str, Any] | None:
        profile = self.profiles[node.model_profile_id]
        tools = self._tool_schemas(node, profile)
        grammar = NATIVE_GRAMMAR if profile.adapter == "native" else CALL_GRAMMAR
        base = [{"role": "system", "content": f"{WORKER_SYSTEM} {grammar}"}, {"role": "user", "content": prompt}]
        history: list[list[dict[str, Any]]] = []
        failed_edits: dict[str, str | None] = {}
        envelope_retries = premature_retries = 0
        for _ in range(node.max_requests):
            response, event = self._request(
                base, history, profile=profile, effort=profile.reasoning_effort, tools=tools, role=node.role,
                parent=parent, tokens_left=tokens_left(), generation_cap=WORKER_TOKEN_CAP, optional=optional,
            )
            if response is None:
                break
            error = None
            try:
                if not response.ok:
                    raise ValueError("Malformed tool envelope from the runtime.")
                action = decode_action(response, profile.adapter)
                if action.kind == "final" and response.tool_calls and "submit_final" not in node.allowed_tools:
                    raise ValueError("submit_final is not declared for this node.")
            except (TypeError, ValueError, RecursionError) as exc:
                error = str(exc)
            if error is not None:
                self.last_error = "tool_syntax_failure"
                self.recorder.emit("tool_call", "Rejected action envelope", parent_event_id=event, ok=False,
                                   agent_id=node.role, data={"error_code": "tool_syntax_failure", "error": error})
                if envelope_retries >= 1:
                    break
                envelope_retries += 1
                self.corrections += 1
                history.append([{"role": "user", "content": f"Action rejected: {error} Send one declared action only."}])
                continue
            self.syntax_seen = True
            if action.kind == "final":
                claims_completion = action.arguments.get("success") is not False
                if node.role in EDITING_ROLES:
                    self.claimed_success = bool(self.claimed_success or claims_completion)
                changed = any(
                    _tracked_file(workspace, path) and (workspace / path).read_bytes() != old.encode("utf-8")
                    for path, old in writes_before.items()
                )
                if node.write_scope and not changed:
                    self.last_error = "tool_execution_failure"
                    self.recorder.emit("validation", "Rejected premature FINAL", parent_event_id=event, ok=False,
                                       agent_id=node.role, data={"error_code": "premature_final",
                                                                "claimed_success": claims_completion})
                    if premature_retries >= 1:
                        break
                    premature_retries += 1
                    self.corrections += 1
                    history.append([{"role": "user", "content": "FINAL rejected: no scoped file changed. "
                                     "Apply a real edit with an exact source anchor before finishing."}])
                    continue
                self.recorder.emit("validation", "Accepted FINAL packet", parent_event_id=event, agent_id=node.role,
                                   data={"claimed_success": claims_completion if node.role in EDITING_ROLES else None})
                self.final_reply = action.arguments
                return action.arguments
            if self.budget.tools >= self.budget.spec.max_tools or self.budget.time_left() <= 0:
                self.budget.stop_reason = ("tool_limit" if self.budget.tools >= self.budget.spec.max_tools
                                           else "online_deadline")
                break
            action_event = self.recorder.emit("tool_call", action.name or "", parent_event_id=event, agent_id=node.role,
                                              data={"tool": action.name, "arguments": action.arguments})
            self._phase("tool_execution")
            start = time.monotonic()
            tools_before = self.budget.tools
            fingerprint = sha256(canonical_json(action.arguments)) if action.name == "edit_file" else None
            try:
                if fingerprint is not None and fingerprint in failed_edits:
                    result = ToolResult(False, "edit_file", error_code="repeated_failed_edit",
                                        error="Identical failed edit was already rejected; use a different exact anchor.")
                else:
                    result = self._tool(workspace, action, node, action_event["event_id"])
            except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
                result = ToolResult(False, action.name or "", error=str(exc), error_code="workspace_io_error")
            if fingerprint is not None and not result.ok:
                failed_edits.setdefault(fingerprint, result.error_code)
            if self.budget.tools == tools_before:
                self.budget.tools += 1
            result.duration_ms = round((time.monotonic() - start) * 1000, 2)
            self.tool_outcomes.append(result.ok)
            self.last_error = (None if result.ok else "tool_syntax_failure" if result.error_code in
                               {"invalid_arguments", "unknown_tool"} else "tool_execution_failure")
            self.recorder.emit("tool_execution", result.tool, parent_event_id=action_event["event_id"],
                               agent_id=node.role, ok=result.ok, duration_ms=result.duration_ms,
                               evidence_ref=result.evidence.get("path") or result.evidence.get("target"),
                               data={**result.to_dict(), "arguments": action.arguments})
            feedback = canonical_json(
                {"ok": True, "output": result.output, "anchor_repaired": result.evidence.get("anchor_repaired", False)}
                if result.ok else {"ok": False, "error_code": result.error_code, "error": result.error}
            )
            scope_denied = (result.error_code == "scope_violation"
                            or fingerprint is not None and failed_edits.get(fingerprint) == "scope_violation")
            content, native_call = response.content, action.native_call
            if scope_denied:
                # Keep the original in the audit events, not in the model's replay history.
                arguments = {key: OUT_OF_SCOPE_PATH for key in ("path", "target") if key in action.arguments}
                if native_call:
                    raw_args = native_call["function"]["arguments"]
                    call_id = native_call.get("id")
                    native_call = {"type": "function", "function": {
                        "name": action.name, "arguments": canonical_json(arguments) if isinstance(raw_args, str) else arguments,
                    }}
                    if call_id is not None:
                        native_call["id"] = (call_id if isinstance(call_id, str) and re.fullmatch(r"[\w-]+", call_id)
                                             else f"call_{action_event['event_id']}")
                    content = ""
                else:
                    content = f"CALL {action.name} {canonical_json(arguments)}"
            assistant = {"role": "assistant", "content": content}
            if native_call:
                assistant["tool_calls"] = [native_call]
                tool_message = {"role": "tool", "content": feedback}
                if profile.provider == "ollama":
                    tool_message["tool_name"] = action.name
                    if response.thinking_content and not scope_denied:
                        assistant["thinking"] = response.thinking_content
                else:
                    tool_message["tool_call_id"] = native_call.get("id")
            else:
                tool_message = {"role": "user", "content": "Tool result: " + feedback}
            history.append([assistant, tool_message])
        return None

    def _node_prompt(
        self, node: OrgNodeSpec, sources: dict[str, str], inputs: dict[str, dict[str, Any]],
        context: list[dict[str, Any]], required_fields: tuple[str, ...], optional: bool,
        may_test: bool, tokens_left: int | None,
    ) -> tuple[str, dict[str, str], list[str]]:
        instruction = (
            f"Task: {self.case.task}\nRole: {node.role}. Scoped responsibility: {node.responsibility}\n"
            f"Writable files: {', '.join(node.write_scope) or 'none'}.\n"
            f"Readable files: {', '.join(sources) or 'none'}.\n"
            f"Acceptance checks: {'; '.join(node.acceptance_checks)}.\n"
        )
        if node.write_scope:
            instruction += (
                "Run the public test after editing." if may_test else
                "Later stages or the host may verify the whole workspace; do not loop on unrelated failures."
            ) + "\n"
        if node.allowed_tools:
            instruction += f"Declared tools: {', '.join(node.allowed_tools)}.\n"
        if inputs:
            allowed = set(node.read_scope) | set(node.write_scope)
            visible = {}
            for key, artifact in inputs.items():
                values = artifact["payload"]
                if artifact["artifact_type"] == "code_patch":
                    values = {**values, "diffs": {p: d for p, d in values["diffs"].items() if p in allowed}}
                visible[key] = values
            instruction += "Validated public handoffs: " + canonical_json(visible) + "\n"
        if context:
            instruction += "Observed public evidence: " + canonical_json(context) + "\n"
        instruction += ARTIFACT_INSTRUCTIONS.get(node.expected_artifact_type, "")
        if required_fields:
            instruction += f"\nRequired artifact fields: {', '.join(required_fields)}."
        profile = self.profiles[node.model_profile_id]
        config = self._config(profile, profile.reasoning_effort)
        model_tools = self._tool_schemas(node, profile)
        budget = min((value for value in (tokens_left, self.remaining()["tokens"], config.num_ctx)
                      if value is not None), default=4096)
        omitted = []
        final_only = node.role == "reviewer" or not node.write_scope and not (set(node.allowed_tools) & TOOL_SPECS.keys())
        if not final_only:
            readonly = sorted(sources.keys() - set(node.write_scope), key=lambda path: (-len(sources[path]), path))
            for path in readonly:
                content = f"{instruction}\n\n{render_sources(sources)}"
                try:
                    reserve = self._reserve(config, [{"role": "system", "content": WORKER_SYSTEM + " " +
                                                      (NATIVE_GRAMMAR if profile.adapter == "native" else CALL_GRAMMAR)},
                                                     {"role": "user", "content": content}], model_tools)
                except ValueError:
                    break
                if reserve + (384 if optional else 512) <= budget:
                    break
                omitted.append(path)
                del sources[path]
        return instruction, sources, omitted

    def reject(self, raw: dict[str, Any] | None, codes: list[str], errors: list[str], *, stage: str) -> None:
        evidence = {"stage": stage, "raw": deepcopy(raw), "error_codes": codes, "errors": errors,
                    "attempt": len(self.trace["rejected_organizations"]) + 1}
        self.trace["rejected_organizations"].append(evidence)
        self.recorder.emit("decomposition", "Organization not admitted", parent_event_id=self.root_event,
                           ok=False, data=evidence)

    def admit(self, raw: OrganizationSpec | dict[str, Any], *, stage: str, allow_restructure: bool) -> ValidationResult:
        result = validate_organization(
            raw, agent_files=self.case.agent_files, editable_files=self.case.editable_files,
            available_profiles=self.profiles, allowed_tools=self.allowed_tools, remaining_budget=self.remaining(),
        )
        if result.spec and not allow_restructure and result.spec.budget_allocation.max_restructurings:
            result = ValidationResult(False, ["restructuring_disabled"], ["No redesign is available for this plan."])
        if not result.ok:
            self.reject(raw.to_dict() if isinstance(raw, OrganizationSpec) else raw,
                        result.error_codes, result.errors, stage=stage)
        else:
            self.recorder.emit(
                "decomposition", "Admitted organization", parent_event_id=self.root_event,
                data={"stage": stage, "organization": result.spec.to_dict(), "node_order": result.node_order,
                      "organization_sha256": sha256(canonical_json(result.spec.to_dict()))},
            )
        return result

    def _condition(self, spec: OrganizationSpec, graph: _Graph, node: OrgNodeSpec) -> tuple[bool, list[ConditionalRule]]:
        active = node.condition is None
        fired = []
        skipped = False
        for rule in spec.conditional_rules:
            if node.id not in rule.activate_node_ids and node.id not in rule.skip_node_ids:
                continue
            state = graph.outcomes.get(rule.source_node_id)
            applies = bool(state and state.attempted and state.trigger == rule.trigger)
            if applies:
                fired.append(rule)
                if node.id in rule.activate_node_ids:
                    active = True
                else:
                    skipped = True
            decision = {
                "rule_id": rule.rule_id, "source_node_id": rule.source_node_id, "node_id": node.id,
                "trigger": rule.trigger, "observed": state.trigger if state else None,
                "decision": ("activated" if node.id in rule.activate_node_ids else "skipped") if applies else "not_triggered",
            }
            self.trace["conditional_decisions"].append(decision)
            self.recorder.emit("validation", "Conditional decision", parent_event_id=self.root_event, data=decision)
        return active and not skipped, fired

    def _node_row(self, node: OrgNodeSpec, phase: str, status: str, **fields: Any) -> dict[str, Any]:
        profile = self.profiles[node.model_profile_id]
        return {
            "id": node.id, "role": node.role, "title": node.title, "model": profile.model,
            "responsibility": node.responsibility, "model_profile_id": node.model_profile_id,
            "reasoning_effort": profile.reasoning_effort, "status": status, "plan_phase": phase,
            "logical_parallel_group": node.logical_parallel_group, "candidate_group": node.candidate_group,
            "prompt": None, "output_summary": None, "allowed_tools": node.allowed_tools,
            "read_scope": node.read_scope, "write_scope": node.write_scope, "depends_on": node.depends_on,
            "condition": node.condition, "expected_artifact_type": node.expected_artifact_type,
            "inputs": node.inputs, "physical_order": None, "tokens_in": None, "tokens_out": None,
            "reasoning_tokens": None, "duration_ms": None, "load_duration_ms": None, "artifact_id": None, **fields,
        }

    def _handoff_failure(self, node: OrgNodeSpec, error: str, *, artifact: str | None = None) -> None:
        failure = {"node_id": node.id, "artifact_id": artifact, "error": error}
        self.trace["handoff_failures"].append(failure)
        self.recorder.emit("validation", "Required handoff unavailable", parent_event_id=self.root_event,
                           agent_id=node.role, ok=False, data=failure)

    @staticmethod
    def _diff(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
        return {
            path: "".join(unified_diff(before[path].splitlines(keepends=True), after[path].splitlines(keepends=True),
                                       fromfile=f"a/{path}", tofile=f"b/{path}"))
            for path in sorted(before.keys() & after.keys()) if before[path] != after[path]
        }

    def _artifacts(
        self, spec: OrganizationSpec, node: OrgNodeSpec, payload: dict[str, Any] | None, error: str | None,
        before: dict[str, str], changes: dict[str, str], inputs: dict[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        declared = [(item.artifact_id, item.consumer_node_ids, item.required_fields)
                    for item in spec.handoff_artifacts if item.producer_node_id == node.id]
        if not declared:
            declared = [(f"{node.id}:{node.expected_artifact_type}", [], [])]
        results = {}
        for key, consumers, required in declared:
            missing = [field for field in required if payload is None or field not in payload]
            reason = error or ("Missing fields: " + ", ".join(missing) if missing else None)
            valid = payload is not None and reason is None
            contents = {
                "payload": payload if valid else None,
                "input_hashes": {key: art["sha256"] for key, art in inputs.items()},
                "file_hashes": {path: sha256(value) for path, value in changes.items()},
                "before_hashes": {path: sha256(before[path]) for path in changes},
            }
            row = {
                "artifact_id": key, "producer": node.id, "consumers": consumers,
                "artifact_type": node.expected_artifact_type, "valid": valid,
                "summary": self._artifact_summary(node.expected_artifact_type, payload) if valid else None,
                "error": reason if not valid else None, "sha256": sha256(canonical_json(contents)) if valid else None, **contents,
            }
            results[key] = row
            self.trace["handoff_artifacts"].append(row)
            self.recorder.emit("validation", "Handoff artifact", parent_event_id=self.root_event,
                               agent_id=node.role, ok=valid, data=row)
            if not valid:
                self._handoff_failure(node, reason or "No valid artifact was produced.", artifact=key)
        return results

    @staticmethod
    def _artifact_summary(kind: str, payload: dict[str, Any]) -> str:
        if kind == "code_patch":
            return "Changed: " + ", ".join(payload["changed_paths"])
        if kind == "review_verdict":
            return "Approved" if payload["approved"] else _bounded(canonical_json(payload["issues"]), 300)
        if kind == "selection_decision":
            return "Selected " + payload["selected_candidate_id"]
        if kind == "public_test_report":
            return "Public tests passed" if payload["passed"] else "Public tests did not pass"
        return _bounded(canonical_json(payload), 350)

    def _model_artifact(
        self, node: OrgNodeSpec, reply: dict[str, Any] | None, public: dict[str, Any] | None,
        integrity: dict[str, Any], sources: dict[str, str],
    ) -> tuple[dict[str, Any] | None, str | None, str]:
        kind = node.expected_artifact_type
        if kind == "review_verdict" and reply is None and public and public.get("passed") is False:
            targets = [path for path in self.case.editable_files if path in sources]
            if targets:
                return {"approved": False, "issues": ["Host public test failed."], "target_files": targets,
                        "review_source": "host_public"}, None, "on_review_issue"
        if not isinstance(reply, dict):
            return None, "No final JSON was returned.", "on_fail"
        if kind == "hypothesis_matrix":
            hypotheses, evidence = reply.get("hypotheses"), reply.get("evidence")
            if not isinstance(hypotheses, list) or len(hypotheses) < 2:
                return None, "Expected at least two competing hypotheses.", "on_fail"
            entries = []
            for item in hypotheses:
                if isinstance(item, str) and item.strip():
                    entries.append((item, item))
                elif isinstance(item, dict) and isinstance(claim := item.get("claim") or item.get("hypothesis"), str) and claim.strip():
                    key = item.get("id", claim)
                    if not isinstance(key, str) or not key.strip():
                        return None, "Each hypothesis needs a nonempty identity.", "on_fail"
                    entries.append((key, claim))
                else:
                    return None, "Each hypothesis needs a distinct identity and nonempty claim.", "on_fail"
            ids = {key for key, _ in entries}
            if len(ids) != len(entries) or len({claim for _, claim in entries}) != len(entries):
                return None, "The competing hypotheses must be distinct.", "on_fail"
            paths = set(sources)
            if not isinstance(evidence, list) or not evidence:
                return None, "Public evidence is required.", "on_fail"
            for item in evidence:
                if isinstance(item, dict):
                    path = item.get("path") or item.get("file") or item.get("target")
                    observation = item.get("observation") or item.get("evidence")
                    valid = isinstance(path, str) and path in paths and isinstance(observation, str) and observation.strip()
                    if valid and "line" in item:
                        valid = type(item["line"]) is int and 1 <= item["line"] <= len(sources[path].splitlines())
                else:
                    valid = isinstance(item, str) and any(
                        re.search(rf"(?<![\w./-]){re.escape(path)}(?![\w./-])", item) for path in paths
                    )
                if not valid:
                    return None, "Evidence must cite a concrete, admitted public source or test.", "on_fail"
            confirmed = reply.get("confirmed")
            if confirmed is not None and type(confirmed) is not bool and not (isinstance(confirmed, str) and confirmed in ids):
                return None, "Confirmed hypothesis does not identify a declared claim.", "on_fail"
            return reply, None, "on_hypothesis_confirmed" if confirmed else "on_pass"
        if kind == "interface_contract":
            contract = reply.get("contract")
            if contract is None and (isinstance(reply.get("signature"), str) and reply["signature"].strip()):
                return reply, None, "on_pass"
            if isinstance(contract, str) and contract.strip() or isinstance(contract, dict) and any(
                isinstance(value, str) and value.strip() for value in contract.values()
            ):
                return reply, None, "on_pass"
            if all(isinstance(reply.get(field), (dict, list, str)) and reply[field] for field in ("inputs", "outputs")):
                return reply, None, "on_pass"
            return None, "Missing a nonempty interface contract or signature.", "on_fail"
        if kind == "review_verdict":
            approved, issues, targets = reply.get("approved"), reply.get("issues"), reply.get("target_files")
            issue_ok = lambda issue: (isinstance(issue, str) and bool(issue.strip()) or
                                      isinstance(issue, dict) and isinstance(issue.get("evidence"), str)
                                      and bool(issue["evidence"].strip()))
            if (type(approved) is not bool or not isinstance(issues, list) or not all(map(issue_ok, issues))
                    or not isinstance(targets, list) or any(not isinstance(path, str) or path not in sources
                    or path not in self.case.editable_files for path in targets) or len(set(targets)) != len(targets)
                    or approved and (issues or targets) or not approved and not (issues and targets)):
                return None, "Malformed review verdict or invalid repair targets.", "on_fail"
            host_flags = [label for key, label in (
                ("ast_valid", "AST check failed."), ("regions_ok", "Protected edit region changed."),
                ("untouched_files_ok", "Workspace scope check failed."),
            ) if integrity.get(key) is False]
            if public and public.get("passed") is False:
                host_flags.append("Host public test failed.")
            if host_flags:
                targets = targets or [path for path in integrity["changed_files"] if path in sources]
                if not targets:
                    targets = [path for path in self.case.editable_files if path in sources]
                if not targets:
                    return None, "The host flagged a failure outside the review scope.", "on_fail"
                reply = {**reply, "approved": False, "issues": [*issues, *host_flags], "target_files": targets}
            return reply, None, "on_pass" if reply["approved"] else "on_review_issue"
        if kind == "diagnostic_report":
            findings = reply.get("findings") or reply.get("diagnosis")
            if isinstance(findings, str) and findings.strip() or isinstance(findings, list) and findings and all(
                isinstance(item, str) and item.strip() for item in findings
            ):
                return reply, None, "on_pass"
            return None, "Missing concrete diagnostic findings.", "on_fail"
        return None, "This artifact cannot be asserted by a model.", "on_fail"

    def _candidate_workspace(self, graph: _Graph, node: OrgNodeSpec, stack: ExitStack) -> Path:
        group = node.candidate_group
        if group not in graph.candidate_base:
            graph.candidate_base[group] = self._public_files(self.workspace, set(self.case.agent_files))
        workspace = Path(stack.enter_context(TemporaryDirectory(prefix="ws_cand_", dir=self.workspace.parent)))
        materialize_files(workspace, graph.candidate_base[group])
        graph.candidate_workspaces[node.id] = workspace
        graph.candidate_paths[node.id] = tuple(node.write_scope)
        return workspace

    def _write_overlay(self, workspace: Path, files: dict[str, str]) -> bool:
        if self.budget.time_left() <= 0 or any(not _tracked_file(workspace, path) for path in files):
            return False
        before = {path: (workspace / path).read_bytes() for path in files}
        try:
            materialize_files(workspace, files)
            if self.budget.time_left() > 0:
                return True
        except OSError:
            pass
        for path, data in before.items():
            (workspace / path).write_bytes(data)
        return False

    def _select_candidate(
        self, node: OrgNodeSpec, graph: _Graph, inputs: dict[str, dict[str, Any]], parent: str,
    ) -> tuple[dict[str, Any] | None, str | None, dict[str, str]]:
        rows = []
        files_by_candidate = {}
        specs = {item.id: item for item in graph.validation.spec.nodes}
        ids = sorted({item["producer"] for item in inputs.values() if specs[item["producer"]].candidate_group})
        for candidate in ids:
            workspace = graph.candidate_workspaces.get(candidate)
            spec = specs[candidate]
            original = graph.candidate_base.get(spec.candidate_group, {})
            if workspace is None:
                rows.append({"candidate_group": spec.candidate_group, "candidate_id": candidate, "public_passed": None, "ast_valid": None,
                             "scope_ok": None, "changed_lines": None, "selected": False, "eligible": False})
                continue
            checks, _ = inspect_workspace(self.case, workspace)
            current = self._public_files(workspace, set(original)) if checks["untouched_files_ok"] else {}
            patch = self._diff(original, current)
            changed_lines = sum(
                (j - i) + (end - start) for path in patch
                for tag, i, j, start, end in SequenceMatcher(None, original[path].splitlines(keepends=True),
                                                             current[path].splitlines(keepends=True), autojunk=False).get_opcodes()
                if tag != "equal"
            )
            scope_ok = checks["untouched_files_ok"] and set(patch) <= set(graph.candidate_paths[candidate])
            public = self._public_check(workspace, parent, optional=False, reuse=False) if scope_ok and checks["ast_valid"] else None
            passed = public.get("passed") if public else None
            eligible = (scope_ok and checks["ast_valid"] and checks["regions_ok"] and bool(patch)
                        and (passed is True or not self.case.public_test_content)
                        and not (public and public.get("isolation_violations")))
            rows.append({"candidate_group": spec.candidate_group, "candidate_id": candidate, "public_passed": passed,
                         "ast_valid": checks["ast_valid"], "scope_ok": scope_ok, "regions_ok": checks["regions_ok"],
                         "changed_lines": changed_lines,
                         "selected": False, "eligible": eligible})
            if eligible:
                files_by_candidate[candidate] = {path: current[path] for path in patch}
        groups = {specs[candidate].candidate_group for candidate in ids}
        winners = []
        for group in sorted(groups):
            eligible = [row for row in rows if row.get("candidate_group") == group and row["eligible"]]
            if eligible:
                winners.append(min(eligible, key=lambda row: (row["changed_lines"], row["candidate_id"])))
        changes: dict[str, str] = {}
        if groups and len(winners) == len(groups):
            for winner in winners:
                candidate = winner["candidate_id"]
                for path, source in files_by_candidate[candidate].items():
                    old = graph.candidate_base[specs[candidate].candidate_group][path]
                    if (path in changes or not _tracked_file(self.workspace, path)
                            or (self.workspace / path).read_bytes() != old.encode("utf-8")):
                        self.trace["candidate_evaluations"].extend(rows)
                        return None, "Candidate base no longer matches the main workspace.", {}
                    changes[path] = source
        if changes and self._write_overlay(self.workspace, changes):
            for winner in winners:
                winner["selected"] = True
            selected = [winner["candidate_id"] for winner in winners]
            self.trace["selected_candidate_id"] = selected[0]
            payload = {"selected_candidate_id": selected[0], "selected_candidate_ids": selected,
                       "candidate_evaluations": rows, "changed_paths": sorted(changes)}
        else:
            payload = None
        self.trace["candidate_evaluations"].extend(rows)
        self.recorder.emit("verification", "Host candidate comparison", parent_event_id=parent, agent_id=node.role,
                           ok=payload is not None, data={"candidates": rows, "selection": payload})
        return payload, None if payload is not None else "No eligible isolated candidate could be committed.", changes if payload else {}

    def _run_node(
        self, graph: _Graph, node: OrgNodeSpec, inputs: dict[str, dict[str, Any]], phase: str, stack: ExitStack,
        evidence: list[dict[str, Any]], *, optional: bool, latest_writer: bool, graph_tokens: Callable[[], int | None],
    ) -> _Terminal:
        spec = graph.validation.spec
        start, call_start, token_start = time.monotonic(), len(self.calls), self.budget.spent

        def tokens_left() -> int | None:
            limits = [n for n in (graph_tokens(), None if node.max_tokens_budget is None else
                                 node.max_tokens_budget - (self.budget.spent - token_start)) if n is not None]
            return max(0, min(limits)) if limits else None

        physical_order = 1 + sum(row.get("physical_order") is not None for row in self.trace["executed_nodes"])
        profile = self.profiles[node.model_profile_id]
        event = self.recorder.emit(
            "subtask", node.title, parent_event_id=self.root_event, model_id=profile.model, agent_id=node.role,
            data={"id": node.id, "role": node.role, "depends_on": node.depends_on, "phase": phase,
                  "logical_parallel_group": node.logical_parallel_group, "candidate_group": node.candidate_group,
                  "physical_order": physical_order, "write_scope": node.write_scope},
        )["event_id"]
        workspace = self._candidate_workspace(graph, node, stack) if node.candidate_group else self.workspace
        before = self._public_files(workspace, set(self.case.agent_files))
        sources = {path: before[path] for path in sorted(set(node.read_scope) | set(node.write_scope))}
        required = tuple(dict.fromkeys(field for item in spec.handoff_artifacts if item.producer_node_id == node.id
                                       for field in item.required_fields))
        integrity, _ = inspect_workspace(self.case, workspace)
        public = None
        if node.role in {"reviewer", "tester_public"}:
            public = self._public_check(workspace, event, optional=node.role == "reviewer")
            if public:
                evidence.append({"public_test": {key: public.get(key) for key in ("target", "passed", "output", "error_code")}})
        if node.role == "reviewer":
            evidence.append({"public_integrity": {key: integrity[key] for key in
                                                 ("ast_valid", "regions_ok", "untouched_files_ok", "changed_files")}})
        instruction, prompt_files, omitted = self._node_prompt(node, dict(sources), inputs, evidence, required, optional,
                                                               latest_writer and "run_tests" in node.allowed_tools, tokens_left())
        rendered = ("Host compares isolated candidates using public tests, AST, scope and changed lines.\n\n"
                    + render_sources(prompt_files) + "\n\n" + FINAL_ONLY_INSTRUCTION if node.role == "selector" else
                    "Host runs the frozen public target." if node.role == "tester_public" else
                    f"{instruction}\n\n{render_sources(prompt_files)}")
        error = None
        trigger = "on_pass"
        payload = None
        changes: dict[str, str] = {}
        if node.role == "selector":
            payload, error, changes = self._select_candidate(node, graph, inputs, event)
        elif node.role == "tester_public":
            if public and not public.get("isolation_violations") and public.get("passed") is not None:
                payload = public
                trigger = "on_pass" if payload["passed"] else "on_fail"
            else:
                error = "Public check was unavailable or invalid."
        else:
            final_only = node.role == "reviewer" or not node.write_scope and not (set(node.allowed_tools) & TOOL_SPECS.keys())
            if final_only:
                rendered += "\n\n" + FINAL_ONLY_INSTRUCTION
                reply, error_code = self.request_final(
                    instruction, role=node.role, profile=profile, effort=profile.reasoning_effort, files=prompt_files,
                    parent=event, cap=WORKER_TOKEN_CAP, request_limit=node.max_requests, optional=optional,
                    tokens_left=tokens_left(), required_fields=required,
                )
            else:
                error_code = None
                reply = self._tool_loop(
                    workspace, node, rendered, event, optional=optional,
                    writes_before={path: before[path] for path in node.write_scope}, tokens_left=tokens_left,
                )
            checks, _ = inspect_workspace(self.case, workspace)
            if checks["untouched_files_ok"]:
                after = self._public_files(workspace, set(before))
                diffs = self._diff(before, after)
                changes = {path: after[path] for path in diffs}
                if not set(changes) <= set(node.write_scope):
                    error = "Node changed files outside its write scope."
                elif node.expected_artifact_type == "code_patch":
                    if changes:
                        payload = {"changed_paths": sorted(changes), "diffs": diffs,
                                   "file_hashes": {path: sha256(after[path]) for path in changes}}
                        cached = self._public_cache.get(checks["final_inventory"]["inventory_hash"])
                        if latest_writer and cached and cached.get("passed") is False:
                            public, trigger = cached, "on_fail"
                    else:
                        error = "No scoped edit was applied."
                else:
                    payload, error, trigger = self._model_artifact(node, reply, public, integrity, sources)
                    error = (error_code or error) if payload is None else None
            else:
                error = "Workspace inventory failed the scope seal."
        artifacts = self._artifacts(spec, node, payload, error, before, changes, inputs)
        valid = all(row["valid"] for row in artifacts.values())
        if not valid:
            trigger = "on_fail"
        data: dict[str, Any] = {"read_hashes": {path: sha256(value) for path, value in sources.items()}}
        if node.role == "reviewer" and payload and not payload["approved"]:
            data.update(review_issues=payload["issues"], target_files=payload["target_files"])
        if public:
            data["public_test"] = {key: public.get(key) for key in ("target", "passed", "output", "error_code")}
        if not valid:
            data["error"] = error or "Handoff fields were not valid."
            data["failure_trigger"] = ("node_failed" if node.write_scope and not changes else "handoff_invalid")
        elif trigger == "on_review_issue":
            data["failure_trigger"] = "review_rejected"
        elif trigger == "on_fail":
            data["failure_trigger"] = "public_test_failed"
        counts = _role_cost(self.calls[call_start:])
        if not counts["calls"] and node.role not in {"selector", "tester_public"}:
            for key in ("input_tokens", "output_tokens"):
                counts[key] = None
        summary = next(iter(artifacts.values()))["summary"] or data.get("error")
        self.trace["executed_nodes"].append(self._node_row(
            node, phase, "completed" if valid and trigger in {"on_pass", "on_hypothesis_confirmed"} else "failed",
            physical_order=physical_order, prompt=rendered, output_summary=summary, omitted_read_files=omitted,
            tokens_in=counts["input_tokens"], tokens_out=counts["output_tokens"], reasoning_tokens=counts["reasoning_tokens"],
            duration_ms=round((time.monotonic() - start) * 1000, 2), load_duration_ms=counts["load_ms"],
            artifact_id=next(iter(artifacts)), artifact_ids=list(artifacts), terminal_trigger=trigger,
            error=data.get("error"),
        ))
        self.recorder.emit("subtask", "Node terminal outcome", parent_event_id=event, agent_id=node.role,
                           ok=valid and trigger in {"on_pass", "on_hypothesis_confirmed"},
                           data={"id": node.id, "trigger": trigger, "valid_artifacts": valid, **data})
        candidate = bool(valid and node.candidate_group)
        return _Terminal(trigger, artifacts, changes if valid and not candidate else {},
                         {path: sha256(before[path]) for path in changes}, data,
                         candidate_base=graph.candidate_base.get(node.candidate_group) if candidate else None,
                         candidate_patch=changes if candidate else None)

    def _run_graph(
        self, validation: ValidationResult, phase: str, *, preserved: dict[str, _Terminal] | None = None,
        check_public: bool = False,
    ) -> _Graph:
        graph = _Graph(validation)
        spec = validation.spec
        nodes = {node.id: node for node in spec.nodes}
        repair_sources: dict[str, str] = {}
        handoffs = {item.artifact_id: item for item in spec.handoff_artifacts}
        tokens_at_start = self.budget.spent

        def graph_tokens() -> int | None:
            cap = spec.budget_allocation.total_token_cap
            return None if cap is None else max(0, cap - (self.budget.spent - tokens_at_start))

        with ExitStack() as stack:
            for key in validation.node_order:
                self.recorder.check_cancelled()
                node = nodes[key]
                if preserved and key in preserved:
                    terminal = graph.outcomes[key] = preserved[key]
                    if node.candidate_group and terminal.candidate_base is not None:
                        graph.candidate_base.setdefault(node.candidate_group, terminal.candidate_base)
                        workspace = self._candidate_workspace(graph, node, stack)
                        materialize_files(workspace, terminal.candidate_patch or {})
                    self.trace["executed_nodes"].append(self._node_row(node, phase, "preserved",
                                                                     artifact_id=next(iter(terminal.artifacts), None)))
                    continue
                active, fired = self._condition(spec, graph, node)
                recovery = next((rule for rule in fired if rule.trigger in {"on_review_issue", "on_fail"}
                                 and node.id in rule.activate_node_ids), None)
                optional = bool(recovery or node.role in {"reviewer", "selector", "tester_public"}
                                or "repair" in node.id.lower() and node.condition)
                reason, status = None, "skipped"
                if not active:
                    reason = "condition_not_active"
                elif self.missing_reason:
                    reason = self.missing_reason
                elif self.budget.time_left() <= 0 or optional and self.budget.time_left() < OPTIONAL_CALL_SECONDS:
                    reason = "optional_time_floor" if optional else "online_deadline"
                elif not self.remaining()["requests"] and node.role not in {"selector", "tester_public"}:
                    reason = "request_limit"
                elif recovery and self.repair_passes >= 1:
                    reason = "repair_limit"
                artifacts = {}
                if reason is None:
                    for item in node.inputs:
                        carrier = graph.outcomes.get(handoffs[item].producer_node_id)
                        artifact = carrier.artifacts.get(item) if carrier else None
                        if not artifact or not artifact["valid"]:
                            self._handoff_failure(node, "Producer did not provide a valid required artifact.", artifact=item)
                            reason, status = "missing_required_artifact", "blocked"
                        else:
                            artifacts[item] = artifact
                    if not reason and any(dep not in graph.outcomes or not graph.outcomes[dep].attempted
                                          for dep in node.depends_on):
                        reason, status = "dependency_not_attempted", "blocked"
                if reason is None and recovery:
                    source = graph.outcomes[recovery.source_node_id]
                    targets = source.evidence.get("target_files")
                    if targets:
                        scope = [path for path in node.write_scope if path in targets]
                        if not scope:
                            reason, status = "repair_scope_does_not_cover_issue", "blocked"
                        else:
                            node = replace(node, write_scope=scope)
                if reason:
                    failure = {"error": reason, **({"failure_trigger": "handoff_invalid"} if status == "blocked" else {})}
                    graph.outcomes[key] = _Terminal("on_fail", evidence=failure, attempted=False)
                    self.trace["executed_nodes"].append(self._node_row(node, phase, status, output_summary=reason))
                    self.recorder.emit("subtask", "Node not attempted", parent_event_id=self.root_event, agent_id=node.role,
                                       ok=status != "blocked", outcome=status, data={"id": node.id, **failure})
                    if reason in {"online_deadline", "request_limit"}:
                        self.budget.stop_reason = reason
                    continue
                if recovery:
                    self.repair_passes += 1
                    repair_sources[key] = recovery.source_node_id
                later = validation.node_order[validation.node_order.index(key) + 1:]
                latest_writer = not any(nodes[later_key].write_scope and not nodes[later_key].condition for later_key in later)
                evidence = [graph.outcomes[rule.source_node_id].evidence for rule in fired
                            if graph.outcomes[rule.source_node_id].evidence]
                try:
                    graph.outcomes[key] = self._run_node(graph, node, artifacts, phase, stack, evidence,
                                                         optional=optional, latest_writer=latest_writer, graph_tokens=graph_tokens)
                except (OSError, UnicodeError, ValueError) as exc:
                    error = f"Workspace action failed: {exc}"
                    self._handoff_failure(node, error)
                    graph.outcomes[key] = _Terminal("on_fail", evidence={"error": error, "failure_trigger": "handoff_invalid"})
                    self.trace["executed_nodes"].append(self._node_row(node, phase, "failed", output_summary=error))

            final_public = self._public_check(self.workspace, self.root_event) if check_public and not self.missing_reason else None
            resolved = {source for repair, source in repair_sources.items()
                        if graph.outcomes[repair].trigger == "on_pass" and (not final_public or final_public.get("passed") is True)}
            for key, outcome in graph.outcomes.items():
                trigger = outcome.evidence.get("failure_trigger")
                if trigger and key not in resolved:
                    graph.failure = trigger, key, outcome.evidence
                    break
            if not graph.failure and final_public and final_public.get("passed") is False:
                graph.failure = "public_test_failed", None, {"public_test": {
                    key: final_public.get(key) for key in ("target", "passed", "output", "error_code")
                }}
        return graph

    def _recoverable_prefix(self, graph: _Graph, failing_node: str | None) -> tuple[dict[str, _Terminal], dict[str, str]]:
        spec = graph.validation.spec
        nodes = {node.id: node for node in spec.nodes}
        state = dict(self.case.agent_files)
        preserved = {}
        valid_artifact_hashes = set()
        for key in graph.validation.node_order:
            node, terminal = nodes[key], graph.outcomes[key]
            if (key == failing_node
                    or terminal.trigger not in {"on_pass", "on_hypothesis_confirmed"}
                    or any(dep not in preserved for dep in node.depends_on)
                    or any(rule.source_node_id not in preserved for rule in spec.conditional_rules if (
                        key in rule.activate_node_ids or key in rule.skip_node_ids))
                    or any(sha256(state[path]) != digest for path, digest in terminal.before_hashes.items())
                    or any(not row["valid"] or set(row["input_hashes"].values()) - valid_artifact_hashes
                           or sha256(canonical_json({field: row[field] for field in (
                               "payload", "input_hashes", "file_hashes", "before_hashes",
                           )})) != row["sha256"]
                           for row in terminal.artifacts.values())):
                continue
            if any(sha256(value) != next(iter(terminal.artifacts.values()))["file_hashes"].get(path)
                   for path, value in (terminal.candidate_patch or terminal.changes).items()):
                continue
            if any(sha256(state[path]) != digest for path, digest in terminal.evidence.get("read_hashes", {}).items()):
                continue
            preserved[key] = terminal
            valid_artifact_hashes.update(row["sha256"] for row in terminal.artifacts.values())
            state.update(terminal.changes)
        return preserved, state

    @staticmethod
    def _reuse_nodes(previous: OrganizationSpec, revision: OrganizationSpec,
                     verified: dict[str, _Terminal]) -> dict[str, _Terminal]:
        old_nodes = {node.id: node for node in previous.nodes}
        carry = {}
        for node in revision.nodes:
            if node.id not in verified:
                continue
            original = old_nodes[node.id]
            if replace(original, max_requests=node.max_requests, max_tokens_budget=node.max_tokens_budget) != node:
                continue
            declarations = [item for item in revision.handoff_artifacts if item.producer_node_id == node.id]
            terminal = verified[node.id]
            artifacts = {}
            for item in declarations:
                row = terminal.artifacts.get(item.artifact_id)
                if not row or not set(item.required_fields) <= row["payload"].keys():
                    break
                artifacts[item.artifact_id] = {**row, "consumers": item.consumer_node_ids}
            else:
                carry[node.id] = replace(terminal, artifacts=artifacts or terminal.artifacts)
        return carry

    def execute_organization(
        self, organization: OrganizationSpec | dict[str, Any], *, allow_restructure: bool = False,
        redesign: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, Any] | None] | None = None,
    ) -> dict[str, Any]:
        """Validate, execute once, and optionally admit one failure-triggered revision."""
        initial = self.admit(organization, stage="initial", allow_restructure=allow_restructure)
        if not initial.spec:
            return self.trace
        normalized = initial.spec.to_dict()
        self.trace.update(initial_organization=normalized, final_organization=normalized,
                          chose_direct=initial.spec.selected_pattern == "direct", initial_organization_sha256=sha256(canonical_json(normalized)))
        graph = self._run_graph(initial, "initial", check_public=allow_restructure)
        self.trace["initial_failure"] = graph.failure[0] if graph.failure else None
        if allow_restructure and redesign and graph.failure and not self.trace["restructuring_events"] and not self.missing_reason:
            trigger, node_id, evidence = graph.failure
            available = self.remaining()
            room = available["tokens"] is None or available["tokens"] >= RESTRUCTURE_MIN_TOKENS
            if room and available["requests"] >= 2 and self.budget.time_left() >= RESTRUCTURE_MIN_SECONDS:
                preserved, restored_state = self._recoverable_prefix(graph, node_id)
                details = {
                    key: {"node": next(node for node in normalized["nodes"] if node["id"] == key),
                          "artifacts": list(outcome.artifacts.values())}
                    for key, outcome in preserved.items()
                }
                detail = {"node_id": node_id, **evidence}
                explanation = evidence.get("error") or (evidence.get("public_test") or {}).get("output")
                if not explanation and evidence.get("review_issues"):
                    explanation = canonical_json(evidence["review_issues"])
                record = {
                    "trigger": trigger, "evidence": explanation or f"Observed {trigger} at {node_id or 'the public check'}.",
                    "evidence_detail": detail, "previous_org": normalized,
                    "new_org": None, "preserved_nodes": [], "budget_remaining_before": {
                        **available, "online_seconds": round(self.budget.time_left(), 3),
                    }, "outcome": "not_admitted",
                }
                self.trace["restructuring_events"].append(record)
                revised = redesign(deepcopy(record), deepcopy(details), dict(restored_state))
                validated = self.admit(revised, stage="restructure", allow_restructure=False) if revised else None
                if validated and validated.spec:
                    carry = self._reuse_nodes(initial.spec, validated.spec, preserved)
                    # Check same-node replay against prior public bytes and dependency lineage.
                    state = dict(self.case.agent_files)
                    for key in initial.node_order:
                        terminal = carry.get(key)
                        if not terminal:
                            continue
                        node = next(n for n in validated.spec.nodes if n.id == key)
                        if (any(parent not in carry for parent in node.depends_on)
                                or any(sha256(state[path]) != digest for path, digest in terminal.before_hashes.items())
                                or any(sha256(state[path]) != digest for path, digest in terminal.evidence.get("read_hashes", {}).items())):
                            del carry[key]
                        else:
                            state.update(terminal.changes)
                    # Valid files from completed upstream stages remain available even if the new
                    # organization doesn't need to refer to those stages' artifact IDs.
                    state = restored_state
                    changes = {path: state[path] for path, value in self._public_files(
                        self.workspace, set(self.case.editable_files)).items() if value != state[path]}
                    if self._write_overlay(self.workspace, changes):
                        new_org = validated.spec.to_dict()
                        record.update(new_org=new_org, preserved_nodes=list(preserved), outcome="executed",
                                      reused_node_ids=list(carry),
                                      preserved_artifact_hashes={key: row["sha256"] for item in preserved.values()
                                                                 for key, row in item.artifacts.items()})
                        self.trace["final_organization"] = new_org
                        resumed = self._run_graph(validated, "restructure", preserved=carry, check_public=True)
                        record["outcome"] = "execution_failure" if resumed.failure or self.missing_reason else "execution_completed"
                    else:
                        record["outcome"] = "restoration_not_committed"
                self.recorder.emit("decomposition", "Bounded organization restructuring", parent_event_id=self.root_event,
                                   ok=record["outcome"] == "execution_completed", data=record)
        self.trace["logical_parallel_branches"] = len({
            (row["plan_phase"], row["id"]) for row in self.trace["executed_nodes"]
            if row["logical_parallel_group"] is not None or row["candidate_group"] is not None
        })
        self.trace["model_switch_count"] = len(self.trace["model_switches"])
        return self.trace


def execute_organization(
    organization: OrganizationSpec | dict[str, Any], *, executor: OrganizationExecutor,
    allow_restructure: bool = False,
    redesign: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    return executor.execute_organization(organization, allow_restructure=allow_restructure, redesign=redesign)
