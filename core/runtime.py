"""Host hardware detection, local model profiling, and runtime qualification for Hivo Lab.

Measures what this machine can really run: hardware profile (including the exact Windows commit
limit), Ollama model facts (architecture, quantization, context, capabilities), cold/warm
inference speed, GPU/CPU placement, memory impact, and a 2-turn tool-use smoke test across tool
protocols. A qualification keeps three verdicts apart: ``generation_ok`` (valid completions; an
HTTP-200 payload with an ``error`` field is a failure), ``transport_replay_ok`` (a scripted tool
history is accepted by the pinned adapter) and ``model_tool_smoke_ok`` (the model itself fixed the
bug). Ollama unloads are confirmed through ``/api/ps``. It can also drive a standalone llama.cpp
``llama-server`` (port must be free, the spawned PID must own it, the process tree is always
stopped) for controlled GPU-layer offload sweeps, paired Ollama-versus-llama-server probes, WDDM
shared-memory counters and sustained-load GPU telemetry.

Values that cannot be measured stay ``None``; nothing is silently estimated. Fields named
``estimated_*`` or documented as heuristics are the only exceptions.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import csv
import ctypes
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import statistics
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Iterator
from urllib import error as urlerror
from urllib import request as urlrequest

import psutil

from core.tools import execute_tool, get_tool_specs, materialize_files, validate_tool_arguments

GIB = 1024**3
MIB = 1024**2
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
REGISTRY_URL = "https://registry.ollama.ai"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
RESULTS_PATH = PROJECT_ROOT / "results" / "runtime_qualification.json"
SCRATCH_DIR = PROJECT_ROOT / ".tmp_runtime_work"
LLAMA_SERVER_PORT = 18081
MIN_FREE_DISK_BYTES = 20 * GIB
# Margin for KV cache, compute buffers and desktop VRAM use. Only the pre-flight guard uses it.
VRAM_RESERVE_BYTES = GIB
PROTOCOLS = ("native", "structured_json", "simplified_protocol")
RUNNER_PROCESS_NAMES = {"ollama.exe", "ollama", "llama-server.exe", "llama-server"}
COLD_CACHE_NOTE = (
    "Cold means the inference process was unloaded first (keep_alive=0). Windows file-cache state "
    "is not flushed, so load_ms can be faster than a first-ever read from disk."
)


class RuntimeRequestError(RuntimeError):
    """HTTP/connection failure while talking to Ollama, llama-server or the registry."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _request_json(
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float,
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urlrequest.Request(
        url,
        data=data,
        method="GET" if payload is None else "POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urlrequest.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(text)
    except urlerror.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        raise RuntimeRequestError(f"HTTP {exc.code} from {url}: {body[:300]}", status=exc.code) from exc
    except (urlerror.URLError, HTTPException, TimeoutError, socket.timeout, OSError, json.JSONDecodeError) as exc:
        raise RuntimeRequestError(f"Request to {url} failed: {exc}") from exc
    if isinstance(parsed, dict) and parsed.get("error"):
        # A 200 whose JSON carries an `error` field is a failure (Ollama reports some runner errors this way).
        raise RuntimeRequestError(f"Error payload from {url}: {str(parsed['error'])[:300]}", status=200)
    return parsed


# --------------------------------------------------------------------------- hardware


@dataclass
class GpuProfile:
    name: str | None = None
    driver_version: str | None = None
    cuda_version: str | None = None
    compute_capability: str | None = None
    vram_total_mib: int | None = None
    vram_used_mib: int | None = None
    vram_free_mib: int | None = None
    power_limit_w: float | None = None
    power_max_limit_w: float | None = None
    power_default_limit_w: float | None = None


@dataclass
class DiskProfile:
    drive: str
    total_bytes: int
    free_bytes: int


@dataclass
class HardwareProfile:
    captured_at: str
    os_name: str
    os_version: str
    os_edition: str | None
    cpu_model: str | None
    cpu_physical_cores: int | None
    cpu_logical_threads: int | None
    ram_total_bytes: int
    ram_available_bytes: int
    commit_limit_bytes: int | None
    commit_available_bytes: int | None
    commit_source: str
    gpu: GpuProfile | None
    disks: list[DiskProfile] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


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


def windows_commit_memory() -> tuple[int, int]:
    """(commit limit, commit still available) in bytes from GlobalMemoryStatusEx (ullTotalPageFile / ullAvailPageFile)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    call = kernel32.GlobalMemoryStatusEx
    call.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
    call.restype = ctypes.c_int
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(status)
    if not call(ctypes.byref(status)):
        raise OSError(ctypes.get_last_error(), "GlobalMemoryStatusEx failed")
    return int(status.ullTotalPageFile), int(status.ullAvailPageFile)


def commit_memory() -> tuple[int | None, int | None, str]:
    """(commit limit, commit available, source): exact OS counters, never a sum of RAM and swap."""
    if os.name == "nt":
        try:
            return (*windows_commit_memory(), "GlobalMemoryStatusEx")
        except OSError:
            pass
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            fields = {k: int(v.split()[0]) * 1024 for k, v in (line.split(":", 1) for line in meminfo.read_text().splitlines() if ":" in line)}
        except (OSError, ValueError):
            fields = {}
        if "CommitLimit" in fields and "Committed_AS" in fields:
            return fields["CommitLimit"], fields["CommitLimit"] - fields["Committed_AS"], "/proc/meminfo"
    return None, None, "unavailable"


_GPU_QUERY_FIELDS = (
    "name",
    "driver_version",
    "memory.total",
    "memory.used",
    "memory.free",
    "power.limit",
    "power.max_limit",
    "power.default_limit",
    "compute_cap",
)


def _number(text: str | None) -> float | None:
    """Parse the first number in an nvidia-smi cell; '[N/A]' and friends become None."""
    match = re.search(r"-?\d+(?:\.\d+)?", text or "")
    return float(match.group()) if match else None


def _int_or_none(value: float | None) -> int | None:
    return None if value is None else int(value)


def parse_nvidia_smi_query(csv_line: str) -> GpuProfile:
    """Parse one `--query-gpu=<_GPU_QUERY_FIELDS> --format=csv,noheader,nounits` line."""
    cells = [cell.strip() for cell in csv_line.strip().split(",")]
    tail = len(_GPU_QUERY_FIELDS) - 1
    if len(cells) < len(_GPU_QUERY_FIELDS):
        raise ValueError(f"Expected {len(_GPU_QUERY_FIELDS)} nvidia-smi fields, got {len(cells)}: {csv_line!r}")
    name = ", ".join(cells[:-tail])
    driver, total, used, free, limit, max_limit, default_limit, capability = cells[-tail:]
    return GpuProfile(
        name=name or None,
        driver_version=driver or None,
        compute_capability=capability if _number(capability) is not None else None,
        vram_total_mib=_int_or_none(_number(total)),
        vram_used_mib=_int_or_none(_number(used)),
        vram_free_mib=_int_or_none(_number(free)),
        power_limit_w=_number(limit),
        power_max_limit_w=_number(max_limit),
        power_default_limit_w=_number(default_limit),
    )


def _run_text(cmd: list[str], timeout: float = 15.0) -> str | None:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout if proc.returncode == 0 else None


def query_gpu() -> GpuProfile | None:
    """First NVIDIA GPU via nvidia-smi, or None when nvidia-smi is unavailable."""
    out = _run_text(["nvidia-smi", f"--query-gpu={','.join(_GPU_QUERY_FIELDS)}", "--format=csv,noheader,nounits"])
    if not out or not out.strip():
        return None
    gpu = parse_nvidia_smi_query(out.strip().splitlines()[0])
    if gpu.power_limit_w is None:  # laptop GPUs report [N/A] here; the verbose section has the enforced limit
        match = re.search(r"Current Power Limit\s*:\s*([\d.]+)\s*W", _run_text(["nvidia-smi", "-q", "-d", "POWER"]) or "")
        gpu.power_limit_w = float(match.group(1)) if match else None
    match = re.search(r"CUDA (?:UMD )?Version:\s*([\d.]+)", _run_text(["nvidia-smi"]) or "")
    gpu.cuda_version = match.group(1) if match else None
    return gpu


def read_vram_used_mib() -> int | None:
    out = _run_text(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], timeout=5.0)
    value = _number(out.strip().splitlines()[0]) if out and out.strip() else None
    return _int_or_none(value)


_TELEMETRY_QUERY = (
    "temperature.gpu",
    "clocks.sm",
    "clocks.max.sm",
    "power.draw",
    "utilization.gpu",
    "pcie.link.gen.current",
    "pcie.link.width.current",
    "clocks_throttle_reasons.active",
)
_THERMAL_THROTTLE_BITS = 0x08 | 0x20 | 0x40  # HW slowdown, SW thermal slowdown, HW thermal slowdown
_POWER_THROTTLE_BITS = 0x04 | 0x80  # SW power cap, HW power brake


def read_gpu_telemetry() -> dict[str, float] | None:
    """Temperature, SM clock, power, utilization, PCIe link and clock-throttle flags from one nvidia-smi query (missing fields omitted)."""
    out = _run_text(["nvidia-smi", f"--query-gpu={','.join(_TELEMETRY_QUERY)}", "--format=csv,noheader,nounits"], timeout=5.0)
    if not out or not out.strip():
        return None
    cells = [cell.strip() for cell in out.strip().splitlines()[0].split(",")]
    if len(cells) != len(_TELEMETRY_QUERY):
        return None
    names = ("temperature_c", "sm_clock_mhz", "sm_clock_max_mhz", "power_draw_w", "gpu_utilization_pct", "pcie_gen", "pcie_width")
    telemetry = {name: value for name, cell in zip(names, cells) if (value := _number(cell)) is not None}
    if re.fullmatch(r"0x[0-9a-fA-F]+", cells[-1]):
        mask = int(cells[-1], 16)
        telemetry.update(throttle_mask=mask, throttle_thermal=float(bool(mask & _THERMAL_THROTTLE_BITS)), throttle_power=float(bool(mask & _POWER_THROTTLE_BITS)))
    return telemetry or None


_WDDM_COUNTER = re.compile(r"\((?P<instance>[^)]+)\)\\(?P<counter>[^\\]+)$")


def parse_typeperf_csv(text: str) -> dict[tuple[str, str], float]:
    """{(counter instance, counter name): value} from one `typeperf ... -sc 1` CSV sample (a header row plus one data row)."""
    rows = list(csv.reader(line for line in text.splitlines() if line.startswith('"')))
    values: dict[tuple[str, str], float] = {}
    if len(rows) < 2:
        return values
    for header, cell in zip(rows[0][1:], rows[1][1:]):
        match = _WDDM_COUNTER.search(header)
        if match:
            try:
                values[(match["instance"], match["counter"])] = float(cell)
            except ValueError:
                continue
    return values


def read_wddm_gpu_memory(pid: int | None = None) -> dict[str, float] | None:
    """WDDM memory counters in bytes (Windows performance counters), or None off Windows or when typeperf yields nothing.

    `process_dedicated_bytes` / `process_shared_bytes` sum the process's 'GPU Process Memory' Dedicated / Shared Usage over all
    adapters (Shared = system RAM that the GPU allocations of that process live in); `adapter_<luid>_dedicated_bytes` /
    `adapter_<luid>_shared_bytes` come from 'GPU Adapter Memory'. nvidia-smi cannot see the shared part.
    """
    if os.name != "nt":
        return None
    paths = [rf"\GPU Adapter Memory(*)\{name}" for name in ("Dedicated Usage", "Shared Usage")]
    if pid is not None:
        paths += [rf"\GPU Process Memory(pid_{pid}_*)\{name}" for name in ("Dedicated Usage", "Shared Usage")]
    out = _run_text(["typeperf", *paths, "-sc", "1"], timeout=30.0)
    values = parse_typeperf_csv(out or "")
    if not values:
        return None
    result: dict[str, float] = {}
    for (instance, counter), value in values.items():
        key = "dedicated" if counter == "Dedicated Usage" else "shared"
        luid = (re.search(r"luid_0x[0-9A-Fa-f]+_(0x[0-9A-Fa-f]+)", instance) or [None, instance])[1]
        if instance.startswith("pid_"):
            result[f"process_{key}_bytes"] = result.get(f"process_{key}_bytes", 0.0) + value
            result[f"process_{luid}_{key}_bytes"] = value
        else:
            result[f"adapter_{luid}_{key}_bytes"] = value
    return result


def _cpu_model() -> str | None:
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    return platform.processor() or None


def detect_hardware_profile(drives: tuple[str, ...] = ("C:\\", "D:\\")) -> HardwareProfile:
    """Snapshot CPU, RAM, commit limit, GPU and free disk space."""
    vm = psutil.virtual_memory()
    disks = []
    for drive in drives:
        if os.path.exists(drive):
            usage = shutil.disk_usage(drive)
            disks.append(DiskProfile(drive=drive.rstrip("\\/"), total_bytes=getattr(usage, "total", usage.free), free_bytes=usage.free))
    commit_limit, commit_available, commit_source = commit_memory()
    return HardwareProfile(
        captured_at=utc_now(),
        os_name=f"{platform.system()} {platform.release()}",
        os_version=platform.version(),
        os_edition=platform.win32_edition() if hasattr(platform, "win32_edition") and os.name == "nt" else None,
        cpu_model=_cpu_model(),
        cpu_physical_cores=psutil.cpu_count(logical=False),
        cpu_logical_threads=psutil.cpu_count(logical=True),
        ram_total_bytes=vm.total,
        ram_available_bytes=vm.available,
        commit_limit_bytes=commit_limit,
        commit_available_bytes=commit_available,
        commit_source=commit_source,
        gpu=query_gpu(),
        disks=disks,
    )


def disk_budget(free_bytes: int, download_bytes: int, floor_bytes: int = MIN_FREE_DISK_BYTES) -> dict[str, Any]:
    """Whether a download keeps the drive above the free-space floor."""
    remaining = free_bytes - download_bytes
    return {
        "free_bytes": free_bytes,
        "download_bytes": download_bytes,
        "remaining_after_bytes": remaining,
        "floor_bytes": floor_bytes,
        "ok": remaining >= floor_bytes,
    }


def check_memory_headroom(model_size_bytes: int, ram_available_bytes: int, vram_free_bytes: int) -> dict[str, Any]:
    """Heuristic pre-flight: how much of the model must live in system RAM (an estimate, not a measurement)."""
    usable_vram = max(0, vram_free_bytes - VRAM_RESERVE_BYTES)
    cpu_resident = max(0, model_size_bytes - usable_vram)
    if cpu_resident == 0:
        verdict = "gpu_only"
    elif cpu_resident <= ram_available_bytes:
        verdict = "gpu_cpu_split"
    else:
        verdict = "exceeds_free_ram"
    return {
        "model_size_bytes": model_size_bytes,
        "usable_vram_bytes": usable_vram,
        "estimated_cpu_resident_bytes": cpu_resident,
        "ram_available_bytes": ram_available_bytes,
        "verdict": verdict,
        "heuristic": f"usable_vram = free_vram - {VRAM_RESERVE_BYTES // MIB} MiB reserve; CPU resident = size - usable_vram",
    }


# --------------------------------------------------------------------------- resource sampling


def runner_processes(
    pids: list[int] | None = None, names: set[str] = RUNNER_PROCESS_NAMES
) -> list[dict[str, Any]]:
    """Memory of inference processes: explicit pids, otherwise Ollama/llama-server by exact process name."""
    found = []
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            if pids is not None:
                wanted = proc.info["pid"] in pids
            else:
                wanted = (proc.info["name"] or "").lower() in names
            if not wanted:
                continue
            mem = proc.memory_info()
            found.append(
                {
                    "pid": proc.info["pid"],
                    "name": proc.info["name"],
                    "rss_bytes": mem.rss,
                    "private_bytes": getattr(mem, "private", None),
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return found


def resource_snapshot(pids: list[int] | None = None) -> dict[str, Any]:
    procs = runner_processes(pids)
    return {
        "ram_available_bytes": psutil.virtual_memory().available,
        "vram_used_mib": read_vram_used_mib(),
        "runner_rss_bytes": sum(p["rss_bytes"] for p in procs),
        "runner_private_bytes": sum(p["private_bytes"] or 0 for p in procs),
        "runner_processes": procs,
    }


class ResourceSampler:
    """Background sampler of free RAM, VRAM and inference-process memory while a request runs.

    `extra_probe` (optional) returns a flat {name: number} dict per sample (e.g. WDDM counters); its maxima, first and last
    values are added to the summary under `extra_max` / `extra_first` / `extra_last`.
    """

    def __init__(
        self,
        interval_seconds: float = 1.0,
        pids: list[int] | None = None,
        extra_probe: Callable[[], dict[str, float] | None] | None = None,
    ) -> None:
        self.interval_seconds = interval_seconds
        self._pids = pids
        self._extra_probe = extra_probe
        self._samples: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = 0.0

    def _sample(self) -> dict[str, Any]:
        snap = resource_snapshot(self._pids)
        snap.pop("runner_processes", None)
        snap["t_s"] = round(time.perf_counter() - self._started, 2)
        if self._extra_probe is not None:
            snap["extra"] = self._extra_probe() or {}
        return snap

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_seconds):
            try:
                self._samples.append(self._sample())
            except Exception:  # sampling must never take the benchmark down (e.g. no memory left to spawn nvidia-smi)
                continue

    def __enter__(self) -> "ResourceSampler":
        self._started = time.perf_counter()
        self._samples = [self._sample()]
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        try:
            self._samples.append(self._sample())
        except Exception:
            pass

    def summary(self) -> dict[str, Any]:
        ram = [s["ram_available_bytes"] for s in self._samples]
        vram = [s["vram_used_mib"] for s in self._samples if s["vram_used_mib"] is not None]
        rss = [s["runner_rss_bytes"] for s in self._samples]
        private = [s["runner_private_bytes"] for s in self._samples]
        summary = {
            "samples": len(self._samples),
            "interval_s": self.interval_seconds,
            "duration_s": self._samples[-1]["t_s"],
            "ram_available_start_bytes": ram[0],
            "ram_available_min_bytes": min(ram),
            "ram_available_end_bytes": ram[-1],
            "vram_used_start_mib": vram[0] if vram else None,
            "vram_used_max_mib": max(vram) if vram else None,
            "vram_used_end_mib": vram[-1] if vram else None,
            "runner_rss_max_bytes": max(rss),
            "runner_private_max_bytes": max(private),
        }
        extras = [s["extra"] for s in self._samples if s.get("extra")]
        if extras:
            keys = sorted({key for extra in extras for key in extra})
            summary["extra_samples"] = len(extras)
            summary["extra_first"] = {key: extras[0].get(key) for key in keys}
            summary["extra_min"] = {key: min(extra[key] for extra in extras if key in extra) for key in keys}
            summary["extra_mean"] = {key: round(statistics.fmean(extra[key] for extra in extras if key in extra), 3) for key in keys}
            summary["extra_max"] = {key: max(extra[key] for extra in extras if key in extra) for key in keys}
            summary["extra_last"] = {key: extras[-1].get(key) for key in keys}
        return summary


def settle_vram(timeout_seconds: float = 20.0) -> int | None:
    """Wait until VRAM usage stops changing (runner exited) and return the settled value."""
    deadline = time.monotonic() + timeout_seconds
    previous = read_vram_used_mib()
    while time.monotonic() < deadline:
        time.sleep(1.0)
        current = read_vram_used_mib()
        if current is None or previous is None or abs(current - previous) <= 16:
            return current
        previous = current
    return previous


# --------------------------------------------------------------------------- Ollama model profile


@dataclass
class OllamaModelProfile:
    name: str
    digest: str | None
    modified_at: str | None
    family: str | None
    architecture: str | None  # "Dense" | "MoE"
    expert_count: int | None
    expert_used_count: int | None
    total_parameters: int | None
    total_parameters_label: str | None
    active_parameters: int | None
    active_parameters_note: str
    quantization: str | None
    tensor_types: dict[str, dict[str, int]]
    file_size_bytes: int | None
    gguf_blob_path: str | None
    gguf_blob_sha256: str | None
    gguf_blob_size_bytes: int | None
    native_context_length: int | None
    serving_context_length: int | None
    block_count: int | None
    embedding_length: int | None
    capabilities: list[str]
    supports_tools: bool
    supports_thinking: bool
    loaded: dict[str, Any] | None
    attention_head_count: int | None = None
    attention_head_count_kv: int | None = None
    attention_key_length: int | None = None
    attention_value_length: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _arch_value(model_info: dict[str, Any], suffix: str) -> Any:
    arch = model_info.get("general.architecture")
    return model_info.get(f"{arch}.{suffix}") if arch else None


def derive_architecture(model_info: dict[str, Any]) -> tuple[str | None, int | None, int | None]:
    """('Dense'|'MoE', expert_count, expert_used_count) from GGUF metadata."""
    if not model_info.get("general.architecture"):
        return None, None, None
    experts = _arch_value(model_info, "expert_count")
    used = _arch_value(model_info, "expert_used_count")
    experts = experts if isinstance(experts, int) else None
    used = used if isinstance(used, int) else None
    return ("MoE" if experts and experts > 1 else "Dense"), experts, used


def tensor_type_summary(tensors: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    summary: dict[str, dict[str, int]] = {}
    for tensor in tensors:
        entry = summary.setdefault(str(tensor.get("type")), {"tensors": 0, "elements": 0})
        entry["tensors"] += 1
        entry["elements"] += math.prod(tensor.get("shape") or [1])
    return summary


def derive_active_parameters(
    architecture: str | None,
    total_parameters: int | None,
    expert_count: int | None,
    expert_used_count: int | None,
    tensors: list[dict[str, Any]] | None,
) -> tuple[int | None, str]:
    """Active parameters per token and where the number comes from (None plus a reason when unknown)."""
    if total_parameters is None:
        return None, "general.parameter_count missing from model_info; active parameters unknown."
    if architecture == "Dense":
        return total_parameters, "Dense: every parameter is used for each token (active == total)."
    if architecture != "MoE":
        return None, "Architecture unknown; active parameters unknown."
    if not tensors or not expert_count or not expert_used_count:
        return None, (
            "MoE but model_info does not document active parameters and the per-tensor shapes "
            "or expert_used_count are unavailable, so the active count cannot be derived."
        )
    expert_elements = sum(math.prod(t["shape"]) for t in tensors if "_exps" in str(t.get("name")))
    active = total_parameters - expert_elements + expert_elements * expert_used_count // expert_count
    return active, (
        f"Derived from GGUF tensor shapes: total - expert tensors ({expert_elements}) + expert tensors * "
        f"{expert_used_count}/{expert_count}. Includes embedding tables; publisher figures may exclude them."
    )


def _find_tag(tags: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    candidates = {name, name if ":" in name else f"{name}:latest"}
    for entry in tags:
        if entry.get("name") in candidates or entry.get("model") in candidates:
            return entry
    return None


def inspect_ollama_model(
    name: str, *, base_url: str = DEFAULT_OLLAMA_URL, timeout_seconds: float = 60.0
) -> OllamaModelProfile:
    """Facts about an installed Ollama model from /api/tags, /api/show (verbose) and /api/ps."""
    base = base_url.rstrip("/")
    tags = _request_json(f"{base}/api/tags", timeout=timeout_seconds).get("models") or []
    show = _request_json(f"{base}/api/show", {"model": name, "verbose": True}, timeout=timeout_seconds)
    loaded_models = _request_json(f"{base}/api/ps", timeout=timeout_seconds).get("models") or []

    tag = _find_tag(tags, name) or {}
    info = show.get("model_info") or {}
    details = show.get("details") or {}
    tensors = show.get("tensors") or []
    architecture, experts, experts_used = derive_architecture(info)
    total = info.get("general.parameter_count")
    total = total if isinstance(total, int) else None
    active, active_note = derive_active_parameters(architecture, total, experts, experts_used, tensors)

    match = re.search(r"^FROM\s+(.+?)\s*$", show.get("modelfile") or "", re.MULTILINE)
    blob_path = match.group(1) if match and Path(match.group(1)).exists() else None
    sha_match = re.search(r"sha256-([0-9a-f]{64})", blob_path or "")
    loaded = _find_tag(loaded_models, name)
    capabilities = [str(c) for c in show.get("capabilities") or []]

    return OllamaModelProfile(
        name=name,
        digest=tag.get("digest"),
        modified_at=show.get("modified_at") or tag.get("modified_at"),
        family=info.get("general.architecture"),
        architecture=architecture,
        expert_count=experts,
        expert_used_count=experts_used,
        total_parameters=total,
        total_parameters_label=details.get("parameter_size"),
        active_parameters=active,
        active_parameters_note=active_note,
        quantization=details.get("quantization_level"),
        tensor_types=tensor_type_summary(tensors),
        file_size_bytes=tag.get("size"),
        gguf_blob_path=blob_path,
        gguf_blob_sha256=sha_match.group(1) if sha_match else None,
        gguf_blob_size_bytes=os.path.getsize(blob_path) if blob_path else None,
        native_context_length=_arch_value(info, "context_length"),
        serving_context_length=show.get("serving_context_length"),
        block_count=_arch_value(info, "block_count"),
        embedding_length=_arch_value(info, "embedding_length"),
        capabilities=capabilities,
        supports_tools="tools" in capabilities,
        supports_thinking="thinking" in capabilities,
        loaded=(
            {k: loaded.get(k) for k in ("size", "size_vram", "context_length", "runner", "expires_at")}
            if loaded
            else None
        ),
        attention_head_count=_arch_value(info, "attention.head_count"),
        attention_head_count_kv=_arch_value(info, "attention.head_count_kv"),
        attention_key_length=_arch_value(info, "attention.key_length"),
        attention_value_length=_arch_value(info, "attention.value_length"),
    )


def summarize_registry_manifest(model: str, manifest: dict[str, Any]) -> dict[str, Any]:
    layers = [
        {"media_type": layer.get("mediaType"), "size_bytes": layer.get("size"), "digest": layer.get("digest")}
        for layer in manifest.get("layers") or []
    ]
    config_bytes = (manifest.get("config") or {}).get("size") or 0
    model_layer = next((layer for layer in layers if str(layer["media_type"]).endswith(".image.model")), None)
    return {
        "model": model,
        "model_layer_bytes": model_layer["size_bytes"] if model_layer else None,
        "model_layer_digest": model_layer["digest"] if model_layer else None,
        "total_bytes": sum(layer["size_bytes"] or 0 for layer in layers) + config_bytes,
        "layers": layers,
    }


def fetch_registry_manifest(model: str, timeout_seconds: float = 30.0) -> dict[str, Any]:
    """Exact layer digests and byte sizes from the public Ollama registry (no download)."""
    repo, _, tag = model.partition(":")
    repo = repo if "/" in repo else f"library/{repo}"
    url = f"{REGISTRY_URL}/v2/{repo}/manifests/{tag or 'latest'}"
    manifest = _request_json(
        url, timeout=timeout_seconds, headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"}
    )
    return {**summarize_registry_manifest(model, manifest), "registry_url": url}


# --------------------------------------------------------------------------- Ollama lifecycle


def ollama_version(base_url: str = DEFAULT_OLLAMA_URL) -> str | None:
    try:
        return _request_json(f"{base_url.rstrip('/')}/api/version", timeout=5.0).get("version")
    except RuntimeRequestError:
        return None


def list_loaded_models(base_url: str = DEFAULT_OLLAMA_URL) -> list[dict[str, Any]]:
    return _request_json(f"{base_url.rstrip('/')}/api/ps", timeout=10.0).get("models") or []


UNLOAD_WAIT_SECONDS = 15.0


def unload_model(name: str, base_url: str = DEFAULT_OLLAMA_URL, wait_seconds: float = UNLOAD_WAIT_SECONDS) -> bool:
    """Send keep_alive=0, then poll /api/ps every 0.5 s (up to wait_seconds) until the model is no longer resident.

    True only when /api/ps itself confirms the model is gone; a request that was merely accepted is not enough.
    """
    _request_json(f"{base_url.rstrip('/')}/api/chat", {"model": name, "keep_alive": 0}, timeout=60.0)
    deadline = time.monotonic() + wait_seconds
    while True:
        if _find_tag(list_loaded_models(base_url), name) is None:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def unload_all_models(base_url: str = DEFAULT_OLLAMA_URL, wait_seconds: float = UNLOAD_WAIT_SECONDS) -> dict[str, bool]:
    """Unload every resident model; maps model name -> whether /api/ps confirmed it is gone."""
    confirmed: dict[str, bool] = {}
    for entry in list_loaded_models(base_url):
        name = entry.get("name") or entry.get("model")
        if name:
            try:
                confirmed[name] = unload_model(name, base_url, wait_seconds)
            except RuntimeRequestError:
                confirmed[name] = False
    return confirmed


def ollama_placement(base_url: str, model: str) -> dict[str, Any] | None:
    """GPU/CPU residency of a loaded model from /api/ps."""
    entry = _find_tag(list_loaded_models(base_url), model)
    if entry is None:
        return None
    size, vram = entry.get("size") or 0, entry.get("size_vram") or 0
    return {
        "size_bytes": size,
        "size_vram_bytes": vram,
        "size_cpu_bytes": max(0, size - vram),
        "gpu_fraction": round(vram / size, 4) if size else None,
        "context_length": entry.get("context_length"),
        "runner": entry.get("runner"),
    }


_LOG_PATTERNS = re.compile(
    r"offloaded \d+/\d+|offloading|common_memory_breakdown_print: \|\s+- (?:CUDA|Host)|llama_kv_cache: size|buffer size|"
    r"system memory|gpu memory|predicted to exceed|disabling mmap|llama-server started in|"
    r"successfully fit|id=\d+, n_layer|cannot meet|evicting|limited|insufficient|out of memory|error",
    re.IGNORECASE,
)
_LLAMA_BUFFER = re.compile(r"(?P<device>CUDA\d*|CUDA_Host|CPU)\s+(?P<kind>model|KV|compute|output)\s+buffer size\s*=\s*(?P<mib>[\d.]+)\s*MiB")


def parse_llama_buffer_sizes(text: str) -> dict[str, float]:
    """MiB per 'DEVICE kind' from llama.cpp load logs, e.g. {'CUDA0 model': 8420.5, 'CUDA_Host model': 417.9, 'CUDA0 KV': 768.0}."""
    sizes: dict[str, float] = {}
    for match in _LLAMA_BUFFER.finditer(text):
        key = f"{match['device']} {match['kind']}"
        sizes[key] = round(sizes.get(key, 0.0) + float(match["mib"]), 2)
    return sizes


def ollama_server_log_path() -> Path | None:
    base = os.environ.get("LOCALAPPDATA")
    path = Path(base) / "Ollama" / "server.log" if base else None
    return path if path and path.exists() else None


def log_size(path: Path | None) -> int:
    return path.stat().st_size if path else 0


def log_excerpt(path: Path | None, since_offset: int = 0, limit: int = 40) -> list[str]:
    """Selected scheduler/loader lines appended to a log after `since_offset` (memory placement evidence)."""
    if path is None or not path.exists():
        return []
    with path.open("rb") as handle:
        handle.seek(since_offset)
        text = handle.read().decode("utf-8", errors="replace")
    lines = [line.strip()[:300] for line in text.splitlines() if _LOG_PATTERNS.search(line)]
    return lines[:limit]


# --------------------------------------------------------------------------- chat adapters


def _ns_to_ms(value: Any) -> float | None:
    return round(value / 1e6, 2) if isinstance(value, (int, float)) else None


def _rate(count: Any, duration_ns: Any) -> float | None:
    if isinstance(count, int) and count > 0 and isinstance(duration_ns, (int, float)) and duration_ns > 0:
        return round(count / (duration_ns / 1e9), 2)
    return None


def _round(value: Any, digits: int = 2) -> float | None:
    return round(value, digits) if isinstance(value, (int, float)) else None


def normalize_tool_call(call: dict[str, Any]) -> dict[str, Any]:
    fn = call.get("function") if isinstance(call.get("function"), dict) else call
    args: Any = fn.get("arguments", {})
    error = None
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError as exc:
            args, error = None, f"malformed arguments JSON: {exc}"
    if args is not None and not isinstance(args, dict):
        args, error = None, "arguments is not a JSON object"
    return {"id": call.get("id"), "name": fn.get("name"), "arguments": args, "error": error}


def _error_text(raw: dict[str, Any]) -> str | None:
    error = raw.get("error")
    if not error:
        return None
    return str(error.get("message") if isinstance(error, dict) else error)[:300]


def normalize_ollama_response(raw: dict[str, Any], wall_ms: float) -> dict[str, Any]:
    message = raw.get("message") or {}
    prompt_tokens = raw.get("prompt_eval_count")
    cached = raw.get("prompt_eval_cached_count") or 0
    fresh = prompt_tokens - cached if isinstance(prompt_tokens, int) else None
    return {
        "error": _error_text(raw),
        "content": message.get("content") or "",
        "thinking": message.get("thinking") or "",
        "tool_calls": [normalize_tool_call(c) for c in message.get("tool_calls") or []],
        "assistant_message": message,
        "done_reason": raw.get("done_reason"),
        "wall_latency_ms": round(wall_ms, 2),
        "load_ms": _ns_to_ms(raw.get("load_duration")),
        "total_ms": _ns_to_ms(raw.get("total_duration")),
        "prompt_tokens": prompt_tokens,
        "prompt_cached_tokens": cached,
        "prompt_eval_ms": _ns_to_ms(raw.get("prompt_eval_duration")),
        "prompt_tokens_per_s": _rate(fresh, raw.get("prompt_eval_duration")),
        "completion_tokens": raw.get("eval_count"),
        "eval_ms": _ns_to_ms(raw.get("eval_duration")),
        "eval_tokens_per_s": _rate(raw.get("eval_count"), raw.get("eval_duration")),
    }


def normalize_openai_response(raw: dict[str, Any], wall_ms: float) -> dict[str, Any]:
    choice = (raw.get("choices") or [{}])[0] or {}
    message = choice.get("message") or {}
    usage = raw.get("usage") or {}
    timings = raw.get("timings") or {}
    total_ms = None
    if isinstance(timings.get("prompt_ms"), (int, float)) and isinstance(timings.get("predicted_ms"), (int, float)):
        total_ms = round(timings["prompt_ms"] + timings["predicted_ms"], 2)
    return {
        "error": _error_text(raw),
        "content": message.get("content") or "",
        "thinking": message.get("reasoning_content") or message.get("reasoning") or "",
        "tool_calls": [normalize_tool_call(c) for c in message.get("tool_calls") or []],
        "assistant_message": message,
        "done_reason": choice.get("finish_reason"),
        "wall_latency_ms": round(wall_ms, 2),
        "load_ms": None,
        "total_ms": total_ms,
        "prompt_tokens": usage.get("prompt_tokens"),
        "prompt_cached_tokens": timings.get("cache_n"),
        "prompt_eval_ms": _round(timings.get("prompt_ms")),
        "prompt_tokens_per_s": _round(timings.get("prompt_per_second")),
        "completion_tokens": usage.get("completion_tokens"),
        "eval_ms": _round(timings.get("predicted_ms")),
        "eval_tokens_per_s": _round(timings.get("predicted_per_second")),
    }


def is_valid_generation(reply: dict[str, Any]) -> bool:
    """A usable completion: no error field, prompt and completion tokens were counted, and decode speed was reported."""
    return bool(
        not reply.get("error")
        and isinstance(reply.get("prompt_tokens"), int)
        and reply["prompt_tokens"] > 0
        and isinstance(reply.get("completion_tokens"), int)
        and reply["completion_tokens"] > 0
        and isinstance(reply.get("eval_tokens_per_s"), (int, float))
        and reply["eval_tokens_per_s"] > 0
    )


TIMING_KEYS = (
    "wall_latency_ms",
    "load_ms",
    "total_ms",
    "prompt_tokens",
    "prompt_cached_tokens",
    "prompt_eval_ms",
    "prompt_tokens_per_s",
    "completion_tokens",
    "eval_ms",
    "eval_tokens_per_s",
    "done_reason",
)


class OllamaChat:
    """Ollama /api/chat adapter with fixed, reload-safe options (same num_ctx on every call)."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str = DEFAULT_OLLAMA_URL,
        num_ctx: int = 4096,
        temperature: float = 0.0,
        seed: int = 42,
        keep_alive: str | int = "10m",
        timeout_seconds: float = 600.0,
        extra_options: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.num_ctx = num_ctx
        self.temperature = temperature
        self.seed = seed
        self.keep_alive = keep_alive
        self.timeout_seconds = timeout_seconds
        self.extra_options = extra_options or {}

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_schema: dict[str, Any] | None = None,
        max_tokens: int = 512,
        think: bool | str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": {
                "num_ctx": self.num_ctx,
                "temperature": self.temperature,
                "seed": self.seed,
                "num_predict": max_tokens,
                **self.extra_options,
            },
        }
        if tools:
            payload["tools"] = tools
        if response_schema is not None:
            payload["format"] = response_schema
        if think is not None:
            payload["think"] = think
        start = time.perf_counter()
        raw = _request_json(f"{self.base_url}/api/chat", payload, timeout=self.timeout_seconds)
        return normalize_ollama_response(raw, (time.perf_counter() - start) * 1000.0)

    def tool_message(self, call: dict[str, Any], output: str) -> dict[str, Any]:
        return {"role": "tool", "tool_name": call["name"], "content": output}

    def assistant_tool_call_message(self, name: str, arguments: dict[str, Any], call_id: str = "call_0") -> dict[str, Any]:
        return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


