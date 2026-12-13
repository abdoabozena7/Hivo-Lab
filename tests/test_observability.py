"""Phase 5 verification without contacting Ollama or collecting real GPU telemetry."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sqlite3
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from core import models, observability
from core.metrics import (
    CaseResult,
    ResourceSnapshot,
    export_run_json,
    get_run,
    list_runs,
    load_case_checkpoints,
    make_run_record,
    save_case_checkpoint,
    save_run,
    summarize_strategy,
)
from core.models import ModelConfig, call_model, list_ollama_models
from core.observability import (
    FAILURE_TAXONOMY,
    ResourceMonitor,
    classify_failure,
    compute_workspace_diff,
    hash_workspace,
    parse_pytest_output,
    seal_workspace_inventory,
    snapshot_workspace_files,
)
from core.runner import EventRecorder, TraceEvent

_MESSAGES = [{"role": "user", "content": "fixture request"}]


@pytest.fixture
def provider_http():
    routes = {}
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self._respond(None)

        def do_POST(self):
            self._respond(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        def _respond(self, payload):
            received.append((self.path, payload, self.headers.get("Authorization")))
            status, mime, body = routes.get(self.path, (404, "application/json", {"error": "unknown route"}))
            chunks = body if isinstance(body, list) else [body if isinstance(body, bytes) else json.dumps(body).encode()]
            chunks = [chunk if isinstance(chunk, tuple) else (0.0, chunk) for chunk in chunks]
            try:
                if status is not None:
                    self.send_response(status)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(sum(len(chunk) for _, chunk in chunks)))
                    self.end_headers()
                for pause, chunk in chunks:
                    if pause:
                        time.sleep(pause)
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except OSError:
                pass  # A deadline test may disconnect before the last chunk.

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", routes, received
        finally:
            server.shutdown()
            thread.join()


def _json_line(frame):
    return json.dumps(frame).encode() + b"\n"


def _sse(frame):
    return b"data: " + _json_line(frame) + b"\n"


def _record_frame_times(monkeypatch):
    captured = []
    accept = models._StreamResponse.accept

    def record(stream, frame, elapsed_ms):
        captured.append(elapsed_ms)
        return accept(stream, frame, elapsed_ms)

    monkeypatch.setattr(models._StreamResponse, "accept", record)
    return captured


def test_ollama_measured_durations_context_and_model_metadata(provider_http):
    base_url, routes, seen = provider_http
    routes["/api/chat"] = (200, "application/json", {
        "message": {"content": "done", "thinking": "provider-visible reasoning"},
        "prompt_eval_count": 8, "eval_count": 3, "done_reason": "length",
        "load_duration": 500_000_000, "prompt_eval_duration": 4_000_000,
        "eval_duration": 750_000_000, "total_duration": 1_254_000_000,
    })
    routes["/api/tags"] = (200, "application/json", {
        "models": [{"name": "mock", "size": 9, "digest": "sha256:example", "details": {
            "family": "qwen", "families": ["qwen"], "parameter_size": "1B", "quantization_level": "Q4",
        }}],
    })
    config = ModelConfig("mock", base_url=base_url, num_ctx=8, reasoning_effort="high",
                         extra_options={"min_p": 0.1, "num_ctx": 99})
    result = call_model(config, _MESSAGES)

    assert result.ok and result.cost_usd == 0.0
    assert result.content == "done" and result.thinking_content == "provider-visible reasoning"
    assert (result.input_tokens, result.output_tokens, result.reasoning_tokens) == (8, 3, None)
    assert (result.load_duration_ms, result.prompt_eval_duration_ms, result.eval_duration_ms) == (500.0, 4.0, 750.0)
    assert result.provider_total_duration_ms == 1254.0
    assert (result.prompt_tps, result.eval_tps, result.ttft_ms) == (2000.0, 4.0, None)
    assert (result.context_used_tokens, result.context_budget_tokens, result.context_occupancy_pct) == (11, 8, 137.5)
    assert result.context_truncated is True and result.is_cold_load is True and result.stop_reason == "length"
    assert not result.malformed_response
    _, payload, _ = seen[0]
    assert payload["stream"] is False and payload["think"] == "high"
    assert payload["options"]["min_p"] == 0.1 and payload["options"]["num_ctx"] == 8
    assert list_ollama_models(base_url) == [{
        "name": "mock", "size_bytes": 9, "parameter_size": "1B", "quantization": "Q4",
        "digest": "sha256:example", "family": "qwen", "families": ["qwen"],
    }]


@pytest.mark.parametrize("reasoning_count", [2, 2.0, True, "2", None], ids=["integer", "float", "bool", "text", "absent"])
def test_openai_only_records_reported_integer_reasoning_tokens(provider_http, reasoning_count):
    base_url, routes, seen = provider_http
    routes["/v1/chat/completions"] = (200, "application/json", {
        "choices": [{"message": {"content": "ready", "reasoning_content": "provided"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 4,
                  "completion_tokens_details": {"reasoning_tokens": reasoning_count}},
    })
    cfg = ModelConfig("mock", "openai_compatible", f"{base_url}/v1", num_ctx=20,
                      reasoning_effort="medium", extra_options={"top_p": 0.8})

    result = call_model(cfg, _MESSAGES)
    assert result.ok and result.content == "ready" and result.thinking_content == "provided"
    assert (result.input_tokens, result.output_tokens) == (7, 4)
    assert result.reasoning_tokens == (2 if type(reasoning_count) is int else None)
    assert result.stop_reason == "stop" and result.context_truncated is False
    assert result.context_occupancy_pct == 55.0
    assert (result.load_duration_ms, result.prompt_tps, result.eval_tps, result.ttft_ms) == (None, None, None, None)
    assert result.is_cold_load is None
    _, payload, _ = seen[0]
    assert "stream" not in payload and payload["reasoning_effort"] == "medium" and payload["top_p"] == 0.8


def test_ollama_stream_times_first_thinking_and_assembles_final_stats(provider_http, monkeypatch):
    base_url, routes, _ = provider_http
    routes["/api/chat"] = (200, "application/x-ndjson", list(map(_json_line, [
        {"message": {"role": "assistant", "content": ""}, "done": False},
        {"message": {"thinking": "split "}, "done": False},
        {"message": {"content": "res", "thinking": "thought", "tool_calls": [
            {"function": {"index": 0, "name": "read_file", "arguments": {"path": "foo.py"}}},
        ]}, "done": False},
        {"message": {"content": "ult", "tool_calls": [
            {"function": {"index": 0, "name": "read_file", "arguments": {"line": 2}}},
        ]}, "done": False},
        {"done": True, "done_reason": "stop", "prompt_eval_count": 5, "eval_count": 4,
         "eval_duration": 200_000_000, "prompt_eval_duration": 0, "load_duration": 10_000_000},
    ])))
    frame_times = _record_frame_times(monkeypatch)

    result = call_model(ModelConfig("mock", base_url=base_url, stream=True), _MESSAGES)
    assert result.ok and len(frame_times) == 5
    assert 0 < result.ttft_ms == frame_times[1] < result.latency_ms
    assert result.content == "result" and result.thinking_content == "split thought"
    assert result.tool_calls == [{"function": {"name": "read_file", "arguments": {"path": "foo.py", "line": 2}}}]
    assert result.raw_response["done"] is True and result.stop_reason == "stop"
    assert (result.input_tokens, result.output_tokens, result.reasoning_tokens) == (5, 4, None)
    assert result.eval_tps == 20.0 and result.prompt_tps is None and result.is_cold_load is False


def test_openai_sse_times_first_tool_delta_and_keeps_usage_only_frame(provider_http, monkeypatch):
    base_url, routes, seen = provider_http
    routes["/v1/chat/completions"] = (200, "text/event-stream", [
        b": keep-alive\n\n",
        _sse({"choices": [{"index": 1, "delta": {"content": "not selected"}},
                          {"index": 0, "delta": {"role": "assistant"}}]}),
        b'data: {"choices": [\ndata: {"index":0,"delta":{"tool_calls":'
        b'[{"index":1,"id":"second","type":"function","function":{"name":"list","arguments":"{}"}},'
        b'{"index":0,"id":"first","type":"function","function":{"name":"read_","arguments":"{\\"path\\":"}}]}}]}\n\n',
        _sse({"choices": [{"index": 0, "delta": {"reasoning_content": "given", "content": "re",
                                               "tool_calls": [{"index": 0, "function": {
                                                   "name": "file", "arguments": '"foo.py"}',
                                               }}]}}]}),
        _sse({"choices": [{"index": 0, "delta": {"content": "ady"}, "finish_reason": "tool_calls"}]}),
        _sse({"choices": [], "usage": {"prompt_tokens": 8, "completion_tokens": 6,
                                      "completion_tokens_details": {"reasoning_tokens": 3}}}),
        b"data: [DONE]\n\n",
    ])
    frame_times = _record_frame_times(monkeypatch)
    config = ModelConfig("mock", "openai_compatible", base_url, stream=True, num_ctx=8)

    result = call_model(config, _MESSAGES)
    assert result.ok and len(frame_times) == 6
    assert 0 < result.ttft_ms == frame_times[1] < result.latency_ms
    assert result.content == "ready" and result.thinking_content == "given"
    assert result.tool_calls == [
        {"id": "first", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"foo.py"}'}},
        {"id": "second", "type": "function", "function": {"name": "list", "arguments": "{}"}},
    ]
    assert result.stop_reason == "tool_calls" and result.context_truncated is True
    assert (result.input_tokens, result.output_tokens, result.reasoning_tokens) == (8, 6, 3)
    assert seen[0][1]["stream"] is True and seen[0][1]["stream_options"] == {"include_usage": True}


@pytest.mark.parametrize("stream", [False, True], ids=["json", "sse"])
def test_llama_server_reasoning_and_provider_timings(provider_http, stream):
    base_url, routes, _ = provider_http
    usage = {"prompt_tokens": 18, "completion_tokens": 8}
    if stream:
        routes["/v1/chat/completions"] = (200, "text/event-stream", [
            b'\xef\xbb\xbfdata: {\r\n: interleaved comment\r\n'
            b'data: "choices":[{"delta":{"reasoning":"provider "}}],\r\n'
            b'data: "timings":{"prompt_ms":25,"prompt_n":3}}\r\ndata:\r\n\r\n',
            b"event: message\r\n" + _sse({
                "choices": [{"delta": {"reasoning": "reasoning", "content": "actual"}, "finish_reason": "stop"}],
            }).replace(b"\n", b"\r\n"),
            _sse({"choices": [], "usage": usage, "timings": {"predicted_ms": 200}}),
            b"data: [DONE]\r\n\r\n",
        ])
    else:
        routes["/v1/chat/completions"] = (200, "application/json", {
            "choices": [{"message": {"reasoning": "provider reasoning", "content": "actual"}, "finish_reason": "stop"}],
            "usage": usage,
            "timings": {"prompt_ms": 25, "prompt_n": 3, "predicted_ms": 200},
        })

    result = call_model(ModelConfig("llama", "openai_compatible", base_url, stream=stream), _MESSAGES)
    assert result.ok and not result.malformed_response
    assert result.thinking_content == "provider reasoning" and result.content == "actual"
    assert result.stop_reason == "stop" and (result.ttft_ms is not None) is stream
    assert result.reasoning_tokens is None and result.load_duration_ms is None
    assert (result.prompt_eval_duration_ms, result.eval_duration_ms) == (25.0, 200.0)
    assert (result.prompt_tps, result.eval_tps) == (720.0, 40.0)


@pytest.mark.parametrize("mode", ["headers", "json", "ndjson", "sse", "http-error"])
def test_model_deadline_stops_a_slow_trickle(provider_http, mode):
    base_url, routes, _ = provider_http
    stream = mode in ("ndjson", "sse")
    provider = "openai_compatible" if mode == "sse" else "ollama"
    path = "/v1/chat/completions" if mode == "sse" else "/api/chat"
    valid_json = b'{"message":{"content":"done"}}'
    pulses = [(0.025, b" ")] * 60
    if mode == "headers":
        routes[path] = (None, None, [
            b"HTTP/1.0 200 OK\r\nX-Slow: ", *pulses,
            f"\r\nContent-Length: {len(valid_json)}\r\n\r\n".encode() + valid_json,
        ])
    elif mode == "sse":
        routes[path] = (200, "text/event-stream", [
            _sse({"choices": [{"delta": {"content": "partial"}}]}),
            b": slow comment", *pulses, b"\n\ndata: [DONE]\n\n",
        ])
    elif mode == "ndjson":
        routes[path] = (200, "application/x-ndjson", [
            _json_line({"message": {"content": "partial"}}), b"{", *pulses, b'"done": true}\n',
        ])
    else:
        suffix = b'"error":"late"}' if mode == "http-error" else valid_json[1:]
        routes[path] = (400 if mode == "http-error" else 200, "application/json", [b"{", *pulses, suffix])

    result = call_model(ModelConfig("mock", provider, base_url, timeout_seconds=0.35, stream=stream), _MESSAGES)
    assert not result.ok and result.error_type == "timeout"
    if stream:
        assert result.content == "partial" and result.ttft_ms is not None
    if mode == "http-error":
        assert result.http_status == 400


def test_missing_usage_and_incomplete_stream_are_not_fabricated(provider_http):
    base_url, routes, _ = provider_http
    routes["/api/chat"] = (200, "application/json", {
        "message": {"content": "ok"}, "prompt_eval_count": 4, "eval_count": True, "eval_duration": 40_000_000,
    })
    result = call_model(ModelConfig("mock", base_url=base_url, num_ctx=None), _MESSAGES)
    assert result.ok and (result.input_tokens, result.output_tokens, result.context_used_tokens) == (4, None, 4)
    assert result.context_budget_tokens is result.context_occupancy_pct is result.context_truncated is None
    assert result.eval_tps is result.stop_reason is result.thinking_content is None

    routes["/api/chat"] = (200, "application/x-ndjson", [_json_line({"message": {"content": "partial"}})])
    partial = call_model(ModelConfig("mock", base_url=base_url, stream=True), _MESSAGES)
    assert not partial.ok and partial.malformed_response and partial.error_type == "invalid_response"
    assert partial.content == "partial" and partial.ttft_ms is not None
    assert partial.reasoning_tokens is partial.eval_tps is partial.input_tokens is None

    routes["/api/chat"] = (200, "text/plain", b"not a response object")
    malformed = call_model(ModelConfig("mock", base_url=base_url), _MESSAGES)
    assert not malformed.ok and malformed.malformed_response and malformed.ttft_ms is None


def test_model_redaction_preserves_wire_values_and_scrubs_serialized_errors(provider_http):
    base_url, routes, seen = provider_http
    routes["/v1/chat/completions"] = (400, "application/json", {
        "error": {"message": "rejected Bearer error-credential", "secret": "nested-credential"},
    })
    options = {"vendor": {"X-API-Key": "private-option", "password": "hidden", "token": 123}}
    config = ModelConfig("mock", "openai_compatible", base_url, "real-credential", extra_options=options)
    messages = [{"role": "user", "content": "request Bearer prompt-credential", "Authorization": "auth-value"}]
    assert config.to_dict()["api_key"] == "***"
    assert config.to_dict()["extra_options"]["vendor"] == {"X-API-Key": "***", "password": "***", "token": "***"}

    result = call_model(config, messages)
    assert not result.ok and result.error_type == "http_error" and result.http_status == 400
    assert seen == [("/v1/chat/completions", {
        "model": "mock", "messages": messages, "temperature": 0.0, "max_tokens": 512, "seed": 42, **options,
    }, "Bearer real-credential")]
    assert result.raw_request["vendor"]["X-API-Key"] == "***"
    assert result.raw_request["messages"][0] == {
        "role": "user", "content": "request Bearer ***", "Authorization": "***",
    }
    stored = json.dumps(result.to_dict())
    assert "credential" not in stored and "auth-value" not in stored
    assert options["vendor"]["password"] == "hidden"


def test_correlated_events_preserve_legacy_fields_and_redact_nested_payloads():
    forwarded = []
    recorder = EventRecorder(context={
        "experiment": "example", "run_id": "run-1", "case_id": "case-1", "trial": 2,
        "strategy": "single", "Authorization": "callback-secret",
    }, on_event=forwarded.append)
    request_data = {"model": "mock", "messages": [{"authorization": "bare", "text": "bearer keep-out"}]}
    request = recorder.emit("model_request", "send", data=request_data)
    result = recorder.emit(
        "model_response", "receive", ok=False, data={"password": "private", "input_tokens": 5},
        parent_event_id=request["event_id"], duration_ms=47.1, event_type="timeout", evidence_ref="artifact#call",
        agent_id="worker-a", model_id="mock",
    )

    assert request["kind"] == request["event_type"] == "model_request" and request["step"] == 1
    assert request["data"]["messages"] == [{"authorization": "***", "text": "bearer ***"}]
    assert request["model_id"] == "mock" and request["outcome"] == "success"
    assert request_data["messages"][0]["authorization"] == "bare"
    assert result["event_id"] != request["event_id"] and result["parent_event_id"] == request["event_id"]
    assert datetime.fromisoformat(request["timestamp"]).utcoffset().total_seconds() == 0
    assert result["step"] == 2 and result["elapsed_ms"] >= request["elapsed_ms"] >= 0
    assert (result["run_id"], result["case_id"], result["trial_id"], result["strategy"]) == ("run-1", "case-1", 2, "single")
    assert (result["agent_id"], result["event_type"], result["outcome"]) == ("worker-a", "timeout", "failure")
    assert (result["duration_ms"], result["evidence_ref"]) == (47.1, "artifact#call")
    assert recorder.events[-1] == forwarded[-1]["event"] == result
    assert forwarded[-1]["Authorization"] == "***" and result["data"] == {"password": "***", "input_tokens": 5}
    assert TraceEvent(1, "input", "legacy", 0.0, True, {"token": "hidden"}).to_dict()["data"] == {"token": "***"}


def test_event_model_prefers_event_payload_and_callback_cannot_mutate_evidence():
    callback_contexts = []

    def listener(envelope):
        callback_contexts.append(list(envelope["metadata"]["labels"]))
        envelope["metadata"]["labels"].append("callback")
        envelope["event"]["data"].setdefault("tags", []).append("callback")
        envelope["event"]["model_id"] = "mutated"

    recorder = EventRecorder(
        context={"model_id": "worker", "model": "fallback", "metadata": {"labels": ["original"]}},
        on_event=listener,
    )
    planner = recorder.emit("model_request", "planner", data={"model_id": "planner", "model": "alias", "tags": ["case"]})
    verifier = recorder.emit("model_request", "verifier", data={"model_id": None, "model": "verifier"})
    explicit = recorder.emit("model_request", "override", model_id="explicit", data={"model_id": "planner"})
    fallback = recorder.emit("input", "no payload model")

    assert [e["model_id"] for e in (planner, verifier, explicit, fallback)] == ["planner", "verifier", "explicit", "worker"]
    assert planner["data"]["tags"] == ["case"] and "tags" not in fallback["data"]
    assert callback_contexts == [["original"]] * 4


def test_resource_monitor_bounds_samples_and_separates_lab_server_and_host(monkeypatch, provider_http):
    base_url, routes, seen = provider_http
    routes["/api/ps"] = (200, "application/json", {"models": [{"name": "resident", "size": 1000, "size_vram": 750}]})
    lab_pid = observability.os.getpid()
    server_pid = lab_pid + 1_000_000
    mib = 1024 * 1024

    def process(pid, name, rss, cpu):
        return SimpleNamespace(pid=pid, info={"name": name}, memory_info=lambda: SimpleNamespace(rss=rss * mib),
                               cpu_percent=lambda interval: cpu)

    lab = process(lab_pid, "ollama.exe", 100, 12.0)
    servers = [process(server_pid, "OLLAMA.EXE", 400, 130.0), process(server_pid + 1, "llama-server", 50, 15.0)]
    monkeypatch.setattr(observability, "psutil", SimpleNamespace(
        Error=RuntimeError,
        Process=lambda pid: lab if pid == lab_pid else None,
        process_iter=lambda attrs: [lab, *servers, process(server_pid + 2, "other.exe", 999, 98.0)],
        virtual_memory=lambda: SimpleNamespace(used=800 * mib, available=200 * mib, total=1000 * mib),
        cpu_percent=lambda interval: 34.0,
        disk_io_counters=lambda: SimpleNamespace(read_bytes=20 * mib, write_bytes=10 * mib),
    ))
    monkeypatch.setattr(observability, "time", SimpleNamespace(
        perf_counter=iter((0, 1, 1.1, 2, 2.1, 3, 3.1, 4, 4.1, 5)).__next__,
        thread_time=iter((0, .02, .02, .04, .04, .06, .06, .08)).__next__,
    ))
    monitor = ResourceMonitor(0.001, 4, ollama_base_url=base_url)
    monitor.set_phase("model_load")
    powers = iter(("20", "40", "N/A", "80"))

    def gpu(cmd, **kwargs):
        assert "temperature.gpu,power.draw" in cmd[1] and kwargs["shell"] is False
        power = next(powers)
        if power == "20":
            monitor.set_phase("inference")
        return SimpleNamespace(returncode=0, stdout=f"Fixture GPU, 512, 1024, 64, 55, {power}\n")

    monkeypatch.setattr(observability.subprocess, "run", gpu)
    monitor.start()
    try:
        monitor._thread.join(timeout=3.0)
        assert not monitor._thread.is_alive()
        monitor.mark_oom()
    finally:
        summary = monitor.stop()

    samples = summary["samples"]
    assert [sample["phase"] for sample in samples] == ["model_load", "inference", "inference", "inference"]
    assert samples[0]["server_cpu_pct"] is samples[0]["lab_cpu_pct"] is samples[0]["system_cpu_pct"] is None
    sample = samples[1]
    assert (sample["lab_pid"], sample["lab_rss_mb"], sample["lab_cpu_pct"]) == (lab_pid, 100.0, 12.0)
    assert sample["server_pids"] == [server_pid, server_pid + 1]
    assert (sample["server_rss_mb"], sample["server_cpu_pct"], sample["system_cpu_pct"]) == (450.0, 145.0, 34.0)
    assert (sample["system_ram_avail_mb"], sample["disk_read_mb"], sample["disk_write_mb"]) == (200.0, 20.0, 10.0)
    assert summary["resident_models"] == [{
        "name": "resident", "digest": None, "size_bytes": 1000, "size_vram_bytes": 750,
        "cpu_offload_bytes": 250, "gpu_residency_pct": 75.0,
    }]
    assert [path for path, _, _ in seen] == ["/api/ps", "/api/ps"]
    assert samples[2]["resident_models"] is None and samples[2]["gpu_power_w"] is None
    assert (summary["peak_vram_mib"], summary["peak_system_ram_mb"], summary["peak_server_rss_mb"]) == (512.0, 800.0, 450.0)
    assert summary["peak_gpu_power_w"] == 80.0 and summary["oom_detected"] is True
    assert summary["integrated_gpu_energy_joules"] == 30.0 and "whole-GPU" in summary["energy_caveat"]
    assert (summary["sampler_overhead_ms"], summary["sampler_cpu_ms"], summary["overhead_pct"]) == (400.0, 80.0, 8.0)
    assert summary["sampler_stop_timed_out"] is False


def test_resource_monitor_keeps_unavailable_readings_null(monkeypatch):
    monkeypatch.setattr(observability, "psutil", None)

    def no_gpu(*_args, **_kwargs):
        raise FileNotFoundError("nvidia-smi not installed")

    monkeypatch.setattr(observability.subprocess, "run", no_gpu)
    monitor = ResourceMonitor(max_samples=1)
    monitor.start()
    try:
        monitor._thread.join(timeout=3.0)
    finally:
        summary = monitor.stop()
    assert len(summary["samples"]) == 1
    sample = summary["samples"][0]
    assert sample["lab_pid"] == observability.os.getpid() and sample["server_pids"] is None
    assert sample["lab_rss_mb"] is sample["system_ram_used_mb"] is sample["vram_used_mib"] is None
    assert summary["peak_vram_mib"] is summary["integrated_gpu_energy_joules"] is summary["oom_detected"] is None


def test_resource_monitor_stop_waits_only_five_seconds_for_stuck_probe():
    joined = []
    monitor = ResourceMonitor()
    monitor._thread = SimpleNamespace(join=lambda *, timeout: joined.append(timeout), is_alive=lambda: True)
    summary = monitor.stop()
    assert joined == [5.0] and monitor._stop_event.is_set()
    assert summary["sampler_stop_timed_out"] is True and summary["samples"] == []


def test_workspace_hash_normalizes_line_endings_and_diff_keeps_path_evidence(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    change = src / "main.py"
    change.write_bytes(b"value = 1\r\n")
    (tmp_path / "delete.txt").write_bytes(b"remove\n")
    (tmp_path / "keep.txt").write_bytes(b"stay")
    (tmp_path / "binary.bin").write_bytes(b"\xff\x00\xfe")
    (tmp_path / ".git").write_bytes(b"gitdir: git-worktree-metadata")
    ignored = src / ".git"
    ignored.mkdir()
    (ignored / "secrets.txt").write_bytes(b"not in workspace evidence")
    before_files = snapshot_workspace_files(tmp_path)
    initial = hash_workspace(tmp_path)
    assert list(before_files) == ["delete.txt", "keep.txt", "src/main.py"]
    change.write_bytes(b"value = 1\n")
    assert hash_workspace(tmp_path) == initial

    change.write_bytes(b"value = 2")
    (tmp_path / "delete.txt").unlink()
    (src / "new.txt").touch()
    result = compute_workspace_diff(before_files, tmp_path)
    assert result["initial_hash"] == initial != result["final_hash"] == hash_workspace(tmp_path)
    assert result["modified_files"] == ["src/main.py"] and result["created_files"] == ["src/new.txt"]
    assert result["deleted_files"] == ["delete.txt"] and result["unchanged_files"] == ["keep.txt"]
    assert "-value = 1\n+value = 2\n\\ No newline at end of file\n" in result["diffs"]["src/main.py"]
    assert result["diffs"]["src/new.txt"] == "--- /dev/null\n+++ b/src/new.txt\n"
    assert result["diffs"]["delete.txt"].startswith("--- a/delete.txt\n+++ /dev/null\n")


def test_raw_workspace_seal_includes_binary_ignored_and_unexpected_entries(tmp_path):
    source = tmp_path / "source.py"
    source.write_bytes(b"value = 1\r\n")
    cache = tmp_path / ".pytest_cache"
    cache.mkdir()
    blob = b"\xff\x00\x99"
    (cache / "generated.bin").write_bytes(blob)
    (tmp_path / "unplanned.txt").write_text("unplanned", encoding="utf-8")

    before_files = snapshot_workspace_files(tmp_path)
    initial = seal_workspace_inventory(tmp_path)
    assert initial == seal_workspace_inventory(tmp_path)
    assert initial["entries"]["source.py"]["sha256"] == hashlib.sha256(b"value = 1\r\n").hexdigest()
    assert initial["entries"][".pytest_cache"]["kind"] == "directory"
    binary = initial["entries"][".pytest_cache/generated.bin"]
    assert binary["is_binary"] is True and binary["cache_or_ignored"] is True
    assert binary["size_bytes"] == len(blob) and binary["sha256"] == hashlib.sha256(blob).hexdigest()
    assert initial["entries"]["unplanned.txt"]["kind"] == "file"

    source.write_bytes(b"value = 1\n")
    display = compute_workspace_diff(before_files, tmp_path)
    assert display["modified_files"] == [] and display["initial_hash"] == display["final_hash"]
    assert seal_workspace_inventory(tmp_path)["inventory_hash"] != initial["inventory_hash"]


def test_workspace_seal_records_links_without_traversing_targets(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").touch()
    alias = ws / "alias"
    try:
        alias.symlink_to(outside, target_is_directory=True)
    except (NotImplementedError, OSError):
        # Windows may disallow symlink creation for this account.
        alias.mkdir()
        (alias / "private.txt").touch()
        original_lstat = Path.lstat
        original_readlink = observability.os.readlink
        monkeypatch.setattr(Path, "lstat", lambda path: (
            SimpleNamespace(st_mode=stat.S_IFLNK) if path == alias else original_lstat(path)
        ))
        monkeypatch.setattr(observability.os, "readlink", lambda path: (
            str(outside) if Path(path) == alias else original_readlink(path)
        ))
    entries = seal_workspace_inventory(ws)["entries"]
    assert list(entries) == ["alias"]
    assert entries["alias"]["kind"] == "symlink"
    assert entries["alias"]["link_target"].endswith("outside") and entries["alias"]["sha256"] is None


def test_pytest_counts_distinguish_empty_and_unavailable_summaries():
    output = ("printed '83 passed' early\nFAILED test_file.py::test_bad\n"
              "\x1b[31m=== 1 failed, 4 passed, 2 skipped, 3 errors, 1 xfailed in 2.07s ===\x1b[0m\n")
    assert parse_pytest_output(output, 1) == {
        "exit_code": 1, "passed_count": 4, "failed_count": 1, "error_count": 3, "skipped_count": 2,
        "total_assertions_ran": 5, "authoritative": True, "unverified_counts": None,
    }
    assert parse_pytest_output("no tests ran in 0.02s", 5)["total_assertions_ran"] == 0
    result = parse_pytest_output("collected 3 items\nprocess interrupted", None)
    assert result["authoritative"] is False and result["unverified_counts"] is None


def test_pytest_printed_success_without_exit_code_is_only_unverified_evidence():
    output = "17 passed in 0.01s"
    unknown = parse_pytest_output(output, None)
    assert unknown["authoritative"] is False and unknown["exit_code"] is None
    assert all(unknown[key] is None for key in ("passed_count", "failed_count", "error_count",
                                               "skipped_count", "total_assertions_ran"))
    assert unknown["unverified_counts"]["passed_count"] == 17
    verified = parse_pytest_output(output, 0)
    assert verified["authoritative"] is True and verified["passed_count"] == 17


_FAILURE_CASES = {
    "runtime_incompatibility": {"error_type": "config_error"},
    "resource_exhaustion": {"oom_detected": True},
    "timeout": {"error_type": "timeout"},
    "context_truncation": {"evidence": {"context_truncation": True}},
    "missing_information": {"evidence": {"missing_information": True}},
    "incorrect_context_selection": {"evidence": {"incorrect_context_selection": True}},
    "tool_syntax_failure": {"syntax_valid": False, "tool_execution_ok": False},
    "tool_execution_failure": {"syntax_valid": True, "tool_execution_ok": False},
    "incorrect_decomposition": {"evidence": {"incorrect_decomposition": True}},
    "incorrect_implementation": {"evidence": {"incorrect_implementation": True}},
    "contract_violation": {"evidence": {"contract_violation": True}},
    "integration_failure": {"evidence": {"integration_failure": True}},
    "verification_failure": {"error_type": "tests_failed"},
    "regression": {"evidence": {"regression": True, "verification_failure": True}},
    "false_success_claim": {"claimed_success": True},
    "unknown": {},
}


@pytest.mark.parametrize(("category", "observed"), _FAILURE_CASES.items(), ids=list(_FAILURE_CASES))
def test_classification_requires_category_evidence(category, observed):
    result = classify_failure(verified_success=False, evidence_refs=["case-1#verify", "case-1#verify"], **observed)
    assert result.primary_cause == category and result.verified_success is False
    assert result.evidence_refs == ["case-1#verify"] and result.explanation
    if category == "false_success_claim":
        assert result.false_claim_detected and result.claimed_success is True
    elif category == "tool_syntax_failure":
        assert result.contributing_causes == []


def test_success_claim_needs_explicit_independent_failure():
    assert set(FAILURE_TAXONOMY) == set(_FAILURE_CASES)
    unverified = classify_failure(claimed_success=True).to_dict()
    assert unverified["primary_cause"] == "unknown" and unverified["verified_success"] is None
    assert unverified["false_claim_detected"] is False
    assert classify_failure(verified_success=False, evidence={"false_success_claim": True}).primary_cause == "unknown"
    verified = classify_failure(claimed_success=True, verified_success=True, error_type="timeout")
    assert verified.verified_success is True and verified.primary_cause == "unknown"
    assert verified.contributing_causes == []


@pytest.mark.parametrize("blocking_cause", ["tool_syntax_failure", "incorrect_implementation", "regression"])
def test_false_success_claim_does_not_override_an_upstream_blocking_cause(blocking_cause):
    failure = classify_failure(
        claimed_success=True, verified_success=False, evidence={blocking_cause: True, "verification_failure": True}
    )
    assert failure.primary_cause == blocking_cause and failure.false_claim_detected is True
    assert failure.contributing_causes == ["verification_failure", "false_success_claim"]
    verification_only = classify_failure(claimed_success=True, verified_success=False, error_type="tests_failed")
    assert verification_only.primary_cause == "false_success_claim"
    assert verification_only.contributing_causes == ["verification_failure"]


def test_strategy_summary_combines_call_evidence_without_double_counting():
    first = CaseResult(
        "a", "dev", "strategy", 1, True, input_tokens=10, output_tokens=5, duration_ms=10_000,
        model_metrics={"calls": [
            {"input_tokens": 100, "output_tokens": 50, "prompt_tps": 12, "eval_tps": 7.8},
            {"role": "orchestrator", "input_tokens": 3, "output_tokens": 1, "prompt_tps": 20, "eval_tps": 12.2},
        ]},
        orchestration_metrics={"orchestrator_input_tokens": 4},
        hardware_telemetry={"peak_vram_mib": 100, "peak_system_ram_mb": 200},
    )
    second = CaseResult(
        "b", "held_out", "strategy", 1, False, failure_category="tests_failed", input_tokens=5,
        orchestrator_output_tokens=1, duration_ms=30_000,
        events=[{"kind": "model_request"}, {"kind": "model_response"}],
        hardware_telemetry={"peak_vram_mib": 120, "peak_system_ram_mb": None},
        failure_attribution=classify_failure(claimed_success=True, verified_success=False).to_dict(),
    )
    summary = summarize_strategy("strategy", [first, second])
    assert summary["task_success_rate"] == 0.5 and summary["success_per_minute"] == 1.5
    assert (summary["median_duration_ms"], summary["p95_duration_ms"]) == (20_000.0, 29_000.0)
    assert (summary["total_model_calls"], summary["total_tokens"], summary["observed_tokens_subtotal"]) == (3, None, 26)
    assert summary["total_worker_tokens"] is summary["total_orchestrator_tokens"] is None
    assert (summary["avg_prompt_tps"], summary["avg_eval_tps"]) == (16.0, 10.0)
    assert (summary["peak_vram_mib"], summary["peak_system_ram_mb"]) == (120.0, 200.0)
    assert summary["failure_categories"] == {"tests_failed": 1}
    assert summary["failure_taxonomy_counts"] == {"false_success_claim": 1}
    assert summarize_strategy("empty", [])["p95_duration_ms"] is None


def test_strategy_and_splits_keep_non_evaluable_cases_out_of_failures_and_accuracy():
    results = [
        CaseResult("pass", "held_out", "s", 1, True, duration_ms=100),
        CaseResult("fail", "held_out", "s", 1, False, duration_ms=300, failure_category="verification_failure"),
        CaseResult("miss", "held_out", "s", 1, None, duration_ms=None, failure_category="timeout", missing_reason="timeout"),
        CaseResult("unqualified", "dev", "s", 1, None, duration_ms=float("inf"), missing_reason="qualification_gate"),
        CaseResult("no-attempt", "dev", "s", 1, None, duration_ms=None),
    ]
    summary = summarize_strategy("s", results)
    counts = ("total_cases", "planned_cases", "evaluable_cases", "passed_cases", "failed_cases", "missing_cases")
    assert tuple(summary[name] for name in counts) == (5, 5, 2, 1, 1, 3)
    assert summary["task_success_rate"] == 0.5 and summary["planned_yield_rate"] == 0.2
    assert summary["failure_categories"] == summary["failure_taxonomy_counts"] == {"verification_failure": 1}
    assert summary["missing_reasons"] == {"timeout": 1, "qualification_gate": 1, "unknown": 1}
    durations = ("total_duration_ms", "avg_duration_ms", "median_duration_ms", "p95_duration_ms")
    assert tuple(summary[name] for name in durations) == (400, 200, 200, 290)

    held_out, dev = (summary["split_breakdown"][split] for split in ("held_out", "dev"))
    assert tuple(held_out[name] for name in counts) == (3, 3, 2, 1, 1, 1)
    assert held_out["success_rate"] == held_out["task_success_rate"] == 0.5
    assert held_out["planned_yield_rate"] == 0.3333 and held_out["missing_reasons"] == {"timeout": 1}
    assert tuple(dev[name] for name in counts) == (2, 2, 0, 0, 0, 2)
    assert dev["task_success_rate"] is None and dev["planned_yield_rate"] == 0.0
    assert dev["failure_categories"] == dev["failure_taxonomy_counts"] == {}
    assert all(dev[name] is None for name in durations)
    empty = summarize_strategy("s", [])
    assert empty["planned_yield_rate"] is empty["task_success_rate"] is empty["total_duration_ms"] is None


@pytest.mark.parametrize("observed_verifier_output", [2, None])
def test_role_totals_measure_verifier_and_treat_planner_as_orchestrator(observed_verifier_output):
    detailed = CaseResult("detail", "dev", "s", 1, True, model_metrics={"calls": [
        {"role": "worker", "input_tokens": 11, "output_tokens": 5},
        {"role": "planner", "input_tokens": 4, "output_tokens": 2},
        {"role": "orchestrator", "input_tokens": 1, "output_tokens": 1},
        {"role": "verifier", "input_tokens": 2, "output_tokens": 3, "reasoning_tokens": 2},
    ]})
    rollup = CaseResult("rollup", "dev", "s", 1, True, orchestration_metrics={
        "worker_model_calls": 1, "worker_input_tokens": 7, "worker_output_tokens": 3,
        "planner_model_calls": 1, "planner_input_tokens": 5, "planner_output_tokens": 7,
        "verifier_model_calls": 1, "verifier_input_tokens": 4, "verifier_output_tokens": 0,
    })
    not_run = CaseResult("not-run", "dev", "s", 1, None, missing_reason="qualification_gate", duration_ms=None)
    complete = [detailed, rollup, not_run]
    summary = summarize_strategy("s", complete)
    totals = ("total_model_calls", "total_worker_tokens", "total_orchestrator_tokens", "total_verifier_tokens")
    assert tuple(summary[name] for name in totals) == (7, 26, 20, 9)
    assert summary["total_tokens"] == summary["observed_tokens_subtotal"] == 55

    unknown = CaseResult("unknown", "dev", "s", 1, False, model_metrics={"calls": [
        {"role": "verifier", "input_tokens": None, "output_tokens": observed_verifier_output},
    ]})
    summary = summarize_strategy("s", [*complete, unknown])
    assert tuple(summary[name] for name in totals) == (8, 26, 20, None)
    assert summary["total_tokens"] is None
    assert summary["observed_tokens_subtotal"] == 55 + (observed_verifier_output or 0)


def test_missing_call_usage_cannot_be_hidden_by_complete_looking_rollups():
    absent = CaseResult("counted", "dev", "s", 1, None, model_metrics={"total_model_calls": 2, "calls": [
        {"input_tokens": 4, "output_tokens": 1},
    ]})
    partial = CaseResult("partial", "dev", "s", 1, True, input_tokens=9, output_tokens=3,
                         model_metrics={"calls": [{"input_tokens": 9, "output_tokens": None}]})
    event_only = CaseResult("event", "dev", "s", 1, False, events=[
        {"kind": "model_response", "data": {"role": "planner", "input_tokens": 3, "output_tokens": None}},
    ])
    summary = summarize_strategy("s", [absent, partial, event_only])
    assert summary["total_model_calls"] == 4
    assert summary["total_tokens"] is None and summary["observed_tokens_subtotal"] == 20


def test_checkpoints_resume_without_changing_legacy_run_payloads(tmp_path):
    db_path = tmp_path / "private.sqlite"
    assert load_case_checkpoints("in-progress", db_path) == [] and not db_path.exists()
    legacy = {
        "run_id": "legacy", "experiment": "sample", "created_at": "2025-01-01T00:00:00Z",
        "status": "completed", "config": {"model": "old"},
        "resources": {"before": {"process_ram_mb": 4}},
        "summaries": {"old-strategy": {"total_cases": 1}},
        "cases": [{"case_id": "old", "strategy": "old-strategy", "split": "dev", "trial": 1, "task_success": True}],
    }
    assert save_run(legacy, db_path) == "legacy"
    assert load_case_checkpoints("legacy", db_path) == []

    failed = CaseResult("same-case", "dev", "direct", 1, False)
    retry = CaseResult("same-case", "dev", "direct", 1, True, events=[{"label": "retry retained"}])
    second_trial = CaseResult("same-case", "dev", "direct", 2, True)
    other_strategy = CaseResult("same-case", "dev", "orchestrated", 1, True)
    for case in (failed, second_trial, retry, other_strategy):
        save_case_checkpoint("in-progress", case, db_path)
    save_case_checkpoint("another-run", failed.to_dict(), db_path)

    assert get_run("in-progress", db_path) is None and get_run("legacy", db_path) == legacy
    resumed = [CaseResult(**record) for record in load_case_checkpoints("in-progress", db_path)]
    assert resumed == [retry, second_trial, other_strategy]
    assert load_case_checkpoints("another-run", db_path) == [failed.to_dict()]

    run = make_run_record(
        experiment="sample", config={"model": "new"}, case_results=resumed,
        resources_before=ResourceSnapshot(), resources_after=ResourceSnapshot(), run_id="in-progress",
    )
    save_run(run, db_path)
    assert get_run("in-progress", db_path) == run and get_run("legacy", db_path) == legacy
    assert {row["run_id"] for row in list_runs("sample", db_path=db_path)} == {"legacy", "in-progress"}
    exported = export_run_json(run, tmp_path / "exports")
    assert json.loads(exported.read_text(encoding="utf-8")) == run
    assert list(exported.parent.iterdir()) == [exported]
    with pytest.raises(ValueError):
        export_run_json({**run, "run_id": "..\\outside"}, exported.parent)


def test_checkpoint_cell_identity_keeps_context_budget_and_profile_distinct(tmp_path):
    db = tmp_path / "cases.sqlite"
    kwargs = {"db_path": db, "manifest_hash": "manifest-a"}

    def cell(context, budget="equal", profile="baseline"):
        return CaseResult("same", "held_out", "s", 1, True, extra={
            "context_mode": context, "budget_mode": budget, "model_profile": profile,
        })

    normal = cell("normal_context")
    complete = cell("complete_context")
    practical = cell("normal_context", budget="practical")
    alternative = cell("normal_context", profile="alternative")
    for case in (normal, complete, practical, alternative):
        save_case_checkpoint("run", case, **kwargs)

    explicit = cell("normal_context", profile="explicit")
    save_case_checkpoint("run", explicit, cell_key="frozen-cell", **kwargs)
    assert load_case_checkpoints("run", db, cell_key="frozen-cell", expected_manifest_hash="manifest-a") == [
        explicit.to_dict()
    ]
    assert load_case_checkpoints("run", db, cell_key="frozen-cell", manifest_hash="manifest-a") == [explicit.to_dict()]
    assert {json.dumps(res["extra"], sort_keys=True)
            for res in load_case_checkpoints("run", db, expected_manifest_hash="manifest-a")} == {
        json.dumps(case.extra, sort_keys=True) for case in (normal, complete, practical, alternative, explicit)
    }
    with pytest.raises(ValueError, match="different planned cell"):
        save_case_checkpoint("run", complete, cell_key="frozen-cell", **kwargs)
    with pytest.raises(ValueError, match="Manifest hash mismatch"):
        save_case_checkpoint("run", explicit, db, cell_key="frozen-cell", manifest_hash="stale")
    with pytest.raises(ValueError, match="Manifest hash mismatch"):
        load_case_checkpoints("run", db, expected_manifest_hash="stale")

    save_case_checkpoint("run", cell("stale_context"), db, manifest_hash="stale")
    with pytest.raises(ValueError, match="Manifest hash mismatch"):
        load_case_checkpoints("run", db, cell_key="frozen-cell", expected_manifest_hash="manifest-a")


def test_checkpoint_migration_keeps_previous_evidence_without_inventing_manifest(tmp_path):
    db = tmp_path / "v1.sqlite"
    legacy = CaseResult("case", "held_out", "direct", 1, True, extra={"context_mode": "normal_context"})
    with closing(sqlite3.connect(db)) as connection:
        connection.execute("""
            CREATE TABLE case_checkpoints (
                run_id TEXT NOT NULL, case_id TEXT NOT NULL, strategy TEXT NOT NULL, trial INTEGER NOT NULL,
                updated_at TEXT NOT NULL, payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, case_id, strategy, trial)
            )
        """)
        connection.execute("INSERT INTO case_checkpoints VALUES (?, ?, ?, ?, ?, ?)", (
            "legacy", legacy.case_id, legacy.strategy, legacy.trial, "2025-01-01T00:00:00Z", json.dumps(legacy.to_dict()),
        ))
        connection.commit()
    assert load_case_checkpoints("legacy", db) == [legacy.to_dict()]
    with pytest.raises(ValueError, match="Manifest hash mismatch"):
        load_case_checkpoints("legacy", db, expected_manifest_hash="manifest")

    other = CaseResult("case", "held_out", "direct", 1, False, extra={"context_mode": "complete_context"})
    save_case_checkpoint("legacy", other, db)  # New and old physical keys coexist after migration.
    assert {record["extra"]["context_mode"] for record in load_case_checkpoints("legacy", db)} == {
        "normal_context", "complete_context",
    }
    with pytest.raises(ValueError, match="Manifest hash mismatch"):
        load_case_checkpoints("legacy", db, expected_manifest_hash="manifest")


def test_persistence_paths_redact_evidence_without_mutating_inputs(tmp_path):
    db = tmp_path / "scrubbed.sqlite"
    case = CaseResult("case", "dev", "direct", 1, True, events=[{
        "data": {"headers": {"Authorization": "private-header"}, "note": "rejected Bearer private-token"},
    }])
    run = make_run_record(
        experiment="sample", config={"model": "mock", "api_key": "private-key"},
        case_results=[case], resources_before=ResourceSnapshot(), resources_after=ResourceSnapshot(), run_id="run",
    )
    run["summaries"]["direct"]["secret"] = "private-summary"
    save_case_checkpoint("run", case, db)
    save_run(run, db)
    path = export_run_json(run, tmp_path / "output")

    record = get_run("run", db)
    assert record == json.loads(path.read_text(encoding="utf-8"))
    assert record["config"]["api_key"] == "***"
    assert list_runs(db_path=db)[0]["summaries"]["direct"]["secret"] == "***"
    assert load_case_checkpoints("run", db) == record["cases"]
    assert record["cases"][0]["events"][0]["data"] == {
        "headers": {"Authorization": "***"}, "note": "rejected Bearer ***",
    }
    assert run["config"]["api_key"] == "private-key" and case.events[0]["data"]["note"].endswith("private-token")
