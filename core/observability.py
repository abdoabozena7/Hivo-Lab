"""Opt-in resource sampling and helpers for measured execution evidence."""

from __future__ import annotations

import codecs
from collections.abc import Iterable, Mapping
import csv
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import difflib
import hashlib
from http.client import HTTPException
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
from typing import Any
from urllib import request as urlrequest

from .tools import IGNORED_DIRS

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

_SECRET_KEYS = {"api_key", "x_api_key", "authorization", "token", "secret", "password"}
_BEARER = re.compile(r"""(?i)\b(Bearer[ \t]+)[^\s"'<>;,}\]]+""")
_MIB = 1024 * 1024
_PHASES = {"idle", "model_load", "inference", "tool_execution", "verification"}
_SERVER_NAMES = {"ollama", "llama-server"}
_ENERGY_CAVEAT = (
    "Trapezoidal estimate from whole-GPU power samples (first listed GPU); "
    "not process-attributed, and excludes unsampled intervals."
)


def redact_secrets(value: Any) -> Any:
    """Copy JSON-like data, masking credential keys and bearer credentials."""
    if isinstance(value, Mapping):
        return {
            key: (
                "***"
                if isinstance(key, str)
                and key.casefold().replace("-", "_") in _SECRET_KEYS
                and item is not None
                and (not isinstance(item, str) or item)
                else redact_secrets(item)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets(item) for item in value)
    if isinstance(value, str):
        return _BEARER.sub(r"\1***", value)
    return value


@dataclass
class ResourceSample:
    timestamp: str
    elapsed_ms: float
    phase: str
    lab_pid: int | None = None
    lab_rss_mb: float | None = None
    lab_cpu_pct: float | None = None
    server_pids: list[int] | None = None
    server_rss_mb: float | None = None
    server_cpu_pct: float | None = None
    system_ram_used_mb: float | None = None
    system_ram_avail_mb: float | None = None
    system_ram_total_mb: float | None = None
    system_cpu_pct: float | None = None
    disk_read_mb: float | None = None
    disk_write_mb: float | None = None
    gpu_name: str | None = None
    vram_used_mib: float | None = None
    vram_total_mib: float | None = None
    gpu_util_pct: float | None = None
    gpu_temp_c: float | None = None
    gpu_power_w: float | None = None
    resident_models: list[dict[str, Any]] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _nonnegative_int(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def query_ollama_ps(
    base_url: str = "http://127.0.0.1:11434", timeout_seconds: float = 2.0
) -> list[dict[str, Any]] | None:
    """Read resident models without loading them; None means the probe was unavailable."""
    try:
        with urlrequest.urlopen(f"{base_url.rstrip('/')}/api/ps", timeout=timeout_seconds) as response:
            payload = json.load(response)
    except (OSError, ValueError, HTTPException):
        return None
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list) or any(not isinstance(model, dict) for model in models):
        return None

    result = []
    for model in models:
        size = _nonnegative_int(model.get("size"))
        vram = _nonnegative_int(model.get("size_vram"))
        result.append({
            "name": model.get("name") or model.get("model"),
            "digest": model.get("digest"),
            "size_bytes": size,
            "size_vram_bytes": vram,
            "cpu_offload_bytes": max(0, size - vram) if size is not None and vram is not None else None,
            "gpu_residency_pct": round(100.0 * vram / size, 2) if size and vram is not None else None,
        })
    return result


def _sample_gpu(sample: ResourceSample) -> None:
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            shell=False,
        )
        row = next(csv.reader(proc.stdout.splitlines(), skipinitialspace=True), [])
    except (OSError, ValueError, subprocess.SubprocessError, csv.Error):
        return
    if proc.returncode != 0 or len(row) != 6:
        return

    sample.gpu_name = row[0].strip() or None
    for name, value in zip(
        ("vram_used_mib", "vram_total_mib", "gpu_util_pct", "gpu_temp_c", "gpu_power_w"), row[1:]
    ):
        try:
            number = float(value)
        except ValueError:
            continue
        if math.isfinite(number):
            setattr(sample, name, number)


