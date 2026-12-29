"""Track A tooling: make local gpt-oss High return a useful plan.

Each probe streams one planner request through the local-only transport, prints a progress line every
`progress_every_s`, and writes a complete JSON record (effective request, stop class, visible text,
reasoning statistics without text, telemetry) under `results/local_adaptive/raw/track_a/`.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from .planner import classify_planner_result, render_planner_prompt
from .residency import ModelSwitcher
from .transport import StreamResult, stream_chat
from .types import RAW_DIR, ROLE_PLANNER, RoleConfig, SamplingConfig, canonical_json, sha256_text

TRACK_A_DIR = RAW_DIR / "track_a"
POSITIVE_CONTROL_PROMPT_SHA256 = "945a41ec888c93abc6590b8c08303ad41029dce72341fe2765b79545a8e03386"


def planner_config(
    *,
    think: str = "high",
    num_ctx: int = 32768,
    num_predict: int = 16384,
    temperature: float | None = 1.0,
    top_p: float | None = None,
    top_k: int | None = None,
    min_p: float | None = None,
    repeat_penalty: float | None = None,
    seed: int | None = 42,
    placement: dict[str, Any] | None = None,
    stall_timeout_s: float = 900.0,
    hard_ceiling_s: float | None = None,
    model: str = "gpt-oss:20b",
    label: str = "",
) -> RoleConfig:
    return RoleConfig(
        role=ROLE_PLANNER,
        model=model,
        think=think,
        num_ctx=num_ctx,
        num_predict=num_predict,
        sampling=SamplingConfig(temperature=temperature, top_p=top_p, top_k=top_k, min_p=min_p,
                                repeat_penalty=repeat_penalty, seed=seed),
        placement=dict(placement or {}),
        stall_timeout_s=stall_timeout_s,
        hard_ceiling_s=hard_ceiling_s,
        label=label,
    )


def positive_control_messages() -> list[dict[str, Any]]:
    """Rebuild the exact Experiment 7 AP-D03 natural-language High input (read-only reuse of Exp 7 code)."""
    from experiments.adaptive_prompting.cases import get_adaptive_cases
    from experiments.adaptive_prompting.study2 import build_study2_prompt

    case = next(c for c in get_adaptive_cases() if c.id == "AP-D03")
    prompt, meta = build_study2_prompt(case, "natural_language")
    if meta["prompt_sha256"] != POSITIVE_CONTROL_PROMPT_SHA256:
        raise RuntimeError("Positive-control prompt no longer matches the recorded Experiment 7 input")
    return [{"role": "user", "content": prompt}]


def positive_control_config(**overrides: Any) -> RoleConfig:
    """The original effective request: think high, T=1.0, num_predict 8192, num_ctx 16384, seed 42, num_gpu 10, mmap."""
    base = planner_config(num_ctx=16384, num_predict=8192, temperature=1.0, seed=42,
                          placement={"num_gpu": 10, "use_mmap": True}, stall_timeout_s=900.0,
                          label="positive_control_exact")
    return replace(base, **overrides) if overrides else base


def ap_task_request(case_id: str) -> str:
    from experiments.adaptive_prompting.cases import get_adaptive_cases

    case = next(c for c in get_adaptive_cases() if c.id == case_id)
    if case.split != "dev":
        raise ValueError("Track A may only use public development tasks")
    return case.task


def _progress_printer(label: str, every_s: float) -> Any:
    state = {"last": 0.0, "start": time.monotonic()}

    def on_progress(progress: dict[str, Any]) -> None:
        now = time.monotonic()
        if now - state["last"] >= every_s:
            state["last"] = now
            elapsed = now - state["start"]
            chunks = progress["thinking_chunks"] + progress["content_chunks"]
            print(f"[{label}] t={elapsed:.0f}s thinking_chunks={progress['thinking_chunks']} "
                  f"content_chunks={progress['content_chunks']} ~{chunks / max(elapsed, 1):.2f} chunks/s",
                  flush=True)

    return on_progress


def run_probe(label: str, cfg: RoleConfig, messages: list[dict[str, Any]], *, note: str = "",
              switch: bool = True, progress_every_s: float = 120.0, out_dir: Path = TRACK_A_DIR,
              cancel_event: threading.Event | None = None) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    switch_event = None
    if switch:
        switch_event = ModelSwitcher(cfg.base_url, foreign_policy="wait", foreign_wait_s=120.0).switch_to(cfg).to_dict()
        if not switch_event.get("ok"):
            raise RuntimeError(f"model switch failed for {cfg.model}: {switch_event.get('error')}")
    started = time.time()
    result: StreamResult = stream_chat(cfg, messages, cancel_event=cancel_event,
                                       on_progress=_progress_printer(label, progress_every_s))
    usable, failure = classify_planner_result(result)
    record = {
        "label": label,
        "note": note,
        "started_unix": started,
        "role_config": cfg.to_dict(),
        "messages": messages,
        "messages_sha256": sha256_text(canonical_json(messages)),
        "switch_event": switch_event,
        "usable": usable,
        "failure": failure,
        "result": result.to_dict(),
    }
    path = out_dir / f"{label}.json"
    path.write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    th = result.thinking
    print(f"PROBE_DONE {label} stop={result.stop_class} done_reason={result.done_reason} usable={usable} "
          f"failure={failure} eval_count={result.eval_count} prompt_tokens={result.prompt_eval_count} "
          f"visible_chars={len(result.content)} first_content_s={(result.first_content_ms or 0) / 1000:.1f} "
          f"wall_s={result.wall_ms / 1000:.1f} eval_tps={result.eval_tps} thinking_chars={th.get('chars')} "
          f"thinking_compress={th.get('compression_ratio')} thinking_repeat_lines={th.get('repeated_line_ratio')} "
          f"error={result.error}", flush=True)
    return record


def qualify_placement(cfg: RoleConfig, *, label: str, out_dir: Path = TRACK_A_DIR) -> dict[str, Any]:
    """Load the planner with its real context/placement, then time a short visible-only generation."""
    probe_cfg = replace(cfg, think="low", num_predict=256, label=f"{label}_qualification")
    messages = [{"role": "user", "content": "List five prime numbers greater than 100, separated by commas."}]
    return run_probe(label, probe_cfg, messages, note="placement qualification (think low, 256 tokens)",
                     switch=True, progress_every_s=60.0, out_dir=out_dir)


def planner_v1_messages(request: str, version: str = "v1") -> list[dict[str, Any]]:
    return [{"role": "user", "content": render_planner_prompt(request, version)}]