class OpenAIChat:
    """OpenAI-compatible /v1/chat/completions adapter (llama-server, or Ollama's /v1 endpoint)."""

    def __init__(
        self,
        base_url: str,
        model: str = "local",
        *,
        temperature: float = 0.0,
        seed: int = 42,
        timeout_seconds: float = 600.0,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.temperature = temperature
        self.seed = seed
        self.timeout_seconds = timeout_seconds

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_schema: dict[str, Any] | None = None,
        max_tokens: int = 512,
        think: bool | str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "seed": self.seed,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = tools
        if response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "tool_call", "strict": True, "schema": response_schema},
            }
        if isinstance(think, str):
            payload["reasoning_effort"] = think
        start = time.perf_counter()
        raw = _request_json(f"{self.base_url}/v1/chat/completions", payload, timeout=self.timeout_seconds)
        return normalize_openai_response(raw, (time.perf_counter() - start) * 1000.0)

    def tool_message(self, call: dict[str, Any], output: str) -> dict[str, Any]:
        return {"role": "tool", "tool_call_id": call.get("id") or "call_0", "content": output}

    def assistant_tool_call_message(self, name: str, arguments: dict[str, Any], call_id: str = "call_0") -> dict[str, Any]:
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}],
        }


# --------------------------------------------------------------------------- benchmark + smoke test