def _sample_process(proc: Any, primed: bool) -> tuple[float | None, float | None, bool]:
    rss = cpu = None
    try:
        rss = proc.memory_info().rss / _MIB
    except (OSError, psutil.Error):
        pass
    try:
        percent = proc.cpu_percent(interval=None)
    except (OSError, psutil.Error):
        return rss, cpu, False
    return rss, percent if primed else None, True


class ResourceMonitor:
    """Collect at most max_samples in a daemon thread, without requiring a GPU."""

    def __init__(
        self, interval_seconds: float = 0.5, max_samples: int = 1200, *, ollama_base_url: str | None = None
    ) -> None:
        if not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError("interval_seconds must be positive and finite")
        if type(max_samples) is not int or max_samples <= 0:
            raise ValueError("max_samples must be a positive integer")
        self.interval_seconds = interval_seconds
        self.max_samples = max_samples
        self.ollama_base_url = ollama_base_url
        self._phase = "idle"
        self._stop_event = threading.Event()
        self._sample_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._started: float | None = None
        self._ended: float | None = None
        self._samples: list[ResourceSample] = []
        self._wall_seconds = self._cpu_seconds = 0.0
        self._oom: bool | None = None
        self._sampler_stop_timed_out = False

    def set_phase(self, phase: str) -> None:
        if phase not in _PHASES:
            raise ValueError(f"Unrecognized resource phase: {phase!r}")
        self._phase = phase

    def mark_oom(self) -> None:
        """Record independent OOM evidence; resource usage alone is not an OOM signal."""
        self._oom = True

    def start(self) -> None:
        if self._thread is not None:
            return
        self._samples.clear()
        self._wall_seconds = self._cpu_seconds = 0.0
        self._oom = None
        self._ended = None
        self._sampler_stop_timed_out = False
        self._stop_event.clear()
        self._started = time.perf_counter()
        self._thread = threading.Thread(
            target=self._sample_loop, args=(self._started,), name="hivo-resource-monitor", daemon=True
        )
        self._thread.start()

    def _sample_loop(self, started: float) -> None:
        lab_pid = os.getpid()
        lab = None
        lab_primed = system_primed = False
        servers_primed: dict[int, Any] = {}
        prior_phase = None
        for idx in range(self.max_samples):
            if self._stop_event.is_set():
                break
            wall_start, cpu_start = time.perf_counter(), time.thread_time()
            sample = ResourceSample(
                datetime.now(timezone.utc).isoformat(), (wall_start - started) * 1000.0, self._phase, lab_pid
            )
            if psutil is not None:
                if lab is None:
                    try:
                        lab = psutil.Process(lab_pid)
                    except (OSError, psutil.Error):
                        pass
                if lab is not None:
                    sample.lab_rss_mb, sample.lab_cpu_pct, lab_primed = _sample_process(lab, lab_primed)
                servers_primed = self._sample_servers(sample, servers_primed)
                system_primed = self._sample_system(sample, system_primed)
            _sample_gpu(sample)
            if self.ollama_base_url and sample.phase != prior_phase:
                sample.resident_models = query_ollama_ps(self.ollama_base_url)
            prior_phase = sample.phase
            with self._sample_lock:
                if self._ended is not None:
                    break
                self._wall_seconds += time.perf_counter() - wall_start
                self._cpu_seconds += time.thread_time() - cpu_start
                self._samples.append(sample)
            if idx + 1 == self.max_samples or self._stop_event.wait(self.interval_seconds):
                break

    @staticmethod
    def _sample_servers(sample: ResourceSample, primed: dict[int, Any]) -> dict[int, Any]:
        try:
            servers = {
                proc.pid: proc
                for proc in psutil.process_iter(["name"])
                if proc.pid != sample.lab_pid
                and (proc.info.get("name") or "").casefold().removesuffix(".exe") in _SERVER_NAMES
            }
        except (OSError, psutil.Error):
            return {}
        sample.server_pids = sorted(servers)
        rss_values, cpu_values = [], []
        next_primed = {}
        for pid, proc in servers.items():
            rss, cpu, ready = _sample_process(proc, proc is primed.get(pid))
            if rss is not None:
                rss_values.append(rss)
            if cpu is not None:
                cpu_values.append(cpu)
            if ready:
                next_primed[pid] = proc
        if len(rss_values) == len(servers):
            sample.server_rss_mb = sum(rss_values, 0.0)
        if len(cpu_values) == len(servers):
            sample.server_cpu_pct = sum(cpu_values, 0.0)
        return next_primed

    @staticmethod
    def _sample_system(sample: ResourceSample, primed: bool) -> bool:
        try:
            vm = psutil.virtual_memory()
            sample.system_ram_used_mb = vm.used / _MIB
            sample.system_ram_avail_mb = vm.available / _MIB
            sample.system_ram_total_mb = vm.total / _MIB
        except (OSError, psutil.Error):
            pass
        try:
            disk = psutil.disk_io_counters()
            if disk is not None:
                sample.disk_read_mb = disk.read_bytes / _MIB
                sample.disk_write_mb = disk.write_bytes / _MIB
        except (OSError, psutil.Error, NotImplementedError):
            pass
        try:
            cpu = psutil.cpu_percent(interval=None)
            if primed:
                sample.system_cpu_pct = cpu
        except (OSError, psutil.Error):
            return False
        return True

    def stop(self) -> dict[str, Any]:
        if self._thread is not None:
            self._stop_event.set()
            self._thread.join(timeout=5.0)
            alive = self._thread.is_alive()
            with self._sample_lock:
                if self._ended is None:
                    self._ended = time.perf_counter()
                    self._sampler_stop_timed_out = alive
            if not alive:
                self._thread = None
        seconds = (
            self._ended - self._started if self._started is not None and self._ended is not None else None
        )
        peak_fields = {
            "peak_vram_mib": "vram_used_mib",
            "peak_system_ram_mb": "system_ram_used_mb",
            "peak_server_rss_mb": "server_rss_mb",
            "peak_lab_rss_mb": "lab_rss_mb",
            "peak_gpu_util_pct": "gpu_util_pct",
            "peak_cpu_pct": "system_cpu_pct",
            "peak_gpu_temp_c": "gpu_temp_c",
            "peak_gpu_power_w": "gpu_power_w",
        }
        peaks = {
            name: max((v for sample in self._samples if (v := getattr(sample, attr)) is not None), default=None)
            for name, attr in peak_fields.items()
        }
        energies = [
            (prev.gpu_power_w + curr.gpu_power_w) * (curr.elapsed_ms - prev.elapsed_ms) / 2000.0
            for prev, curr in zip(self._samples, self._samples[1:])
            if prev.gpu_power_w is not None and curr.gpu_power_w is not None
        ]
        return {
            **peaks,
            "integrated_gpu_energy_joules": round(sum(energies), 3) if energies else None,
            "energy_caveat": _ENERGY_CAVEAT,
            "resident_models": next(
                (s.to_dict()["resident_models"] for s in reversed(self._samples) if s.resident_models is not None),
                None,
            ),
            "oom_detected": self._oom,
            "samples": [s.to_dict() for s in self._samples],
            "sampler_stop_timed_out": self._sampler_stop_timed_out,
            "sampler_overhead_ms": round(self._wall_seconds * 1000.0, 3),
            "sampler_cpu_ms": round(self._cpu_seconds * 1000.0, 3),
            "overhead_pct": round(100.0 * self._wall_seconds / seconds, 3) if seconds else None,
        }


