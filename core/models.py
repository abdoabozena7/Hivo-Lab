"""Minimal model interface supporting local Ollama and OpenAI-compatible endpoints."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from functools import partial
from http.client import HTTPException, HTTPResponse
from io import BufferedReader, RawIOBase
import json
import math
import socket
import time
from typing import Any, Iterable, Iterator
from urllib import error as urlerror
from urllib import request as urlrequest

from .observability import redact_secrets

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
_SSE_DONE = object()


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
    stream: bool = False
    reasoning_effort: str | None = None
    extra_options: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return redact_secrets(asdict(self))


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
    reasoning_tokens: int | None = None
    thinking_content: str | None = None
    load_duration_ms: float | None = None
    prompt_eval_duration_ms: float | None = None
    eval_duration_ms: float | None = None
    provider_total_duration_ms: float | None = None
    ttft_ms: float | None = None
    prompt_tps: float | None = None
    eval_tps: float | None = None
    context_used_tokens: int | None = None
    context_budget_tokens: int | None = None
    context_occupancy_pct: float | None = None
    context_truncated: bool | None = None
    stop_reason: str | None = None
    is_cold_load: bool | None = None
    malformed_response: bool = False

    def __post_init__(self) -> None:
        self.raw_request = redact_secrets(self.raw_request)

    def to_dict(self) -> dict[str, Any]:
        return redact_secrets(asdict(self))


def _json_or_text(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _make_post_request(url: str, payload: dict[str, Any], headers: dict[str, str]) -> urlrequest.Request:
    return urlrequest.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")


def _before_deadline(deadline: float) -> float:
    now = time.perf_counter()
    if now >= deadline:
        raise TimeoutError("Whole-call deadline exceeded")
    return now


class _DeadlineReader(RawIOBase):
    def __init__(self, sock: socket.socket, reader: RawIOBase, deadline: float) -> None:
        super().__init__()
        self._socket = sock
        self._reader = reader
        self._deadline = deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int | None:
        self._socket.settimeout(self._deadline - _before_deadline(self._deadline))
        return self._reader.readinto(buffer)

    def close(self) -> None:
        self._reader.close()
        super().close()


class _DeadlineHTTPResponse(HTTPResponse):
    def __init__(self, sock: socket.socket, *args: Any, deadline: float, **kwargs: Any) -> None:
        super().__init__(sock, *args, **kwargs)
        # Rebudget every socket read, including reads within a single header or chunk.
        self.fp = BufferedReader(_DeadlineReader(sock, self.fp.detach(), deadline))


class _DeadlineTransport(urlrequest.HTTPHandler, urlrequest.HTTPSHandler):
    def __init__(self, deadline: float) -> None:
        super().__init__()
        self._deadline = deadline

    def do_open(self, http_class: Any, req: urlrequest.Request, **http_conn_args: Any) -> HTTPResponse:
        def connect(host: str, **kwargs: Any) -> Any:
            kwargs["timeout"] = self._deadline - _before_deadline(self._deadline)
            connection = http_class(host, **kwargs)
            connection.response_class = partial(_DeadlineHTTPResponse, deadline=self._deadline)
            return connection

        return super().do_open(connect, req, **http_conn_args)


def _open_post(url: str, payload: dict[str, Any], headers: dict[str, str], deadline: float) -> HTTPResponse:
    request = _make_post_request(url, payload, headers)
    opener = urlrequest.build_opener(_DeadlineTransport(deadline))
    return opener.open(request, timeout=deadline - _before_deadline(deadline))


def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str],
    deadline: float,
) -> tuple[int, dict[str, Any] | str]:
    with _open_post(url, payload, headers, deadline) as resp:
        body = resp.read()
        _before_deadline(deadline)
        return resp.status, _json_or_text(body.decode("utf-8", errors="replace"))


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
        **{key: value for key, value in (config.extra_options or {}).items()
           if key not in {"temperature", "num_predict", "num_ctx", "seed"}},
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
        "stream": config.stream,
        "options": options,
    }
    if config.reasoning_effort is not None:
        payload["think"] = config.reasoning_effort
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
    if base.endswith("/chat/completions"):
        url = base
    else:
        url = f"{base}{'' if base.endswith('/v1') else '/v1'}/chat/completions"
    reserved = {"model", "messages", "temperature", "max_tokens", "seed", "tools", "response_format",
                "stream", "stream_options", "reasoning_effort"}
    extra = config.extra_options or {}
    payload: dict[str, Any] = {
        **{key: value for key, value in extra.items() if key not in reserved},
        "model": config.model,
        "messages": messages,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
    }
    if config.seed is not None:
        payload["seed"] = config.seed
    if config.stream:
        payload["stream"] = True
        stream_options = extra.get("stream_options", {"include_usage": True})
        if stream_options is not None:
            payload["stream_options"] = stream_options
    if config.reasoning_effort is not None:
        payload["reasoning_effort"] = config.reasoning_effort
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


def _sse_frame(data: str) -> Any:
    return _SSE_DONE if data.strip() == "[DONE]" else _json_or_text(data)


def _stream_frames(lines: Iterable[bytes], *, sse: bool, deadline: float) -> Iterator[Any]:
    pending: list[str] = []
    for index, raw in enumerate(lines):
        _before_deadline(deadline)
        line = raw.decode("utf-8-sig" if sse and index == 0 else "utf-8", errors="replace").rstrip("\r\n")
        if not sse:
            if line.strip():
                yield _json_or_text(line)
        elif not line:
            if pending:
                data = "\n".join(pending)
                pending.clear()
                if data.strip():
                    frame = _sse_frame(data)
                    yield frame
                    if frame is _SSE_DONE:
                        return
        else:
            field_name, _, value = line.partition(":")
            if field_name == "data":
                pending.append(value.removeprefix(" "))
    if pending:
        data = "\n".join(pending)
        if data.strip():
            yield _sse_frame(data)


def _merge_tool_delta(call: dict[str, Any], delta: dict[str, Any], *, partial_name: bool) -> None:
    for key, value in delta.items():
        if key == "index" or value is None:
            continue
        if key == "function" and isinstance(value, dict):
            function = call.setdefault(key, {})
            for name, fragment in value.items():
                if fragment is None or name == "index":
                    continue
                previous = function.get(name)
                if (
                    (name == "arguments" or (name == "name" and partial_name))
                    and isinstance(previous, str)
                    and isinstance(fragment, str)
                ):
                    fragment = previous + fragment
                elif name == "arguments" and isinstance(previous, dict) and isinstance(fragment, dict):
                    fragment = {**previous, **fragment}
                function[name] = fragment
        elif key == "id" and isinstance(value, str) and isinstance(call.get(key), str):
            if value != call[key]:
                call[key] += value
        else:
            call[key] = value


@dataclass
class _StreamResponse:
    provider: str
    status: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    choice: dict[str, Any] = field(default_factory=dict)
    message: dict[str, Any] = field(default_factory=dict)
    text: list[str] = field(default_factory=list)
    thinking: list[str] = field(default_factory=list)
    complete_tools: list[dict[str, Any]] = field(default_factory=list)
    indexed_tools: dict[int, dict[str, Any]] = field(default_factory=dict)
    saw_message: bool = False
    finished: bool = False
    malformed: bool = False
    ttft_ms: float | None = None

    @property
    def sse(self) -> bool:
        return self.provider == "openai_compatible"

    @property
    def thinking_key(self) -> str:
        return "reasoning_content" if self.sse else "thinking"

    def accept(self, frame: Any, elapsed_ms: float) -> bool:
        if frame is _SSE_DONE:
            self.finished = True
            return False
        if not isinstance(frame, dict):
            self.malformed = True
            return True
        if "error" in frame:
            self.metadata["error"] = frame["error"]
            return False

        if self.sse:
            self.metadata.update({
                key: value for key, value in frame.items() if key not in {"choices", "usage", "timings"}
            })
            for key in ("usage", "timings"):
                if isinstance(data := frame.get(key), dict):
                    self.metadata.setdefault(key, {}).update(data)
            choices = frame.get("choices", [])
            if choices is None and any(isinstance(frame.get(key), dict) for key in ("usage", "timings")):
                return True
            if not isinstance(choices, list) or any(not isinstance(choice, dict) for choice in choices):
                self.malformed = True
                return True
            for choice in choices:
                if choice.get("index", 0) != 0:
                    continue
                self.choice.update({key: value for key, value in choice.items()
                                    if key not in {"delta", "message"} and value is not None})
                if isinstance(choice.get("finish_reason"), str):
                    self.finished = True
                message = choice.get("delta", choice.get("message", {}))
                self._accept_message(message, elapsed_ms)
                break
            return True

        self.metadata.update({key: value for key, value in frame.items() if key != "message"})
        if "message" in frame:
            self._accept_message(frame["message"], elapsed_ms)
        self.finished = frame.get("done") is True
        return not self.finished

    def _accept_message(self, message: Any, elapsed_ms: float) -> None:
        if not isinstance(message, dict):
            self.malformed = True
            return
        self.saw_message = True
        response_fields = {"content", self.thinking_key, "tool_calls"}
        if self.sse:
            response_fields.add("reasoning")
        self.message.update({key: value for key, value in message.items() if key not in response_fields})
        content, tools = message.get("content"), message.get("tool_calls")
        thinking = _openai_reasoning(message) if self.sse else _reported_text(message.get("thinking"))
        if isinstance(content, str):
            self.text.append(content)
        elif content is not None:
            self.malformed = True
        if isinstance(thinking, str):
            self.thinking.append(thinking)
        has_tool_delta = False
        if isinstance(tools, list):
            for offset, tool in enumerate(tools):
                if not isinstance(tool, dict):
                    self.malformed = True
                    continue
                function = tool.get("function")
                if function is not None and not isinstance(function, dict):
                    self.malformed = True
                    continue
                has_tool_delta |= bool(tool.keys() - {"index"})
                index = tool.get("index", function.get("index") if isinstance(function, dict) else None)
                if type(index) is int or self.sse:
                    key = index if type(index) is int else offset
                    _merge_tool_delta(self.indexed_tools.setdefault(key, {}), tool, partial_name=self.sse)
                else:
                    self.complete_tools.append(tool)
        elif tools is not None:
            self.malformed = True
        if self.ttft_ms is None and (
            (isinstance(content, str) and content)
            or (isinstance(thinking, str) and thinking)
            or has_tool_delta
        ):
            self.ttft_ms = elapsed_ms

    def assembled(self) -> dict[str, Any]:
        response = dict(self.metadata)
        if self.saw_message:
            message = {**self.message, "content": "".join(self.text)}
            if self.thinking:
                message[self.thinking_key] = "".join(self.thinking)
            tools = [*self.complete_tools, *(self.indexed_tools[index] for index in sorted(self.indexed_tools))]
            if tools:
                message["tool_calls"] = tools
            if self.sse:
                response["choices"] = [{**self.choice, "message": message}]
            else:
                response["message"] = message
        return response


def _post_stream(
    url: str, payload: dict[str, Any], headers: dict[str, str], deadline: float, started: float, stream: _StreamResponse
) -> None:
    with _open_post(url, payload, headers, deadline) as response:
        stream.status = response.status
        for frame in _stream_frames(response, sse=stream.sse, deadline=deadline):
            if not stream.accept(frame, (_before_deadline(deadline) - started) * 1000.0):
                break


def _reported_int(value: Any) -> int | None:
    return value if type(value) is int else None


def _reported_text(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _openai_reasoning(message: dict[str, Any]) -> str | None:
    content = _reported_text(message.get("reasoning_content"))
    alias = _reported_text(message.get("reasoning"))
    return content if content or alias is None else alias


def _duration_ms(value: Any, *, divisor: int = 1_000_000) -> float | None:
    return value / divisor if type(value) in {int, float} and math.isfinite(value) and value >= 0 else None


def _tokens_per_second(tokens: int | None, duration_ms: float | None) -> float | None:
    return round(tokens / (duration_ms / 1000.0), 2) if tokens is not None and tokens > 0 and duration_ms else None


def _context_metrics(config: ModelConfig, input_tokens: int | None, output_tokens: int | None) -> dict[str, Any]:
    used = input_tokens + output_tokens if input_tokens is not None and output_tokens is not None else input_tokens
    budget = config.num_ctx
    return {
        "context_used_tokens": used,
        "context_budget_tokens": budget,
        "context_occupancy_pct": round(100.0 * used / budget, 2) if budget and budget > 0 and used is not None else None,
        "context_truncated": input_tokens >= budget if budget is not None and input_tokens is not None else None,
    }


def _invalid_response(result: ModelResponse, error: str) -> ModelResponse:
    result.ok = False
    result.cost_usd = None
    result.error = error
    result.error_type = "invalid_response"
    result.malformed_response = True
    return result


def _parse_ollama_response(
    config: ModelConfig,
    raw_request: dict[str, Any],
    raw_response: Any,
    latency_ms: float,
    http_status: int | None,
) -> ModelResponse:
    return _parse_response(config, raw_request, raw_response, latency_ms, http_status, ollama=True)


def _parse_openai_response(
    config: ModelConfig,
    raw_request: dict[str, Any],
    raw_response: Any,
    latency_ms: float,
    http_status: int | None,
) -> ModelResponse:
    return _parse_response(config, raw_request, raw_response, latency_ms, http_status, ollama=False)


def _parse_response(
    config: ModelConfig,
    raw_request: dict[str, Any],
    raw_response: Any,
    latency_ms: float,
    http_status: int | None,
    *,
    ollama: bool,
) -> ModelResponse:
    result = ModelResponse(
        ok=False,
        provider=config.provider,
        model=config.model,
        latency_ms=latency_ms,
        raw_request=raw_request,
        raw_response=raw_response,
        http_status=http_status,
        context_budget_tokens=config.num_ctx,
    )
    if not isinstance(raw_response, dict):
        endpoint = "Ollama" if ollama else "OpenAI-compatible endpoint"
        return _invalid_response(result, f"{endpoint} returned a non-object response")
    if "error" in raw_response:
        result.error = str(redact_secrets(raw_response["error"]))
        result.error_type = "provider_error"
        return result

    if ollama:
        message = raw_response.get("message")
        result.input_tokens = _reported_int(raw_response.get("prompt_eval_count"))
        result.output_tokens = _reported_int(raw_response.get("eval_count"))
        result.reasoning_tokens = _reported_int(raw_response.get("reasoning_tokens"))
        result.load_duration_ms = _duration_ms(raw_response.get("load_duration"))
        result.prompt_eval_duration_ms = _duration_ms(raw_response.get("prompt_eval_duration"))
        result.eval_duration_ms = _duration_ms(raw_response.get("eval_duration"))
        result.provider_total_duration_ms = _duration_ms(raw_response.get("total_duration"))
        result.stop_reason = _reported_text(raw_response.get("done_reason"))
        if result.load_duration_ms is not None:
            result.is_cold_load = result.load_duration_ms >= 500.0
    else:
        choices = raw_response.get("choices")
        if not isinstance(choices, list) or not choices:
            return _invalid_response(result, "Response contained no choices")
        if not isinstance(choices[0], dict):
            return _invalid_response(result, "Response choice is not an object")
        message = choices[0].get("message")
        usage = raw_response.get("usage")
        if isinstance(usage, dict):
            result.input_tokens = _reported_int(usage.get("prompt_tokens"))
            result.output_tokens = _reported_int(usage.get("completion_tokens"))
            details = usage.get("completion_tokens_details")
            if isinstance(details, dict):
                result.reasoning_tokens = _reported_int(details.get("reasoning_tokens"))
        timings = raw_response.get("timings")
        if isinstance(timings, dict):
            result.prompt_eval_duration_ms = _duration_ms(timings.get("prompt_ms"), divisor=1)
            result.eval_duration_ms = _duration_ms(timings.get("predicted_ms"), divisor=1)
        result.stop_reason = _reported_text(choices[0].get("finish_reason"))

    result.prompt_tps = _tokens_per_second(result.input_tokens, result.prompt_eval_duration_ms)
    result.eval_tps = _tokens_per_second(result.output_tokens, result.eval_duration_ms)
    for key, value in _context_metrics(config, result.input_tokens, result.output_tokens).items():
        setattr(result, key, value)
    if not isinstance(message, dict):
        return _invalid_response(result, "Response contained no message object")
    content = message.get("content") or ""
    tool_calls = message.get("tool_calls")
    result.ok = True
    result.content = content if isinstance(content, str) else str(content)
    result.thinking_content = _reported_text(message.get("thinking")) if ollama else _openai_reasoning(message)
    result.tool_calls = tool_calls if isinstance(tool_calls, list) else []
    result.cost_usd = 0.0 if config.base_url.startswith(("http://127.0.0.1", "http://localhost")) else None
    return result


def call_model(
    config: ModelConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    response_schema: dict[str, Any] | None = None,
) -> ModelResponse:
    """Send a chat request to Ollama or an OpenAI-compatible endpoint."""
    start = time.perf_counter()
    deadline = start + config.timeout_seconds
    if config.provider == "ollama":
        url, payload, headers = _build_ollama_request(
            config, messages, tools=tools, response_schema=response_schema
        )
        parser = _parse_ollama_response
    elif config.provider == "openai_compatible":
        url, payload, headers = _build_openai_request(
            config, messages, tools=tools, response_schema=response_schema
        )
        parser = _parse_openai_response
    else:
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            error=f"Unsupported provider: {config.provider!r}",
            error_type="config_error",
            context_budget_tokens=config.num_ctx,
        )

    stream = _StreamResponse(config.provider) if config.stream else None

    def elapsed(*, check_deadline: bool = False) -> float:
        now = _before_deadline(deadline) if check_deadline else time.perf_counter()
        return round((now - start) * 1000.0, 2)

    def failed(
        error: str, error_type: str, *, status: int | None = None, raw_response: Any = None
    ) -> ModelResponse:
        latency = elapsed()
        if stream is not None and stream.status is not None:
            result = parser(config, payload, stream.assembled(), latency, stream.status)
            result.ok = False
            result.cost_usd = None
            result.ttft_ms = stream.ttft_ms
            result.malformed_response = stream.malformed
            result.error = redact_secrets(error)
            result.error_type = error_type
            return result
        return ModelResponse(
            ok=False,
            provider=config.provider,
            model=config.model,
            latency_ms=latency,
            raw_request=payload,
            raw_response=raw_response,
            error=redact_secrets(error),
            error_type=error_type,
            http_status=status,
            context_budget_tokens=config.num_ctx,
        )

    try:
        if stream is None:
            status, raw_response = _post_json(
                url, payload, headers=headers, deadline=deadline
            )
            return parser(config, payload, raw_response, elapsed(check_deadline=True), status)

        _post_stream(url, payload, headers, deadline, start, stream)
        result = parser(config, payload, stream.assembled(), elapsed(check_deadline=True), stream.status)
        result.ttft_ms = stream.ttft_ms
        if result.error_type == "provider_error":
            result.malformed_response = stream.malformed
        elif stream.malformed:
            return _invalid_response(result, "Stream contained a malformed response chunk")
        elif not stream.finished:
            return _invalid_response(result, "Stream ended before a completion marker")
        return result
    except urlerror.HTTPError as exc:
        try:
            body_text = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
            _before_deadline(deadline)
        except TimeoutError as err:
            return failed(f"Request timed out after {config.timeout_seconds}s: {err}", "timeout", status=exc.code)
        except (OSError, HTTPException):
            body_text = str(exc)
        finally:
            exc.close()
        parsed_err = _json_or_text(body_text)
        sanitized = redact_secrets(parsed_err)
        if sanitized != parsed_err:
            body_text = sanitized if isinstance(sanitized, str) else json.dumps(sanitized)
        return failed(f"HTTP {exc.code}: {redact_secrets(body_text)[:300]}", "http_error",
                      status=exc.code, raw_response=parsed_err)
    except (TimeoutError, socket.timeout) as exc:
        return failed(f"Request timed out after {config.timeout_seconds}s: {exc}", "timeout")
    except urlerror.URLError as exc:
        err_type = "timeout" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "connection_error"
        return failed(f"Connection failed to {url}: {exc.reason}", err_type)
    except HTTPException as exc:
        if stream is not None and stream.status is not None:
            stream.malformed = True
            return failed(f"Malformed or interrupted stream: {exc}", "invalid_response")
        return failed(f"Unexpected error: {exc}", "unexpected_error")
    except Exception as exc:  # pragma: no cover - defensive catch
        return failed(f"Unexpected error: {exc}", "unexpected_error")


def list_ollama_models(base_url: str = DEFAULT_OLLAMA_URL, timeout_seconds: float = 5.0) -> list[dict[str, Any]]:
    """Query locally installed Ollama models from /api/tags."""
    url = f"{base_url.rstrip('/')}/api/tags"
    req = urlrequest.Request(url, method="GET")
    with urlrequest.urlopen(req, timeout=timeout_seconds) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    models = []
    for item in data.get("models") or []:
        details = item.get("details") or {}
        models.append(
            {
                "name": item.get("name"),
                "size_bytes": item.get("size"),
                "parameter_size": details.get("parameter_size"),
                "quantization": details.get("quantization_level"),
                "digest": item.get("digest"),
                "family": details.get("family"),
                "families": details.get("families"),
            }
        )
    return models
