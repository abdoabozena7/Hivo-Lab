"""Local-only streaming Ollama transport for Experiment 8.

Design rules:
- Every request targets a loopback endpoint (`assert_local_url`); hosted inference is refused.
- A call is judged by stream activity, not a short total deadline: it is declared `stall` only after
  `stall_timeout_s` without any streamed byte, and `ceiling` only after an absolute safety ceiling.
- Private reasoning text is never stored. Only counts, timings and compressibility statistics are kept;
  the statistics are computed incrementally and the text is discarded chunk by chunk.
"""

from __future__ import annotations

import ctypes
import http.client
import json
import socket
import subprocess
import threading
import time
import zlib
from dataclasses import asdict, dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

from .types import RoleConfig, assert_local_url, canonical_json, sha256_text

# Floor throughput used only to derive a generous absolute ceiling when none is configured.
CEILING_FLOOR_TOKENS_PER_S = 2.0
CEILING_MIN_S = 1800.0
TELEMETRY_INTERVAL_S = 30.0
_LINE_MIN_CHARS = 24


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def available_ram_mb() -> float | None:
    try:
        status = _MemoryStatusEx()
        status.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return None
        return round(status.ullAvailPhys / (1024 * 1024), 1)
    except (AttributeError, OSError):
        return None


def gpu_memory_used_mib() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10, check=False,
        ).stdout.strip().splitlines()
        return int(out[0].strip()) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def ollama_get(base_url: str, route: str, timeout_s: float = 15.0) -> dict[str, Any]:
    base = assert_local_url(base_url)
    parsed = urlparse(base)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout_s)
    try:
        conn.request("GET", f"/api/{route}")
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status != 200:
            raise RuntimeError(f"GET /api/{route} -> HTTP {resp.status}: {body[:300]}")
        return json.loads(body)
    finally:
        conn.close()