_BENCH_SOURCE = '''
def {fn}(records, key, default=None):
    """Group records by key and return the value with the largest group."""
    groups = {{}}
    for record in records:
        value = record.get(key, default)
        groups.setdefault(value, []).append(record)
    best = None
    for value, items in groups.items():
        if best is None or len(items) > len(groups[best]):
            best = value
    return best, groups[best]


def {fn}_report(records, keys):
    lines = []
    for key in keys:
        best, items = {fn}(records, key)
        lines.append(f"{{key}}: {{best}} ({{len(items)}} records)")
    return "\\n".join(lines)
'''


def benchmark_messages(variant: str) -> list[dict[str, str]]:
    """~350-token coding prompt. Different variants share no prefix, so the prompt cache cannot hide prompt-eval cost."""
    fn = f"largest_group_{variant}"
    return [
        {"role": "system", "content": "You are a precise senior Python engineer. Answer concisely."},
        {
            "role": "user",
            "content": (
                f"[{variant}] Review this module. List the three most likely bugs or edge cases, "
                f"then show a corrected `{fn}`.\n```python{_BENCH_SOURCE.format(fn=fn)}```"
            ),
        },
    ]


SMOKE_FILES = {
    "discount.py": (
        "def apply_discount(price, percent):\n"
        '    """Return the price after taking `percent` percent off."""\n'
        "    return price - price * percent\n"
    ),
    "test_discount.py": (
        "from discount import apply_discount\n\n\n"
        "def test_apply_discount():\n"
        "    assert apply_discount(200, 10) == 180\n"
    ),
}
SMOKE_TOOLS = ["list_files", "read_file", "edit_file", "run_tests"]
SMOKE_TASK = (
    "test_discount.py fails: apply_discount(200, 10) must return 180. "
    "Step 1: call read_file on discount.py. Step 2: after you have read it, call edit_file to fix the bug. "
    "Call exactly one tool per turn."
)


def first_balanced_json(text: str) -> str | None:
    """First brace-balanced {...} span in free text, honouring quoted strings and escapes."""
    start = text.find("{")
    if start < 0:
        return None
    depth, quote, escaped = 0, None, False
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = None
        elif char in "\"'":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return None


def parse_tool_call(protocol: str, reply: dict[str, Any], tool_names: set[str]) -> tuple[dict[str, Any] | None, str | None]:
    """Extract one tool call from a normalized reply; returns (call, failure_category)."""
    if protocol == "native":
        if not reply["tool_calls"]:
            return None, "json_text_instead_of_tool_call" if first_balanced_json(reply["content"]) else "no_tool_call"
        call = reply["tool_calls"][0]
        return (None, "malformed_arguments") if call["error"] else (call, None)

    text = reply["content"].strip()
    if not text:
        # e.g. gpt-oss: the model calls tools through its own channel even when no `tools` were declared
        return None, "tool_call_via_native_channel" if reply["tool_calls"] else "empty_output"
    if protocol == "structured_json":
        blob: str | None = text
    else:  # simplified_protocol: `CALL <tool> {json}`, falling back to a bare {"tool": ..., "arguments": ...} object
        match = re.search(r"CALL\s+([A-Za-z_]\w*)", text)
        blob = first_balanced_json(text[match.end() :] if match else text)
        if match and blob is None:
            blob = "{}"
        if blob is None:
            return None, "no_tool_call"
    try:
        obj = json.loads(blob)
    except json.JSONDecodeError:
        return None, "invalid_json"
    if protocol == "simplified_protocol" and match:
        name, args = match.group(1), obj
    elif isinstance(obj, dict):
        name, args = obj.get("tool") or obj.get("name"), obj.get("arguments", {})
    else:
        return None, "invalid_json"
    if name not in tool_names:
        return None, "unknown_tool"
    if not isinstance(args, dict):
        return None, "malformed_arguments"
    if protocol == "structured_json":  # the shared schema can force unused keys; drop explicit nulls
        args = {key: value for key, value in args.items() if value is not None}
    return {"id": None, "name": name, "arguments": args, "error": None}, None


def _tool_catalog(specs: list[Any]) -> str:
    lines = []
    for spec in specs:
        required = set(spec.parameters.get("required", []))
        args = ", ".join(
            f"{key}: {meta.get('type', 'any')}{'' if key in required else '?'}"
            for key, meta in spec.parameters.get("properties", {}).items()
        )
        lines.append(f"- {spec.name}({args}): {spec.description}")
    return "\n".join(lines)


def _smoke_system_prompt(protocol: str, specs: list[Any]) -> str:
    base = "You are a coding agent working in a small Python project. Use tools; do not answer in prose."
    if protocol == "native":
        return base
    if protocol == "structured_json":
        return (
            f"{base}\nAvailable tools:\n{_tool_catalog(specs)}\n"
            'Respond ONLY with JSON: {"tool": "<tool_name>", "arguments": {...}}.'
        )
    return (
        f"{base}\nAvailable tools:\n{_tool_catalog(specs)}\n"
        'Respond with exactly one line: CALL <tool_name> {"arg": "value"}. No explanations, no markdown.'
    )


def structured_tool_schema(specs: list[Any]) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    for spec in specs:
        for key, meta in spec.parameters.get("properties", {}).items():
            properties[key] = {"type": meta.get("type", "string")}
    return {
        "type": "object",
        "properties": {
            "tool": {"type": "string", "enum": [spec.name for spec in specs]},
            "arguments": {"type": "object", "properties": properties},
        },
        "required": ["tool", "arguments"],
    }


def _smoke_turn(
    adapter: Any,
    protocol: str,
    messages: list[dict[str, Any]],
    specs: list[Any],
    expected_tool: str,
    *,
    max_tokens: int,
    think: bool | str | None,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """One model turn: request, parse, validate. Returns (turn record, valid call or None, raw reply)."""
    turn: dict[str, Any] = {"expected_tool": expected_tool, "ok": False}
    tools = [spec.to_openai_tool() for spec in specs] if protocol == "native" else None
    schema = structured_tool_schema(specs) if protocol == "structured_json" else None
    try:
        reply = adapter.chat(messages, tools=tools, response_schema=schema, max_tokens=max_tokens, think=think)
    except RuntimeRequestError as exc:
        turn.update(failure="request_error", error=str(exc)[:300])
        return turn, None, None
    turn.update({key: reply[key] for key in TIMING_KEYS})
    turn["content_excerpt"] = reply["content"][:200]
    turn["thinking_chars"] = len(reply["thinking"])
    call, failure = parse_tool_call(protocol, reply, {spec.name for spec in specs})
    turn["parsed_call"] = {"name": call["name"], "arguments": call["arguments"]} if call else None
    if failure == "json_text_instead_of_tool_call":  # strict native parsing failed, but was the intent right?
        recovered, _ = parse_tool_call("simplified_protocol", reply, {spec.name for spec in specs})
        turn["recoverable_text_call"] = {"name": recovered["name"], "arguments": recovered["arguments"]} if recovered else None
    if call is not None:
        spec = next(s for s in specs if s.name == call["name"])
        error = validate_tool_arguments(spec, call["arguments"])
        if error:
            call, failure = None, "invalid_arguments"
            turn["validation_error"] = error
        elif call["name"] != expected_tool:
            call, failure = None, f"wrong_tool:{call['name']}"
    turn["failure"] = failure
    turn["ok"] = call is not None
    return turn, call, reply


def run_tool_smoke_test(
    adapter: Any,
    protocol: str,
    workspace: Path,
    *,
    max_tokens: int = 768,
    think: bool | str | None = None,
) -> dict[str, Any]:
    """2-turn read -> edit bug-fix against a real workspace; the fix is verified by running pytest, not by the model's claim."""
    if protocol not in PROTOCOLS:
        raise ValueError(f"Unknown protocol {protocol!r}; expected one of {PROTOCOLS}")
    specs = get_tool_specs(SMOKE_TOOLS)
    materialize_files(workspace, SMOKE_FILES)
    baseline = execute_tool(workspace, "run_tests", {})
    result: dict[str, Any] = {
        "protocol": protocol,
        "baseline_tests_failed": bool(baseline.ok and baseline.evidence.get("exit_code") != 0),
        "turns": [],
        "bug_fixed": False,
        "success": False,
    }
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _smoke_system_prompt(protocol, specs)},
        {"role": "user", "content": SMOKE_TASK},
    ]

    turn1, call1, reply1 = _smoke_turn(adapter, protocol, messages, specs, "read_file", max_tokens=max_tokens, think=think)
    result["turns"].append(turn1)
    if call1 is not None and reply1 is not None:
        read = execute_tool(workspace, "read_file", call1["arguments"])
        turn1["tool_executed_ok"] = read.ok
        turn1["ok"] = read.ok and read.evidence.get("path") == "discount.py"
        if not turn1["ok"]:
            turn1["failure"] = read.error_code or "wrong_file"
        else:
            if protocol == "native":
                messages += [reply1["assistant_message"], adapter.tool_message(call1, read.output)]
            else:
                messages += [
                    {"role": "assistant", "content": reply1["content"]},
                    {"role": "user", "content": f"Tool result for read_file:\n{read.output}\n\nNow call the next tool."},
                ]
            turn2, call2, _ = _smoke_turn(adapter, protocol, messages, specs, "edit_file", max_tokens=max_tokens, think=think)
            result["turns"].append(turn2)
            if call2 is not None:
                edit = execute_tool(workspace, "edit_file", call2["arguments"])
                turn2["tool_executed_ok"] = edit.ok
                turn2["edited_file"] = edit.evidence.get("path")
                turn2["ok"] = edit.ok
                if not edit.ok:
                    turn2["failure"] = edit.error_code
                after = execute_tool(workspace, "run_tests", {})
                tests_untouched = (workspace / "test_discount.py").read_text(encoding="utf-8") == SMOKE_FILES["test_discount.py"]
                result["tests_untouched"] = tests_untouched
                result["bug_fixed"] = bool(after.ok and after.evidence.get("passed") and tests_untouched)
    result["success"] = bool(len(result["turns"]) == 2 and all(t["ok"] for t in result["turns"]) and result["bug_fixed"])
    result["total_latency_ms"] = round(sum(t.get("wall_latency_ms") or 0.0 for t in result["turns"]), 2)
    result["total_completion_tokens"] = sum(t.get("completion_tokens") or 0 for t in result["turns"])
    return result


def _measured_request(
    adapter: Any,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int,
    think: bool | str | None,
    interval_seconds: float,
    pids: list[int] | None = None,
    extra_probe: Callable[[], dict[str, float] | None] | None = None,
) -> dict[str, Any]:
    """One request with a background resource sampler; failures are recorded, not raised.

    `ok` means the server answered without an error; `generation_ok` additionally requires a usable completion
    (tokens counted, decode speed reported), and only that makes a benchmark entry count as a successful generation.
    """
    reply = None
    error = None
    with ResourceSampler(interval_seconds, pids, extra_probe) as sampler:
        try:
            reply = adapter.chat(messages, max_tokens=max_tokens, think=think)
        except RuntimeRequestError as exc:
            error = str(exc)[:300]
    entry: dict[str, Any] = {"ok": reply is not None, "generation_ok": False, "error": error, "resources": sampler.summary()}
    if reply is not None:
        entry.update({key: reply[key] for key in TIMING_KEYS})
        entry["content_excerpt"] = reply["content"][:200]
        entry["thinking_chars"] = len(reply["thinking"])
        entry["generation_ok"] = is_valid_generation(reply)
        if not entry["generation_ok"]:
            entry["ok"] = False
            entry["error"] = reply["error"] or "completion has no tokens or no decode-speed telemetry"
    return entry


def _smoke_workspace(root: Path | None) -> Path:
    base = root or SCRATCH_DIR
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="smoke_", dir=base))


