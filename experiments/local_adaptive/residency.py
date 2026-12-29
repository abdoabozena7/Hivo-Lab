"""Sequential model residency for Experiment 8: one Hivo-owned model resident at a time.

Unlike the inherited `SequentialOllamaCoordinator`, this switcher only unloads models that Hivo itself
loaded. Foreign resident models (unrelated user workloads) are never evicted by default: the switcher waits
for them to expire, then proceeds and records that they were present.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .transport import available_ram_mb, gpu_memory_used_mib, ollama_get, ollama_post
from .types import (DEFAULT_OLLAMA_URL, RESULTS_DIR, HostedInferenceForbidden, RoleConfig, assert_local_model,
                    assert_local_url)

FOREIGN_WAIT = "wait"
FOREIGN_PROCEED = "proceed"
FOREIGN_EVICT = "evict"  # explicit opt-in only
# Models loaded by any Hivo process are recorded here so a later process recognises leftovers as Hivo-owned.
OWNED_REGISTRY = RESULTS_DIR / "residency_owned.json"


def _read_registry(path: Path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).get("owned") or [])
    except (OSError, ValueError):
        return set()


def _write_registry(path: Path, owned: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"owned": sorted(owned)}), encoding="utf-8")


def assert_local_weights(base_url: str, model: str) -> dict[str, Any]:
    """Refuse models that Ollama would run remotely (cloud models expose remote_host/remote_model in /api/show)."""
    assert_local_model(model)
    show = ollama_post(base_url, "show", {"model": model}, timeout_s=60)
    if show.get("remote_host") or show.get("remote_model"):
        raise HostedInferenceForbidden(f"{model!r} is served remotely ({show.get('remote_host')}); local weights only")
    return show


def list_resident(base_url: str = DEFAULT_OLLAMA_URL) -> list[dict[str, Any]]:
    models = ollama_get(base_url, "ps").get("models") or []
    return [
        {
            "name": m.get("name") or m.get("model"),
            "digest": m.get("digest"),
            "size": m.get("size"),
            "size_vram": m.get("size_vram"),
            "context_length": m.get("context_length"),
            "expires_at": m.get("expires_at"),
        }
        for m in models
    ]


def installed_digests(base_url: str = DEFAULT_OLLAMA_URL) -> dict[str, str]:
    tags = ollama_get(base_url, "tags").get("models") or []
    return {str(m.get("name")): str(m.get("digest")) for m in tags if m.get("name")}


def runtime_version(base_url: str = DEFAULT_OLLAMA_URL) -> str | None:
    """The Ollama server version, or None when it cannot be read. The app can update itself at a start, so every model
    load records the version that served it (audit B1)."""
    try:
        version = ollama_get(base_url, "version").get("version")
    except Exception:  # noqa: BLE001 - a missing version must never stop a run
        return None
    return str(version) if version else None


_PROCESS_QUERY = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
                  "Select-Object ProcessId, ParentProcessId, CommandLine | ConvertTo-Json -Compress")


def python_processes() -> list[tuple[int, int, str]] | None:
    """(pid, parent pid, command line) of the running Python processes, or None when they cannot be listed."""
    try:
        if os.name == "nt":
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PROCESS_QUERY],
                                 capture_output=True, text=True, timeout=120, check=False).stdout.strip()
            data = json.loads(out) if out else []
            return [(int(row["ProcessId"]), int(row.get("ParentProcessId") or 0), str(row.get("CommandLine") or ""))
                    for row in (data if isinstance(data, list) else [data])]
        out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="], capture_output=True, text=True, timeout=120,
                             check=False).stdout
        parts = [line.split(None, 2) for line in out.splitlines()]
        return [(int(p[0]), int(p[1]), p[2]) for p in parts if len(p) == 3 and "python" in p[2]]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def other_experiment_processes(processes: list[tuple[int, int, str]] | None = None, *,
                               own_pid: int | None = None) -> int:
    """Running `experiments.local_adaptive` processes other than this one and the ones that launched it (a batch runs
    its items one at a time). Processes that cannot be listed count as busy."""
    rows = python_processes() if processes is None else processes
    if rows is None:
        return 1
    parents = {pid: parent for pid, parent, _ in rows}
    current = os.getpid() if own_pid is None else own_pid
    mine = {current}
    while current in parents and parents[current] not in mine:
        current = parents[current]
        mine.add(current)
    return sum(1 for pid, _, command in rows if "experiments.local_adaptive" in command and pid not in mine)


def _same_model(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    norm = lambda n: n if ":" in n else f"{n}:latest"  # noqa: E731
    return norm(a) == norm(b)


@dataclass
class SwitchEvent:
    target: str
    ok: bool = False
    target_digest: str | None = None
    unloaded: list[dict[str, Any]] = field(default_factory=list)
    foreign_present: list[str] = field(default_factory=list)
    foreign_policy: str = FOREIGN_WAIT
    foreign_wait_s: float = 0.0
    load_ms: float | None = None
    load_options: dict[str, Any] = field(default_factory=dict)
    resident_before: list[dict[str, Any]] = field(default_factory=list)
    resident_after: list[dict[str, Any]] = field(default_factory=list)
    size_vram: int | None = None
    context_length: int | None = None
    ram_avail_mb_before: float | None = None
    ram_avail_mb_after: float | None = None
    gpu_used_mib_before: int | None = None
    gpu_used_mib_after: int | None = None
    error: str | None = None
    runtime_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ModelSwitcher:
    def __init__(
        self,
        base_url: str = DEFAULT_OLLAMA_URL,
        *,
        foreign_policy: str = FOREIGN_WAIT,
        foreign_wait_s: float = 300.0,
        owned: set[str] | None = None,
        registry_path: Path | None = OWNED_REGISTRY,
    ) -> None:
        self.base_url = assert_local_url(base_url)
        if foreign_policy not in (FOREIGN_WAIT, FOREIGN_PROCEED, FOREIGN_EVICT):
            raise ValueError(f"Unknown foreign policy {foreign_policy!r}")
        self.foreign_policy = foreign_policy
        self.foreign_wait_s = foreign_wait_s
        self.registry_path = registry_path
        self.owned: set[str] = set(owned or ()) | (_read_registry(registry_path) if registry_path else set())
        self.events: list[SwitchEvent] = []

    def _persist(self) -> None:
        if self.registry_path is not None:
            _write_registry(self.registry_path, self.owned)

    def unload(self, model: str, timeout_s: float = 120.0) -> dict[str, Any]:
        started = time.monotonic()
        ok = False
        error = None
        try:
            ollama_post(self.base_url, "generate", {"model": model, "keep_alive": 0}, timeout_s=timeout_s)
            while time.monotonic() - started < timeout_s:
                if not any(_same_model(r["name"], model) for r in list_resident(self.base_url)):
                    ok = True
                    break
                time.sleep(0.5)
        except Exception as exc:  # noqa: BLE001
            error = str(exc)[:300]
        if ok:
            self.owned.discard(model)
            self._persist()
        return {"name": model, "ok": ok, "ms": round((time.monotonic() - started) * 1000, 1), "error": error}

    def load(self, cfg: RoleConfig, timeout_s: float = 1200.0) -> dict[str, Any]:
        assert_local_weights(self.base_url, cfg.model)
        options = {**cfg.placement, "num_ctx": cfg.num_ctx}
        started = time.monotonic()
        self.owned.add(cfg.model)
        self._persist()
        ollama_post(self.base_url, "generate",
                    {"model": cfg.model, "prompt": "", "keep_alive": cfg.keep_alive, "options": options},
                    timeout_s=timeout_s)
        return {"load_ms": round((time.monotonic() - started) * 1000, 1), "options": options}

    def switch_to(self, cfg: RoleConfig, *, fresh: bool = False) -> SwitchEvent:
        """Make `cfg.model` the only Hivo-owned resident model. `fresh` reloads it when it is already resident: the model
        server keeps the state of earlier conversations in RAM (up to 8 GB), one per finished session, and on this host
        that pushes the model itself out of memory (3.7 -> 1 tokens/s, J84). Unloading is the way to empty it."""
        event = SwitchEvent(target=cfg.model, foreign_policy=self.foreign_policy)
        event.ram_avail_mb_before = available_ram_mb()
        event.gpu_used_mib_before = gpu_memory_used_mib()
        event.runtime_version = runtime_version(self.base_url)
        try:
            resident = list_resident(self.base_url)
            event.resident_before = resident
            for entry in resident:
                name = entry["name"]
                if _same_model(name, cfg.model) and not (fresh and name in self.owned):
                    continue
                if name in self.owned:
                    event.unloaded.append(self.unload(name))
                else:
                    event.foreign_present.append(name)
            if event.foreign_present and self.foreign_policy == FOREIGN_EVICT:
                for name in event.foreign_present:
                    event.unloaded.append({**self.unload(name), "foreign": True})
            elif event.foreign_present and self.foreign_policy == FOREIGN_WAIT:
                waited = time.monotonic()
                while time.monotonic() - waited < self.foreign_wait_s:
                    names = {r["name"] for r in list_resident(self.base_url)}
                    if not names.intersection(event.foreign_present):
                        break
                    time.sleep(5.0)
                event.foreign_wait_s = round(time.monotonic() - waited, 1)
            loaded = self.load(cfg)
            event.load_ms = loaded["load_ms"]
            event.load_options = loaded["options"]
            after = list_resident(self.base_url)
            event.resident_after = after
            target = next((r for r in after if _same_model(r["name"], cfg.model)), None)
            if target is None:
                event.error = "target model not resident after load"
                return event
            event.target_digest = target.get("digest")
            event.size_vram = target.get("size_vram")
            event.context_length = target.get("context_length")
            others_owned = [r["name"] for r in after if not _same_model(r["name"], cfg.model) and r["name"] in self.owned]
            if others_owned:
                event.error = f"other Hivo-owned models still resident: {others_owned}"
                return event
            event.ok = True
            return event
        except Exception as exc:  # noqa: BLE001
            event.error = f"{type(exc).__name__}: {exc}"[:500]
            return event
        finally:
            event.ram_avail_mb_after = available_ram_mb()
            event.gpu_used_mib_after = gpu_memory_used_mib()
            self.events.append(event)

    def release_all(self) -> list[dict[str, Any]]:
        return [self.unload(name) for name in sorted(self.owned)]
