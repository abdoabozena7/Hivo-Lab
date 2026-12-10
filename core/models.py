"""Minimal model interface supporting local Ollama and OpenAI-compatible endpoints."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import socket
import time
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


@dataclass(frozen=True)
class ModelConfig:
    """Explicit configuration for a single model call."""

    model: str
    provider: str = "ollama"  # "ollama" | "openai_compatible"
    base_url: str = DEFAULT_OLLAMA_URL
    api_key: str | None = None
    temperature: float = 0.0
    max_tokens: int = 512
    num_ctx: int | None = 4096
    timeout_seconds: float = 120.0
    seed: int | None = 42

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if data["api_key"]:
            data["api_key"] = "***"
        return data


@dataclass
class ModelResponse:
    """Observable result of a model request, including raw payloads and measured metrics."""

    ok: bool
    provider: str
    model: str
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float = 0.0
    cost_usd: float | None = None
    raw_request: dict[str, Any] = field(default_factory=dict)
    raw_response: dict[str, Any] | str | None = None
    error: str | None = None
    error_type: str | None = None
    http_status: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str],
    timeout_seconds: float,
) -> tuple[int, dict[str, Any] | str]:
    body = json.dumps(payload).encode("utf-8")
    req = urlrequest.Request(url, data=body, headers=headers, method="POST")
    with urlrequest.urlopen(req, timeout=timeout_seconds) as resp:
        raw_bytes = resp.read()
        text = raw_bytes.decode("utf-8", errors="replace")
        try:
            return resp.status, json.loads(text)
        except json.JSONDecodeError:
            return resp.status, text


def _build_ollama_request(
    config: ModelConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    response_schema: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], dict[str, str]]:
    base = config.base_url.rstrip("/")
    url = f"{base}/api/chat"
    options: dict[str, Any] = {
        "temperature": config.temperature,
        "num_predict": config.max_tokens,
    }
    if config.num_ctx is not None:
        options["num_ctx"] = config.num_ctx
    if config.seed is not None:
        options["seed"] = config.seed

    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "stream": False,
        "options": options,
    }
    if tools:
        payload["tools"] = tools
    if response_schema is not None:
        payload["format"] = response_schema

    headers = {"Content-Type": "application/json"}
    return url, payload, headers


def _build_openai_request(
    config: ModelConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    response_schema: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any], dict[str, str]]:
    base = config.base_url.rstrip("/")
    url = base if base.endswith("/chat/completions") else f"{base}/v1/chat/completions"
    payload: dict[str, Any] = {
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
    }
    if config.seed is not None:
        payload["seed"] = config.seed
    if tools:
        payload["tools"] = tools
    if response_schema is not None:
        payload["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "hivo_lab_response",
                "strict": True,
                "schema": response_schema,
            },
        }

    headers = {"Content-Type": "application/json"}
    if config.api_key:
        headers["Authorization"] = f"Bearer {config.api_key}"
    return url, payload, headers


def _parse_ollama_response(
    config: ModelConfig,
    raw_request: dict[str, Any],
    raw_response: dict[str, Any] | str,
    latency_ms: float,
    http_status: int,
) -> ModelResponse:
    if not isinstance(raw_response, dict):
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=raw_request,
            raw_response=raw_response,
            error="Ollama returned non-JSON response",
            error_type="invalid_response",
            http_status=http_status,
        )
    if "error" in raw_response:
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=raw_request,
            raw_response=raw_response,
            error=str(raw_response["error"]),
            error_type="provider_error",
            http_status=http_status,
        )

    message = raw_response.get("message") or {}
    content = message.get("content") or ""
    tool_calls = message.get("tool_calls") or []
    input_tokens = raw_response.get("prompt_eval_count")
    output_tokens = raw_response.get("eval_count")

    return ModelResponse(
        ok=True,
        provider=config.provider,
        model=config.model,
        content=content if isinstance(content, str) else str(content),
        tool_calls=tool_calls if isinstance(tool_calls, list) else [],
        input_tokens=int(input_tokens) if isinstance(input_tokens, int) else None,
        output_tokens=int(output_tokens) if isinstance(output_tokens, int) else None,
        latency_ms=latency_ms,
        cost_usd=0.0 if config.base_url.startswith(("http://127.0.0.1", "http://localhost")) else None,
        raw_request=raw_request,
        raw_response=raw_response,
        http_status=http_status,
    )


def _parse_openai_response(
    config: ModelConfig,
    raw_request: dict[str, Any],
    raw_response: dict[str, Any] | str,
    latency_ms: float,
    http_status: int,
) -> ModelResponse:
    if not isinstance(raw_response, dict):
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=raw_request,
            raw_response=raw_response,
            error="OpenAI-compatible endpoint returned non-JSON response",
            error_type="invalid_response",
            http_status=http_status,
        )

    choices = raw_response.get("choices") or []
    if not choices or not isinstance(choices, list):
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=raw_request,
            raw_response=raw_response,
            error="Response contained no choices",
            error_type="invalid_response",
            http_status=http_status,
        )

    message = (choices[0] or {}).get("message") or {}
    content = message.get("content") or ""
    tool_calls = message.get("tool_calls") or []
    usage = raw_response.get("usage") or {}
    in_tok = usage.get("prompt_tokens")
    out_tok = usage.get("completion_tokens")

    return ModelResponse(
        ok=True,
        provider=config.provider,
        model=config.model,
        content=content if isinstance(content, str) else str(content),
        tool_calls=tool_calls if isinstance(tool_calls, list) else [],
        input_tokens=int(in_tok) if isinstance(in_tok, int) else None,
        output_tokens=int(out_tok) if isinstance(out_tok, int) else None,
        latency_ms=latency_ms,
        cost_usd=0.0 if config.base_url.startswith(("http://127.0.0.1", "http://localhost")) else None,
        raw_request=raw_request,
        raw_response=raw_response,
        http_status=http_status,
    )


def call_model(
    config: ModelConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    response_schema: dict[str, Any] | None = None,
) -> ModelResponse:
    """Send a chat request to Ollama or an OpenAI-compatible endpoint."""
    if config.provider == "ollama":
        url, payload, headers = _build_ollama_request(
            config, messages, tools=tools, response_schema=response_schema
        )
    elif config.provider == "openai_compatible":
        url, payload, headers = _build_openai_request(
            config, messages, tools=tools, response_schema=response_schema
        )
    else:
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            error=f"Unsupported provider: {config.provider!r}",
            error_type="config_error",
        )

    start = time.perf_counter()
    try:
        status, raw_response = _post_json(
            url, payload, headers=headers, timeout_seconds=config.timeout_seconds
        )
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        if config.provider == "ollama":
            return _parse_ollama_response(config, payload, raw_response, latency_ms, status)
        return _parse_openai_response(config, payload, raw_response, latency_ms, status)
    except urlerror.HTTPError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        body_text = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        parsed_err: dict[str, Any] | str = body_text
        try:
            parsed_err = json.loads(body_text)
        except json.JSONDecodeError:
            pass
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=payload,
            raw_response=parsed_err,
            error=f"HTTP {exc.code}: {body_text[:300]}",
            error_type="http_error",
            http_status=exc.code,
        )
    except (TimeoutError, socket.timeout) as exc:
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=payload,
            error=f"Request timed out after {config.timeout_seconds}s: {exc}",
            error_type="timeout",
        )
    except urlerror.URLError as exc:
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        err_type = "timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "connection_error"
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=payload,
            error=f"Connection failed to {url}: {exc.reason}",
            error_type=err_type,
        )
    except Exception as exc:  # pragma: no cover - defensive catch
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency_ms,
            raw_request=payload,
            error=f"Unexpected error: {exc}",
            error_type="unexpected_error",
        )


def list_ollama_models(base_url: str = DEFAULT_OLLAMA_URL, timeout_seconds: float = 5.0) -> list[dict[str, Any]]:
    """Query locally installed Ollama models from /api/tags."""
    url = f"{base_url.rstrip('/')}/api/tags"
    req = urlrequest.Request(url, method="GET")
    with urlrequest.urlopen(req, timeout=timeout_seconds) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    models = []
    for item in data.get("models") or []:
        models.append(
            {
                "name": item.get("name"),
                "size_bytes": item.get("size"),
                "parameter_size": (item.get("details") or {}).get("parameter_size"),
                "quantization": (item.get("details") or {}).get("quantization_level"),
            }
        )
    return models
