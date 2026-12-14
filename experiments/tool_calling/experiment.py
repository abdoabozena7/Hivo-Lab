"""Experiment 1 runner: compares tool-calling strategies under controlled conditions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile
import threading
from typing import Any

from core.metrics import CaseResult, capture_resources, export_run_json, make_run_record, save_run
from core.models import DEFAULT_OLLAMA_URL, ModelConfig
from core.runner import EventCallback, EventRecorder, RunCancelled
from core.tools import TOOL_SPECS, ToolResult, execute_tool, get_tool_specs, materialize_files
from experiments.tool_calling.cases import ToolCallingCase, get_cases
from experiments.tool_calling.strategies import (
    STRATEGIES,
    STRATEGY_DESCRIPTIONS,
    build_messages,
    execute_strategy_call,
    parse_model_output,
)

EXPERIMENT_ID = "tool_calling"
EXPERIMENT_META = {
    "id": EXPERIMENT_ID,
    "title": "Experiment 1 — Small Model Tool Calling",
    "question": "Can we improve a small model's ability to execute tools reliably without changing or retraining the model?",
    "strategies": [
        {"id": s, "label": s.replace("_", " ").title(), "description": STRATEGY_DESCRIPTIONS[s]}
        for s in STRATEGIES
    ],
    "default_tools": list(TOOL_SPECS.keys()),
}


def run_single_case(
    case: ToolCallingCase,
    strategy: str,
    model_config: ModelConfig,
    *,
    allowed_tools: list[str] | None = None,
    max_retries: int = 1,
    trial: int = 1,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> CaseResult:
    specs = get_tool_specs(allowed_tools)
    recorder = EventRecorder(
        context={"experiment": EXPERIMENT_ID, "strategy": strategy, "case_id": case.case_id, "trial": trial},
        on_event=on_event,
        cancel_event=cancel_event,
    )

    recorder.emit(
        "input",
        f"Case {case.case_id} ({case.split})",
        data={
            "case_id": case.case_id,
            "title": case.title,
            "split": case.split,
            "prompt": case.prompt,
            "strategy": strategy,
            "model": model_config.model,
            "allowed_tools": [s.name for s in specs],
            "files": sorted(case.files.keys()),
        },
    )

    messages, tools_payload, schema_payload = build_messages(strategy, case.prompt, specs)

    total_in_tokens: list[int] = []
    total_out_tokens: list[int] = []
    costs: list[float] = []
    retries = 0
    parsed = None
    last_response = None

    for attempt in range(max_retries + 1):
        recorder.check_cancelled()
        recorder.emit(
            "model_request",
            f"Model request (attempt {attempt + 1})",
            data={
                "attempt": attempt + 1,
                "model": model_config.model,
                "provider": model_config.provider,
                "messages": messages,
                "tools": tools_payload,
                "response_schema": schema_payload,
            },
        )

        resp = execute_strategy_call(strategy, model_config, messages, tools_payload, schema_payload)
        last_response = resp
        if resp.input_tokens is not None:
            total_in_tokens.append(resp.input_tokens)
        if resp.output_tokens is not None:
            total_out_tokens.append(resp.output_tokens)
        if resp.cost_usd is not None:
            costs.append(resp.cost_usd)

        recorder.emit(
            "model_response",
            f"Model response ({resp.latency_ms} ms)",
            ok=resp.ok,
            data={
                "attempt": attempt + 1,
                "ok": resp.ok,
                "latency_ms": resp.latency_ms,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "content": resp.content,
                "tool_calls": resp.tool_calls,
                "error": resp.error,
                "raw_response": resp.raw_response,
            },
        )

        parsed = parse_model_output(strategy, resp, specs)
        recorder.emit(
            "tool_call",
            f"Parsed call: {parsed.name or 'invalid'}",
            ok=parsed.syntax_valid,
            data=parsed.to_dict(),
        )

        if parsed.syntax_valid or attempt >= max_retries or not resp.ok:
            break

        retries += 1
        messages = [
            *messages,
            {"role": "assistant", "content": resp.content or json.dumps(resp.tool_calls)},
            {
                "role": "user",
                "content": (
                    f"Your previous tool call was invalid: {parsed.parse_error}. "
                    "Retry once using the exact required tool protocol and schema."
                ),
            },
        ]

    assert parsed is not None
    assert last_response is not None

    with tempfile.TemporaryDirectory(prefix="hivo_exp1_") as tmp:
        ws = materialize_files(Path(tmp), case.files)
        if parsed.syntax_valid and parsed.name is not None and parsed.arguments is not None:
            recorder.check_cancelled()
            tool_res = execute_tool(
                ws,
                parsed.name,
                parsed.arguments,
                allowed_tools=[s.name for s in specs],
            )
            recorder.emit(
                "tool_execution",
                f"Executed {parsed.name}",
                ok=tool_res.ok,
                data=tool_res.to_dict(),
            )
            validation = case.validator(ws, {"name": parsed.name, "arguments": parsed.arguments}, tool_res)
            tool_exec_ok = tool_res.ok
        else:
            tool_res = ToolResult(
                ok=False,
                tool=parsed.name or "<none>",
                error=parsed.parse_error or "Skipped execution due to invalid tool call.",
                error_code=parsed.failure_category or "parse_error",
            )
            recorder.emit(
                "tool_execution",
                "Skipped (invalid tool call)",
                ok=False,
                data=tool_res.to_dict(),
            )
            validation = {
                "passed": False,
                "checks": {"syntax_valid": False},
                "failure_reason": parsed.failure_category or "parse_error",
            }
            tool_exec_ok = False

    passed = bool(validation.get("passed"))
    failure_cat = None if passed else (validation.get("failure_reason") or parsed.failure_category or "validation_failed")

    recorder.emit(
        "validation",
        "Validation PASSED" if passed else f"Validation FAILED ({failure_cat})",
        ok=passed,
        data=validation,
    )
    recorder.emit(
        "result",
        "PASS" if passed else f"FAIL: {failure_cat}",
        ok=passed,
        data={
            "task_success": passed,
            "syntax_valid": parsed.syntax_valid,
            "tool_execution_ok": tool_exec_ok,
            "failure_category": failure_cat,
            "retries": retries,
            "duration_ms": recorder.elapsed_ms,
        },
    )

    return CaseResult(
        case_id=case.case_id,
        split=case.split,
        strategy=strategy,
        trial=trial,
        task_success=passed,
        syntax_valid=parsed.syntax_valid,
        tool_execution_ok=tool_exec_ok,
        failure_category=failure_cat,
        input_tokens=sum(total_in_tokens) if total_in_tokens else None,
        output_tokens=sum(total_out_tokens) if total_out_tokens else None,
        duration_ms=recorder.elapsed_ms,
        retries=retries,
        cost_usd=round(sum(costs), 6) if costs else None,
        validation=validation,
        events=recorder.events,
        extra={"title": case.title, "expected_tool": case.expected_tool},
    )


def run_experiment(
    *,
    model: str = "qwen2.5-coder:1.5b",
    provider: str = "ollama",
    base_url: str = DEFAULT_OLLAMA_URL,
    api_key: str | None = None,
    strategies: list[str] | None = None,
    case_ids: list[str] | None = None,
    split: str | None = None,
    allowed_tools: list[str] | None = None,
    max_retries: int = 1,
    trials: int = 1,
    temperature: float = 0.0,
    num_ctx: int = 4096,
    persist: bool = True,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    selected_strategies = strategies or list(STRATEGIES)
    selected_cases = get_cases(case_ids=case_ids, split=split)
    model_cfg = ModelConfig(
        model=model,
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        temperature=temperature,
        max_tokens=256,
        num_ctx=num_ctx,
        timeout_seconds=120.0,
    )

    res_before = capture_resources()
    results: list[CaseResult] = []
    status = "completed"

    try:
        for strategy in selected_strategies:
            for trial in range(1, trials + 1):
                for case in selected_cases:
                    if cancel_event is not None and cancel_event.is_set():
                        raise RunCancelled()
                    case_result = run_single_case(
                        case,
                        strategy,
                        model_cfg,
                        allowed_tools=allowed_tools,
                        max_retries=max_retries,
                        trial=trial,
                        on_event=on_event,
                        cancel_event=cancel_event,
                    )
                    results.append(case_result)
    except RunCancelled:
        status = "cancelled"

    res_after = capture_resources()
    record = make_run_record(
        experiment=EXPERIMENT_ID,
        config={
            "model": model,
            "provider": provider,
            "base_url": base_url,
            "strategies": selected_strategies,
            "case_ids": [c.case_id for c in selected_cases],
            "split": split or "all",
            "allowed_tools": allowed_tools or list(TOOL_SPECS.keys()),
            "max_retries": max_retries,
            "trials": trials,
            "temperature": temperature,
            "num_ctx": num_ctx,
        },
        case_results=results,
        resources_before=res_before,
        resources_after=res_after,
        status=status,
        run_id=run_id,
    )
    if persist:
        save_run(record)
        export_run_json(record)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Experiment 1: Small Model Tool Calling")
    parser.add_argument("--model", default="qwen2.5-coder:1.5b")
    parser.add_argument("--strategies", nargs="+", default=STRATEGIES)
    parser.add_argument("--split", choices=["dev", "held_out", "all"], default="all")
    parser.add_argument("--trials", type=int, default=1)
    parser.add_argument("--max-retries", type=int, default=1)
    args = parser.parse_args()

    record = run_experiment(
        model=args.model,
        strategies=args.strategies,
        split=None if args.split == "all" else args.split,
        trials=args.trials,
        max_retries=args.max_retries,
    )
    print(json.dumps({"run_id": record["run_id"], "summaries": record["summaries"]}, indent=2))


if __name__ == "__main__":
    main()