def _remove_if_empty(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass


def run_smoke_protocols(
    adapter: Any, protocols: tuple[str, ...], *, max_tokens: int, think: bool | str | None, workspace_root: Path | None
) -> dict[str, Any]:
    results = {}
    for protocol in protocols:
        workspace = _smoke_workspace(workspace_root)
        try:
            results[protocol] = run_tool_smoke_test(adapter, protocol, workspace, max_tokens=max_tokens, think=think)
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
            _remove_if_empty(workspace.parent)
    return results


def model_tool_smoke_summary(smoke_tests: dict[str, Any] | None) -> tuple[bool | None, dict[str, bool]]:
    """(model_tool_smoke_ok, per-protocol success): ok when at least one tested protocol passed end to end; None if none ran."""
    by_protocol = {protocol: bool(entry.get("success")) for protocol, entry in (smoke_tests or {}).items()}
    return (any(by_protocol.values()) if by_protocol else None), by_protocol


_REPLAY_EDIT = {
    "path": "discount.py",
    "old_text": "return price - price * percent",
    "new_text": "return price - price * percent / 100",
}


def _replay_step(
    adapter: Any,
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None,
    response_schema: dict[str, Any] | None,
    max_tokens: int,
    think: bool | str | None,
) -> dict[str, Any]:
    try:
        reply = adapter.chat(list(messages), tools=tools, response_schema=response_schema, max_tokens=max_tokens, think=think)
    except RuntimeRequestError as exc:
        return {"ok": False, "error": str(exc)[:300], "messages_sent": len(messages)}
    ok = is_valid_generation(reply)
    return {
        "ok": ok,
        "error": None if ok else (reply["error"] or "completion has no tokens or no decode-speed telemetry"),
        "messages_sent": len(messages),
        "wall_latency_ms": reply["wall_latency_ms"],
        "completion_tokens": reply["completion_tokens"],
        "eval_tokens_per_s": reply["eval_tokens_per_s"],
        "done_reason": reply["done_reason"],
        "tool_calls": [call["name"] for call in reply["tool_calls"]],
        "content_excerpt": reply["content"][:80],
        "thinking_chars": len(reply["thinking"]),
    }


def run_transport_replay(
    adapter: Any, *, protocol: str = "native", max_tokens: int = 48, think: bool | str | None = None
) -> dict[str, Any]:
    """Scripted two-step tool roundtrip that exercises the adapter and server, independent of what the model would call.

    The history (assistant tool call, tool result, second tool call, second result) is canned and uses exactly the message
    shapes the smoke test sends for `protocol` (native tool_calls and tool-role results; or assistant text plus user-role
    results, with the response schema for structured_json), so the outcome depends only on whether this adapter and server
    accept those shapes and answer each step with a valid completion, not on the model's tool-calling skill.
    """
    if protocol not in PROTOCOLS:
        raise ValueError(f"Unknown protocol {protocol!r}; expected one of {PROTOCOLS}")
    specs = get_tool_specs(SMOKE_TOOLS)
    tools = [spec.to_openai_tool() for spec in specs] if protocol == "native" else None
    schema = structured_tool_schema(specs) if protocol == "structured_json" else None
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _smoke_system_prompt(protocol, specs)},
        {"role": "user", "content": SMOKE_TASK},
    ]
    scripted = (
        ({"id": "call_0", "name": "read_file", "arguments": {"path": "discount.py"}}, SMOKE_FILES["discount.py"]),
        ({"id": "call_1", "name": "edit_file", "arguments": dict(_REPLAY_EDIT)}, "Edited discount.py successfully."),
    )
    steps = []
    for call, output in scripted:
        if protocol == "native":
            messages += [adapter.assistant_tool_call_message(call["name"], call["arguments"], call["id"]), adapter.tool_message(call, output)]
        else:
            arguments = json.dumps(call["arguments"])
            said = f"CALL {call['name']} {arguments}" if protocol == "simplified_protocol" else json.dumps({"tool": call["name"], "arguments": call["arguments"]})
            messages += [
                {"role": "assistant", "content": said},
                {"role": "user", "content": f"Tool result for {call['name']}:\n{output}\n\nNow call the next tool."},
            ]
        steps.append(_replay_step(adapter, messages, tools=tools, response_schema=schema, max_tokens=max_tokens, think=think))
    return {"protocol": protocol, "scripted": True, "steps": steps, "ok": all(step["ok"] for step in steps)}


def run_replay_suite(
    adapter: Any,
    protocols: tuple[str, ...],
    *,
    pinned_protocol: str | None = None,
    max_tokens: int = 48,
    think: bool | str | None = None,
) -> dict[str, Any]:
    """Replay every protocol (the pinned one first). transport_replay_ok judges the pinned protocol, or all when none is pinned."""
    order = tuple(dict.fromkeys([*([pinned_protocol] if pinned_protocol else []), *protocols]))
    records = {protocol: run_transport_replay(adapter, protocol=protocol, max_tokens=max_tokens, think=think) for protocol in order}
    by_protocol = {protocol: record["ok"] for protocol, record in records.items()}
    judged = [pinned_protocol] if pinned_protocol else list(order)
    return {
        "records": records,
        "by_protocol": by_protocol,
        "pinned_protocol": pinned_protocol,
        "transport_replay_ok": bool(judged) and all(by_protocol[protocol] for protocol in judged),
    }