def snapshot_workspace_files(ws: Path) -> dict[str, str]:
    """Snapshot UTF-8 text with universal newlines, without following workspace links."""
    root = ws.resolve(strict=True)

    def raise_walk_error(exc: OSError) -> None:
        raise exc

    files = {}
    for base, dirs, names in os.walk(root, onerror=raise_walk_error):
        directory = Path(base)
        dirs[:] = [
            name for name in dirs
            if name not in IGNORED_DIRS and (directory / name).resolve() == directory / name
        ]
        for name in names:
            path = directory / name
            if name in IGNORED_DIRS or path.is_symlink() or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if "\x00" not in text:
                files[path.relative_to(root).as_posix()] = text
    return dict(sorted(files.items()))


def _hash_files(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name, text in sorted(files.items()):
        for part in (name.encode("utf-8"), text.encode("utf-8")):
            digest.update(len(part).to_bytes(8, "big"))
            digest.update(part)
    return digest.hexdigest()


def hash_workspace(ws: Path) -> str:
    return _hash_files(snapshot_workspace_files(ws))


def _seal_file(path: Path) -> tuple[str, int, bool]:
    digest = hashlib.sha256()
    decoder = codecs.getincrementaldecoder("utf-8")()
    size = 0
    binary = False
    with path.open("rb") as source:
        while chunk := source.read(64 * 1024):
            digest.update(chunk)
            size += len(chunk)
            if not binary:
                try:
                    binary = b"\x00" in chunk
                    if not binary:
                        decoder.decode(chunk)
                except UnicodeDecodeError:
                    binary = True
    if not binary:
        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError:
            binary = True
    return digest.hexdigest(), size, binary


def seal_workspace_inventory(ws: Path) -> dict[str, Any]:
    """Record all entries, hashing raw file bytes without following links."""
    root = ws.resolve(strict=True)
    pending = [root]
    entries = {}
    while pending:
        for path in pending.pop().iterdir():
            relative = path.relative_to(root)
            info = path.lstat()
            item = {
                "kind": "other",
                "sha256": None,
                "size_bytes": None,
                "is_binary": None,
                "link_target": None,
                "cache_or_ignored": any(part in IGNORED_DIRS for part in relative.parts),
            }
            if stat.S_ISLNK(info.st_mode):
                item.update(kind="symlink", link_target=os.readlink(path))
            elif getattr(info, "st_reparse_tag", None) == stat.IO_REPARSE_TAG_MOUNT_POINT:
                item.update(kind="junction", link_target=os.readlink(path))
            elif getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                item["kind"] = "reparse_point"
            elif stat.S_ISDIR(info.st_mode):
                item["kind"] = "directory"
                pending.append(path)
            elif stat.S_ISREG(info.st_mode):
                sha256, size, binary = _seal_file(path)
                item.update(kind="file", sha256=sha256, size_bytes=size, is_binary=binary)
            entries[relative.as_posix()] = item
    canonical = json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return {"inventory_hash": hashlib.sha256(canonical.encode("utf-8")).hexdigest(), "entries": dict(sorted(entries.items()))}


def compute_workspace_diff(before_files: dict[str, str], ws: Path) -> dict[str, Any]:
    before = {path: text.replace("\r\n", "\n").replace("\r", "\n") for path, text in before_files.items()}
    after = snapshot_workspace_files(ws)
    shared = before.keys() & after.keys()
    modified = sorted(path for path in shared if before[path] != after[path])
    created = sorted(after.keys() - before.keys())
    deleted = sorted(before.keys() - after.keys())
    diffs = {}
    for path in sorted(modified + created + deleted):
        old_name = f"a/{path}" if path in before else "/dev/null"
        new_name = f"b/{path}" if path in after else "/dev/null"
        lines = difflib.unified_diff(
            StringIO(before.get(path, "")).readlines(),
            StringIO(after.get(path, "")).readlines(),
            fromfile=old_name,
            tofile=new_name,
        )
        diffs[path] = "".join(
            line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n" for line in lines
        ) or f"--- {old_name}\n+++ {new_name}\n"
    return {
        "initial_hash": _hash_files(before),
        "final_hash": _hash_files(after),
        "modified_files": modified,
        "created_files": created,
        "deleted_files": deleted,
        "unchanged_files": sorted(shared - set(modified)),
        "diffs": diffs,
    }


_PYTEST_COUNT = r"\d+\s+(?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|warnings?|reruns?)"
_PYTEST_SUMMARY = re.compile(
    rf"(?:no tests ran|{_PYTEST_COUNT}(?:,\s*{_PYTEST_COUNT})*)"
    r"(?:\s+in\s+\d+(?:\.\d+)?s(?:\s+\([^)]+\))?|\s+during collection)?"
)
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def parse_pytest_output(output: str, exit_code: int | None) -> dict[str, Any]:
    counts = None
    for line in reversed(_ANSI_ESCAPE.sub("", output).splitlines()):
        line = line.strip(" =\t")
        if _PYTEST_SUMMARY.fullmatch(line):
            counts = {
                ("error" if label == "errors" else label): int(number)
                for number, label in re.findall(r"(\d+)\s+([a-z]+)", line)
            }
            break
    parsed = {
        f"{label}_count": counts.get(label, 0) if counts is not None else None
        for label in ("passed", "failed", "error", "skipped")
    }
    parsed["total_assertions_ran"] = counts.get("passed", 0) + counts.get("failed", 0) if counts is not None else None
    authoritative = exit_code is not None
    return {
        "exit_code": exit_code,
        "authoritative": authoritative,
        **(parsed if authoritative else dict.fromkeys(parsed)),
        "unverified_counts": parsed if not authoritative and counts is not None else None,
    }


FAILURE_TAXONOMY = {
    "runtime_incompatibility": "The runtime or provider configuration does not support the requested operation.",
    "resource_exhaustion": "The available resources were insufficient for execution.",
    "timeout": "An operation exceeded its time limit.",
    "context_truncation": "Evidence shows that relevant context was truncated.",
    "missing_information": "Required information was not available to the agent.",
    "incorrect_context_selection": "Available relevant context was omitted or the wrong context was selected.",
    "tool_syntax_failure": "The tool call could not be parsed or did not satisfy its argument schema.",
    "tool_execution_failure": "An attempted tool operation failed.",
    "incorrect_decomposition": "The plan or task dependencies were incorrect.",
    "incorrect_implementation": "The implementation was shown to be incorrect.",
    "contract_violation": "Execution or the artifact violated an explicit contract.",
    "integration_failure": "Components did not work together during integration.",
    "verification_failure": "An independent verification check failed without a more specific cause.",
    "regression": "A previously passing behavior failed after the change.",
    "false_success_claim": "Success was claimed but independent verification failed.",
    "unknown": "The available evidence does not establish a failure cause.",
}
_ERROR_CAUSES = {
    "config_error": "runtime_incompatibility",
    "oom": "resource_exhaustion",
    "out_of_memory": "resource_exhaustion",
    "invalid_arguments": "tool_syntax_failure",
    "tests_failed": "verification_failure",
    "validation_failed": "verification_failure",
}
_CAUSE_PRECEDENCE = (
    *(name for name in FAILURE_TAXONOMY if name not in {"verification_failure", "false_success_claim", "unknown"}),
    "verification_failure",
)


@dataclass
class FailureAttribution:
    primary_cause: str
    contributing_causes: list[str] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)
    explanation: str = ""
    claimed_success: bool | None = None
    verified_success: bool | None = None
    false_claim_detected: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_failure(
    *,
    verified_success: bool | None = None,
    claimed_success: bool | None = None,
    evidence: Mapping[str, bool | None] | None = None,
    evidence_refs: Iterable[str] = (),
    error_type: str | None = None,
    oom_detected: bool | None = None,
    syntax_valid: bool | None = None,
    tool_execution_ok: bool | None = None,
) -> FailureAttribution:
    """Attribute explicit observations, not prose, inferred intent, or usage thresholds."""
    observed = {name for name, present in (evidence or {}).items() if present is True}
    if error_type is not None:
        observed.add(_ERROR_CAUSES.get(error_type, error_type))
    if oom_detected is True:
        observed.add("resource_exhaustion")
    if syntax_valid is False:
        observed.add("tool_syntax_failure")
    elif tool_execution_ok is False:
        observed.add("tool_execution_failure")

    causes = [name for name in _CAUSE_PRECEDENCE if name in observed]
    false_claim = claimed_success is True and verified_success is False
    if false_claim:
        if causes and causes[0] != "verification_failure":
            causes.append("false_success_claim")
        else:
            causes.insert(0, "false_success_claim")
    if verified_success is True:
        causes = []
    primary = causes[0] if causes else "unknown"
    return FailureAttribution(
        primary_cause=primary,
        contributing_causes=causes[1:],
        evidence_refs=list(dict.fromkeys(evidence_refs)),
        explanation=(
            "Independent verification passed; no failure attributed."
            if verified_success is True
            else FAILURE_TAXONOMY[primary]
        ),
        claimed_success=claimed_success,
        verified_success=verified_success,
        false_claim_detected=false_claim,
    )
