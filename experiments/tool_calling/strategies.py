"""Three controlled tool-calling strategies for Experiment 1.

- Strategy A (`native`): Ollama/OpenAI native `tools` field.
- Strategy B (`structured_json`): Schema-constrained JSON output (`format` in Ollama).
- Strategy C (`simplified_protocol`): Minimal `CALL <tool> <json>` text protocol
  with brace-balanced JSON extraction and small-model repair (inspired by little-coder).
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Any

from core.models import ModelConfig, ModelResponse
from core.runtime import SEQUENTIAL_COORDINATOR
from core.tools import ToolSpec, validate_tool_arguments

STRATEGIES = ["native", "structured_json", "simplified_protocol"]

STRATEGY_DESCRIPTIONS = {
    "native": "Baseline: Provider native function/tool calling via `tools` payload.",
    "structured_json": "Schema-constrained JSON output (`format` JSON Schema) forcing `{tool, arguments}`.",
    "simplified_protocol": "Minimal single-line text protocol `CALL <tool_name> <json_args>` with brace-balanced extraction.",
}


@dataclass
class ParsedCallResult:
    syntax_valid: bool
    name: str | None = None
    arguments: dict[str, Any] | None = None
    parse_error: str | None = None
    failure_category: str | None = None
    repairs: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "syntax_valid": self.syntax_valid,
            "name": self.name,
            "arguments": self.arguments,
            "parse_error": self.parse_error,
            "failure_category": self.failure_category,
            "repairs": self.repairs or [],
        }


def _describe_tools_compact(specs: list[ToolSpec]) -> str:
    lines: list[str] = []
    for spec in specs:
        props = spec.parameters.get("properties", {})
        req = set(spec.parameters.get("required", []))
        arg_desc = []
        for k, meta in props.items():
            t = meta.get("type", "any")
            mark = "required" if k in req else "optional"
            arg_desc.append(f"{k}: {t} ({mark})")
        lines.append(f"- {spec.name}({', '.join(arg_desc)}): {spec.description}")
    return "\n".join(lines)


def build_structured_json_schema(specs: list[ToolSpec]) -> dict[str, Any]:
    """Simple Ollama-compatible JSON schema constraining tool name and arguments."""
    all_arg_props: dict[str, Any] = {}
    for spec in specs:
        for k, v in spec.parameters.get("properties", {}).items():
            all_arg_props[k] = {"type": v.get("type", "string")}

    return {
        "type": "object",
        "properties": {
            "tool": {"type": "string", "enum": [s.name for s in specs]},
            "arguments": {
                "type": "object",
                "properties": all_arg_props,
            },
        },
        "required": ["tool", "arguments"],
    }


def _first_balanced_json(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    quote: str | None = None
    escaped = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = None
            continue
        if ch in ('"', "'"):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : idx + 1]
    return None


def _repair_and_parse_json(raw: str) -> tuple[dict[str, Any] | None, list[str], str | None]:
    repairs: list[str] = []
    text = raw.strip()
    if not text:
        return {}, repairs, None
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed, repairs, None
        return None, repairs, "JSON payload is not an object."
    except json.JSONDecodeError:
        pass

    fixed = text
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", fixed, re.DOTALL)
    if fence:
        fixed = fence.group(1).strip()
        repairs.append("stripped_code_fence")

    no_trailing = re.sub(r",\s*([}\]])", r"\1", fixed)
    if no_trailing != fixed:
        fixed = no_trailing
        repairs.append("removed_trailing_comma")

    if '"' not in fixed and "'" in fixed:
        fixed = fixed.replace("'", '"')
        repairs.append("single_to_double_quotes")

    missing_braces = fixed.count("{") - fixed.count("}")
    if missing_braces > 0:
        fixed = fixed + ("}" * missing_braces)
        repairs.append("closed_missing_braces")

    try:
        parsed = json.loads(fixed)
        if isinstance(parsed, dict):
            return parsed, repairs, None
        return None, repairs, "Repaired JSON payload is not an object."
    except json.JSONDecodeError as exc:
        return None, repairs, f"Invalid JSON: {exc}"


def _validate_parsed_call(name: str, arguments: Any, specs: list[ToolSpec], repairs: list[str] | None = None) -> ParsedCallResult:
    by_name = {s.name: s for s in specs}
    if name not in by_name:
        return ParsedCallResult(
            syntax_valid=False,
            name=name,
            arguments=arguments if isinstance(arguments, dict) else None,
            parse_error=f"Unknown or disallowed tool '{name}'.",
            failure_category="unknown_tool",
            repairs=repairs,
        )
    if not isinstance(arguments, dict):
        return ParsedCallResult(
            syntax_valid=False,
            name=name,
            parse_error="Tool arguments must be a JSON object.",
            failure_category="invalid_arguments",
            repairs=repairs,
        )
    err = validate_tool_arguments(by_name[name], arguments)
    if err is not None:
        return ParsedCallResult(
            syntax_valid=False,
            name=name,
            arguments=arguments,
            parse_error=err,
            failure_category="invalid_arguments",
            repairs=repairs,
        )
    return ParsedCallResult(
        syntax_valid=True,
        name=name,
        arguments=arguments,
        repairs=repairs,
    )


def build_messages(strategy: str, prompt: str, specs: list[ToolSpec]) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None, dict[str, Any] | None]:
    tool_catalog = _describe_tools_compact(specs)

    if strategy == "native":
        system = (
            "You are a precise coding assistant. You MUST accomplish the user's request by "
            "calling exactly ONE of the provided tools with accurate arguments. Do not answer in prose."
        )
        return (
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            [s.to_openai_tool() for s in specs],
            None,
        )

    if strategy == "structured_json":
        system = (
            "You are a precise coding assistant. Select exactly ONE tool to fulfill the request.\n"
            "Available tools:\n"
            f"{tool_catalog}\n\n"
            'Respond ONLY with a JSON object of the form {"tool": "<tool_name>", "arguments": {...}}. '
            "Include ONLY arguments defined for the chosen tool."
        )
        return (
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            None,
            build_structured_json_schema(specs),
        )

    if strategy == "simplified_protocol":
        system = (
            "You are a precise coding assistant. Call exactly ONE tool using this exact single-line format:\n"
            'CALL <tool_name> {"arg": "value"}\n\n'
            "Available tools:\n"
            f"{tool_catalog}\n\n"
            "Rules:\n"
            "- Output ONLY one line starting with CALL followed by the tool name and a valid JSON object of arguments.\n"
            "- If a tool needs no arguments, write: CALL run_tests {}\n"
            "- Do not add explanations or markdown fences."
        )
        return (
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            None,
            None,
        )

    raise ValueError(f"Unknown strategy: {strategy!r}")


def parse_model_output(strategy: str, response: ModelResponse, specs: list[ToolSpec]) -> ParsedCallResult:
    if not response.ok:
        return ParsedCallResult(
            syntax_valid=False,
            parse_error=response.error or "Model call failed.",
            failure_category="model_error",
        )

    if strategy == "native":
        if not response.tool_calls:
            return ParsedCallResult(
                syntax_valid=False,
                parse_error="Model emitted no native tool_calls.",
                failure_category="no_tool_call",
            )
        first = response.tool_calls[0]
        fn = first.get("function") if isinstance(first, dict) and isinstance(first.get("function"), dict) else first
        name = str((fn or {}).get("name") or "").strip()
        raw_args = (fn or {}).get("arguments", {})
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args) if raw_args.strip() else {}
            except json.JSONDecodeError as exc:
                return ParsedCallResult(
                    syntax_valid=False,
                    name=name or None,
                    parse_error=f"Malformed JSON in native tool arguments: {exc}",
                    failure_category="parse_error",
                )
        else:
            args = raw_args
        return _validate_parsed_call(name, args, specs)

    if strategy == "structured_json":
        text = response.content.strip()
        if not text:
            return ParsedCallResult(
                syntax_valid=False,
                parse_error="Empty structured JSON output.",
                failure_category="no_tool_call",
            )
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as exc:
            return ParsedCallResult(
                syntax_valid=False,
                parse_error=f"Invalid structured JSON: {exc}",
                failure_category="parse_error",
            )
        if not isinstance(obj, dict):
            return ParsedCallResult(
                syntax_valid=False,
                parse_error="Structured output root must be a JSON object.",
                failure_category="parse_error",
            )
        name = str(obj.get("tool") or "").strip()
        raw_args = obj.get("arguments", {})
        if isinstance(raw_args, dict):
            cleaned_args = {k: v for k, v in raw_args.items() if v is not None}
        else:
            cleaned_args = raw_args
        return _validate_parsed_call(name, cleaned_args, specs)

    if strategy == "simplified_protocol":
        text = response.content.strip()
        if not text:
            return ParsedCallResult(
                syntax_valid=False,
                parse_error="Empty model output.",
                failure_category="no_tool_call",
            )
        call_match = re.search(r"(?:^|\n)\s*CALL\s+([A-Za-z_]\w*)\s*(.*)", text, re.DOTALL)
        if call_match:
            name = call_match.group(1).strip()
            tail = call_match.group(2).strip()
            json_blob = _first_balanced_json(tail) if "{" in tail else "{}"
            if json_blob is None:
                json_blob = tail[tail.find("{") :] if "{" in tail else tail
            args, repairs, err = _repair_and_parse_json(json_blob)
            if err is not None:
                return ParsedCallResult(
                    syntax_valid=False,
                    name=name,
                    parse_error=err,
                    failure_category="parse_error",
                    repairs=repairs,
                )
            return _validate_parsed_call(name, args, specs, repairs=repairs)

        known_names = {s.name for s in specs}
        blob = _first_balanced_json(text)
        if blob:
            obj, repairs, err = _repair_and_parse_json(blob)
            if err is None and isinstance(obj, dict):
                cand_name = str(obj.get("tool") or obj.get("name") or "").strip()
                if cand_name in known_names:
                    cand_args = obj.get("arguments")
                    if cand_args is None:
                        cand_args = obj.get("input", {})
                    return _validate_parsed_call(
                        cand_name, cand_args, specs, repairs=[*repairs, "recovered_json_object"]
                    )

        return ParsedCallResult(
            syntax_valid=False,
            parse_error="Output did not match `CALL <tool_name> <json_args>` protocol.",
            failure_category="no_tool_call",
        )

    raise ValueError(f"Unknown strategy: {strategy!r}")


def execute_strategy_call(
    strategy: str,
    config: ModelConfig,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    schema: dict[str, Any] | None,
) -> ModelResponse:
    return SEQUENTIAL_COORDINATOR.call_sequential(config, messages, tools=tools, response_schema=schema)