def qualify_model_runtime(
    model: str,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    num_ctx: int = 4096,
    max_tokens: int = 128,
    smoke_max_tokens: int = 768,
    protocols: tuple[str, ...] = PROTOCOLS,
    think: bool | str | None = None,
    unload_others: bool = True,
    allow_ram_overcommit: bool = False,
    warm_repeats: int = 1,
    replay: bool = True,
    replay_max_tokens: int = 48,
    pinned_protocol: str | None = None,
    unload_wait_seconds: float = UNLOAD_WAIT_SECONDS,
    extra_options: dict[str, Any] | None = None,
    cold_timeout_seconds: float = 900.0,
    request_timeout_seconds: float = 600.0,
    sample_interval_seconds: float = 1.0,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Cold load, warm call(s), scripted transport replay and 2-turn tool smoke tests for one Ollama model, sequentially.

    Three separate verdicts are recorded:
      generation_ok        - the cold and every warm request returned a valid completion (no error payload, tokens, telemetry);
      transport_replay_ok  - a canned two-step tool history is accepted and answered by this exact adapter and option set
                             (for `pinned_protocol` when given, otherwise for every protocol replayed);
      model_tool_smoke_ok  - the model itself solved the read -> edit -> pytest task with at least one protocol.
    `status` is "ok" only when generation_ok; a failed warm request makes it "failed".
    """
    result: dict[str, Any] = {
        "runtime": "ollama",
        "model": model,
        "started_at": utc_now(),
        "options": {
            "num_ctx": num_ctx,
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "seed": 42,
            "think": think,
            **(extra_options or {}),
        },
        "pinned_protocol": pinned_protocol,
        "ollama_version": ollama_version(base_url),
        "notes": [COLD_CACHE_NOTE],
        "status": "ok",
        "generation_ok": False,
        "transport_replay_ok": None,
        "model_tool_smoke_ok": None,
    }
    try:
        profile = inspect_ollama_model(model, base_url=base_url)
    except RuntimeRequestError as exc:
        result.update(status="not_installed", error=str(exc))
        return result
    result["profile"] = profile.to_dict()

    hardware = detect_hardware_profile()
    vram_free = ((hardware.gpu.vram_free_mib or 0) if hardware.gpu else 0) * MIB
    result["preflight"] = check_memory_headroom(profile.file_size_bytes or 0, hardware.ram_available_bytes, vram_free)
    result["preflight"]["disk_free_bytes"] = {d.drive: d.free_bytes for d in hardware.disks}
    if result["preflight"]["verdict"] == "exceeds_free_ram" and not allow_ram_overcommit:
        result.update(
            status="skipped",
            error="Estimated CPU-resident weights exceed free RAM; rerun with allow_ram_overcommit=True to try anyway.",
        )
        return result

    adapter = OllamaChat(
        model, base_url=base_url, num_ctx=num_ctx, timeout_seconds=cold_timeout_seconds, extra_options=extra_options
    )
    log_path = ollama_server_log_path()
    try:
        if unload_others:
            result["unloaded_before"] = unload_all_models(base_url, unload_wait_seconds)
            result["unload_before_confirmed"] = all(result["unloaded_before"].values())
        settle_vram()
        result["baseline"] = resource_snapshot()
        offset = log_size(log_path)

        result["cold"] = _measured_request(
            adapter, benchmark_messages("cold"), max_tokens=max_tokens, think=think, interval_seconds=sample_interval_seconds
        )
        result["cold"]["placement"] = ollama_placement(base_url, model)
        result["cold"]["post_request"] = resource_snapshot()
        result["server_log_excerpt"] = log_excerpt(log_path, offset)
        runs: list[dict[str, Any]] = []
        if result["cold"]["generation_ok"]:
            adapter.timeout_seconds = request_timeout_seconds
            # Models larger than free RAM keep speeding up while the OS settles its memory, so allow repeated warm runs;
            # "warm" is the last (steadiest) one and every run is kept in "warm_runs".
            for index in range(max(1, warm_repeats)):
                runs.append(
                    _measured_request(
                        adapter, benchmark_messages("warm" if index == 0 else f"warm{index}"), max_tokens=max_tokens,
                        think=think, interval_seconds=sample_interval_seconds,
                    )  # fmt: skip
                )
                if not runs[-1]["generation_ok"]:
                    break
            result["warm"] = runs[-1]
            if len(runs) > 1:
                result["warm_runs"] = runs
            result["warm"]["placement"] = ollama_placement(base_url, model)
        result["generation_ok"] = bool(result["cold"]["generation_ok"] and runs and all(run["generation_ok"] for run in runs))
        if not result["generation_ok"]:
            failed = result["cold"] if not result["cold"]["generation_ok"] else runs[-1]
            stage = "cold" if failed is result["cold"] else "warm"
            result.update(status="failed", error=f"{stage} inference failed: {failed['error']}")
        else:
            if replay:
                wanted = tuple(protocols) or (("native",) if profile.supports_tools else ("simplified_protocol",))
                suite = run_replay_suite(adapter, wanted, pinned_protocol=pinned_protocol, max_tokens=replay_max_tokens, think=think)
                result["transport_replay"] = suite["records"]
                result["transport_replay_by_protocol"] = suite["by_protocol"]
                result["transport_replay_ok"] = suite["transport_replay_ok"]
            if protocols:
                result["smoke_tests"] = run_smoke_protocols(
                    adapter, protocols, max_tokens=smoke_max_tokens, think=think, workspace_root=workspace_root
                )
                result["model_tool_smoke_ok"], result["model_tool_smoke_by_protocol"] = model_tool_smoke_summary(result["smoke_tests"])
    except RuntimeRequestError as exc:
        result.update(status="failed", generation_ok=False, error=str(exc)[:300])
    finally:
        try:
            result["unload_confirmed"] = unload_model(model, base_url, unload_wait_seconds)
        except RuntimeRequestError:
            result["unload_confirmed"] = False
        result["unload_poll_seconds"] = unload_wait_seconds
        if not result["unload_confirmed"]:
            result.setdefault("warnings", []).append(f"/api/ps still listed {model} {unload_wait_seconds:.0f} s after keep_alive=0")
        result["after_unload"] = {"vram_used_mib": settle_vram(), "ram_available_bytes": psutil.virtual_memory().available}
        result["finished_at"] = utc_now()
    return result


def _probe_case(label: str, call: Any) -> dict[str, Any]:
    """Run one probe request; record what the provider did with the parameters (never raises)."""
    try:
        reply = call()
    except RuntimeRequestError as exc:
        return {"case": label, "ok": False, "error": str(exc)[:300]}
    try:
        is_json_object = isinstance(json.loads(reply["content"]), dict)
    except json.JSONDecodeError:
        is_json_object = False
    return {
        "case": label,
        "ok": True,
        "done_reason": reply["done_reason"],
        "completion_tokens": reply["completion_tokens"],
        "content_chars": len(reply["content"]),
        "thinking_chars": len(reply["thinking"]),
        "content_is_json_object": is_json_object,
        "content_excerpt": reply["content"][:120],
        "thinking_excerpt": reply["thinking"][:120],
        "tool_calls": [{"name": c["name"], "arguments": c["arguments"]} for c in reply["tool_calls"]],
        "eval_tokens_per_s": reply["eval_tokens_per_s"],
        "wall_latency_ms": reply["wall_latency_ms"],
    }


def probe_reasoning_behavior(
    model: str, *, base_url: str = DEFAULT_OLLAMA_URL, num_ctx: int = 4096, timeout_seconds: float = 600.0
) -> dict[str, Any]:
    """How a model treats think, token budgets (num_predict / max_tokens), JSON-schema format and native tools."""
    native = OllamaChat(model, base_url=base_url, num_ctx=num_ctx, timeout_seconds=timeout_seconds)
    compat = OpenAIChat(base_url, model, timeout_seconds=timeout_seconds)
    arithmetic = [{"role": "user", "content": "What is 17 * 23? Reply with only the number."}]
    coding = [{"role": "user", "content": "Write a Python function is_prime(n). Code only."}]
    schema = {"type": "object", "properties": {"product": {"type": "integer"}}, "required": ["product"]}
    specs = get_tool_specs(SMOKE_TOOLS)
    tool_messages = [
        {"role": "system", "content": _smoke_system_prompt("native", specs)},
        {"role": "user", "content": SMOKE_TASK},
    ]
    tools = [spec.to_openai_tool() for spec in specs]
    cases: list[dict[str, Any]] = []
    try:
        for think in (None, True, False, "low", "medium", "high"):
            cases.append(_probe_case(f"think={think!r} num_predict=256", lambda t=think: native.chat(arithmetic, max_tokens=256, think=t)))
        for think, budget in ((None, 32), (None, 128), ("low", 32), ("low", 128), ("low", 384)):
            cases.append(_probe_case(f"coding think={think!r} num_predict={budget}", lambda t=think, b=budget: native.chat(coding, max_tokens=b, think=t)))
        cases.append(_probe_case("format=json_schema think='low'", lambda: native.chat(arithmetic, response_schema=schema, max_tokens=256, think="low")))
        cases.append(_probe_case("format=json_schema think=False", lambda: native.chat(arithmetic, response_schema=schema, max_tokens=256, think=False)))
        cases.append(_probe_case("native tools think='low'", lambda: native.chat(tool_messages, tools=tools, max_tokens=512, think="low")))
        cases.append(_probe_case("native tools think=None", lambda: native.chat(tool_messages, tools=tools, max_tokens=512)))
        for effort, budget in (("low", 32), ("low", 256), (None, 256)):
            cases.append(_probe_case(f"/v1 reasoning_effort={effort!r} max_tokens={budget}", lambda e=effort, b=budget: compat.chat(arithmetic, max_tokens=b, think=e)))
        cases.append(_probe_case("/v1 response_format=json_schema", lambda: compat.chat(arithmetic, response_schema=schema, max_tokens=256, think="low")))
        cases.append(_probe_case("/v1 tools reasoning_effort='low'", lambda: compat.chat(tool_messages, tools=tools, max_tokens=512, think="low")))
    finally:
        unload_model(model, base_url)
    return {"model": model, "num_ctx": num_ctx, "cases": cases}


# --------------------------------------------------------------------------- llama.cpp (llama-server)


def default_llama_server_path() -> Path:
    base = os.environ.get("LOCALAPPDATA", "")
    return Path(base) / "Programs" / "Ollama" / "lib" / "ollama" / "llama-server.exe"


def start_llama_server(
    gguf_path: str | Path,
    *,
    n_gpu_layers: int,
    n_ctx: int = 4096,
    port: int = LLAMA_SERVER_PORT,
    exe_path: str | Path | None = None,
    load_mode: str = "none",
    log_path: Path | None = None,
    extra_args: tuple[str, ...] = (),
) -> tuple[subprocess.Popen[bytes], Path]:
    """Spawn a standalone llama-server. Run from the CUDA backend dir so ggml can find ggml-cuda.dll."""
    exe = Path(exe_path or default_llama_server_path())
    cuda_dirs = sorted(exe.parent.glob("cuda_v*"), reverse=True)
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    log_path = log_path or SCRATCH_DIR / f"llama_server_{port}.log"
    cmd = [
        str(exe), "--model", str(gguf_path), "--host", "127.0.0.1", "--port", str(port),
        "-c", str(n_ctx), "-ngl", str(n_gpu_layers), "-np", "1", "-fit", "off", "-lm", load_mode,
        "--no-webui", "--offline", "--log-verbosity", "4", "--no-log-prefix", "--no-log-timestamps", *extra_args,
    ]  # fmt: skip
    with log_path.open("wb") as log:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cuda_dirs[0] if cuda_dirs else exe.parent),
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    return proc, log_path


def wait_for_llama_server(base_url: str, proc: subprocess.Popen[bytes], timeout_seconds: float) -> str | None:
    """None when /health is ok; otherwise the reason it never became ready."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return f"llama-server exited with code {proc.returncode}"
        try:
            if _request_json(f"{base_url}/health", timeout=2.0).get("status") == "ok":
                return None
        except RuntimeRequestError:
            pass
        time.sleep(0.5)
    return f"llama-server not ready after {timeout_seconds:.0f}s"


def stop_llama_server(proc: subprocess.Popen[bytes], timeout_seconds: float = 15.0) -> dict[str, Any]:
    """Terminate exactly the process tree we spawned (the llama-server PID and its descendants), never anything else.

    The tree is only walked while our own Popen handle says the process is alive, so a recycled PID is never touched.
    """
    tree: list[psutil.Process] = []
    processes: list[dict[str, Any]] = []
    if proc.poll() is None:
        try:
            parent = psutil.Process(proc.pid)
            tree = [*parent.children(recursive=True), parent]
        except psutil.NoSuchProcess:
            pass
    for member in tree:
        try:
            processes.append({"pid": member.pid, "name": member.name()})
        except psutil.Error:
            processes.append({"pid": member.pid, "name": None})
        try:
            member.terminate()
        except psutil.NoSuchProcess:
            pass
    _, alive = psutil.wait_procs(tree, timeout=timeout_seconds)
    for member in alive:
        try:
            member.kill()
        except psutil.NoSuchProcess:
            pass
    if alive:
        psutil.wait_procs(alive, timeout=timeout_seconds)
    try:
        exit_code = proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        exit_code = None
    return {
        "exit_code": exit_code,
        "tree_pids": [member.pid for member in tree],
        "tree_processes": processes,
        "killed_after_terminate_timeout": [member.pid for member in alive],
        "still_running": proc.poll() is None,
    }


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    """True when something accepts TCP connections on host:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((host, port)) == 0


def port_listener_pids(port: int) -> set[int]:
    """PIDs holding a listening TCP socket on `port` (system-wide scan; empty when nothing listens or the scan is denied)."""
    try:
        connections = psutil.net_connections(kind="tcp")
    except psutil.AccessDenied:
        return set()
    return {
        conn.pid
        for conn in connections
        if conn.pid and conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port
    }


def process_owns_port(pid: int, port: int) -> bool:
    """True when the spawned `pid` (or one of its descendants) is the listener on `port`, so /health replies come from it."""
    listeners = port_listener_pids(port)
    if not listeners:
        return False
    try:
        family = {pid, *(child.pid for child in psutil.Process(pid).children(recursive=True))}
    except psutil.NoSuchProcess:
        return False
    return bool(listeners & family)


def _wait_port_released(port: int, timeout_seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while port_in_use(port):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
    return True


@contextmanager
def llama_server_session(
    gguf_path: str | Path,
    *,
    n_gpu_layers: int,
    n_ctx: int = 4096,
    port: int = LLAMA_SERVER_PORT,
    exe_path: str | Path | None = None,
    load_mode: str = "none",
    extra_args: tuple[str, ...] = (),
    ready_timeout_seconds: float = 300.0,
    sample_interval_seconds: float = 1.0,
) -> Iterator[dict[str, Any]]:
    """Start llama-server and yield a session dict; the spawned process tree is always torn down on exit.

    Before spawning, the port must be free (otherwise a /health reply could come from a server this run did not start).
    Once /health is ok the spawned PID must own the port. `session["failure"]` is None only when both hold.
    After the block, `teardown` and `port_released` describe the shutdown.
    """
    session: dict[str, Any] = {
        "failure": None,
        "pid": None,
        "port": port,
        "base_url": f"http://127.0.0.1:{port}",
        "port_owner_verified": False,
        "log_path": None,
        "teardown": None,
        "port_released": None,
    }
    proc: subprocess.Popen[bytes] | None = None
    try:
        if port_in_use(port):
            session["failure"] = f"port {port} is already in use; refusing to probe a server this run did not start"
        else:
            try:
                proc, session["log_path"] = start_llama_server(
                    gguf_path, n_gpu_layers=n_gpu_layers, n_ctx=n_ctx, port=port, exe_path=exe_path, load_mode=load_mode,
                    extra_args=extra_args,
                )  # fmt: skip
            except OSError as exc:
                session["failure"] = str(exc)
        if proc is not None:
            session["pid"] = proc.pid
            started = time.perf_counter()
            with ResourceSampler(sample_interval_seconds, [proc.pid]) as sampler:
                failure = wait_for_llama_server(session["base_url"], proc, ready_timeout_seconds)
            session["ready_seconds"] = round(time.perf_counter() - started, 2)
            session["load_resources"] = sampler.summary()
            if failure is None and not process_owns_port(proc.pid, port):
                failure = f"spawned llama-server pid {proc.pid} does not own port {port} (listeners: {sorted(port_listener_pids(port))})"
            session["port_listener_pids"] = sorted(port_listener_pids(port))
            session["port_owner_verified"] = failure is None
            session["failure"] = failure
        yield session
    finally:
        if proc is not None:
            session["teardown"] = stop_llama_server(proc)
            session["port_released"] = _wait_port_released(port)


def _read_log_tail(path: Path, limit: int = 40) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line.strip()[:300] for line in lines[-limit:]]


def estimate_cpu_resident_bytes(model_bytes: int, n_gpu_layers: int, total_layers: int) -> int:
    """Weights left in system RAM when n_gpu_layers of total_layers are offloaded (layers assumed equally sized)."""
    return int(model_bytes * (1 - min(max(n_gpu_layers, 0), total_layers) / total_layers))


def fit_offload_bandwidth_model(gpu_bytes_per_s: float, points: list[tuple[int, int, int, float]]) -> dict[str, Any]:
    """Least-squares CPU bandwidth for: seconds/token = (1-f)*bytes/B_cpu + f*bytes/B_gpu with f = ngl/total_layers.

    `points` are (model_bytes, total_layers, n_gpu_layers, measured_tokens_per_s) of partial-offload runs; B_gpu comes
    from a fully offloaded run. A derived model for dense weights that fit in RAM, not a measurement.
    """
    num = den = 0.0
    for size, layers, ngl, tps in points:
        f = min(max(ngl, 0), layers) / layers
        x = (1 - f) * size
        num += x * (1 / tps - f * size / gpu_bytes_per_s)
        den += x * x
    cpu_bytes_per_s = den / num
    rows = []
    for size, layers, ngl, tps in points:
        f = min(max(ngl, 0), layers) / layers
        predicted = 1 / ((1 - f) * size / cpu_bytes_per_s + f * size / gpu_bytes_per_s)
        rows.append({"n_gpu_layers": ngl, "measured_tok_s": tps, "predicted_tok_s": round(predicted, 2), "error_pct": round(100 * (predicted - tps) / tps, 1)})
    return {
        "gpu_bytes_per_s": gpu_bytes_per_s,
        "cpu_bytes_per_s": cpu_bytes_per_s,
        "points": rows,
        "mean_abs_error_pct": round(sum(abs(r["error_pct"]) for r in rows) / len(rows), 1),
    }


def qualify_llama_cpp_runtime(
    gguf_path: str | Path,
    *,
    n_gpu_layers: int,
    n_ctx: int = 4096,
    port: int = LLAMA_SERVER_PORT,
    exe_path: str | Path | None = None,
    load_mode: str = "none",
    extra_args: tuple[str, ...] = (),
    total_layers: int | None = None,
    allow_ram_overcommit: bool = False,
    max_tokens: int = 128,
    smoke_max_tokens: int = 768,
    protocols: tuple[str, ...] = (),
    replay: bool | None = None,
    replay_max_tokens: int = 48,
    pinned_protocol: str | None = None,
    ready_timeout_seconds: float = 300.0,
    request_timeout_seconds: float = 900.0,
    sample_interval_seconds: float = 1.0,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Start llama-server with a fixed -ngl, measure load/cold/warm (+ transport replay and tool smoke tests), then stop it.

    With `total_layers` set and weights read into RAM (load_mode "none"), a pre-flight skips configurations whose
    CPU-resident share would not fit in free RAM (they would only page the whole machine to disk). The port must be free
    before the start and owned by the spawned PID afterwards; the spawned process tree is always torn down. `replay`
    defaults to running whenever smoke protocols are requested. Records carry the same generation_ok /
    transport_replay_ok / model_tool_smoke_ok verdicts as the Ollama qualification.
    """
    gguf = Path(gguf_path)
    result: dict[str, Any] = {
        "runtime": "llama.cpp",
        "model_path": str(gguf),
        "model_size_bytes": gguf.stat().st_size if gguf.exists() else None,
        "n_gpu_layers": n_gpu_layers,
        "n_ctx": n_ctx,
        "load_mode": load_mode,
        "extra_args": list(extra_args),
        "port": port,
        "started_at": utc_now(),
        "status": "ok",
        "generation_ok": False,
        "transport_replay_ok": None,
        "model_tool_smoke_ok": None,
    }
    settle_vram()
    baseline = resource_snapshot()
    result["baseline"] = {k: v for k, v in baseline.items() if k != "runner_processes"}
    if total_layers and result["model_size_bytes"] and load_mode == "none":
        result["estimated_cpu_resident_bytes"] = estimate_cpu_resident_bytes(
            result["model_size_bytes"], n_gpu_layers, total_layers
        )
        if result["estimated_cpu_resident_bytes"] > baseline["ram_available_bytes"] - 512 * MIB and not allow_ram_overcommit:
            result.update(
                status="skipped",
                error="Estimated CPU-resident weights exceed free RAM minus 512 MiB; not started to avoid paging the machine.",
            )
            return result
    with llama_server_session(
        gguf, n_gpu_layers=n_gpu_layers, n_ctx=n_ctx, port=port, exe_path=exe_path, load_mode=load_mode,
        extra_args=extra_args, ready_timeout_seconds=ready_timeout_seconds, sample_interval_seconds=sample_interval_seconds,
    ) as session:  # fmt: skip
        if session["pid"] is not None:
            result["pid"] = session["pid"]
        result["ready_seconds"] = session.get("ready_seconds")
        result["load_resources"] = session.get("load_resources")
        result["port_owner_verified"] = session["port_owner_verified"]
        if session["failure"]:
            result.update(status="failed_to_start", error=session["failure"])
        else:
            pid = session["pid"]
            post = resource_snapshot([pid])
            used, base_used = post["vram_used_mib"], baseline["vram_used_mib"]
            result["post_load"] = {
                "vram_used_mib": used,
                "vram_delta_mib": None if used is None or base_used is None else used - base_used,
                "ram_available_bytes": post["ram_available_bytes"],
                "server_rss_bytes": post["runner_rss_bytes"],
                "server_private_bytes": post["runner_private_bytes"],
            }
            adapter = OpenAIChat(session["base_url"], timeout_seconds=request_timeout_seconds)
            for label in ("cold", "warm"):
                result[label] = _measured_request(
                    adapter, benchmark_messages(label), max_tokens=max_tokens, think=None,
                    interval_seconds=sample_interval_seconds, pids=[pid],
                )  # fmt: skip
                if not result[label]["generation_ok"]:
                    break
            result["generation_ok"] = all(result.get(label, {}).get("generation_ok") for label in ("cold", "warm"))
            if not result["generation_ok"]:
                failed = result["cold"] if not result["cold"]["generation_ok"] else result["warm"]
                result.update(status="request_failed", error=failed["error"])
            else:
                if replay or (replay is None and protocols):
                    suite = run_replay_suite(
                        adapter, tuple(protocols) or ("native",), pinned_protocol=pinned_protocol, max_tokens=replay_max_tokens
                    )
                    result["transport_replay"] = suite["records"]
                    result["transport_replay_by_protocol"] = suite["by_protocol"]
                    result["transport_replay_ok"] = suite["transport_replay_ok"]
                if protocols:
                    result["smoke_tests"] = run_smoke_protocols(
                        adapter, protocols, max_tokens=smoke_max_tokens, think=None, workspace_root=workspace_root
                    )
                    result["model_tool_smoke_ok"], result["model_tool_smoke_by_protocol"] = model_tool_smoke_summary(result["smoke_tests"])
    # the session block has exited: the spawned process tree is stopped and the port checked
    result["teardown"] = session["teardown"]
    result["exit_code"] = (session["teardown"] or {}).get("exit_code")
    result["port_released"] = session["port_released"]
    if session["teardown"] and (session["teardown"]["still_running"] or session["port_released"] is False):
        result.setdefault("warnings", []).append("llama-server teardown incomplete (process still running or port not released)")
    log_path = session["log_path"]
    if log_path is not None:
        result["log_excerpt"] = log_excerpt(log_path)
        result["log_tail"] = _read_log_tail(log_path, 12)
        log_path.unlink(missing_ok=True)
        _remove_if_empty(log_path.parent)
    result["after_stop"] = {"vram_used_mib": settle_vram(), "ram_available_bytes": psutil.virtual_memory().available}
    result["finished_at"] = utc_now()
    layers = re.search(r"offloaded (\d+)/(\d+) layers to GPU", "\n".join(result.get("log_excerpt", [])))
    result["layers_offloaded"] = {"gpu": int(layers.group(1)), "total": int(layers.group(2))} if layers else None
    return result


def probe_wddm_shared_memory(
    gguf_path: str | Path,
    *,
    n_gpu_layers: int,
    n_ctx: int = 4096,
    max_tokens: int = 64,
    port: int = LLAMA_SERVER_PORT,
    load_mode: str = "none",
    extra_args: tuple[str, ...] = (),
    allow_ram_overcommit: bool = False,
    total_layers: int | None = None,
    ready_timeout_seconds: float = 300.0,
    request_timeout_seconds: float = 900.0,
) -> dict[str, Any]:
    """Direct check of GPU shared-memory use: Windows WDDM per-process counters next to nvidia-smi while llama-server decodes.

    nvidia-smi only reports dedicated VRAM. The 'GPU Process Memory' counters add the process's Shared Usage (GPU allocations
    that live in system RAM), which is where an over-committed `-ngl` would spill on Windows.
    """
    gguf = Path(gguf_path)
    size = gguf.stat().st_size if gguf.exists() else None
    result: dict[str, Any] = {
        "runtime": "llama.cpp",
        "model_path": str(gguf),
        "model_size_bytes": size,
        "n_gpu_layers": n_gpu_layers,
        "n_ctx": n_ctx,
        "load_mode": load_mode,
        "extra_args": list(extra_args),
        "started_at": utc_now(),
        "status": "ok",
    }
    settle_vram()
    baseline = resource_snapshot()
    result["baseline"] = {
        "ram_available_bytes": baseline["ram_available_bytes"],
        "vram_used_mib": baseline["vram_used_mib"],
        "wddm": read_wddm_gpu_memory(),
    }
    if total_layers and size and load_mode == "none" and not allow_ram_overcommit:
        resident = estimate_cpu_resident_bytes(size, n_gpu_layers, total_layers)
        if resident > baseline["ram_available_bytes"] - 512 * MIB:
            result.update(status="skipped", error="Estimated CPU-resident weights exceed free RAM minus 512 MiB.")
            return result
    with llama_server_session(
        gguf, n_gpu_layers=n_gpu_layers, n_ctx=n_ctx, port=port, load_mode=load_mode, extra_args=extra_args,
        ready_timeout_seconds=ready_timeout_seconds,
    ) as session:  # fmt: skip
        result.update(pid=session["pid"], port_owner_verified=session["port_owner_verified"])
        if session["failure"]:
            result.update(status="failed_to_start", error=session["failure"])
        else:
            pid = session["pid"]
            result["after_load"] = {"vram_used_mib": read_vram_used_mib(), "wddm": read_wddm_gpu_memory(pid)}
            result["request"] = _measured_request(
                OpenAIChat(session["base_url"], timeout_seconds=request_timeout_seconds), benchmark_messages("wddm"),
                max_tokens=max_tokens, think=None, interval_seconds=1.0, pids=[pid], extra_probe=lambda: read_wddm_gpu_memory(pid),
            )  # fmt: skip
            result["generation_ok"] = result["request"]["generation_ok"]
            peak = (result["request"]["resources"].get("extra_max") or {})
            result["peak"] = {
                "vram_used_mib": result["request"]["resources"]["vram_used_max_mib"],
                "process_dedicated_bytes": peak.get("process_dedicated_bytes"),
                "process_shared_bytes": peak.get("process_shared_bytes"),
            }
    result["teardown"], result["port_released"] = session["teardown"], session["port_released"]
    result["after_stop"] = {"vram_used_mib": settle_vram(), "ram_available_bytes": psutil.virtual_memory().available}
    log_path = session["log_path"]
    if log_path is not None:
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        result["log_excerpt"] = log_excerpt(log_path)
        result["llama_buffers_mib"] = buffers = parse_llama_buffer_sizes(log_text)
        result["cuda0_allocated_mib"] = round(sum(v for k, v in buffers.items() if k.startswith("CUDA0")), 2)
        result["cuda_host_allocated_mib"] = round(sum(v for k, v in buffers.items() if k.startswith("CUDA_Host")), 2)
        log_path.unlink(missing_ok=True)
        _remove_if_empty(log_path.parent)
    peak = result.get("peak") or {}
    if peak.get("process_dedicated_bytes") is not None and peak.get("process_shared_bytes") is not None and "cuda0_allocated_mib" in result:
        dedicated, shared = peak["process_dedicated_bytes"] / MIB, peak["process_shared_bytes"] / MIB
        result["accounting_mib"] = {
            "process_dedicated_peak": round(dedicated, 1),
            "process_shared_peak": round(shared, 1),
            "cuda0_allocated_by_llama_cpp": result["cuda0_allocated_mib"],
            "cuda_host_allocated_by_llama_cpp": result["cuda_host_allocated_mib"],
            "cuda0_allocation_beyond_dedicated_peak": round(result["cuda0_allocated_mib"] - dedicated, 1),
            "shared_beyond_cuda_host_buffers": round(shared - result["cuda_host_allocated_mib"], 1),
        }
    layers = re.search(r"offloaded (\d+)/(\d+) layers to GPU", "\n".join(result.get("log_excerpt", [])))
    result["layers_offloaded"] = {"gpu": int(layers.group(1)), "total": int(layers.group(2))} if layers else None
    result["finished_at"] = utc_now()
    return result


def probe_gpu_thermal(
    gguf_path: str | Path,
    *,
    n_gpu_layers: int = 99,
    n_ctx: int = 4096,
    duration_seconds: float = 300.0,
    max_tokens: int = 512,
    port: int = LLAMA_SERVER_PORT,
    load_mode: str = "none",
    ready_timeout_seconds: float = 300.0,
    request_timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Sustained decode on llama-server with 1 Hz GPU telemetry (temperature, SM clock, power, PCIe link, throttle flags).

    Requests of `max_tokens` run back to back for `duration_seconds`. The decode rate per minute shows whether the GPU slowed
    down; the thermal / power-cap bits of nvidia-smi's clocks_throttle_reasons show whether the driver reported a reason.
    """
    gguf = Path(gguf_path)
    result: dict[str, Any] = {
        "runtime": "llama.cpp",
        "model_path": str(gguf),
        "n_gpu_layers": n_gpu_layers,
        "n_ctx": n_ctx,
        "duration_seconds": duration_seconds,
        "max_tokens": max_tokens,
        "started_at": utc_now(),
        "status": "ok",
        "generation_ok": False,
    }
    settle_vram()
    result["idle_before"] = read_gpu_telemetry()
    with llama_server_session(
        gguf, n_gpu_layers=n_gpu_layers, n_ctx=n_ctx, port=port, load_mode=load_mode, ready_timeout_seconds=ready_timeout_seconds
    ) as session:  # fmt: skip
        result.update(pid=session["pid"], port_owner_verified=session["port_owner_verified"])
        if session["failure"]:
            result.update(status="failed_to_start", error=session["failure"])
        else:
            adapter = OpenAIChat(session["base_url"], timeout_seconds=request_timeout_seconds)
            rates: list[tuple[float, float | None, bool]] = []  # (finish time, decode tok/s, valid)
            started = time.monotonic()
            with ResourceSampler(1.0, [session["pid"]], extra_probe=read_gpu_telemetry) as sampler:
                while time.monotonic() - started < duration_seconds:
                    try:
                        reply = adapter.chat(benchmark_messages(f"thermal{len(rates)}"), max_tokens=max_tokens)
                    except RuntimeRequestError as exc:
                        result.update(status="request_failed", error=str(exc)[:300])
                        break
                    rates.append((time.monotonic() - started, reply["eval_tokens_per_s"], is_valid_generation(reply)))
            result["telemetry"] = sampler.summary()
            result["requests"] = len(rates)
            result["generation_ok"] = bool(rates) and all(valid for _, _, valid in rates) and result["status"] == "ok"
            by_minute: dict[int, list[float]] = {}
            for finished, rate, valid in rates:
                if valid and rate:
                    by_minute.setdefault(int(finished // 60), []).append(rate)
            result["eval_tok_s_mean_by_minute"] = {str(minute): round(statistics.fmean(values), 2) for minute, values in sorted(by_minute.items())}
            result["eval_tok_s_range"] = [min(r for _, r, v in rates if v and r), max(r for _, r, v in rates if v and r)] if by_minute else None
    result["idle_after"] = read_gpu_telemetry()
    result["teardown"], result["port_released"] = session["teardown"], session["port_released"]
    log_path = session["log_path"]
    if log_path is not None:
        log_path.unlink(missing_ok=True)
        _remove_if_empty(log_path.parent)
    result["finished_at"] = utc_now()
    return result


def replay_ollama_transport(
    model: str,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    num_ctx: int = 4096,
    extra_options: dict[str, Any] | None = None,
    protocols: tuple[str, ...] = PROTOCOLS,
    pinned_protocol: str | None = None,
    think: bool | str | None = None,
    max_tokens: int = 48,
    allow_ram_overcommit: bool = False,
    unload_wait_seconds: float = UNLOAD_WAIT_SECONDS,
) -> dict[str, Any]:
    """Load one Ollama model with its pinned options, run only the scripted transport replay, unload and confirm via /api/ps."""
    result: dict[str, Any] = {
        "runtime": "ollama",
        "model": model,
        "started_at": utc_now(),
        "options": {"num_ctx": num_ctx, "temperature": 0.0, "seed": 42, "think": think, **(extra_options or {})},
        "pinned_protocol": pinned_protocol,
        "status": "ok",
        "transport_replay_ok": False,
    }
    try:
        profile = inspect_ollama_model(model, base_url=base_url)
    except RuntimeRequestError as exc:
        result.update(status="not_installed", error=str(exc))
        return result
    hardware = detect_hardware_profile()
    vram_free = ((hardware.gpu.vram_free_mib or 0) if hardware.gpu else 0) * MIB
    result["preflight"] = check_memory_headroom(profile.file_size_bytes or 0, hardware.ram_available_bytes, vram_free)
    if result["preflight"]["verdict"] == "exceeds_free_ram" and not allow_ram_overcommit:
        result.update(status="skipped", error="Estimated CPU-resident weights exceed free RAM; rerun with allow_ram_overcommit=True.")
        return result
    adapter = OllamaChat(model, base_url=base_url, num_ctx=num_ctx, timeout_seconds=900.0, extra_options=extra_options)
    try:
        result["unloaded_before"] = unload_all_models(base_url, unload_wait_seconds)
        suite = run_replay_suite(adapter, protocols, pinned_protocol=pinned_protocol, max_tokens=max_tokens, think=think)
        result["transport_replay"] = suite["records"]
        result["transport_replay_by_protocol"] = suite["by_protocol"]
        result["transport_replay_ok"] = suite["transport_replay_ok"]
    except RuntimeRequestError as exc:
        result.update(status="failed", error=str(exc)[:300])
    finally:
        try:
            result["unload_confirmed"] = unload_model(model, base_url, unload_wait_seconds)
        except RuntimeRequestError:
            result["unload_confirmed"] = False
        result["finished_at"] = utc_now()
    return result


def summarize_paired_ratios(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    """Median / min / max of the per-pair Ollama-over-llama-server ratios (decode tokens/s and wall latency)."""

    def stats(key: str) -> dict[str, Any] | None:
        values = [pair[key] for pair in pairs if isinstance(pair.get(key), (int, float))]
        if not values:
            return None
        return {"ratios": values, "median": round(statistics.median(values), 4), "min": min(values), "max": max(values)}

    return {
        "pairs": len(pairs),
        "complete_pairs": sum(1 for pair in pairs if "ratio_eval_tok_s" in pair),
        "eval_tok_s_ratio_ollama_over_llama_server": stats("ratio_eval_tok_s"),
        "wall_latency_ratio_ollama_over_llama_server": stats("ratio_wall_latency"),
    }


def _probe_entry(reply: dict[str, Any]) -> dict[str, Any]:
    ok = is_valid_generation(reply)
    return {
        "ok": ok,
        "error": None if ok else (reply["error"] or "completion has no tokens or no decode-speed telemetry"),
        "completion_tokens": reply["completion_tokens"],
        "eval_tokens_per_s": reply["eval_tokens_per_s"],
        "prompt_tokens_per_s": reply["prompt_tokens_per_s"],
        "wall_latency_ms": reply["wall_latency_ms"],
        "done_reason": reply["done_reason"],
    }


def paired_runtime_probe(
    model: str,
    gguf_path: str | Path,
    *,
    pairs: int = 6,
    max_tokens: int = 32,
    warmup_tokens: int = 8,
    num_ctx: int = 4096,
    n_gpu_layers: int = 99,
    ollama_options: dict[str, Any] | None = None,
    base_url: str = DEFAULT_OLLAMA_URL,
    port: int = LLAMA_SERVER_PORT,
    load_mode: str = "none",
    ready_timeout_seconds: float = 300.0,
    request_timeout_seconds: float = 300.0,
    unload_wait_seconds: float = UNLOAD_WAIT_SECONDS,
) -> dict[str, Any]:
    """Paired warm decode probes: Ollama versus a standalone llama-server on the same weights, strictly one runtime at a time.

    Each pair loads one runtime, sends a short warm-up request, measures one `max_tokens` generation, and shuts that runtime
    down (Ollama unload confirmed via /api/ps; llama-server process tree stopped, port released) before the other runtime
    starts. The order within a pair alternates (Ollama first on odd pairs, llama-server first on even pairs) and the prompts are
    identical within a pair. Ratios are Ollama / llama-server.
    """
    adapter_options = {"num_gpu": 99, **(ollama_options or {})}
    results: list[dict[str, Any]] = []
    unloaded = unload_all_models(base_url, unload_wait_seconds)
    for index in range(pairs):
        order = ("ollama", "llama_server") if index % 2 == 0 else ("llama_server", "ollama")
        pair: dict[str, Any] = {"pair": index + 1, "order": list(order)}
        for name in order:
            entry: dict[str, Any] = {"runtime": name}
            settle_vram()
            warmup, probe = benchmark_messages(f"warmup{index}"), benchmark_messages(f"probe{index}")
            if name == "ollama":
                adapter = OllamaChat(model, base_url=base_url, num_ctx=num_ctx, keep_alive="2m", timeout_seconds=request_timeout_seconds, extra_options=adapter_options)
                try:
                    loaded = adapter.chat(warmup, max_tokens=warmup_tokens)
                    entry.update(_probe_entry(adapter.chat(probe, max_tokens=max_tokens)))
                    entry["warmup_load_ms"] = loaded["load_ms"]
                    entry["placement"] = ollama_placement(base_url, model)
                except RuntimeRequestError as exc:
                    entry.update(ok=False, error=str(exc)[:300])
                finally:
                    try:
                        entry["unload_confirmed"] = unload_model(model, base_url, unload_wait_seconds)
                    except RuntimeRequestError:
                        entry["unload_confirmed"] = False
            else:
                with llama_server_session(
                    gguf_path, n_gpu_layers=n_gpu_layers, n_ctx=num_ctx, port=port, load_mode=load_mode,
                    ready_timeout_seconds=ready_timeout_seconds,
                ) as session:  # fmt: skip
                    if session["failure"]:
                        entry.update(ok=False, error=session["failure"])
                    else:
                        adapter = OpenAIChat(session["base_url"], timeout_seconds=request_timeout_seconds)
                        try:
                            adapter.chat(warmup, max_tokens=warmup_tokens)
                            entry.update(_probe_entry(adapter.chat(probe, max_tokens=max_tokens)))
                            entry["ready_seconds"] = session["ready_seconds"]
                        except RuntimeRequestError as exc:
                            entry.update(ok=False, error=str(exc)[:300])
                entry.update(port_owner_verified=session["port_owner_verified"], port_released=session["port_released"], teardown=session["teardown"])
            pair[name] = entry
        ollama_entry, llama_entry = pair["ollama"], pair["llama_server"]
        if ollama_entry.get("ok") and llama_entry.get("ok"):
            pair["ratio_eval_tok_s"] = round(ollama_entry["eval_tokens_per_s"] / llama_entry["eval_tokens_per_s"], 4)
            pair["ratio_wall_latency"] = round(ollama_entry["wall_latency_ms"] / llama_entry["wall_latency_ms"], 4)
        results.append(pair)
    final_unload = unload_all_models(base_url, unload_wait_seconds)
    return {
        "model": model,
        "gguf_path": str(gguf_path),
        "config": {
            "ollama_options": {"num_ctx": num_ctx, "temperature": 0.0, "seed": 42, **adapter_options},
            "llama_server": {"n_gpu_layers": n_gpu_layers, "n_ctx": num_ctx, "load_mode": load_mode, "fit": "off", "port": port},
            "max_tokens": max_tokens,
            "warmup_tokens": warmup_tokens,
        },
        "unloaded_before": unloaded,
        "pairs": results,
        "summary": summarize_paired_ratios(results),
        "final_unload_confirmed": all(final_unload.values()),
        "ollama_resident_after": [entry.get("name") for entry in list_loaded_models(base_url)],
        "llama_server_port_free_after": not port_in_use(port),
        "finished_at": utc_now(),
    }


# --------------------------------------------------------------------------- adaptive sequential placement & time planner


def _format_duration_human(seconds: float | None) -> str:
    if seconds is None or not math.isfinite(seconds):
        return "Unavailable"
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"~{total}s"
    mins, secs = divmod(total, 60)
    if mins < 60:
        return f"~{mins}m {secs}s" if secs else f"~{mins}m"
    hours, rem_mins = divmod(mins, 60)
    return f"~{hours}h {rem_mins}m"


def estimate_kv_cache_bytes(profile: OllamaModelProfile, num_ctx: int = 4096) -> int:
    """Compute FP16 KV-cache footprint at `num_ctx` from GGUF attention dimensions (with safe fallback)."""
    ctx = max(256, int(num_ctx))
    blocks = profile.block_count if isinstance(profile.block_count, int) and profile.block_count > 0 else None
    heads = profile.attention_head_count if isinstance(profile.attention_head_count, int) and profile.attention_head_count > 0 else None
    kv_heads = (
        profile.attention_head_count_kv
        if isinstance(profile.attention_head_count_kv, int) and profile.attention_head_count_kv > 0
        else heads
    )
    embed = profile.embedding_length if isinstance(profile.embedding_length, int) and profile.embedding_length > 0 else None
    key_len = (
        profile.attention_key_length
        if isinstance(profile.attention_key_length, int) and profile.attention_key_length > 0
        else ((embed // heads) if embed and heads else None)
    )
    val_len = (
        profile.attention_value_length
        if isinstance(profile.attention_value_length, int) and profile.attention_value_length > 0
        else key_len
    )
    if blocks and kv_heads and key_len and val_len:
        # 2 bytes per FP16 element across K and V per transformer block
        return int(blocks * kv_heads * (key_len + val_len) * 2 * ctx)
    if blocks and embed:
        # Typical GQA (~1/4 KV heads) FP16 fallback when head counts are omitted
        return int(blocks * embed * 4 * 0.25 * ctx)
    size = profile.file_size_bytes or profile.gguf_blob_size_bytes or (4 * GIB)
    return int(size * 0.06 * (ctx / 4096.0))


def _heuristic_gpu_bandwidth_gbps(gpu: GpuProfile | None) -> float:
    if gpu is None or not gpu.vram_total_mib:
        return 0.0
    name = (gpu.name or "").lower()
    table = (
        ("5090", 1790.0), ("4090", 1008.0), ("3090", 936.0), ("a100", 1555.0), ("h100", 2000.0),
        ("4080", 716.0), ("3080", 760.0), ("4070 ti", 504.0), ("4070", 504.0), ("3070", 448.0),
        ("4060 ti", 288.0), ("4060", 272.0), ("3060 ti", 448.0), ("3060", 305.0), ("2080", 448.0),
        ("2070", 448.0), ("2060", 336.0), ("a6000", 768.0), ("a5000", 768.0), ("a4000", 448.0),
        ("t4", 320.0), ("l4", 300.0), ("1660", 192.0), ("1650", 128.0), ("3050", 192.0), ("4050", 192.0),
    )
    for token, bw in table:
        if token in name:
            return bw * 0.85 if "laptop" in name and token not in ("3060", "4060", "4050", "3050") else bw
    if gpu.power_limit_w and gpu.power_limit_w > 0:
        return round(min(900.0, max(96.0, gpu.power_limit_w * 2.3)), 1)
    return round(min(700.0, max(110.0, (gpu.vram_total_mib / 1024.0) * 45.0)), 1)


def estimate_host_bandwidths(
    hardware: HardwareProfile, calibrated_report: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Resolve GPU, CPU RAM, and Disk sequential read bandwidths (using calibrated host data only when hardware matches)."""
    report = calibrated_report if isinstance(calibrated_report, dict) else {}
    ref_hw = report.get("hardware") or {}
    ref_gpu = (ref_hw.get("gpu") or {}).get("name")
    cur_gpu = hardware.gpu.name if hardware.gpu else None
    bw_model = report.get("bandwidth_model_derived") or {}
    if (
        cur_gpu and ref_gpu == cur_gpu
        and ref_hw.get("cpu_model") == hardware.cpu_model
        and bw_model.get("gpu_bytes_per_s") and bw_model.get("cpu_bytes_per_s")
    ):
        return {
            "source": "calibrated_host",
            "gpu_bytes_per_s": float(bw_model["gpu_bytes_per_s"]),
            "cpu_bytes_per_s": float(bw_model["cpu_bytes_per_s"]),
            "disk_bytes_per_s": 2.1 * 1e9,
        }
    cores = hardware.cpu_physical_cores or max(2, (hardware.cpu_logical_threads or 4) // 2)
    gpu_gbps = _heuristic_gpu_bandwidth_gbps(hardware.gpu)
    cpu_gbps = round(min(96.0, max(16.0, cores * 4.25)), 1)
    disk_gbps = 2.0
    return {
        "source": "hardware_heuristic",
        "gpu_bytes_per_s": gpu_gbps * 1e9,
        "cpu_bytes_per_s": cpu_gbps * 1e9,
        "disk_bytes_per_s": disk_gbps * 1e9,
    }


@dataclass
class ModelPlacementPlan:
    model: str
    installed: bool
    architecture: str | None
    quantization: str | None
    total_parameters: int | None
    active_parameters: int | None
    model_size_bytes: int
    num_ctx: int
    total_layers: int
    gpu_layers: int
    cpu_layers: int
    ollama_num_gpu: int
    use_mmap: bool
    execution_mode: str
    vram_total_mib: int
    vram_usable_budget_mib: float
    vram_kv_cache_mib: float
    vram_weights_mib: float
    vram_estimated_peak_mib: float
    ram_total_mib: float
    ram_effective_available_mib: float
    ram_safe_budget_mib: float
    cpu_offload_mib: float
    ram_working_set_mib: float
    disk_streamed_per_token_mib: float
    active_bytes_per_token: int
    reclaimable_ollama_vram_mib: float
    reclaimable_ollama_ram_mib: float
    evict_models_before_run: list[str]
    recommended_adapter: str
    recommended_reasoning_effort: str | None
    recommended_min_max_tokens: int
    bandwidth_source: str
    gpu_bandwidth_gbps: float
    cpu_bandwidth_gbps: float
    disk_bandwidth_gbps: float
    estimated_load_seconds: float | None
    estimated_eval_tps: float | None
    estimated_prompt_tps: float | None
    can_execute_locally: bool
    warnings: list[str] = field(default_factory=list)
    explanation: str = ""

    def ollama_options(self) -> dict[str, Any]:
        return {"num_gpu": self.ollama_num_gpu, "use_mmap": self.use_mmap}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_model_placement_plan(
    profile: OllamaModelProfile,
    hardware: HardwareProfile,
    *,
    num_ctx: int = 4096,
    resident_models: list[dict[str, Any]] | None = None,
    calibrated_report: dict[str, Any] | None = None,
    reasoning_effort: str | None = None,
    installed: bool = True,
) -> ModelPlacementPlan:
    """Compute exact layer split (`num_gpu`), `use_mmap`, memory working set, and speed for ANY model on ANY host."""
    ctx = max(256, int(num_ctx))
    model_bytes = int(profile.file_size_bytes or profile.gguf_blob_size_bytes or 0)
    total_layers = (
        int(profile.block_count) + 1
        if isinstance(profile.block_count, int) and profile.block_count > 0
        else max(1, round(max(model_bytes, 512 * MIB) / (160 * MIB)))
    )

    resident = resident_models or []
    target_names = {profile.name, profile.name if ":" in profile.name else f"{profile.name}:latest"}
    evict_names = [
        str(m.get("name") or m.get("model"))
        for m in resident
        if (m.get("name") or m.get("model")) and (m.get("name") or m.get("model")) not in target_names
    ]
    # Because Hivo Lab's sequential coordinator unloads other resident Ollama models first,
    # their VRAM/RAM is reclaimable for this model's placement calculation (plus our own if already loaded).
    reclaimable_vram_bytes = sum(int(m.get("size_vram") or 0) for m in resident)
    reclaimable_ram_bytes = sum(max(0, int(m.get("size") or 0) - int(m.get("size_vram") or 0)) for m in resident)

    vram_total_mib = int(hardware.gpu.vram_total_mib or 0) if hardware.gpu else 0
    vram_total_bytes = vram_total_mib * MIB
    vram_used_bytes = int(hardware.gpu.vram_used_mib or 0) * MIB if hardware.gpu else 0
    non_ollama_vram_bytes = max(0, vram_used_bytes - reclaimable_vram_bytes)
    compute_reserve_bytes = (
        min(max(350 * MIB, int(vram_total_bytes * 0.055)), 768 * MIB) if vram_total_bytes > 0 else 0
    )
    kv_bytes = estimate_kv_cache_bytes(profile, ctx)
    vram_weight_budget = max(0, vram_total_bytes - non_ollama_vram_bytes - compute_reserve_bytes - kv_bytes)

    bytes_per_layer = model_bytes / total_layers if total_layers > 0 and model_bytes > 0 else 0.0
    if vram_total_bytes == 0 or model_bytes == 0 or vram_weight_budget <= 0:
        gpu_layers = 0
        ollama_num_gpu = 0
    elif model_bytes <= vram_weight_budget:
        gpu_layers = total_layers
        ollama_num_gpu = 99
    else:
        gpu_layers = max(0, min(total_layers, int(vram_weight_budget // bytes_per_layer)))
        ollama_num_gpu = gpu_layers

    cpu_layers = max(0, total_layers - gpu_layers)
    gpu_weight_bytes = min(model_bytes, int(round(gpu_layers * bytes_per_layer))) if gpu_layers < total_layers else model_bytes
    cpu_weight_bytes = max(0, model_bytes - gpu_weight_bytes)

    effective_ram_avail = hardware.ram_available_bytes + reclaimable_ram_bytes
    os_ram_reserve = min(max(1024 * MIB, int(hardware.ram_total_bytes * 0.08)), 2048 * MIB)
    # Modern OS memory managers trim idle background working sets up to ~52% of physical RAM before disk-thrashing active mmap pages
    reclaimable_working_set = int(hardware.ram_total_bytes * 0.52)
    safe_ram_budget = max(256 * MIB, effective_ram_avail - os_ram_reserve, reclaimable_working_set)

    active_ratio = (
        min(1.0, max(0.05, profile.active_parameters / profile.total_parameters))
        if profile.active_parameters and profile.total_parameters and profile.total_parameters > 0
        else (
            min(1.0, max(0.1, (profile.expert_used_count / profile.expert_count) + 0.08))
            if profile.architecture == "MoE" and profile.expert_count and profile.expert_used_count
            else 1.0
        )
    )
    active_bytes_per_token = int(round(model_bytes * active_ratio))
    gpu_fraction = gpu_layers / total_layers if total_layers > 0 else 0.0
    gpu_active_bytes = min(gpu_weight_bytes, int(round(active_bytes_per_token * gpu_fraction)))
    cpu_active_bytes = max(0, active_bytes_per_token - gpu_active_bytes)

    # Always enable file-backed memory mapping (`use_mmap=True`) so OS page cache streams offloaded/MoE tensors
    # cleanly without allocating huge private commit blocks or crashing with "requires more system memory".
    use_mmap = True
    ram_working_set_bytes = min(cpu_weight_bytes, max(cpu_active_bytes, min(cpu_weight_bytes, safe_ram_budget)))
    disk_streamed_bytes = max(0, cpu_active_bytes - safe_ram_budget)

    warnings: list[str] = []
    if cpu_layers == 0:
        mode = "full_gpu"
    elif gpu_layers == 0 and disk_streamed_bytes == 0:
        mode = "cpu_only_ram"
        warnings.append("No usable GPU layers available; running sequentially in system RAM via mmap.")
    elif disk_streamed_bytes > 0:
        mode = "mmap_layer_streaming"
        warnings.append(
            f"Active CPU layer footprint ({round(cpu_active_bytes / GIB, 2)} GiB/token) exceeds estimated RAM working-set budget "
            f"({round(safe_ram_budget / GIB, 2)} GiB). Hivo Lab will request use_mmap=True to stream "
            f"~{round(disk_streamed_bytes / GIB, 2)} GiB/token from disk at reduced speed (subject to OS pagefile/commit limits)."
        )
    elif profile.architecture == "MoE":
        mode = "hybrid_moe_mmap"
    else:
        mode = "hybrid_gpu_cpu"

    if evict_names:
        warnings.append(
            f"Sequential mode will automatically unload resident model(s) ({', '.join(evict_names)}) before loading {profile.name}."
        )

    bw = estimate_host_bandwidths(hardware, calibrated_report)
    b_gpu, b_cpu, b_disk = bw["gpu_bytes_per_s"], bw["cpu_bytes_per_s"], bw["disk_bytes_per_s"]
    ram_cached_active = min(cpu_active_bytes, safe_ram_budget)

    if model_bytes > 0:
        sec_per_token = (
            (gpu_active_bytes / b_gpu if b_gpu > 0 else 0.0)
            + (ram_cached_active / b_cpu if b_cpu > 0 else 0.0)
            + (disk_streamed_bytes / b_disk if b_disk > 0 else 0.0)
            + 0.0008
        )
        eval_tps = round(1.0 / max(sec_per_token, 1e-4), 2)
        prompt_mult = 28.0 if cpu_layers == 0 else (14.0 if disk_streamed_bytes == 0 else 3.5)
        prompt_tps = round(eval_tps * prompt_mult, 1)
        load_s = round(
            (gpu_weight_bytes / min(max(b_disk, 5e8), 2.5e9))
            + (0.6 if use_mmap else (cpu_weight_bytes / max(b_disk, 5e8)))
            + 1.5,
            1,
        )
    else:
        eval_tps = prompt_tps = load_s = None

    native_thinking_tools = bool(profile.supports_thinking and profile.supports_tools)
    adapter = "native" if native_thinking_tools else "call_protocol"
    effort = reasoning_effort if reasoning_effort is not None else ("low" if profile.supports_thinking else None)
    min_tok = 2048 if effort == "high" else (1024 if profile.supports_thinking else 0)
    if effort == "high" and profile.supports_thinking:
        warnings.append(
            "High reasoning effort shares token output budget with thinking; Hivo Lab automatically raises per-call max_tokens >= 2048."
        )

    vram_peak_bytes = (
        non_ollama_vram_bytes + gpu_weight_bytes + (kv_bytes if gpu_layers > 0 else 0) + (256 * MIB if gpu_layers > 0 else 0)
    )
    explanation = (
        f"Sequential {mode}: {gpu_layers}/{total_layers} layers on GPU (num_gpu={ollama_num_gpu}), "
        f"{cpu_layers} layers via CPU/mmap (use_mmap={use_mmap}), KV cache {round(kv_bytes / MIB, 0):.0f} MiB @ ctx={ctx}, "
        f"estimated {eval_tps} tok/s."
    )

    return ModelPlacementPlan(
        model=profile.name,
        installed=installed,
        architecture=profile.architecture,
        quantization=profile.quantization,
        total_parameters=profile.total_parameters,
        active_parameters=profile.active_parameters,
        model_size_bytes=model_bytes,
        num_ctx=ctx,
        total_layers=total_layers,
        gpu_layers=gpu_layers,
        cpu_layers=cpu_layers,
        ollama_num_gpu=ollama_num_gpu,
        use_mmap=use_mmap,
        execution_mode=mode,
        vram_total_mib=vram_total_mib,
        vram_usable_budget_mib=round(vram_weight_budget / MIB, 1),
        vram_kv_cache_mib=round(kv_bytes / MIB, 1),
        vram_weights_mib=round(gpu_weight_bytes / MIB, 1),
        vram_estimated_peak_mib=round(min(vram_total_bytes, vram_peak_bytes) / MIB, 1) if vram_total_bytes else 0.0,
        ram_total_mib=round(hardware.ram_total_bytes / MIB, 1),
        ram_effective_available_mib=round(effective_ram_avail / MIB, 1),
        ram_safe_budget_mib=round(safe_ram_budget / MIB, 1),
        cpu_offload_mib=round(cpu_weight_bytes / MIB, 1),
        ram_working_set_mib=round(ram_working_set_bytes / MIB, 1),
        disk_streamed_per_token_mib=round(disk_streamed_bytes / MIB, 1),
        active_bytes_per_token=active_bytes_per_token,
        reclaimable_ollama_vram_mib=round(reclaimable_vram_bytes / MIB, 1),
        reclaimable_ollama_ram_mib=round(reclaimable_ram_bytes / MIB, 1),
        evict_models_before_run=evict_names,
        recommended_adapter=adapter,
        recommended_reasoning_effort=effort,
        recommended_min_max_tokens=min_tok,
        bandwidth_source=bw["source"],
        gpu_bandwidth_gbps=round(b_gpu / 1e9, 1),
        cpu_bandwidth_gbps=round(b_cpu / 1e9, 1),
        disk_bandwidth_gbps=round(b_disk / 1e9, 1),
        estimated_load_seconds=load_s,
        estimated_eval_tps=eval_tps,
        estimated_prompt_tps=prompt_tps,
        can_execute_locally=installed and model_bytes > 0,
        warnings=warnings,
        explanation=explanation,
    )


def _load_calibrated_report() -> dict[str, Any]:
    try:
        return json.loads(RESULTS_PATH.read_text(encoding="utf-8")) if RESULTS_PATH.exists() else {}
    except (OSError, ValueError):
        return {}


def plan_model_execution(
    model: str,
    *,
    base_url: str = DEFAULT_OLLAMA_URL,
    num_ctx: int = 4096,
    reasoning_effort: str | None = None,
    hardware: HardwareProfile | None = None,
    calibrated_report: dict[str, Any] | None = None,
    timeout_seconds: float = 15.0,
) -> ModelPlacementPlan:
    """Inspect host + live Ollama model (or registry fallback if not yet pulled) and compute its sequential execution plan."""
    hw = hardware or detect_hardware_profile()
    report = calibrated_report if calibrated_report is not None else _load_calibrated_report()
    resident: list[dict[str, Any]] = []
    try:
        resident = list_loaded_models(base_url)
    except RuntimeRequestError:
        pass
    try:
        prof = inspect_ollama_model(model, base_url=base_url, timeout_seconds=timeout_seconds)
        return compute_model_placement_plan(
            prof, hw, num_ctx=num_ctx, resident_models=resident,
            calibrated_report=report, reasoning_effort=reasoning_effort, installed=True,
        )
    except RuntimeRequestError:
        reg_bytes = 0
        try:
            manifest = fetch_registry_manifest(model, timeout_seconds=8.0)
            reg_bytes = int(manifest.get("model_layer_bytes") or manifest.get("total_bytes") or 0)
        except RuntimeRequestError:
            pass
        fallback_prof = OllamaModelProfile(
            name=model, digest=None, modified_at=None, family=None, architecture="Dense",
            expert_count=None, expert_used_count=None, total_parameters=None, total_parameters_label=None,
            active_parameters=None, active_parameters_note="Model not installed locally.", quantization=None,
            tensor_types={}, file_size_bytes=reg_bytes or None, gguf_blob_path=None, gguf_blob_sha256=None,
            gguf_blob_size_bytes=None, native_context_length=None, serving_context_length=None,
            block_count=None, embedding_length=None, capabilities=[], supports_tools=True, supports_thinking=False,
            loaded=None,
        )
        plan = compute_model_placement_plan(
            fallback_prof, hw, num_ctx=num_ctx, resident_models=resident,
            calibrated_report=report, reasoning_effort=reasoning_effort, installed=False,
        )
        plan.warnings.insert(0, f"Model '{model}' is not currently installed in Ollama (`ollama pull {model}`).")
        return plan


_EXPERIMENT_WORKLOAD_PROFILES: dict[str, tuple[float, int, int]] = {
    # (avg_model_calls_per_case, avg_uncached_input_tokens_per_call, avg_output_tokens_per_call)
    "tool_calling": (1.1, 220, 25),
    "code_editing": (1.2, 360, 95),
    "decomposition": (2.8, 450, 190),
    "qualification": (2.5, 420, 75),
    "coding_benchmark": (3.5, 450, 90),
}


def plan_experiment_execution(
    experiment: str,
    model: str,
    *,
    orchestrator_model: str | None = None,
    base_url: str = DEFAULT_OLLAMA_URL,
    num_ctx: int = 4096,
    case_count: int = 1,
    strategy_count: int = 1,
    trials: int = 1,
    reasoning_effort: str | None = None,
    hardware: HardwareProfile | None = None,
    calibrated_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a complete pre-execution memory, layer-partition, sequential-swap, and duration plan for a run."""
    hw = hardware or detect_hardware_profile()
    report = calibrated_report if calibrated_report is not None else _load_calibrated_report()
    worker_plan = plan_model_execution(
        model, base_url=base_url, num_ctx=num_ctx, reasoning_effort=reasoning_effort,
        hardware=hw, calibrated_report=report,
    )
    orch_plan = (
        plan_model_execution(
            orchestrator_model, base_url=base_url, num_ctx=num_ctx,
            hardware=hw, calibrated_report=report,
        )
        if orchestrator_model and orchestrator_model != model
        else None
    )

    calls_per_case, in_tok_per_call, out_tok_per_call = _EXPERIMENT_WORKLOAD_PROFILES.get(
        experiment, (3.0, 700, 160)
    )
    if worker_plan.recommended_reasoning_effort == "high":
        out_tok_per_call = int(out_tok_per_call * 4.5)
    elif worker_plan.recommended_reasoning_effort in ("low", "medium"):
        out_tok_per_call = int(out_tok_per_call * 2.1)

    total_cells = max(1, int(case_count) * max(1, int(strategy_count)) * max(1, int(trials)))
    case_seconds: float | None = None
    total_seconds: float | None = None
    swap_count = 0
    swap_overhead_seconds = 0.0

    if worker_plan.estimated_eval_tps and worker_plan.estimated_prompt_tps:
        prefill_s = (calls_per_case * in_tok_per_call) / max(worker_plan.estimated_prompt_tps, 1.0)
        decode_s = (calls_per_case * out_tok_per_call) / max(worker_plan.estimated_eval_tps, 0.05)
        tool_verify_s = 1.8 if experiment in ("qualification", "coding_benchmark", "decomposition", "code_editing") else 0.4
        case_seconds = round(prefill_s + decode_s + tool_verify_s, 1)
        initial_load_s = worker_plan.estimated_load_seconds or 0.0
        if orch_plan is not None and orch_plan.estimated_load_seconds is not None:
            # Dual-model runs swap sequentially between orchestrator and worker so only one model occupies VRAM/RAM
            swap_count = max(2, int(case_count) * max(1, int(trials)) * 2)
            avg_swap = ((worker_plan.estimated_load_seconds or 3.0) + (orch_plan.estimated_load_seconds or 3.0)) / 2.0
            swap_overhead_seconds = round(swap_count * avg_swap, 1)
        total_seconds = round(initial_load_s + total_cells * case_seconds + swap_overhead_seconds, 1)

    warnings = list(worker_plan.warnings)
    if orch_plan is not None:
        warnings.extend(w for w in orch_plan.warnings if w not in warnings)
        warnings.append(
            f"Dual-model sequential swap forecast: Hivo Lab will request eviction of '{model}' <-> '{orchestrator_model}' between roles "
            f"(~{swap_count} swaps, ~{_format_duration_human(swap_overhead_seconds)} estimated swap overhead) to reduce concurrent VRAM/RAM contention."
        )

    return {
        "experiment": experiment,
        "sequential_mode": True,
        "total_planned_cases": total_cells,
        "case_count": int(case_count),
        "strategy_count": int(strategy_count),
        "trials": int(trials),
        "worker_plan": worker_plan.to_dict(),
        "orchestrator_plan": orch_plan.to_dict() if orch_plan else None,
        "estimated_calls_per_case": calls_per_case,
        "estimated_case_seconds": case_seconds,
        "estimated_case_display": _format_duration_human(case_seconds),
        "estimated_swap_count": swap_count,
        "estimated_swap_overhead_seconds": swap_overhead_seconds,
        "estimated_total_seconds": total_seconds,
        "estimated_total_display": _format_duration_human(total_seconds),
        "warnings": warnings,
    }


class SequentialOllamaCoordinator:
    """Enforces 1-at-a-time model residency and dynamic layer/mmap placement across all local Ollama calls."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._plan_cache: dict[tuple[str, str, int, str | None], ModelPlacementPlan] = {}
        self._last_model_by_url: dict[str, str] = {}

    def clear_cache(self) -> None:
        with self._lock:
            self._plan_cache.clear()
            self._last_model_by_url.clear()

    def get_or_compute_plan(
        self, model: str, base_url: str = DEFAULT_OLLAMA_URL, num_ctx: int = 4096, reasoning_effort: str | None = None
    ) -> ModelPlacementPlan:
        key = (base_url.rstrip("/"), model, int(num_ctx or 4096), reasoning_effort)
        with self._lock:
            cached = self._plan_cache.get(key)
            if cached is not None:
                return cached
            plan = plan_model_execution(model, base_url=base_url, num_ctx=int(num_ctx or 4096), reasoning_effort=reasoning_effort)
            if plan.installed:
                self._plan_cache[key] = plan
            return plan

    def ensure_exclusive_residency(
        self, model: str, base_url: str = DEFAULT_OLLAMA_URL, wait_seconds: float = UNLOAD_WAIT_SECONDS
    ) -> dict[str, bool]:
        """Evict every resident Ollama model OTHER than `model` before loading `model` sequentially."""
        base = base_url.rstrip("/")
        evicted: dict[str, bool] = {}
        with self._lock:
            try:
                loaded = list_loaded_models(base)
            except RuntimeRequestError:
                return evicted
            wanted = {model, model if ":" in model else f"{model}:latest"}
            for entry in loaded:
                name = entry.get("name") or entry.get("model")
                if name and name not in wanted:
                    try:
                        evicted[str(name)] = unload_model(str(name), base, wait_seconds)
                    except RuntimeRequestError:
                        evicted[str(name)] = False
            self._last_model_by_url[base] = model
        return evicted

    def call_sequential(
        self,
        config: Any,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        response_schema: dict[str, Any] | None = None,
        auto_options: bool = True,
    ) -> Any:
        """Execute a model call sequentially, evicting competing Ollama models and applying computed num_gpu/use_mmap."""
        from dataclasses import replace as dc_replace
        from core.models import call_model

        if getattr(config, "provider", None) != "ollama":
            return call_model(config, messages, tools=tools, response_schema=response_schema)

        with self._lock:
            self.ensure_exclusive_residency(config.model, config.base_url)
            effective_cfg = config
            if auto_options:
                existing = dict(config.extra_options or {})
                if "num_gpu" not in existing or "use_mmap" not in existing:
                    plan = self.get_or_compute_plan(
                        config.model, config.base_url, config.num_ctx or 4096, config.reasoning_effort
                    )
                    if plan.installed:
                        merged = {**plan.ollama_options(), **existing}
                        effective_cfg = dc_replace(config, extra_options=merged)
            return call_model(effective_cfg, messages, tools=tools, response_schema=response_schema)


SEQUENTIAL_COORDINATOR = SequentialOllamaCoordinator()


# --------------------------------------------------------------------------- persistence + CLI


def update_results_file(keys: list[str], value: Any, path: Path = RESULTS_PATH) -> None:
    """Merge `value` into the JSON results file at the nested location `keys`."""
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema_version": 1}
    node = data
    for key in keys[:-1]:
        node = node.setdefault(key, {})
    node[keys[-1]] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m core.runtime", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    hardware_p = sub.add_parser("hardware", help="print the detected hardware profile")
    inspect_p = sub.add_parser("inspect", help="print an Ollama model profile")
    inspect_p.add_argument("model")
    plan_p = sub.add_parser("plan", help="compute dynamic GPU/CPU/mmap layer placement and run-time estimate for any model")
    plan_p.add_argument("model")
    plan_p.add_argument("--experiment", default="coding_benchmark")
    plan_p.add_argument("--orchestrator", default=None)
    plan_p.add_argument("--num-ctx", type=int, default=4096)
    plan_p.add_argument("--cases", type=int, default=1)
    plan_p.add_argument("--strategies", type=int, default=1)
    plan_p.add_argument("--trials", type=int, default=1)
    plan_p.add_argument("--think", default=None)
    registry_p = sub.add_parser("registry", help="print exact registry layer sizes and the disk budget for a model")
    registry_p.add_argument("model")
    qualify_p = sub.add_parser("qualify", help="cold/warm/tool-smoke qualification on Ollama")
    qualify_p.add_argument("model")
    qualify_p.add_argument("--max-tokens", type=int, default=128)
    qualify_p.add_argument("--smoke-max-tokens", type=int, default=768)
    qualify_p.add_argument("--think", default=None, help="true|false|low|medium|high (passed through to Ollama)")
    qualify_p.add_argument("--protocols", default=",".join(PROTOCOLS))
    qualify_p.add_argument("--pinned-protocol", default=None, choices=PROTOCOLS, help="protocol whose scripted replay decides transport_replay_ok")
    qualify_p.add_argument("--allow-ram-overcommit", action="store_true")
    qualify_p.add_argument("--warm-repeats", type=int, default=1, help="repeat the warm benchmark (steady state for RAM-starved models)")
    qualify_p.add_argument("--num-gpu", type=int, default=None, help="Ollama options.num_gpu (layers forced onto the GPU)")
    probe_p = sub.add_parser("probe", help="probe think / token-budget / format / tools behavior of a reasoning model")
    probe_p.add_argument("model")
    replay_p = sub.add_parser("replay", help="scripted multi-turn tool transport replay (no model skill involved) on one Ollama model")
    replay_p.add_argument("model")
    replay_p.add_argument("--num-gpu", type=int, default=None, help="Ollama options.num_gpu (layers forced onto the GPU)")
    replay_p.add_argument("--num-ctx", type=int, default=4096)
    replay_p.add_argument("--think", default=None, help="true|false|low|medium|high (passed through to Ollama)")
    replay_p.add_argument("--protocols", default=",".join(PROTOCOLS))
    replay_p.add_argument("--pinned-protocol", default=None, choices=PROTOCOLS, help="protocol whose scripted replay decides transport_replay_ok")
    replay_p.add_argument("--allow-ram-overcommit", action="store_true")
    paired_p = sub.add_parser("paired", help="paired warm decode probes: Ollama versus standalone llama-server on the same GGUF")
    paired_p.add_argument("model")
    paired_p.add_argument("--pairs", type=int, default=6)
    paired_p.add_argument("--max-tokens", type=int, default=32)
    paired_p.add_argument("--num-ctx", type=int, default=4096)
    paired_p.add_argument("--num-gpu", type=int, default=99, help="Ollama options.num_gpu")
    paired_p.add_argument("--ngl", type=int, default=99, help="llama-server -ngl")
    wddm_p = sub.add_parser("wddm", help="llama-server -ngl runs with Windows WDDM per-process dedicated/shared GPU memory counters")
    wddm_p.add_argument("gguf")
    wddm_p.add_argument("--ngl", default="99,30", help="comma-separated GPU layer counts")
    wddm_p.add_argument("--ctx", type=int, default=4096, help="llama-server -c (context tokens)")
    wddm_p.add_argument("--layers", type=int, default=None, help="total offloadable layers (enables the RAM pre-flight)")
    wddm_p.add_argument("--max-tokens", type=int, default=64)
    wddm_p.add_argument("--allow-ram-overcommit", action="store_true")
    thermal_p = sub.add_parser("thermal", help="sustained llama-server decode with 1 Hz GPU temperature / clock / power / throttle telemetry")
    thermal_p.add_argument("gguf")
    thermal_p.add_argument("--ngl", type=int, default=99)
    thermal_p.add_argument("--ctx", type=int, default=4096)
    thermal_p.add_argument("--seconds", type=float, default=300.0)
    thermal_p.add_argument("--max-tokens", type=int, default=512)
    llama_p = sub.add_parser("llamacpp", help="llama-server -ngl sweep on a GGUF file")
    llama_p.add_argument("gguf")
    llama_p.add_argument("--ngl", default="99,28,20,12", help="comma-separated GPU layer counts")
    llama_p.add_argument("--ctx", type=int, default=4096, help="llama-server -c (context tokens)")
    llama_p.add_argument("--smoke-ngl", default="", help="comma-separated ngl values that also run the tool smoke tests")
    llama_p.add_argument("--load-mode", default="none", help="llama-server --load-mode: none (read into RAM), mmap, mmap+mlock, dio")
    llama_p.add_argument("--layers", type=int, default=None, help="total offloadable layers (blocks + output); enables the RAM pre-flight")
    llama_p.add_argument("--extra", default="", help="extra llama-server arguments, e.g. '--n-cpu-moe 12'")
    llama_p.add_argument("--allow-ram-overcommit", action="store_true")
    llama_p.add_argument("--max-tokens", type=int, default=128)
    for p in (hardware_p, inspect_p, plan_p, registry_p, qualify_p, probe_p, replay_p, paired_p, wddm_p, thermal_p, llama_p):
        p.add_argument("--save-key", default=None, help="'/'-separated path inside results/runtime_qualification.json")
    args = parser.parse_args(argv)

    try:
        output = _run_command(args)
    except RuntimeRequestError as exc:
        print(json.dumps({"error": str(exc)}, indent=2))
        return 1
    if getattr(args, "save_key", None):
        update_results_file(args.save_key.split("/"), output)
    print(json.dumps(output, indent=2))  # ASCII-escaped so any console code page can print it
    return 0


def _parse_think(text: str | None) -> bool | str | None:
    return {"true": True, "false": False}.get((text or "").lower(), text)


def _run_command(args: argparse.Namespace) -> Any:
    if args.command == "hardware":
        return detect_hardware_profile().to_dict()
    if args.command == "inspect":
        return inspect_ollama_model(args.model).to_dict()
    if args.command == "plan":
        return plan_experiment_execution(
            args.experiment,
            args.model,
            orchestrator_model=args.orchestrator,
            num_ctx=args.num_ctx,
            case_count=args.cases,
            strategy_count=args.strategies,
            trials=args.trials,
            reasoning_effort=args.think,
        )
    if args.command == "registry":
        output = fetch_registry_manifest(args.model)
        free = {d.drive: d.free_bytes for d in detect_hardware_profile().disks}
        output["disk_budget"] = {drive: disk_budget(f, output["total_bytes"]) for drive, f in free.items()}
        return output
    if args.command == "probe":
        return probe_reasoning_behavior(args.model)
    if args.command == "qualify":
        return qualify_model_runtime(
            args.model,
            max_tokens=args.max_tokens,
            smoke_max_tokens=args.smoke_max_tokens,
            think=_parse_think(args.think),
            protocols=tuple(p for p in args.protocols.split(",") if p),
            pinned_protocol=args.pinned_protocol,
            allow_ram_overcommit=args.allow_ram_overcommit,
            warm_repeats=args.warm_repeats,
            extra_options={"num_gpu": args.num_gpu} if args.num_gpu is not None else None,
        )
    if args.command == "replay":
        return replay_ollama_transport(
            args.model,
            num_ctx=args.num_ctx,
            extra_options={"num_gpu": args.num_gpu} if args.num_gpu is not None else None,
            protocols=tuple(p for p in args.protocols.split(",") if p),
            pinned_protocol=args.pinned_protocol,
            think=_parse_think(args.think),
            allow_ram_overcommit=args.allow_ram_overcommit,
        )
    if args.command == "paired":
        profile = inspect_ollama_model(args.model)
        if not profile.gguf_blob_path:
            raise RuntimeRequestError(f"GGUF blob for {args.model} could not be resolved from the Ollama modelfile")
        return paired_runtime_probe(
            args.model,
            profile.gguf_blob_path,
            pairs=args.pairs,
            max_tokens=args.max_tokens,
            num_ctx=args.num_ctx,
            n_gpu_layers=args.ngl,
            ollama_options={"num_gpu": args.num_gpu},
        )
    if args.command == "thermal":
        unload_all_models()
        return probe_gpu_thermal(args.gguf, n_gpu_layers=args.ngl, n_ctx=args.ctx, duration_seconds=args.seconds, max_tokens=args.max_tokens)
    if args.command == "wddm":
        unload_all_models()
        return [
            probe_wddm_shared_memory(
                args.gguf, n_gpu_layers=int(ngl), n_ctx=args.ctx, max_tokens=args.max_tokens, total_layers=args.layers,
                allow_ram_overcommit=args.allow_ram_overcommit,
            )
            for ngl in args.ngl.split(",")
        ]  # fmt: skip
    unloaded = unload_all_models()
    smoke = {int(v) for v in args.smoke_ngl.split(",") if v}
    records = [
        qualify_llama_cpp_runtime(
            args.gguf,
            n_gpu_layers=int(ngl),
            n_ctx=args.ctx,
            load_mode=args.load_mode,
            extra_args=tuple(args.extra.split()),
            total_layers=args.layers,
            allow_ram_overcommit=args.allow_ram_overcommit,
            max_tokens=args.max_tokens,
            protocols=PROTOCOLS if int(ngl) in smoke else (),
        )
        for ngl in args.ngl.split(",")
    ]
    for record in records:
        record["ollama_unloaded_before"] = unloaded
    return records


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
