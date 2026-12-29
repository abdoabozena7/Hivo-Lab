"""Role-config builders shared by the CLI and experiment scripts (planner and worker identities stay separate)."""

from __future__ import annotations

from typing import Any

from .track_a import planner_config
from .types import ROLE_WORKER, RoleConfig, SamplingConfig

DEFAULT_WORKER_MODEL = "qwen2.5-coder:7b"


def worker_config(
    *,
    model: str = DEFAULT_WORKER_MODEL,
    think: str | bool | None = None,
    num_ctx: int = 16384,
    num_predict: int = 4096,
    temperature: float | None = 0.2,
    top_p: float | None = 0.9,
    top_k: int | None = None,
    repeat_penalty: float | None = None,
    seed: int | None = None,
    placement: dict[str, Any] | None = None,
    stall_timeout_s: float = 300.0,
    hard_ceiling_s: float | None = None,
    label: str = "",
) -> RoleConfig:
    return RoleConfig(
        role=ROLE_WORKER,
        model=model,
        think=think,
        num_ctx=num_ctx,
        num_predict=num_predict,
        sampling=SamplingConfig(temperature=temperature, top_p=top_p, top_k=top_k, repeat_penalty=repeat_penalty,
                                seed=seed),
        placement=dict(placement or {}),
        stall_timeout_s=stall_timeout_s,
        hard_ceiling_s=hard_ceiling_s,
        label=label,
    )


__all__ = ["DEFAULT_WORKER_MODEL", "planner_config", "worker_config"]
