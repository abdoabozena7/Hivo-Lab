"""Minimal explicit execution trace & event emitter for Hivo Lab experiments."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import threading
import time
from typing import Any, Callable
import uuid

from .observability import redact_secrets

EventCallback = Callable[[dict[str, Any]], None]


@dataclass
class TraceEvent:
    """Single observable execution step."""

    step: int
    kind: str  # input | model_request | model_response | tool_call | tool_execution | validation | result | escalation | subtask
    label: str
    elapsed_ms: float
    ok: bool = True
    data: dict[str, Any] = field(default_factory=dict)
    event_id: str | None = None
    parent_event_id: str | None = None
    timestamp: str | None = None
    duration_ms: float | None = None
    event_type: str | None = None
    outcome: str | None = None
    run_id: str | None = None
    case_id: str | None = None
    trial_id: int | str | None = None
    strategy: str | None = None
    model_id: str | None = None
    agent_id: str | None = None
    evidence_ref: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return redact_secrets(asdict(self))


class RunCancelled(Exception):
    """Raised when the user cancels an active experiment run."""


class EventRecorder:
    """Collects observable events for one case run and forwards them to an optional listener."""

    def __init__(
        self,
        *,
        context: dict[str, Any] | None = None,
        on_event: EventCallback | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self._start = time.perf_counter()
        self._step = 0
        self._context = redact_secrets(dict(context or {}))
        self._on_event = on_event
        self._cancel_event = cancel_event
        self.events: list[dict[str, Any]] = []

    def check_cancelled(self) -> None:
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise RunCancelled("Experiment run cancelled by user.")

    def emit(
        self,
        kind: str,
        label: str,
        *,
        ok: bool = True,
        data: dict[str, Any] | None = None,
        event_id: str | None = None,
        parent_event_id: str | None = None,
        timestamp: str | None = None,
        duration_ms: float | None = None,
        event_type: str | None = None,
        outcome: str | None = None,
        run_id: str | None = None,
        case_id: str | None = None,
        trial_id: int | str | None = None,
        strategy: str | None = None,
        model_id: str | None = None,
        agent_id: str | None = None,
        evidence_ref: str | None = None,
    ) -> dict[str, Any]:
        self._step += 1
        context = self._context
        payload = data or {}
        if model_id is None:
            model_id = next(
                (value for source in (payload, context) if isinstance(source, dict)
                 for key in ("model_id", "model") if isinstance(value := source.get(key), str) and value),
                None,
            )
        ev = TraceEvent(
            step=self._step,
            kind=kind,
            label=label,
            elapsed_ms=round((time.perf_counter() - self._start) * 1000.0, 2),
            ok=ok,
            data=payload,
            event_id=event_id if event_id is not None else uuid.uuid4().hex,
            parent_event_id=parent_event_id if parent_event_id is not None else context.get("parent_event_id"),
            timestamp=timestamp if timestamp is not None else datetime.now(timezone.utc).isoformat(),
            duration_ms=duration_ms,
            event_type=event_type if event_type is not None else kind,
            outcome=outcome if outcome is not None else ("success" if ok else "failure"),
            run_id=run_id if run_id is not None else context.get("run_id"),
            case_id=case_id if case_id is not None else context.get("case_id"),
            trial_id=trial_id if trial_id is not None else context.get("trial_id", context.get("trial")),
            strategy=strategy if strategy is not None else context.get("strategy"),
            model_id=model_id,
            agent_id=agent_id if agent_id is not None else context.get("agent_id"),
            evidence_ref=evidence_ref if evidence_ref is not None else context.get("evidence_ref"),
        ).to_dict()
        self.events.append(ev)
        if self._on_event is not None:
            self._on_event(deepcopy({**context, "event": ev}))
        return ev

    @property
    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._start) * 1000.0, 2)
