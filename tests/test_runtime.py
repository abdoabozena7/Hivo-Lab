"""Verification tests for core/runtime.py: hardware, model profiles, qualification harness, llama.cpp."""

from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any

import psutil
import pytest

from core import runtime

GIB = 1024**3
SMALL_MODEL = "qwen2.5-coder:1.5b"
FAKE_MODEL = "fake:1b"
SLEEPER = "import time; time.sleep(300)"
# Prints a port it listens on, then idles (the venv python.exe may be a launcher that spawns the real interpreter as a child).
LISTENER = "import socket, time\ns = socket.socket()\ns.bind(('127.0.0.1', 0))\ns.listen()\nprint(s.getsockname()[1], flush=True)\ntime.sleep(300)\n"
# A parent that spawns a child and prints the child's pid, to prove the whole spawned tree is stopped.
PARENT_WITH_CHILD = f"import subprocess, sys, time\nchild = subprocess.Popen([sys.executable, '-c', {SLEEPER!r}])\nprint(child.pid, flush=True)\ntime.sleep(300)\n"
HEALTH_SERVER = (
    "import http.server, sys\n"
    "class Handler(http.server.BaseHTTPRequestHandler):\n"
    "    def do_GET(self):\n"
    "        body = b'{\"status\": \"ok\"}'\n"
    "        self.send_response(200)\n"
    "        self.send_header('Content-Length', str(len(body)))\n"
    "        self.end_headers()\n"
    "        self.wfile.write(body)\n"
    "    def log_message(self, *args):\n"
    "        pass\n"
    "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()\n"
)


class HealthHandler(BaseHTTPRequestHandler):
    """Answers every GET with an ok llama-server /health payload."""

    def do_GET(self) -> None:
        body = b'{"status": "ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture()
def scratch_dir():
    """Scratch space inside the project (never the system temp dir)."""
    root = runtime.SCRATCH_DIR / "tests"
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="t_", dir=root))
    yield path
    shutil.rmtree(path, ignore_errors=True)
    runtime._remove_if_empty(root)
    runtime._remove_if_empty(runtime.SCRATCH_DIR)


