"""Experiment 3 runner: compares Search-and-Replace vs Unified Diff vs Hashline editing.

Performs strict 5-point independent verification on the actual filesystem:
1. intended_file_modified (and no unrelated files changed)
2. correct_lines_modified (edits fall within expected line window)
3. unrelated_content_untouched (all required untouched snippets preserved verbatim)
4. syntax_valid (ast.parse succeeds)
5. behavior_tests_pass (independent pytest suite passes)
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import tempfile
import threading
from typing import Any

from core.metrics import CaseResult, capture_resources, export_run_json, make_run_record, save_run
from core.models import DEFAULT_OLLAMA_URL, ModelConfig
from core.runtime import SEQUENTIAL_COORDINATOR
call_model = SEQUENTIAL_COORDINATOR.call_sequential
from core.runner import EventCallback, EventRecorder, RunCancelled
from core.tools import execute_tool, materialize_files
from experiments.code_editing.cases import CodeEditingCase, get_cases
from experiments.code_editing.mechanisms import (
    STRATEGIES,
    STRATEGY_DESCRIPTIONS,
    EditApplyResult,
    apply_hashline_ops,
    apply_search_replace,
    apply_unified_diff,
    format_hashline,
)

EXPERIMENT_ID = "code_editing"
EXPERIMENT_META = {
    "id": EXPERIMENT_ID,
    "title": "Experiment 3 — Reliable Code Editing",
    "question": "Which editing mechanism allows small models to modify code most reliably without corrupting surrounding lines?",
    "strategies": [
        {"id": s, "label": s.replace("_", " ").title(), "description": STRATEGY_DESCRIPTIONS[s]}
        for s in STRATEGIES
    ],
}

SEARCH_REPLACE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "old_text": {"type": "string"},
        "new_text": {"type": "string"},
    },
    "required": ["old_text", "new_text"],
}

UNIFIED_DIFF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "diff": {"type": "string"},
    },
    "required": ["diff"],
}

HASHLINE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ops": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["replace", "insert_after", "delete"]},
                    "start_ref": {"type": "string"},
                    "end_ref": {"type": "string"},
                    "new_lines": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["op", "start_ref", "new_lines"],
            },
        }
    },
    "required": ["ops"],
}


def _build_edit_request(strategy: str, case: CodeEditingCase, content: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if strategy == "search_replace":
        system = (
            "You are a precise code editor. Emit JSON `{\"old_text\": \"...\", \"new_text\": \"...\"}`. "
            "`old_text` MUST match the target file verbatim and uniquely (include surrounding context lines if needed)."
        )
        user = (
            f"Objective: {case.prompt}\n\n"
            f"Target file: `{case.target_file}`\n"
            f"```python\n{content}```"
        )
        return [{"role": "system", "content": system}, {"role": "user", "content": user}], SEARCH_REPLACE_SCHEMA

    if strategy == "unified_diff":
        numbered = "\n".join(f"{i:2d}| {ln}" for i, ln in enumerate(content.splitlines(), start=1))
        system = (
            "You are a precise code editor. Emit JSON `{\"diff\": \"...\"}` containing a valid unified diff "
            "with `@@ -start,count +start,count @@` hunk headers, 1-2 unchanged context lines prefixed by a single space ` `, "
            "removed lines prefixed by `-`, and added lines prefixed by `+`."
        )
        user = (
            f"Objective: {case.prompt}\n\n"
            f"Target file: `{case.target_file}` (line numbers shown for reference only, do NOT include line numbers in the diff):\n"
            f"```python\n{numbered}\n```"
        )
        return [{"role": "system", "content": system}, {"role": "user", "content": user}], UNIFIED_DIFF_SCHEMA

    if strategy == "hashline":
        hashed = format_hashline(content)
        system = (
            "You are a precise code editor using Hashline anchors. Each file line is shown as `LINE:HASH|content`.\n"
            'Emit JSON `{"ops": [{"op": "replace"|"insert_after"|"delete", "start_ref": "LINE:HASH", "end_ref": "LINE:HASH", "new_lines": ["..."]}]}`.\n'
            "Rules:\n"
            "- Copy `LINE:HASH` EXACTLY from the displayed file.\n"
            "- `replace`: replaces inclusive lines `start_ref`..`end_ref` with `new_lines`.\n"
            "- `insert_after`: inserts `new_lines` immediately after `start_ref` (keep `end_ref` equal to `start_ref`).\n"
            "- `delete`: removes inclusive lines `start_ref`..`end_ref` (`new_lines`: []).\n"
            "- Do NOT include `LINE:HASH|` prefixes inside `new_lines`; preserve exact Python indentation."
        )
        user = (
            f"Objective: {case.prompt}\n\n"
            f"Target file: `{case.target_file}`\n"
            f"```\n{hashed}\n```"
        )
        return [{"role": "system", "content": system}, {"role": "user", "content": user}], HASHLINE_SCHEMA

    raise ValueError(f"Unknown strategy: {strategy!r}")


def _verify_filesystem(
    ws: Path,
    case: CodeEditingCase,
    original_files: dict[str, str],
    changed_lines: list[int],
) -> dict[str, Any]:
    target_path = ws / case.target_file
    final_code = target_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    orig_code = original_files[case.target_file].replace("\r\n", "\n")

    intended_modified = final_code != orig_code
    other_files_untouched = all(
        (ws / rel).read_text(encoding="utf-8").replace("\r\n", "\n") == text.replace("\r\n", "\n")
        for rel, text in original_files.items()
        if rel != case.target_file
    )
    lo, hi = case.expected_changed_range
    # Allow +/-1 line slack for adjacent blank line / context boundary
    correct_lines = bool(changed_lines) and all((lo - 1) <= ln <= (hi + 1) for ln in changed_lines)
    unrelated_untouched = all(snippet in final_code for snippet in case.untouched_snippets)

    syntax_ok = True
    syntax_err: str | None = None
    try:
        ast.parse(final_code)
    except SyntaxError as exc:
        syntax_ok = False
        syntax_err = f"{exc.msg} (line {exc.lineno})"

    test_res = execute_tool(ws, "run_tests", {"target": case.test_file_path}, test_timeout_seconds=15.0)
    behavior_ok = bool(test_res.ok and test_res.evidence.get("passed") is True)

    checks = {
        "intended_file_modified": intended_modified and other_files_untouched,
        "correct_lines_modified": correct_lines,
        "unrelated_content_untouched": unrelated_untouched,
        "syntax_valid": syntax_ok,
        "behavior_tests_pass": behavior_ok,
    }
    passed = all(checks.values())
    reason: str | None = None
    if not passed:
        for k, v in checks.items():
            if not v:
                reason = f"failed_{k}"
                break

    return {
        "passed": passed,
        "checks": checks,
        "changed_lines": changed_lines,
        "expected_range": list(case.expected_changed_range),
        "syntax_error": syntax_err,
        "test_output": test_res.output[:500] if test_res.output else test_res.error,
        "failure_reason": reason,
    }


def run_single_case(
    case: CodeEditingCase,
    strategy: str,
    model_config: ModelConfig,
    *,
    max_retries: int = 1,
    trial: int = 1,
    on_event: EventCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> CaseResult:
    recorder = EventRecorder(
        context={"experiment": EXPERIMENT_ID, "strategy": strategy, "case_id": case.case_id, "trial": trial},
        on_event=on_event,
        cancel_event=cancel_event,
    )

    recorder.emit(
        "input",
        f"Case {case.case_id} ({strategy})",
        data={
            "case_id": case.case_id,
            "title": case.title,
            "split": case.split,
            "target_file": case.target_file,
            "prompt": case.prompt,
            "strategy": strategy,
            "model": model_config.model,
        },
    )

    orig_target_content = case.source_files[case.target_file]
    messages, schema = _build_edit_request(strategy, case, orig_target_content)

    in_tokens: list[int] = []
    out_tokens: list[int] = []
    costs: list[float] = []
    retries = 0
    syntax_valid = False
    apply_res = EditApplyResult(ok=False, error="No edit attempted.", failure_category="no_edit")

    for attempt in range(max_retries + 1):
        recorder.check_cancelled()
        recorder.emit(
            "model_request",
            f"Edit request (attempt {attempt + 1})",
            data={"attempt": attempt + 1, "model": model_config.model, "messages": messages, "response_schema": schema},
        )

        resp = call_model(model_config, messages, response_schema=schema)
        if resp.input_tokens is not None:
            in_tokens.append(resp.input_tokens)
        if resp.output_tokens is not None:
            out_tokens.append(resp.output_tokens)
        if resp.cost_usd is not None:
            costs.append(resp.cost_usd)

        recorder.emit(
            "model_response",
            f"Edit response ({resp.latency_ms} ms)",
            ok=resp.ok,
            data={
                "attempt": attempt + 1,
                "model": model_config.model,
                "latency_ms": resp.latency_ms,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
                "content": resp.content,
                "error": resp.error,
            },
        )

        parsed_payload: dict[str, Any] | None = None
        parse_err: str | None = None
        if not resp.ok:
            parse_err = resp.error or "Model request failed."
            apply_res = EditApplyResult(ok=False, error=parse_err, failure_category="model_error")
        else:
            try:
                obj = json.loads(resp.content)
                if isinstance(obj, dict):
                    parsed_payload = obj
                    syntax_valid = True
                else:
                    parse_err = "JSON root must be an object."
            except json.JSONDecodeError as exc:
                parse_err = f"Invalid JSON: {exc}"

        recorder.emit(
            "tool_call",
            f"Parsed {strategy} payload",
            ok=parsed_payload is not None,
            data={"strategy": strategy, "arguments": parsed_payload, "parse_error": parse_err},
        )

        if parsed_payload is not None:
            if strategy == "search_replace":
                apply_res = apply_search_replace(
                    case.target_file,
                    orig_target_content,
                    str(parsed_payload.get("old_text", "")),
                    str(parsed_payload.get("new_text", "")),
                )
            elif strategy == "unified_diff":
                apply_res = apply_unified_diff(
                    case.target_file,
                    orig_target_content,
                    str(parsed_payload.get("diff", "")),
                )
            elif strategy == "hashline":
                apply_res = apply_hashline_ops(
                    case.target_file,
                    orig_target_content,
                    parsed_payload.get("ops", []),
                )
        else:
            apply_res = EditApplyResult(ok=False, error=parse_err, failure_category="parse_error")

        recorder.emit(
            "tool_execution",
            f"Apply {strategy}: {'OK' if apply_res.ok else apply_res.failure_category}",
            ok=apply_res.ok,
            data={
                "tool": strategy,
                "ok": apply_res.ok,
                "diff": apply_res.diff,
                "changed_lines": apply_res.changed_line_numbers,
                "error": apply_res.error,
                "failure_category": apply_res.failure_category,
            },
        )

        if apply_res.ok or attempt >= max_retries or not resp.ok:
            break

        retries += 1
        messages = [
            *messages,
            {"role": "assistant", "content": resp.content},
            {
                "role": "user",
                "content": (
                    f"Your edit failed to apply ({apply_res.failure_category}): {apply_res.error}\n"
                    "Retry once with an exact, unambiguous edit."
                ),
            },
        ]

    with tempfile.TemporaryDirectory(prefix="hivo_exp3_") as tmp:
        ws = materialize_files(Path(tmp), {**case.source_files, case.test_file_path: case.test_file_content})

        if apply_res.ok and apply_res.new_content is not None:
            (ws / case.target_file).write_text(apply_res.new_content, encoding="utf-8", newline="\n")
            validation = _verify_filesystem(ws, case, case.source_files, apply_res.changed_line_numbers or [])
        else:
            validation = {
                "passed": False,
                "checks": {
                    "intended_file_modified": False,
                    "correct_lines_modified": False,
                    "unrelated_content_untouched": True,
                    "syntax_valid": True,
                    "behavior_tests_pass": False,
                },
                "failure_reason": apply_res.failure_category or "edit_apply_failed",
            }

    passed = bool(validation.get("passed"))
    failure_cat = None if passed else (validation.get("failure_reason") or apply_res.failure_category or "validation_failed")

    recorder.emit(
        "validation",
        "5-Point Verification PASSED" if passed else f"Verification FAILED ({failure_cat})",
        ok=passed,
        data=validation,
    )
    recorder.emit(
        "result",
        "PASS" if passed else f"FAIL: {failure_cat}",
        ok=passed,
        data={"task_success": passed, "apply_ok": apply_res.ok, "retries": retries, "duration_ms": recorder.elapsed_ms},
    )

    return CaseResult(
        case_id=case.case_id,
        split=case.split,
        strategy=strategy,
        trial=trial,
        task_success=passed,
        syntax_valid=syntax_valid,
        tool_execution_ok=apply_res.ok,
        failure_category=failure_cat,
        input_tokens=sum(in_tokens) if in_tokens else None,
        output_tokens=sum(out_tokens) if out_tokens else None,
        duration_ms=recorder.elapsed_ms,
        retries=retries,
        cost_usd=round(sum(costs), 6) if costs else None,
        validation=validation,
        events=recorder.events,
        extra={"title": case.title, "target_file": case.target_file, "diff": apply_res.diff},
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
        max_tokens=512,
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
                    results.append(
                        run_single_case(
                            case,
                            strategy,
                            model_cfg,
                            max_retries=max_retries,
                            trial=trial,
                            on_event=on_event,
                            cancel_event=cancel_event,
                        )
                    )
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
    parser = argparse.ArgumentParser(description="Run Experiment 3: Reliable Code Editing")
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