def ollama_post(base_url: str, route: str, payload: dict[str, Any], timeout_s: float = 600.0) -> dict[str, Any]:
    base = assert_local_url(base_url)
    parsed = urlparse(base)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=timeout_s)
    try:
        conn.request("POST", f"/api/{route}", body=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status != 200:
            raise RuntimeError(f"POST /api/{route} -> HTTP {resp.status}: {body[:300]}")
        text = body.strip()
        if not text:
            return {}
        last = text.splitlines()[-1]
        return json.loads(last)
    finally:
        conn.close()


@dataclass
class ThinkingStats:
    """Aggregate statistics of the private reasoning stream; the text itself is never retained."""

    chunks: int = 0
    chars: int = 0
    lines: int = 0
    long_lines: int = 0
    repeated_long_lines: int = 0
    compressed_bytes: int = 0
    raw_bytes: int = 0
    first_ms: float | None = None
    last_ms: float | None = None

    @property
    def compression_ratio(self) -> float | None:
        return round(self.compressed_bytes / self.raw_bytes, 4) if self.raw_bytes else None

    @property
    def repeated_line_ratio(self) -> float | None:
        return round(self.repeated_long_lines / self.long_lines, 4) if self.long_lines else None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["compression_ratio"] = self.compression_ratio
        data["repeated_line_ratio"] = self.repeated_line_ratio
        return data


class _ThinkingAccumulator:
    def __init__(self) -> None:
        self.stats = ThinkingStats()
        self._compressor = zlib.compressobj(level=6)
        self._partial_line = ""
        self._line_hashes: set[str] = set()

    def feed(self, text: str, now_ms: float) -> None:
        if not text:
            return
        stats = self.stats
        stats.chunks += 1
        stats.chars += len(text)
        raw = text.encode("utf-8")
        stats.raw_bytes += len(raw)
        stats.compressed_bytes += len(self._compressor.compress(raw))
        if stats.first_ms is None:
            stats.first_ms = now_ms
        stats.last_ms = now_ms
        buffer = self._partial_line + text
        parts = buffer.split("\n")
        self._partial_line = parts.pop()
        for line in parts:
            self._close_line(line)

    def _close_line(self, line: str) -> None:
        stats = self.stats
        stats.lines += 1
        normalized = " ".join(line.split()).lower()
        if len(normalized) >= _LINE_MIN_CHARS:
            stats.long_lines += 1
            digest = sha256_text(normalized)
            if digest in self._line_hashes:
                stats.repeated_long_lines += 1
            else:
                self._line_hashes.add(digest)

    def finish(self) -> ThinkingStats:
        if self._partial_line:
            self._close_line(self._partial_line)
            self._partial_line = ""
        self.stats.compressed_bytes += len(self._compressor.flush())
        self._line_hashes.clear()
        return self.stats


@dataclass
class StreamResult:
    ok: bool
    role: str
    model: str
    stop_class: str  # stop | length | stall | ceiling | cancelled | http_error | connection_error | protocol_error
    content: str = ""
    done_reason: str | None = None
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    prompt_eval_count: int | None = None
    eval_count: int | None = None
    load_ms: float | None = None
    prompt_eval_ms: float | None = None
    eval_ms: float | None = None
    provider_total_ms: float | None = None
    eval_tps: float | None = None
    first_byte_ms: float | None = None
    first_content_ms: float | None = None
    content_chunks: int = 0
    wall_ms: float = 0.0
    thinking: dict[str, Any] = field(default_factory=dict)
    effective_request: dict[str, Any] = field(default_factory=dict)
    telemetry: list[dict[str, Any]] = field(default_factory=list)
    resident_after: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    http_status: int | None = None

    @property
    def visible(self) -> bool:
        return bool(self.content.strip())

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["visible"] = self.visible
        return data


def build_chat_payload(cfg: RoleConfig, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None = None,
                       response_format: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": cfg.model,
        "messages": messages,
        "stream": True,
        "options": cfg.ollama_options(),
        "keep_alive": cfg.keep_alive,
    }
    if cfg.think is not None:
        payload["think"] = cfg.think
    if tools:
        payload["tools"] = tools
    if response_format is not None:
        payload["format"] = response_format
    return payload


def effective_request_record(cfg: RoleConfig, payload: dict[str, Any]) -> dict[str, Any]:
    messages = payload.get("messages") or []
    return {
        "url": f"{assert_local_url(cfg.base_url)}/api/chat",
        "role": cfg.role,
        "model": payload.get("model"),
        "think": payload.get("think"),
        "stream": payload.get("stream"),
        "keep_alive": payload.get("keep_alive"),
        "options": dict(payload.get("options") or {}),
        "tools": [t.get("function", {}).get("name") for t in payload.get("tools") or []] or None,
        "message_count": len(messages),
        "messages_sha256": sha256_text(canonical_json(messages)),
        "role_config_sha256": sha256_text(canonical_json(cfg.to_dict())),
        **({"format_sha256": sha256_text(canonical_json(payload["format"]))} if payload.get("format") else {}),
    }


def derive_ceiling_s(cfg: RoleConfig) -> float:
    if cfg.hard_ceiling_s is not None:
        return float(cfg.hard_ceiling_s)
    return max(CEILING_MIN_S, cfg.num_predict / CEILING_FLOOR_TOKENS_PER_S + cfg.stall_timeout_s)


def _ns_ms(value: Any) -> float | None:
    return round(value / 1_000_000, 2) if isinstance(value, (int, float)) else None


class _Telemetry(threading.Thread):
    def __init__(self, cfg: RoleConfig, progress: Callable[[], dict[str, Any]], interval_s: float) -> None:
        super().__init__(daemon=True)
        self.cfg = cfg
        self.progress = progress
        self.interval_s = interval_s
        self.samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self.started_at = time.monotonic()

    def sample(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"t_s": round(time.monotonic() - self.started_at, 1),
                                 "ram_avail_mb": available_ram_mb(), "gpu_used_mib": gpu_memory_used_mib()}
        try:
            models = ollama_get(self.cfg.base_url, "ps", timeout_s=10).get("models") or []
            entry["resident"] = [
                {"name": m.get("name"), "size": m.get("size"), "size_vram": m.get("size_vram"),
                 "context_length": m.get("context_length")}
                for m in models
            ]
        except Exception as exc:  # noqa: BLE001 - telemetry must never break the call
            entry["ps_error"] = str(exc)[:200]
        entry.update(self.progress())
        return entry

    def run(self) -> None:
        while not self._stop.wait(self.interval_s):
            self.samples.append(self.sample())

    def stop(self) -> None:
        self._stop.set()


def stream_chat(
    cfg: RoleConfig,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    response_format: dict[str, Any] | None = None,
    cancel_event: threading.Event | None = None,
    telemetry_interval_s: float = TELEMETRY_INTERVAL_S,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> StreamResult:
    """Stream one `/api/chat` request and return visible content plus reasoning statistics (never reasoning text)."""
    base = assert_local_url(cfg.base_url)
    parsed = urlparse(base)
    payload = build_chat_payload(cfg, messages, tools=tools, response_format=response_format)
    request_record = effective_request_record(cfg, payload)
    ceiling_s = derive_ceiling_s(cfg)

    thinking = _ThinkingAccumulator()
    content_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    state: dict[str, Any] = {"content_chunks": 0, "first_byte_ms": None, "first_content_ms": None}
    start = time.monotonic()

    def elapsed_ms() -> float:
        return round((time.monotonic() - start) * 1000.0, 1)

    def progress() -> dict[str, Any]:
        return {"thinking_chunks": thinking.stats.chunks, "thinking_chars": thinking.stats.chars,
                "content_chunks": state["content_chunks"], "content_chars": sum(len(p) for p in content_parts)}

    result = StreamResult(ok=False, role=cfg.role, model=cfg.model, stop_class="connection_error",
                          effective_request=request_record)
    telemetry = _Telemetry(cfg, progress, telemetry_interval_s) if telemetry_interval_s > 0 else None
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port or 80, timeout=cfg.stall_timeout_s)
    cancel_watch_stop = threading.Event()

    def cancel_watch() -> None:
        while not cancel_watch_stop.wait(0.5):
            if cancel_event is not None and cancel_event.is_set():
                sock = conn.sock
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    try:
                        sock.close()
                    except OSError:
                        pass
                return

    watcher = threading.Thread(target=cancel_watch, daemon=True)
    final_chunk: dict[str, Any] = {}
    try:
        if telemetry is not None:
            telemetry.samples.append(telemetry.sample())
            telemetry.start()
        watcher.start()
        conn.request("POST", "/api/chat", body=json.dumps(payload).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        result.http_status = resp.status
        if resp.status != 200:
            body = resp.read().decode("utf-8", errors="replace")
            result.stop_class = "http_error"
            result.error = f"HTTP {resp.status}: {body[:500]}"
            return result
        while True:
            if cancel_event is not None and cancel_event.is_set():
                result.stop_class = "cancelled"
                result.error = "cancelled by caller"
                return result
            if time.monotonic() - start > ceiling_s:
                result.stop_class = "ceiling"
                result.error = f"absolute ceiling {ceiling_s:.0f}s exceeded"
                return result
            try:
                line = resp.readline()
            except TimeoutError:
                if cancel_event is not None and cancel_event.is_set():
                    result.stop_class = "cancelled"
                    result.error = "cancelled by caller"
                else:
                    result.stop_class = "stall"
                    result.error = f"no stream activity for {cfg.stall_timeout_s:.0f}s"
                return result
            except OSError as exc:
                if cancel_event is not None and cancel_event.is_set():
                    result.stop_class = "cancelled"
                    result.error = "cancelled by caller"
                else:
                    result.stop_class = "connection_error"
                    result.error = f"stream read failed: {exc}"
                return result
            if not line:
                result.stop_class = "protocol_error"
                result.error = "stream ended without a done chunk"
                return result
            if state["first_byte_ms"] is None:
                state["first_byte_ms"] = elapsed_ms()
            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue
            if chunk.get("error"):
                result.stop_class = "http_error"
                result.error = str(chunk.get("error"))[:500]
                return result
            message = chunk.get("message") or {}
            think_text = message.get("thinking") or ""
            if think_text:
                thinking.feed(think_text, elapsed_ms())
            text = message.get("content") or ""
            if text:
                if state["first_content_ms"] is None:
                    state["first_content_ms"] = elapsed_ms()
                state["content_chunks"] += 1
                content_parts.append(text)
            if message.get("tool_calls"):
                tool_calls.extend(message["tool_calls"])
            if on_progress is not None and (think_text or text):
                on_progress(progress())
            if chunk.get("done"):
                final_chunk = chunk
                break
        result.done_reason = final_chunk.get("done_reason")
        result.stop_class = "length" if result.done_reason == "length" else "stop"
        result.ok = True
        return result
    except TimeoutError:
        if cancel_event is not None and cancel_event.is_set():
            result.stop_class = "cancelled"
            result.error = "cancelled by caller"
        else:
            result.stop_class = "stall"
            result.error = f"no response within {cfg.stall_timeout_s:.0f}s"
        return result
    except (ConnectionError, OSError, http.client.HTTPException) as exc:
        if cancel_event is not None and cancel_event.is_set():
            result.stop_class = "cancelled"
            result.error = "cancelled by caller"
        else:
            result.stop_class = "connection_error"
            result.error = f"{type(exc).__name__}: {exc}"
        return result
    finally:
        cancel_watch_stop.set()
        try:
            conn.close()
        except OSError:
            pass
        if telemetry is not None:
            telemetry.stop()
        result.wall_ms = elapsed_ms()
        result.content = "".join(content_parts)
        result.content_chunks = state["content_chunks"]
        result.first_byte_ms = state["first_byte_ms"]
        result.first_content_ms = state["first_content_ms"]
        result.tool_calls = tool_calls
        result.thinking = thinking.finish().to_dict()
        result.prompt_eval_count = final_chunk.get("prompt_eval_count")
        result.eval_count = final_chunk.get("eval_count")
        result.load_ms = _ns_ms(final_chunk.get("load_duration"))
        result.prompt_eval_ms = _ns_ms(final_chunk.get("prompt_eval_duration"))
        result.eval_ms = _ns_ms(final_chunk.get("eval_duration"))
        result.provider_total_ms = _ns_ms(final_chunk.get("total_duration"))
        if result.eval_count and result.eval_ms:
            result.eval_tps = round(result.eval_count / (result.eval_ms / 1000.0), 2)
        if telemetry is not None:
            try:
                result.telemetry = telemetry.samples + [telemetry.sample()]
            except Exception:  # noqa: BLE001
                result.telemetry = telemetry.samples
            last = result.telemetry[-1] if result.telemetry else {}
            result.resident_after = list(last.get("resident") or [])