class FakeOllama:
    """Local HTTP stand-in for Ollama (/api/*) and llama-server (/v1/chat/completions) with scriptable failures."""

    SIZE = GIB

    def __init__(
        self,
        *,
        supports_tools: bool = True,
        eval_tok_s: float = 50.0,
        openai_eval_tok_s: float = 25.0,
        error_on_generation: set[int] | None = None,
        reject_tool_history: bool = False,
        stuck_unload: bool = False,
        unload_after_polls: int = 0,
    ) -> None:
        self.supports_tools = supports_tools
        self.eval_tok_s = eval_tok_s
        self.openai_eval_tok_s = openai_eval_tok_s
        self.error_on_generation = error_on_generation or set()
        self.reject_tool_history = reject_tool_history
        self.stuck_unload = stuck_unload
        self.unload_after_polls = unload_after_polls
        self.generations: list[dict[str, Any]] = []  # /api/chat generation requests
        self.openai_requests: list[dict[str, Any]] = []
        self.events: list[str] = []  # "ollama", "llama_server", "unload" in arrival order
        self.ps_calls = 0
        self.resident = False
        self._unload_requested = False
        self._polls_since_unload = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def _send(self, payload: dict[str, Any], status: int = 200) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                self._send(fake.get(self.path))

            def do_POST(self) -> None:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                self._send(fake.post(self.path, payload))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _listed(self) -> list[dict[str, Any]]:
        return [{"name": FAKE_MODEL, "model": FAKE_MODEL, "size": self.SIZE, "size_vram": self.SIZE, "context_length": 4096}]

    def get(self, path: str) -> dict[str, Any]:
        if path == "/api/version":
            return {"version": "fake"}
        if path == "/api/tags":
            return {"models": [{"name": FAKE_MODEL, "model": FAKE_MODEL, "digest": "ab" * 32, "size": self.SIZE, "modified_at": "2026-01-01T00:00:00Z"}]}
        if path == "/api/ps":
            self.ps_calls += 1
            if self._unload_requested and not self.stuck_unload:
                if self._polls_since_unload >= self.unload_after_polls:
                    self.resident = self._unload_requested = False
                else:
                    self._polls_since_unload += 1
            return {"models": self._listed() if self.resident else []}
        return {"error": f"unknown path {path}"}

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        if path == "/api/show":
            capabilities = ["completion", "tools"] if self.supports_tools else ["completion"]
            info = {"general.architecture": "llama", "general.parameter_count": 1_000_000_000, "llama.context_length": 4096}
            return {"modelfile": "FROM nowhere", "details": {"parameter_size": "1B", "quantization_level": "Q4_K_M"}, "model_info": info, "capabilities": capabilities, "tensors": []}
        if path == "/api/chat" and payload.get("keep_alive") == 0 and not payload.get("messages"):
            self.events.append("unload")
            self._unload_requested, self._polls_since_unload = True, 0
            return {"model": FAKE_MODEL, "done": True, "done_reason": "unload"}
        if path == "/api/chat":
            self.generations.append(payload)
            self.events.append("ollama")
            if len(self.generations) in self.error_on_generation or self._rejects(payload):
                return {"error": "model runner has unexpectedly stopped"}
            self.resident = True
            return {
                "model": FAKE_MODEL,
                "message": {"role": "assistant", "content": "ok"},
                "done": True,
                "done_reason": "stop",
                "total_duration": 200_000_000,
                "load_duration": 50_000_000,
                "prompt_eval_count": 40,
                "prompt_eval_duration": 50_000_000,
                "eval_count": 10,
                "eval_duration": int(10 / self.eval_tok_s * 1e9),
            }
        if path == "/v1/chat/completions":
            self.openai_requests.append(payload)
            self.events.append("llama_server")
            if self._rejects(payload):
                return {"error": {"message": "unsupported message shape"}}
            return {
                "choices": [{"finish_reason": "stop", "message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 40, "completion_tokens": 10},
                "timings": {"prompt_per_second": 800.0, "predicted_per_second": self.openai_eval_tok_s, "prompt_ms": 50.0, "predicted_ms": 10 / self.openai_eval_tok_s * 1000},
            }
        return {"error": f"unknown path {path}"}

    def _rejects(self, payload: dict[str, Any]) -> bool:
        return self.reject_tool_history and any(m.get("tool_calls") or m.get("role") == "tool" for m in payload.get("messages", []))


@pytest.fixture()
def fake_ollama():
    servers: list[FakeOllama] = []

    def make(**options: Any) -> FakeOllama:
        servers.append(FakeOllama(**options))
        return servers[-1]

    yield make
    for server in servers:
        server.close()


@pytest.fixture()
def quick_vram(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the multi-second VRAM settling waits when the model is a fake."""
    monkeypatch.setattr(runtime, "settle_vram", lambda timeout_seconds=20.0: 0)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def reply(content: str = "", tool_calls: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A normalized model reply as produced by OllamaChat / OpenAIChat."""
    calls = [{"id": f"call_{i}", "name": c["name"], "arguments": c["arguments"], "error": None} for i, c in enumerate(tool_calls or [])]
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]
    base = {key: None for key in runtime.TIMING_KEYS}
    return {**base, "content": content, "thinking": "", "tool_calls": calls, "assistant_message": message, "wall_latency_ms": 5.0, "completion_tokens": 7}


class ScriptedModel:
    """Deterministic stand-in for a model: replays prepared replies and records the requests it saw."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def chat(self, messages: list[dict[str, Any]], *, tools=None, response_schema=None, max_tokens: int = 512, think=None) -> dict[str, Any]:
        self.requests.append({"messages": list(messages), "tools": tools, "schema": response_schema})
        return self.replies.pop(0)

    def tool_message(self, call: dict[str, Any], output: str) -> dict[str, Any]:
        return {"role": "tool", "tool_name": call["name"], "content": output}


READ = {"name": "read_file", "arguments": {"path": "discount.py"}}
FIX = {
    "name": "edit_file",
    "arguments": {
        "path": "discount.py",
        "old_text": "return price - price * percent",
        "new_text": "return price - price * percent / 100",
    },
}


# ------------------------------------------------------------------ hardware and budgets


def test_parse_nvidia_smi_query_maps_unavailable_fields_to_none() -> None:
    line = "NVIDIA GeForce RTX 3060 Laptop GPU, 617.14, 6144, 10, 5985, [N/A], 140.00, 100.00, 8.6"
    gpu = runtime.parse_nvidia_smi_query(line)
    assert gpu.name == "NVIDIA GeForce RTX 3060 Laptop GPU"
    assert (gpu.vram_total_mib, gpu.vram_used_mib, gpu.vram_free_mib) == (6144, 10, 5985)
    assert gpu.power_limit_w is None and gpu.power_max_limit_w == 140.0 and gpu.power_default_limit_w == 100.0
    assert gpu.compute_capability == "8.6"
    with pytest.raises(ValueError):
        runtime.parse_nvidia_smi_query("only, three, fields")


def test_detect_hardware_profile_matches_the_real_host() -> None:
    hw = runtime.detect_hardware_profile()
    vm = psutil.virtual_memory()
    assert hw.cpu_model and hw.cpu_physical_cores and hw.cpu_physical_cores <= hw.cpu_logical_threads
    assert hw.ram_total_bytes == vm.total
    assert 0 < hw.ram_available_bytes <= hw.ram_total_bytes
    assert hw.commit_source in {"GlobalMemoryStatusEx", "/proc/meminfo", "unavailable"}
    if hw.commit_limit_bytes is not None:
        assert hw.commit_limit_bytes >= hw.ram_total_bytes and 0 < hw.commit_available_bytes <= hw.commit_limit_bytes
    for disk in hw.disks:
        assert abs(disk.free_bytes - shutil.disk_usage(disk.drive + "\\").free) < GIB
        assert 0 < disk.free_bytes <= disk.total_bytes
    if shutil.which("nvidia-smi"):
        assert hw.gpu is not None and hw.gpu.vram_total_mib and hw.gpu.vram_total_mib > 0 and hw.gpu.driver_version
    json.dumps(hw.to_dict())


def test_commit_memory_reads_the_exact_os_counters() -> None:
    limit, available, source = runtime.commit_memory()
    if os.name != "nt":
        assert source in {"/proc/meminfo", "unavailable"}
        return
    vm, swap = psutil.virtual_memory(), psutil.swap_memory()
    assert source == "GlobalMemoryStatusEx"
    assert vm.total <= limit and 0 < available <= limit
    # psutil defines the Windows swap total as page-file total minus physical memory, so an independent native call must agree
    assert abs(limit - (vm.total + swap.total)) < GIB


def test_disk_budget_keeps_the_free_space_floor() -> None:
    fits = runtime.disk_budget(int(57.77 * GIB), 8_988_123_810)
    assert fits["ok"] is True and fits["remaining_after_bytes"] > runtime.MIN_FREE_DISK_BYTES
    # C: after the 14b and gpt-oss:20b pulls, a 19.85 GB qwen2.5-coder:32b would break the 20 GiB floor
    blocked = runtime.disk_budget(int(36.55 * GIB), 19_851_349_410)
    assert blocked["ok"] is False and blocked["remaining_after_bytes"] < runtime.MIN_FREE_DISK_BYTES


def test_memory_headroom_verdicts() -> None:
    check = runtime.check_memory_headroom
    assert check(4 * GIB, 5 * GIB, int(5.8 * GIB))["verdict"] == "gpu_only"
    split = check(9 * GIB, 5 * GIB, int(5.8 * GIB))
    assert split["verdict"] == "gpu_cpu_split" and 0 < split["estimated_cpu_resident_bytes"] < 5 * GIB
    assert check(20 * GIB, 5 * GIB, int(5.8 * GIB))["verdict"] == "exceeds_free_ram"
    assert check(4 * GIB, 5 * GIB, 0)["verdict"] == "gpu_cpu_split"


def test_resource_sampler_reports_ram_and_vram_extremes() -> None:
    with runtime.ResourceSampler(interval_seconds=0.1) as sampler:
        time.sleep(0.35)
    summary = sampler.summary()
    assert summary["samples"] >= 3 and summary["duration_s"] >= 0.3
    assert summary["ram_available_min_bytes"] <= min(summary["ram_available_start_bytes"], summary["ram_available_end_bytes"])
    if shutil.which("nvidia-smi"):
        assert summary["vram_used_max_mib"] >= summary["vram_used_start_mib"] >= 0
    assert "extra_max" not in summary


def test_read_gpu_telemetry_decodes_throttle_bits_and_skips_unavailable_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "_run_text", lambda cmd, timeout=15.0: "79, 1350, 2100, 98.5, 100, 4, 16, 0x0000000000000024\n")
    hot = runtime.read_gpu_telemetry()
    assert hot["temperature_c"] == 79 and hot["sm_clock_mhz"] == 1350 and hot["power_draw_w"] == 98.5 and hot["pcie_gen"] == 4 and hot["pcie_width"] == 16
    assert hot["throttle_mask"] == 0x24 and hot["throttle_thermal"] == 1.0 and hot["throttle_power"] == 1.0  # SW thermal slowdown + SW power cap
    monkeypatch.setattr(runtime, "_run_text", lambda cmd, timeout=15.0: "43, 210, 2100, [N/A], 0, 1, 8, 0x0000000000000001\n")
    idle = runtime.read_gpu_telemetry()
    assert "power_draw_w" not in idle and idle["throttle_thermal"] == 0.0 and idle["throttle_power"] == 0.0  # 0x1 = GPU idle
    monkeypatch.setattr(runtime, "_run_text", lambda cmd, timeout=15.0: None)
    assert runtime.read_gpu_telemetry() is None


def test_resource_sampler_summarizes_extra_probe_values() -> None:
    values = iter([{"a": 1.0}, {"a": 5.0, "b": 2.0}, {"a": 3.0}])
    with runtime.ResourceSampler(interval_seconds=0.05, extra_probe=lambda: next(values, {"a": 0.0})) as sampler:
        time.sleep(0.3)
    summary = sampler.summary()
    assert summary["extra_first"] == {"a": 1.0, "b": None}
    assert summary["extra_max"] == {"a": 5.0, "b": 2.0} and summary["extra_min"] == {"a": 0.0, "b": 2.0}
    assert summary["extra_samples"] == summary["samples"] and 0.0 < summary["extra_mean"]["a"] < 5.0


TYPEPERF_SAMPLE = r"""
"(PDH-CSV 4.0)","\\HOST\GPU Adapter Memory(luid_0x00000000_0x0000E197_phys_0)\Dedicated Usage","\\HOST\GPU Adapter Memory(luid_0x00000000_0x0000E197_phys_0)\Shared Usage","\\HOST\GPU Process Memory(pid_7_luid_0x00000000_0x0000D308_phys_0)\Dedicated Usage","\\HOST\GPU Process Memory(pid_7_luid_0x00000000_0x0000E197_phys_0)\Dedicated Usage","\\HOST\GPU Process Memory(pid_7_luid_0x00000000_0x0000E197_phys_0)\Shared Usage"
"12/12/2026 17:33:32.683","6500.000000","2100.000000","1000.000000","5000.000000","2000.000000"
Exiting, please wait...
"""


def test_parse_typeperf_csv_reads_counter_instances_and_values() -> None:
    parsed = runtime.parse_typeperf_csv(TYPEPERF_SAMPLE)
    assert parsed[("pid_7_luid_0x00000000_0x0000E197_phys_0", "Shared Usage")] == 2000.0
    assert parsed[("luid_0x00000000_0x0000E197_phys_0", "Dedicated Usage")] == 6500.0 and len(parsed) == 5
    assert runtime.parse_typeperf_csv("Error: No valid counters.\n") == {}


def test_parse_llama_buffer_sizes_sums_per_device_and_kind() -> None:
    text = (
        "load_tensors:        CUDA0 model buffer size =  5130.25 MiB\n"
        "load_tensors:    CUDA_Host model buffer size =   417.90 MiB\n"
        "llama_context:  CUDA_Host  output buffer size =     0.58 MiB\n"
        "llama_kv_cache:      CUDA0 KV buffer size =   768.00 MiB\n"
        "llama_kv_cache: size =  768.00 MiB (  4096 cells)\n"
        "sched_reserve:      CUDA0 compute buffer size =   464.00 MiB\n"
        "sched_reserve:  CUDA_Host compute buffer size =    16.02 MiB\n"
    )
    assert runtime.parse_llama_buffer_sizes(text) == {
        "CUDA0 model": 5130.25, "CUDA_Host model": 417.9, "CUDA_Host output": 0.58, "CUDA0 KV": 768.0, "CUDA0 compute": 464.0, "CUDA_Host compute": 16.02,
    }  # fmt: skip
    assert runtime.parse_llama_buffer_sizes("nothing here") == {}


@pytest.mark.skipif(os.name != "nt", reason="WDDM performance counters exist on Windows only")
def test_read_wddm_gpu_memory_sums_the_process_over_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runtime, "_run_text", lambda cmd, timeout=15.0: TYPEPERF_SAMPLE)
    memory = runtime.read_wddm_gpu_memory(7)
    assert memory["process_dedicated_bytes"] == 6000.0 and memory["process_shared_bytes"] == 2000.0
    assert memory["process_0x0000E197_shared_bytes"] == 2000.0 and memory["adapter_0x0000E197_shared_bytes"] == 2100.0
    monkeypatch.setattr(runtime, "_run_text", lambda cmd, timeout=15.0: None)
    assert runtime.read_wddm_gpu_memory(7) is None


# ------------------------------------------------------------------ model profile derivations


def test_derive_architecture_detects_moe_from_expert_metadata() -> None:
    moe = {"general.architecture": "gptoss", "gptoss.expert_count": 32, "gptoss.expert_used_count": 4}
    assert runtime.derive_architecture(moe) == ("MoE", 32, 4)
    assert runtime.derive_architecture({"general.architecture": "qwen2", "qwen2.block_count": 28}) == ("Dense", None, None)
    single = {"general.architecture": "x", "x.expert_count": 1, "x.expert_used_count": 1}
    assert runtime.derive_architecture(single)[0] == "Dense"
    assert runtime.derive_architecture({}) == (None, None, None)


def test_active_parameters_are_derived_from_expert_tensor_shapes() -> None:
    tensors = [
        {"name": "token_embd.weight", "type": "BF16", "shape": [100, 10]},
        {"name": "blk.0.attn_q.weight", "type": "BF16", "shape": [10, 10]},
        {"name": "blk.0.ffn_up_exps.weight", "type": "MXFP4", "shape": [10, 20, 8]},
        {"name": "blk.0.ffn_down_exps.weight", "type": "MXFP4", "shape": [20, 10, 8]},
    ]
    total = 1000 + 100 + 1600 + 1600
    assert sum(t["elements"] for t in runtime.tensor_type_summary(tensors).values()) == total
    active, note = runtime.derive_active_parameters("MoE", total, 8, 2, tensors)
    assert active == 1000 + 100 + 3200 * 2 // 8 and "tensor shapes" in note
    unknown, why = runtime.derive_active_parameters("MoE", total, 8, 2, None)
    assert unknown is None and "cannot be derived" in why
    assert runtime.derive_active_parameters("Dense", 7_615_616_512, None, None, None)[0] == 7_615_616_512


def test_registry_manifest_summary_matches_ollama_reported_size() -> None:
    manifest = {
        "config": {"size": 487},
        "layers": [
            {"mediaType": "application/vnd.ollama.image.model", "size": 4683074048, "digest": "sha256:60e0"},
            {"mediaType": "application/vnd.ollama.image.system", "size": 68, "digest": "sha256:66b9"},
            {"mediaType": "application/vnd.ollama.image.template", "size": 1615, "digest": "sha256:1e65"},
            {"mediaType": "application/vnd.ollama.image.license", "size": 11343, "digest": "sha256:832d"},
        ],
    }
    summary = runtime.summarize_registry_manifest("qwen2.5-coder:7b", manifest)
    assert summary["model_layer_bytes"] == 4683074048
    assert summary["total_bytes"] == 4683087561  # what /api/tags reports for the installed model


def test_inspect_ollama_model_reports_real_profile() -> None:
    profile = runtime.inspect_ollama_model(SMALL_MODEL)
    tags = runtime._request_json(f"{runtime.DEFAULT_OLLAMA_URL}/api/tags", timeout=10)["models"]
    expected = next(m for m in tags if m["name"] == SMALL_MODEL)
    assert profile.digest == expected["digest"] and len(profile.digest) == 64
    assert profile.file_size_bytes == expected["size"]
    assert profile.architecture == "Dense" and profile.active_parameters == profile.total_parameters
    assert profile.quantization == "Q4_K_M" and profile.supports_tools and not profile.supports_thinking
    assert profile.native_context_length == 32768
    assert sum(t["elements"] for t in profile.tensor_types.values()) == profile.total_parameters
    assert profile.gguf_blob_path and Path(profile.gguf_blob_path).stat().st_size == profile.gguf_blob_size_bytes
    assert profile.gguf_blob_sha256 and profile.gguf_blob_sha256 in profile.gguf_blob_path
    with pytest.raises(runtime.RuntimeRequestError):
        runtime.inspect_ollama_model("nonexistent-model-xyz:999b")


# ------------------------------------------------------------------ response normalization and tool parsing


def test_normalize_ollama_response_converts_durations_and_rates() -> None:
    raw = {
        "message": {
            "role": "assistant",
            "content": "",
            "thinking": "reasoning",
            "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "a.py"}}}],
        },
        "done_reason": "stop",
        "total_duration": 3_000_000_000,
        "load_duration": 1_000_000_000,
        "prompt_eval_count": 200,
        "prompt_eval_cached_count": 100,
        "prompt_eval_duration": 500_000_000,
        "eval_count": 50,
        "eval_duration": 1_000_000_000,
    }
    norm = runtime.normalize_ollama_response(raw, 3100.0)
    assert norm["load_ms"] == 1000.0 and norm["total_ms"] == 3000.0 and norm["wall_latency_ms"] == 3100.0
    assert norm["prompt_tokens_per_s"] == 200.0  # 100 uncached tokens in 0.5 s
    assert norm["eval_tokens_per_s"] == 50.0
    assert norm["thinking"] == "reasoning"
    assert norm["tool_calls"] == [{"id": None, "name": "read_file", "arguments": {"path": "a.py"}, "error": None}]


def test_normalize_openai_response_reads_llama_cpp_timings_and_string_arguments() -> None:
    raw = {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "content": None,
                    "reasoning_content": "think",
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}},
                        {"id": "c2", "type": "function", "function": {"name": "edit_file", "arguments": "{oops"}},
                    ],
                },
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        "timings": {"prompt_per_second": 123.456, "predicted_per_second": 65.4321, "prompt_ms": 80.0, "predicted_ms": 76.0, "cache_n": 3},
    }
    norm = runtime.normalize_openai_response(raw, 200.0)
    assert norm["eval_tokens_per_s"] == 65.43 and norm["prompt_tokens_per_s"] == 123.46
    assert norm["total_ms"] == 156.0 and norm["prompt_cached_tokens"] == 3 and norm["thinking"] == "think"
    assert norm["tool_calls"][0]["arguments"] == {"path": "a.py"} and norm["tool_calls"][0]["id"] == "c1"
    assert norm["tool_calls"][1]["arguments"] is None and "malformed" in norm["tool_calls"][1]["error"]


def test_first_balanced_json_ignores_braces_inside_strings() -> None:
    text = 'noise {"a": "}\\"{", "b": {"c": 1}} trailing {"x": 1}'
    assert json.loads(runtime.first_balanced_json(text) or "") == {"a": '}"{', "b": {"c": 1}}
    assert runtime.first_balanced_json("no braces") is None
    assert runtime.first_balanced_json('{"unclosed": 1') is None


def test_parse_tool_call_covers_the_three_protocols() -> None:
    names = {"read_file", "edit_file", "run_tests", "list_files"}
    parse = runtime.parse_tool_call

    native_text = reply('{"name": "read_file", "arguments": {"path": "a.py"}}')
    assert parse("native", native_text, names) == (None, "json_text_instead_of_tool_call")
    assert parse("native", reply("sure"), names) == (None, "no_tool_call")
    call, failure = parse("native", reply(tool_calls=[READ]), names)
    assert failure is None and call is not None and call["name"] == "read_file"

    call, failure = parse("structured_json", reply('{"tool": "read_file", "arguments": {"path": "a.py", "start_line": null}}'), names)
    assert failure is None and call is not None and call["arguments"] == {"path": "a.py"}
    assert parse("structured_json", reply("not json"), names)[1] == "invalid_json"
    assert parse("structured_json", reply('{"tool": "rm_rf", "arguments": {}}'), names)[1] == "unknown_tool"

    call, failure = parse("simplified_protocol", reply('CALL edit_file {"path": "a.py", "old_text": "}", "new_text": "x"}'), names)
    assert failure is None and call is not None and call["arguments"]["old_text"] == "}"
    call, failure = parse("simplified_protocol", reply("CALL run_tests"), names)
    assert failure is None and call is not None and call["arguments"] == {}
    call, failure = parse("simplified_protocol", reply('```json\n{"name": "read_file", "arguments": {"path": "a.py"}}\n```'), names)
    assert failure is None and call is not None and call["name"] == "read_file"
    assert parse("simplified_protocol", reply("I will read it"), names)[1] == "no_tool_call"
    assert parse("simplified_protocol", reply("   "), names)[1] == "empty_output"
    # gpt-oss style: the model answers through the native tool channel even though no `tools` were declared
    via_native_channel = reply("", tool_calls=[READ])
    assert parse("structured_json", via_native_channel, names)[1] == "tool_call_via_native_channel"
    assert parse("simplified_protocol", via_native_channel, names)[1] == "tool_call_via_native_channel"


# ------------------------------------------------------------------ smoke-test harness (scripted model, real tools + pytest)


def test_smoke_harness_confirms_a_real_fix_with_pytest(scratch_dir: Path) -> None:
    model = ScriptedModel([reply(tool_calls=[READ]), reply(tool_calls=[FIX])])
    result = runtime.run_tool_smoke_test(model, "native", scratch_dir)
    assert result["baseline_tests_failed"] is True
    assert [t["ok"] for t in result["turns"]] == [True, True]
    assert result["bug_fixed"] is True and result["tests_untouched"] is True and result["success"] is True
    assert "price * percent / 100" in (scratch_dir / "discount.py").read_text(encoding="utf-8")
    # turn 2 must have seen the real file content returned by the real read_file tool
    tool_message = model.requests[1]["messages"][-1]
    assert tool_message["role"] == "tool" and "def apply_discount" in tool_message["content"]
    assert model.requests[0]["tools"] and len(model.requests[0]["tools"]) == 4


def test_smoke_harness_rejects_tampering_with_the_tests(scratch_dir: Path) -> None:
    cheat = {
        "name": "edit_file",
        "arguments": {"path": "test_discount.py", "old_text": "== 180", "new_text": "== 200"},
    }
    result = runtime.run_tool_smoke_test(ScriptedModel([reply(tool_calls=[READ]), reply(tool_calls=[cheat])]), "native", scratch_dir)
    assert result["turns"][1]["ok"] is True  # the edit itself was applied
    assert result["tests_untouched"] is False
    assert result["bug_fixed"] is False and result["success"] is False


def test_smoke_harness_fails_cleanly_when_the_model_does_not_call_tools(scratch_dir: Path) -> None:
    prose = ScriptedModel([reply('{"name": "read_file", "arguments": {"path": "discount.py"}}')])
    result = runtime.run_tool_smoke_test(prose, "native", scratch_dir)
    assert result["success"] is False and result["bug_fixed"] is False and len(result["turns"]) == 1
    assert result["turns"][0]["failure"] == "json_text_instead_of_tool_call"
    assert result["turns"][0]["recoverable_text_call"]["name"] == "read_file"


def test_smoke_harness_text_protocols_and_wrong_tool(scratch_dir: Path) -> None:
    structured = ScriptedModel(
        [
            reply('{"tool": "read_file", "arguments": {"path": "discount.py"}}'),
            reply(json.dumps({"tool": FIX["name"], "arguments": FIX["arguments"]})),
        ]
    )
    result = runtime.run_tool_smoke_test(structured, "structured_json", scratch_dir)
    assert result["success"] is True
    assert structured.requests[0]["schema"]["properties"]["tool"]["enum"] == ["list_files", "read_file", "edit_file", "run_tests"]

    simplified = ScriptedModel(
        [
            reply('CALL read_file {"path": "discount.py"}'),
            reply("CALL edit_file " + json.dumps(FIX["arguments"])),
        ]
    )
    assert runtime.run_tool_smoke_test(simplified, "simplified_protocol", scratch_dir)["success"] is True

    wrong = ScriptedModel([reply('CALL list_files {"path": "."}')])
    outcome = runtime.run_tool_smoke_test(wrong, "simplified_protocol", scratch_dir)
    assert outcome["turns"][0]["failure"] == "wrong_tool:list_files" and outcome["success"] is False
    with pytest.raises(ValueError):
        runtime.run_tool_smoke_test(wrong, "bogus", scratch_dir)


# ------------------------------------------------------------------ admission: error payloads, verdicts, unload confirmation


def test_http_200_error_payloads_are_never_successful_generations(fake_ollama, quick_vram) -> None:
    fake = fake_ollama(error_on_generation={1, 2})
    adapter = runtime.OllamaChat(FAKE_MODEL, base_url=fake.url, num_ctx=4096)
    with pytest.raises(runtime.RuntimeRequestError) as raised:
        adapter.chat([{"role": "user", "content": "hi"}], max_tokens=8)
    assert raised.value.status == 200 and "unexpectedly stopped" in str(raised.value)

    entry = runtime._measured_request(adapter, [{"role": "user", "content": "hi"}], max_tokens=8, think=None, interval_seconds=0.2)
    assert entry["ok"] is False and entry["generation_ok"] is False and "unexpectedly stopped" in entry["error"]
    good = runtime._measured_request(adapter, [{"role": "user", "content": "hi"}], max_tokens=8, think=None, interval_seconds=0.2)
    assert good["ok"] and good["generation_ok"] and good["error"] is None


def test_normalizers_surface_error_fields_and_validity_needs_tokens_and_decode_speed() -> None:
    raw = {"error": "boom", "message": {"content": "partial"}, "prompt_eval_count": 5, "eval_count": 5, "eval_duration": 1_000_000_000}
    normalized = runtime.normalize_ollama_response(raw, 10.0)
    assert normalized["error"] == "boom" and not runtime.is_valid_generation(normalized)
    openai = runtime.normalize_openai_response({"error": {"message": "context overflow"}, "choices": []}, 10.0)
    assert openai["error"] == "context overflow" and not runtime.is_valid_generation(openai)

    good = runtime.normalize_ollama_response({"message": {"content": "x"}, "prompt_eval_count": 5, "eval_count": 5, "eval_duration": 1_000_000_000}, 10.0)
    assert good["error"] is None and runtime.is_valid_generation(good)
    for broken in ({"prompt_tokens": 0}, {"completion_tokens": 0}, {"eval_tokens_per_s": None}, {"prompt_tokens": None}):
        assert not runtime.is_valid_generation({**good, **broken})


def test_qualification_fails_when_the_warm_request_returns_an_error_payload(fake_ollama, quick_vram, scratch_dir: Path) -> None:
    fake = fake_ollama(error_on_generation={2})
    result = runtime.qualify_model_runtime(
        FAKE_MODEL, base_url=fake.url, max_tokens=8, protocols=("simplified_protocol",), unload_others=False,
        workspace_root=scratch_dir, sample_interval_seconds=0.2, unload_wait_seconds=2.0,
    )  # fmt: skip
    assert result["status"] == "failed" and result["error"].startswith("warm inference failed")
    assert result["cold"]["generation_ok"] is True and result["warm"]["generation_ok"] is False
    assert result["generation_ok"] is False
    assert result["transport_replay_ok"] is None and result["model_tool_smoke_ok"] is None and "smoke_tests" not in result
    assert len(fake.generations) == 2  # no replay or smoke request was sent after the failure
    assert result["unload_confirmed"] is True and fake.resident is False


def test_qualification_fails_when_the_cold_request_returns_an_error_payload(fake_ollama, quick_vram) -> None:
    fake = fake_ollama(error_on_generation={1})
    result = runtime.qualify_model_runtime(FAKE_MODEL, base_url=fake.url, max_tokens=8, protocols=(), unload_others=False, sample_interval_seconds=0.2, unload_wait_seconds=2.0)
    assert result["status"] == "failed" and result["error"].startswith("cold inference failed") and result["generation_ok"] is False
    assert "warm" not in result and len(fake.generations) == 1


def test_generation_replay_and_model_smoke_are_separate_verdicts(fake_ollama, quick_vram, scratch_dir: Path) -> None:
    # The fake always answers "ok": generation and the scripted replay work, but the "model" never calls a tool.
    fake = fake_ollama()
    result = runtime.qualify_model_runtime(
        FAKE_MODEL, base_url=fake.url, max_tokens=8, protocols=("simplified_protocol",), pinned_protocol="native", unload_others=False,
        workspace_root=scratch_dir, sample_interval_seconds=0.2, unload_wait_seconds=2.0,
    )  # fmt: skip
    assert result["status"] == "ok" and result["generation_ok"] is True
    assert result["transport_replay_ok"] is True and result["transport_replay_by_protocol"] == {"native": True, "simplified_protocol": True}
    assert result["pinned_protocol"] == "native"
    assert result["model_tool_smoke_ok"] is False and result["model_tool_smoke_by_protocol"] == {"simplified_protocol": False}
    assert result["unload_confirmed"] is True


def test_transport_replay_failure_does_not_fail_generation(fake_ollama, quick_vram) -> None:
    fake = fake_ollama(reject_tool_history=True)
    result = runtime.qualify_model_runtime(
        FAKE_MODEL, base_url=fake.url, max_tokens=8, protocols=(), pinned_protocol="native", unload_others=False,
        sample_interval_seconds=0.2, unload_wait_seconds=2.0,
    )  # fmt: skip
    assert result["status"] == "ok" and result["generation_ok"] is True
    assert result["transport_replay_ok"] is False and result["transport_replay_by_protocol"] == {"native": False}
    assert result["transport_replay"]["native"]["steps"][0]["ok"] is False
    assert result["model_tool_smoke_ok"] is None  # no smoke protocols were requested


def test_unload_is_confirmed_by_polling_api_ps_not_by_the_request_alone(fake_ollama) -> None:
    slow = fake_ollama(unload_after_polls=3)
    slow.resident = True
    assert runtime.unload_model(FAKE_MODEL, slow.url, wait_seconds=10.0) is True
    assert slow.ps_calls >= 4 and slow.resident is False  # polled until /api/ps stopped listing the model

    stuck = fake_ollama(stuck_unload=True)
    stuck.resident = True
    started = time.monotonic()
    assert runtime.unload_model(FAKE_MODEL, stuck.url, wait_seconds=1.0) is False
    assert time.monotonic() - started >= 1.0
    assert runtime.unload_all_models(stuck.url, wait_seconds=0.5) == {FAKE_MODEL: False}


def test_qualification_records_an_unconfirmed_unload(fake_ollama, quick_vram) -> None:
    fake = fake_ollama(stuck_unload=True)
    result = runtime.qualify_model_runtime(FAKE_MODEL, base_url=fake.url, max_tokens=8, protocols=(), replay=False, unload_others=False, sample_interval_seconds=0.2, unload_wait_seconds=1.0)
    assert result["status"] == "ok" and result["unload_confirmed"] is False
    assert any("still listed" in warning for warning in result["warnings"])


def test_replay_sends_each_protocols_message_shapes(fake_ollama) -> None:
    fake = fake_ollama()
    adapter = runtime.OllamaChat(FAKE_MODEL, base_url=fake.url)
    native = runtime.run_transport_replay(adapter, protocol="native")
    assert native["ok"] and [step["messages_sent"] for step in native["steps"]] == [4, 6]
    last = fake.generations[-1]
    roles = [message["role"] for message in last["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "tool"] and len(last["tools"]) == 4
    assert last["messages"][2]["tool_calls"][0]["function"] == {"name": "read_file", "arguments": {"path": "discount.py"}}
    assert last["messages"][3]["tool_name"] == "read_file" and "def apply_discount" in last["messages"][3]["content"]

    structured = runtime.run_transport_replay(adapter, protocol="structured_json")
    assert structured["ok"] and fake.generations[-1]["format"]["required"] == ["tool", "arguments"] and "tools" not in fake.generations[-1]
    assert json.loads(fake.generations[-1]["messages"][2]["content"])["tool"] == "read_file"
    simplified = runtime.run_transport_replay(adapter, protocol="simplified_protocol")
    assert simplified["ok"] and fake.generations[-1]["messages"][2]["content"].startswith("CALL read_file {")
    result_message = fake.generations[-1]["messages"][3]
    assert result_message["role"] == "user" and result_message["content"].startswith("Tool result for read_file:")
    with pytest.raises(ValueError):
        runtime.run_transport_replay(adapter, protocol="bogus")

    openai = runtime.run_transport_replay(runtime.OpenAIChat(fake.url), protocol="native")
    assert openai["ok"]
    messages = fake.openai_requests[-1]["messages"]
    assert messages[2]["content"] is None and messages[2]["tool_calls"][0]["id"] == "call_0"
    assert json.loads(messages[2]["tool_calls"][0]["function"]["arguments"]) == {"path": "discount.py"}
    assert messages[3]["role"] == "tool" and messages[3]["tool_call_id"] == "call_0"


def test_replay_suite_judges_the_pinned_protocol_only(fake_ollama) -> None:
    fake = fake_ollama(reject_tool_history=True)  # native history is refused, text protocols are accepted
    adapter = runtime.OllamaChat(FAKE_MODEL, base_url=fake.url)
    pinned_text = runtime.run_replay_suite(adapter, ("native", "simplified_protocol"), pinned_protocol="simplified_protocol")
    assert pinned_text["by_protocol"] == {"simplified_protocol": True, "native": False} and pinned_text["transport_replay_ok"] is True
    assert runtime.run_replay_suite(adapter, ("native", "simplified_protocol"))["transport_replay_ok"] is False  # all must pass when nothing is pinned
    assert runtime.run_replay_suite(adapter, ())["transport_replay_ok"] is False


# ------------------------------------------------------------------ llama-server process control (no model needed)


def test_stop_llama_server_kills_the_spawned_process_tree_and_spares_bystanders() -> None:
    bystander = subprocess.Popen([sys.executable, "-c", SLEEPER])
    proc = subprocess.Popen([sys.executable, "-c", PARENT_WITH_CHILD], stdout=subprocess.PIPE, text=True)
    try:
        child_pid = int(proc.stdout.readline())
        outcome = runtime.stop_llama_server(proc, timeout_seconds=10.0)
        assert {proc.pid, child_pid} <= set(outcome["tree_pids"])
        assert [entry["pid"] for entry in outcome["tree_processes"]] == outcome["tree_pids"] and all(entry["name"] for entry in outcome["tree_processes"])
        assert outcome["still_running"] is False and outcome["exit_code"] is not None
        assert not psutil.pid_exists(child_pid) and not psutil.pid_exists(proc.pid)
        assert bystander.poll() is None  # an unrelated process is never touched
    finally:
        proc.stdout.close()
        bystander.kill()
        bystander.wait()


def test_stop_llama_server_leaves_an_already_finished_process_alone() -> None:
    proc = subprocess.Popen([sys.executable, "-c", "raise SystemExit(3)"])
    proc.wait()
    assert runtime.stop_llama_server(proc) == {"exit_code": 3, "tree_pids": [], "tree_processes": [], "killed_after_terminate_timeout": [], "still_running": False}


def test_port_ownership_follows_the_actual_listener() -> None:
    bystander = subprocess.Popen([sys.executable, "-c", SLEEPER])
    proc = subprocess.Popen([sys.executable, "-c", LISTENER], stdout=subprocess.PIPE, text=True)
    try:
        port = int(proc.stdout.readline())
        family = {proc.pid, *(child.pid for child in psutil.Process(proc.pid).children(recursive=True))}
        assert runtime.port_in_use(port) is True
        assert runtime.port_listener_pids(port) and runtime.port_listener_pids(port) <= family
        assert runtime.process_owns_port(proc.pid, port) is True
        assert runtime.process_owns_port(bystander.pid, port) is False  # another process does not own the port
    finally:
        runtime.stop_llama_server(proc)
        runtime.stop_llama_server(bystander)
        proc.stdout.close()
    assert runtime._wait_port_released(port) is True and runtime.process_owns_port(proc.pid, port) is False


def test_session_refuses_a_port_that_is_already_in_use(monkeypatch: pytest.MonkeyPatch, scratch_dir: Path) -> None:
    monkeypatch.setattr(runtime, "start_llama_server", lambda *args, **kwargs: pytest.fail("must not spawn when the port is taken"))
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        with runtime.llama_server_session(scratch_dir / "x.gguf", n_gpu_layers=1, port=busy.getsockname()[1]) as session:
            pass
    assert "already in use" in session["failure"] and session["pid"] is None and session["teardown"] is None


def test_session_rejects_a_health_reply_from_a_process_it_did_not_spawn(monkeypatch: pytest.MonkeyPatch, scratch_dir: Path) -> None:
    impostor = ThreadingHTTPServer(("127.0.0.1", 0), HealthHandler)  # answers /health ok from this very test process
    threading.Thread(target=impostor.serve_forever, daemon=True).start()
    port = impostor.server_address[1]
    monkeypatch.setattr(runtime, "port_in_use", lambda port, host="127.0.0.1": False)  # simulate losing the race for the port
    monkeypatch.setattr(runtime, "start_llama_server", lambda *args, **kwargs: (subprocess.Popen([sys.executable, "-c", SLEEPER]), scratch_dir / "x.log"))
    try:
        with runtime.llama_server_session(scratch_dir / "x.gguf", n_gpu_layers=1, port=port, ready_timeout_seconds=10) as session:
            assert session["failure"] and "does not own port" in session["failure"] and session["port_owner_verified"] is False
    finally:
        impostor.shutdown()
        impostor.server_close()
    assert session["teardown"]["still_running"] is False and not psutil.pid_exists(session["pid"])


def test_session_verifies_ownership_and_always_tears_down(monkeypatch: pytest.MonkeyPatch, scratch_dir: Path) -> None:
    port = free_port()
    monkeypatch.setattr(runtime, "start_llama_server", lambda *args, **kwargs: (subprocess.Popen([sys.executable, "-c", HEALTH_SERVER, str(port)]), scratch_dir / "x.log"))
    with runtime.llama_server_session(scratch_dir / "x.gguf", n_gpu_layers=1, port=port, ready_timeout_seconds=30, sample_interval_seconds=0.2) as session:
        assert session["failure"] is None and session["port_owner_verified"] is True and session["port_listener_pids"]
        assert runtime.port_in_use(port) and session["load_resources"]["samples"] >= 2
    assert session["teardown"]["still_running"] is False and session["port_released"] is True and not psutil.pid_exists(session["pid"])

    # an exception inside the block must not leave the server behind
    with pytest.raises(RuntimeError, match="boom"):
        with runtime.llama_server_session(scratch_dir / "x.gguf", n_gpu_layers=1, port=port, ready_timeout_seconds=30) as crashed:
            assert crashed["failure"] is None
            raise RuntimeError("boom")
    assert crashed["teardown"]["still_running"] is False and not psutil.pid_exists(crashed["pid"]) and runtime._wait_port_released(port)


# ------------------------------------------------------------------ paired Ollama / llama-server probe


def test_summarize_paired_ratios_reports_median_min_max() -> None:
    pairs = [{"ratio_eval_tok_s": value, "ratio_wall_latency": 1 / value} for value in (1.0, 0.9, 1.1, 1.0, 0.95, 1.05)] + [{"pair": 7}]
    summary = runtime.summarize_paired_ratios(pairs)
    ratios = summary["eval_tok_s_ratio_ollama_over_llama_server"]
    assert summary["pairs"] == 7 and summary["complete_pairs"] == 6
    assert ratios["ratios"] == [1.0, 0.9, 1.1, 1.0, 0.95, 1.05] and ratios["median"] == 1.0 and (ratios["min"], ratios["max"]) == (0.9, 1.1)
    assert runtime.summarize_paired_ratios([])["eval_tok_s_ratio_ollama_over_llama_server"] is None


def test_paired_probe_alternates_order_and_never_overlaps_runtimes(fake_ollama, quick_vram, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = fake_ollama(eval_tok_s=60.0, openai_eval_tok_s=30.0)

    @contextmanager
    def fake_session(gguf_path: Any, **kwargs: Any):
        fake.events.append("server_up")
        yield {"failure": None, "pid": 1, "base_url": fake.url, "ready_seconds": 0.1, "port_owner_verified": True, "port_released": True, "teardown": {"still_running": False}}
        fake.events.append("server_down")

    monkeypatch.setattr(runtime, "llama_server_session", fake_session)
    result = runtime.paired_runtime_probe(FAKE_MODEL, "x.gguf", pairs=4, max_tokens=12, warmup_tokens=4, base_url=fake.url, unload_wait_seconds=2.0)
    assert [pair["order"] for pair in result["pairs"]] == [["ollama", "llama_server"], ["llama_server", "ollama"]] * 2
    assert all(pair["ratio_eval_tok_s"] == 2.0 for pair in result["pairs"])
    assert result["summary"]["eval_tok_s_ratio_ollama_over_llama_server"]["median"] == 2.0 and result["summary"]["complete_pairs"] == 4
    assert result["final_unload_confirmed"] is True and result["ollama_resident_after"] == []

    options = fake.generations[0]["options"]
    assert (options["num_gpu"], options["num_ctx"], options["num_predict"]) == (99, 4096, 4)  # warm-up request first
    assert fake.generations[1]["options"]["num_predict"] == 12 and fake.openai_requests[1]["max_tokens"] == 12
    # one runtime at a time: the model is unloaded / the server is down before the other runtime serves anything
    serving = [event for event in fake.events if event != "server_up"]
    for previous, following in zip(serving, serving[1:]):
        if {previous, following} == {"ollama", "llama_server"}:
            pytest.fail(f"{previous} was followed directly by {following}: {serving}")
    assert fake.events[:6] == ["ollama", "ollama", "unload", "server_up", "llama_server", "llama_server"]


# ------------------------------------------------------------------ persistence and CLI


def test_update_results_file_merges_nested_keys(scratch_dir: Path) -> None:
    path = scratch_dir / "results.json"
    runtime.update_results_file(["ollama", "models", "a:1b"], {"x": 1}, path)
    runtime.update_results_file(["ollama", "models", "b:2b"], {"y": 2}, path)
    runtime.update_results_file(["hardware"], {"cpu": "z"}, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["ollama"]["models"] == {"a:1b": {"x": 1}, "b:2b": {"y": 2}}
    assert data["hardware"] == {"cpu": "z"} and data["schema_version"] == 1


def test_cli_hardware_prints_json_and_reports_missing_models() -> None:
    hardware = subprocess.run([sys.executable, "-m", "core.runtime", "hardware"], capture_output=True, text=True, timeout=60, cwd=runtime.PROJECT_ROOT)
    assert hardware.returncode == 0 and json.loads(hardware.stdout)["ram_total_bytes"] > 0
    missing = subprocess.run([sys.executable, "-m", "core.runtime", "inspect", "nonexistent-model-xyz:999b"], capture_output=True, text=True, timeout=60, cwd=runtime.PROJECT_ROOT)
    assert missing.returncode == 1 and "error" in json.loads(missing.stdout)


def test_fit_offload_bandwidth_model_recovers_known_bandwidths() -> None:
    gpu, cpu = 300e9, 30e9

    def tokens_per_s(size: float, layers: int, ngl: int) -> float:
        share = ngl / layers
        return 1 / ((1 - share) * size / cpu + share * size / gpu)

    points = [(int(size), layers, ngl, tokens_per_s(size, layers, ngl)) for size, layers in ((4.7e9, 29), (9.0e9, 49)) for ngl in (0, 10, 20, 28)]
    fit = runtime.fit_offload_bandwidth_model(gpu, points)
    assert fit["cpu_bytes_per_s"] == pytest.approx(cpu, rel=0.01)
    assert fit["mean_abs_error_pct"] < 0.5 and len(fit["points"]) == len(points)


# ------------------------------------------------------------------ persisted evidence


def test_results_file_is_complete_and_self_consistent() -> None:
    data = json.loads(runtime.RESULTS_PATH.read_text(encoding="utf-8"))
    for key in ("hardware", "ollama", "llama_cpp", "registry", "airllm", "bandwidth_model_derived", "feasibility", "runtime_matrix", "findings", "nulls_and_limitations", "paired_runtime_probe", "c_drive_free_timeline", "commit_memory_check", "hardware_snapshots", "audit_1_response"):
        assert key in data, key
    assert data["hardware"]["gpu"]["vram_total_mib"] > 0 and data["hardware"]["ram_total_bytes"] > 0
    models = data["ollama"]["models"]
    for name in ("qwen2.5-coder:7b", "qwen2.5-coder:14b", "gpt-oss:20b"):
        assert models[name]["status"] == "ok" and models[name]["cold"]["load_ms"] and models[name]["warm"]["eval_tokens_per_s"] > 0
    assert models["gpt-oss:20b"]["profile"]["architecture"] == "MoE" and models["gpt-oss:20b"]["profile"]["expert_used_count"] == 4
    assert models["qwen2.5-coder:7b"]["profile"]["architecture"] == "Dense"
    assert data["airllm"]["verdict"] and data["airllm"]["executions"]["qwen2.5_coder_0.5b_instruct_real_checkpoint_cpu"]["status"] == "ok"
    assert all(item["reason"] for item in data["nulls_and_limitations"])
    ids = [finding["id"] for finding in data["findings"]]
    assert len(ids) == len(set(ids)) and all(finding["type"] in {"measured", "derived", "interpretation"} for finding in data["findings"])
    for finding in data["findings"]:
        if finding["type"] == "interpretation":
            assert finding["label"] == "EVIDENCE-SUPPORTED INTERPRETATION" and finding["evidence"] and finding["not_measured"]
    assert all(row["status"] in {"ok", "skipped", "failed_to_start", "request_failed", "failed"} for row in data["runtime_matrix"])

    bw = data["bandwidth_model_derived"]
    refit = runtime.fit_offload_bandwidth_model(bw["gpu_bytes_per_s"], [tuple(point) for point in bw["fit_inputs"]])
    assert refit["cpu_bytes_per_s"] == pytest.approx(bw["cpu_bytes_per_s"], rel=1e-9)
    assert bw["mean_abs_error_pct"] == refit["mean_abs_error_pct"] < 5


def test_results_file_records_admission_verdicts_and_pinned_configs() -> None:
    data = json.loads(runtime.RESULTS_PATH.read_text(encoding="utf-8"))
    ollama = data["ollama"]
    for group in ("models", "experiments"):  # every record carries the three verdicts and a confirmed unload
        for name, record in ollama[group].items():
            assert isinstance(record["generation_ok"], bool) and isinstance(record["unload_confirmed"], bool), name
            assert record["transport_replay_ok"] in (True, False, None) and record["model_tool_smoke_ok"] in (True, False, None), name
            assert record["generation_ok"] == (record["status"] == "ok"), name
    pinned = ollama["pinned_configs"]
    for name, num_gpu in (("qwen2.5-coder:7b", 99), ("qwen2.5-coder:14b", 30)):
        record = pinned[name]
        assert record["options"]["num_gpu"] == num_gpu and record["options"]["num_ctx"] == 4096
        assert record["status"] == "ok" and record["generation_ok"] is True and record["unload_confirmed"] is True and record["unload_before_confirmed"] is True
        assert record["transport_replay_ok"] is True and record["pinned_protocol"] == "structured_json" and set(record["transport_replay_by_protocol"]) == set(runtime.PROTOCOLS)
        assert record["model_tool_smoke_ok"] is True and record["model_tool_smoke_by_protocol"]["structured_json"] is True and record["model_tool_smoke_by_protocol"]["simplified_protocol"] is True
        assert all(test["bug_fixed"] for protocol, test in record["smoke_tests"].items() if record["model_tool_smoke_by_protocol"][protocol])
        row = next(r for r in data["runtime_matrix"] if r.get("record") == f"ollama.pinned_configs.{name}")
        assert row["tool_smoke_success"] == record["model_tool_smoke_by_protocol"] and row["model_tool_smoke_ok"] is True and row["generation_ok"] is True
    # the round-1 rows that had a null smoke result for these configs are superseded, not left behind
    assert not [r for r in data["runtime_matrix"] if r.get("config") in {"options.num_gpu=99", "options.num_gpu=30"}]
    assert all(isinstance(row["generation_ok"], bool) for row in data["runtime_matrix"])

    probe = data["paired_runtime_probe"]["qwen2.5-coder:7b"]
    ratios = probe["summary"]["eval_tok_s_ratio_ollama_over_llama_server"]
    assert len(probe["pairs"]) == 6 and len(ratios["ratios"]) == 6
    assert [pair["order"][0] for pair in probe["pairs"]] == ["ollama", "llama_server"] * 3  # alternated order
    assert ratios["median"] == pytest.approx(statistics.median(ratios["ratios"]), abs=1e-4)
    for pair in probe["pairs"]:
        assert pair["ratio_eval_tok_s"] == pytest.approx(pair["ollama"]["eval_tokens_per_s"] / pair["llama_server"]["eval_tokens_per_s"], abs=1e-3)
        assert pair["ollama"]["unload_confirmed"] is True and pair["llama_server"]["port_owner_verified"] is True and pair["llama_server"]["teardown"]["still_running"] is False
    assert probe["config"]["ollama_options"]["num_gpu"] == 99 and probe["config"]["ollama_options"]["num_ctx"] == 4096 and probe["config"]["max_tokens"] == 32
    assert probe["final_unload_confirmed"] is True and probe["ollama_resident_after"] == [] and probe["llama_server_port_free_after"] is True


def test_results_file_reconciles_disk_and_commit_numbers_and_labels_undownloaded_models() -> None:
    data = json.loads(runtime.RESULTS_PATH.read_text(encoding="utf-8"))
    timeline = data["c_drive_free_timeline"]
    free = {point["id"]: point["free_gib"] for point in timeline["points"]}
    assert 57.77 <= free["phase0_start"] <= 57.78 and free["hardware_snapshot_round1"] == 54.29 and 37.5 < free["qualification_gpt_oss_20b"] < 38
    assert timeline["reconciliation"]["never_below_floor"] is True and min(free.values()) > 20
    expected = timeline["points"][0]["free_bytes"] - sum(timeline["model_pull_sizes_bytes"].values())
    assert timeline["reconciliation"]["expected_free_after_both_pulls_bytes"] == expected
    assert [snap["label"] for snap in data["hardware_snapshots"]] == ["round1_mid_qualification", "audit1_followup"]
    commit = data["commit_memory_check"]
    assert commit["source"] in {"GlobalMemoryStatusEx", "/proc/meminfo"} and commit["ullTotalPageFile_commit_limit_bytes"] == data["hardware"]["commit_limit_bytes"]
    assert commit["wmi_total_virtual_memory_bytes"] == commit["ullTotalPageFile_commit_limit_bytes"] == commit["psutil_ram_plus_swap_bytes"]
    for name in ("qwen2.5-coder:32b", "devstral:latest", "devstral-small-2:latest", "gpt-oss:120b"):
        entry = data["feasibility"][name]
        assert entry["measured"] is None and entry["status"].startswith("null") and entry["why_not_measured"].startswith("null")
        assert "impossible" not in (entry["status"] + entry["why_not_measured"]).lower()
    assert "not runnable" in data["feasibility"]["qwen2.5-coder:32b"]["status"] and "not runnable" in data["feasibility"]["gpt-oss:120b"]["status"]
    assert "not runnable" not in data["feasibility"]["devstral:latest"]["status"]  # the disk floor would hold; only its RAM fit is untested


def test_results_file_wddm_and_thermal_evidence_supports_the_labelled_interpretations() -> None:
    data = json.loads(runtime.RESULTS_PATH.read_text(encoding="utf-8"))
    rows = {f"{row['case']} -ngl {row['n_gpu_layers']}": row for row in data["llama_cpp"]["wddm_shared_memory_probe_summary"]["rows"]}
    spilled, control = rows["qwen2.5-coder:14b -ngl 99"], rows["qwen2.5-coder:14b -ngl 30"]
    assert spilled["cuda0_allocation_beyond_dedicated_peak_mib"] > 2000 and spilled["shared_beyond_cuda_host_buffers_mib"] > 2000
    assert control["cuda0_allocation_beyond_dedicated_peak_mib"] < 0 and control["shared_beyond_cuda_host_buffers_mib"] < 300  # pinned host buffers, not spill
    assert control["eval_tok_s"] > 1.5 * spilled["eval_tok_s"]
    assert rows["qwen2.5-coder:7b_ctx4096 -ngl 99"]["shared_beyond_cuda_host_buffers_mib"] < 200 < rows["qwen2.5-coder:7b_ctx32768 -ngl 99"]["shared_beyond_cuda_host_buffers_mib"]
    findings = {finding["id"]: finding for finding in data["findings"]}
    assert findings["F16"]["type"] == "interpretation" and "silently spills" not in findings["F05"]["finding"]
    assert "EVIDENCE-SUPPORTED INTERPRETATION" in findings["F05"]["finding"] and "EVIDENCE-SUPPORTED INTERPRETATION" in findings["F03"]["finding"]
    thermal = data["llama_cpp"]["thermal_telemetry_probe"]["qwen2.5-coder:7b"]
    summary = thermal["summary"]
    assert thermal["generation_ok"] is True and thermal["teardown"]["still_running"] is False and thermal["port_owner_verified"] is True
    assert 0 <= summary["fraction_of_samples_with_sw_or_hw_thermal_slowdown_flag"] <= 1 and abs(summary["decode_tok_s_drift_pct"]) < 5
    assert findings["F17"]["interpretation"]["label"] == "EVIDENCE-SUPPORTED INTERPRETATION"
    assert not any("no throttling signature" in item["reason"] and "superseded" not in item["reason"] for item in data["nulls_and_limitations"])


# ------------------------------------------------------------------ real runtimes


def test_real_ollama_qualification_measures_cold_warm_placement_and_smoke(scratch_dir: Path) -> None:
    result = runtime.qualify_model_runtime(
        SMALL_MODEL,
        max_tokens=32,
        smoke_max_tokens=256,
        protocols=("structured_json",),
        unload_others=False,
        workspace_root=scratch_dir,
        sample_interval_seconds=0.25,
    )
    assert result["status"] == "ok", result.get("error")
    assert result["generation_ok"] is True and result["transport_replay_ok"] is True
    assert result["transport_replay_by_protocol"] == {"structured_json": True}
    assert result["model_tool_smoke_ok"] in (True, False) and set(result["model_tool_smoke_by_protocol"]) == {"structured_json"}
    cold, warm = result["cold"], result["warm"]
    assert cold["ok"] and warm["ok"] and cold["generation_ok"] and warm["generation_ok"]
    assert warm["load_ms"] is not None and cold["load_ms"] is not None
    assert cold["eval_tokens_per_s"] and cold["eval_tokens_per_s"] > 0
    assert warm["prompt_tokens"] and warm["prompt_tokens_per_s"] > 0
    placement = cold["placement"]
    assert 0 < placement["size_vram_bytes"] <= placement["size_bytes"] and placement["context_length"] == 4096
    assert cold["resources"]["samples"] >= 2 and cold["resources"]["vram_used_max_mib"] >= 1
    assert result["smoke_tests"]["structured_json"]["baseline_tests_failed"] is True
    assert result["unload_confirmed"] is True and "unloaded_after" not in result
    assert all(entry.get("name") != SMALL_MODEL for entry in runtime.list_loaded_models())
    json.dumps(result)


def test_real_llama_server_roundtrip_stops_only_the_spawned_process(scratch_dir: Path) -> None:
    exe = runtime.default_llama_server_path()
    if not exe.exists():
        pytest.skip("Ollama's llama-server.exe is not installed")
    blob = runtime.inspect_ollama_model(SMALL_MODEL).gguf_blob_path
    assert blob
    port = 18082
    result = runtime.qualify_llama_cpp_runtime(
        blob,
        n_gpu_layers=99,
        port=port,
        max_tokens=24,
        smoke_max_tokens=256,
        protocols=("simplified_protocol",),
        workspace_root=scratch_dir,
        ready_timeout_seconds=120,
        sample_interval_seconds=0.25,
    )
    assert result["status"] == "ok", result.get("error")
    assert result["generation_ok"] is True and result["transport_replay_ok"] is True
    assert result["model_tool_smoke_ok"] in (True, False) and result["port_owner_verified"] is True
    assert result["layers_offloaded"] == {"gpu": 29, "total": 29}
    assert result["warm"]["eval_tokens_per_s"] and result["warm"]["eval_tokens_per_s"] > 0
    assert result["post_load"]["vram_delta_mib"] and result["post_load"]["vram_delta_mib"] > 500
    assert result["smoke_tests"]["simplified_protocol"]["baseline_tests_failed"] is True
    assert result["teardown"]["still_running"] is False and result["port_released"] is True
    assert not psutil.pid_exists(result["pid"])
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    assert runtime.ollama_version() is not None  # the user's Ollama service was not touched


def test_llama_server_start_failure_is_reported_not_raised(scratch_dir: Path) -> None:
    result = runtime.qualify_llama_cpp_runtime(scratch_dir / "missing.gguf", n_gpu_layers=1, port=18083, ready_timeout_seconds=30)
    assert result["status"] == "failed_to_start" and result["error"]
    assert not psutil.pid_exists(result["pid"]) if "pid" in result else True


def test_llama_cpp_ram_preflight_skips_configs_that_cannot_fit(scratch_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 9 GB model, 12 of 49 layers on the GPU: ~6.8 GB must live in RAM
    assert runtime.estimate_cpu_resident_bytes(9 * GIB, 12, 49) == int(9 * GIB * 37 / 49)
    assert runtime.estimate_cpu_resident_bytes(9 * GIB, 99, 49) == 0 and runtime.estimate_cpu_resident_bytes(9 * GIB, 0, 49) == 9 * GIB

    low_ram = {"ram_available_bytes": 600 * 1024**2, "vram_used_mib": 10, "runner_rss_bytes": 0, "runner_private_bytes": 0}
    monkeypatch.setattr(runtime, "resource_snapshot", lambda pids=None: {**low_ram, "runner_processes": []})
    monkeypatch.setattr(runtime, "settle_vram", lambda timeout_seconds=20.0: 10)
    fake = scratch_dir / "fake.gguf"
    with fake.open("wb") as handle:
        handle.truncate(200 * 1024**2)
    skipped = runtime.qualify_llama_cpp_runtime(fake, n_gpu_layers=0, total_layers=29, port=18084)
    assert skipped["status"] == "skipped" and "pid" not in skipped
    assert skipped["estimated_cpu_resident_bytes"] == 200 * 1024**2
    mmap_mode = runtime.qualify_llama_cpp_runtime(fake, n_gpu_layers=0, total_layers=29, port=18084, load_mode="mmap", ready_timeout_seconds=15)
    assert mmap_mode["status"] != "skipped"  # file-backed pages are evictable, so the guard does not apply


def test_hardware_agnostic_placement_planner_scales_across_machines_and_never_rejects_installed_models() -> None:
    def make_hw(vram_mib: int | None, ram_gib: float, avail_ram_gib: float, gpu_name: str = "NVIDIA GeForce RTX 4090", cores: int = 12) -> runtime.HardwareProfile:
        gpu = (
            runtime.GpuProfile(
                name=gpu_name, driver_version="560.0", cuda_version="12.6", compute_capability="8.9",
                vram_total_mib=vram_mib, vram_used_mib=200 if vram_mib else None,
                vram_free_mib=(vram_mib - 200) if vram_mib else None, power_limit_w=300.0,
            )
            if vram_mib is not None
            else None
        )
        return runtime.HardwareProfile(
            captured_at="2026-12-13T00:00:00Z", os_name="Windows 11", os_version="10.0", os_edition="Pro",
            cpu_model="Generic 12-Core CPU", cpu_physical_cores=cores, cpu_logical_threads=cores * 2,
            ram_total_bytes=int(ram_gib * GIB), ram_available_bytes=int(avail_ram_gib * GIB),
            commit_limit_bytes=int(ram_gib * 2 * GIB), commit_available_bytes=int(avail_ram_gib * 2 * GIB),
            commit_source="test", gpu=gpu, disks=[],
        )

    dense_14b = runtime.OllamaModelProfile(
        name="custom-coder:14b", digest="11" * 32, modified_at=None, family="qwen2", architecture="Dense",
        expert_count=None, expert_used_count=None, total_parameters=14_800_000_000, total_parameters_label="14.8B",
        active_parameters=14_800_000_000, active_parameters_note="Dense", quantization="Q4_K_M",
        tensor_types={}, file_size_bytes=int(8.4 * GIB), gguf_blob_path=None, gguf_blob_sha256=None,
        gguf_blob_size_bytes=None, native_context_length=32768, serving_context_length=4096,
        block_count=48, embedding_length=5120, capabilities=["completion", "tools"],
        supports_tools=True, supports_thinking=False, loaded=None,
        attention_head_count=40, attention_head_count_kv=8, attention_key_length=128, attention_value_length=128,
    )
    moe_20b = runtime.OllamaModelProfile(
        name="custom-moe:20b", digest="22" * 32, modified_at=None, family="gptoss", architecture="MoE",
        expert_count=32, expert_used_count=4, total_parameters=21_000_000_000, total_parameters_label="21B",
        active_parameters=3_800_000_000, active_parameters_note="MoE", quantization="MXFP4",
        tensor_types={}, file_size_bytes=int(13.0 * GIB), gguf_blob_path=None, gguf_blob_sha256=None,
        gguf_blob_size_bytes=None, native_context_length=131072, serving_context_length=4096,
        block_count=24, embedding_length=2880, capabilities=["completion", "tools", "thinking"],
        supports_tools=True, supports_thinking=True, loaded=None,
        attention_head_count=32, attention_head_count_kv=8, attention_key_length=64, attention_value_length=64,
    )
    huge_32b = runtime.OllamaModelProfile(
        name="custom-coder:32b", digest="33" * 32, modified_at=None, family="qwen2", architecture="Dense",
        expert_count=None, expert_used_count=None, total_parameters=32_500_000_000, total_parameters_label="32.5B",
        active_parameters=32_500_000_000, active_parameters_note="Dense", quantization="Q4_K_M",
        tensor_types={}, file_size_bytes=int(18.5 * GIB), gguf_blob_path=None, gguf_blob_sha256=None,
        gguf_blob_size_bytes=None, native_context_length=32768, serving_context_length=4096,
        block_count=64, embedding_length=5120, capabilities=["completion", "tools"],
        supports_tools=True, supports_thinking=False, loaded=None,
        attention_head_count=40, attention_head_count_kv=8, attention_key_length=128, attention_value_length=128,
    )

    # 1. 24 GiB workstation GPU fits 14B completely on GPU
    plan_24g = runtime.compute_model_placement_plan(dense_14b, make_hw(24576, 64, 48), calibrated_report={})
    assert plan_24g.execution_mode == "full_gpu" and plan_24g.gpu_layers == 49 and plan_24g.ollama_num_gpu == 99
    assert plan_24g.can_execute_locally is True and (plan_24g.estimated_eval_tps or 0) > 50

    # 2. 6 GiB GPU with another resident Ollama model occupying 4 GiB reclaims VRAM and computes partial split + MoE mmap
    hw_6g_busy = make_hw(6144, 16, 6, gpu_name="NVIDIA GeForce RTX 4060 Laptop GPU", cores=8)
    hw_6g_busy.gpu.vram_used_mib = 4400
    resident = [{"name": "other:7b", "size": 4200 * 1024**2, "size_vram": 4200 * 1024**2}]
    plan_moe = runtime.compute_model_placement_plan(moe_20b, hw_6g_busy, resident_models=resident, calibrated_report={})
    assert plan_moe.execution_mode == "hybrid_moe_mmap" and 0 < plan_moe.gpu_layers < plan_moe.total_layers
    assert plan_moe.use_mmap is True and plan_moe.evict_models_before_run == ["other:7b"]
    assert plan_moe.recommended_adapter == "native" and plan_moe.recommended_reasoning_effort == "low"

    # 3. 4 GiB GPU + 8 GiB RAM laptop running an installed 32B model switches to sequential mmap_layer_streaming instead of failing
    plan_stream = runtime.compute_model_placement_plan(huge_32b, make_hw(4096, 8, 2.5, gpu_name="GTX 1650", cores=4), calibrated_report={})
    assert plan_stream.execution_mode == "mmap_layer_streaming" and plan_stream.use_mmap is True
    assert plan_stream.can_execute_locally is True and plan_stream.disk_streamed_per_token_mib > 0
    assert any("stream" in w.lower() for w in plan_stream.warnings)
    assert not any("without oom" in w.lower() or "never overflow" in w.lower() for w in plan_stream.warnings)

    # 4. CPU-only laptop (no discrete GPU) runs 14B in system RAM via mmap
    plan_cpu = runtime.compute_model_placement_plan(dense_14b, make_hw(None, 32, 20, cores=8), calibrated_report={})
    assert plan_cpu.execution_mode == "cpu_only_ram" and plan_cpu.gpu_layers == 0 and plan_cpu.ollama_num_gpu == 0


def test_sequential_coordinator_evicts_competing_models_and_injects_computed_options(fake_ollama) -> None:
    from core.models import ModelConfig

    fake = fake_ollama()
    fake.resident = True
    fake._listed = lambda: [{"name": "competing:7b", "model": "competing:7b", "size": GIB, "size_vram": GIB, "context_length": 4096}]
    coord = runtime.SequentialOllamaCoordinator()
    cfg = ModelConfig(model=FAKE_MODEL, provider="ollama", base_url=fake.url, max_tokens=16, num_ctx=4096)
    resp = coord.call_sequential(cfg, [{"role": "user", "content": "hi"}])
    assert resp.ok is True
    assert "unload" in fake.events  # competing:7b was unloaded sequentially before FAKE_MODEL ran
    sent_opts = fake.generations[-1]["options"]
    assert "num_gpu" in sent_opts and sent_opts["use_mmap"] is True
