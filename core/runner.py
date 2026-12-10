"""Minimal explicit execution trace & event emitter for Hivo Lab experiments."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import threading
import time
from typing import Any, Callable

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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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
        self._context = dict(context or {})
        self._on_event = on_event
        self._cancel_event = cancel_event
        self.events: list[dict[str, Any]] = []

    def check_cancelled(self) -> None:
        if self._cancel_event is not None and self._cancel_event.is_set():
            raise RunCancelled("Experiment run cancelled by user.")

    def emit(self, kind: str, label: str, *, ok: bool = True, data: dict[str, Any] | None = None) -> dict[str, Any]:
        self._step += 1
        ev = TraceEvent(
            step=self._step,
            kind=kind,
            label=label,
            elapsed_ms=round((time.perf_counter() - self._start) * 1000.0, 2),
            ok=ok,
            data=data or {},
        ).to_dict()
        self.events.append(ev)
        if self._on_event is not None:
            self._on_event({**self._context, "event": ev})
        return ev

    @property
    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._start) * 1000.0, 2)
