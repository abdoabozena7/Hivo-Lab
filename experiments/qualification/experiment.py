"""Capability qualification and the shared bounded workspace agent/evaluator."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from http.client import HTTPException
import json
from pathlib import Path, PurePosixPath
import os
import random
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any, Callable
import uuid

from core.metrics import (
    DB_PATH, RESULTS_DIR, CaseResult, capture_resources, export_run_json, get_run,
    load_case_checkpoints, make_run_record, save_case_checkpoint, save_run,
)
from core.models import DEFAULT_OLLAMA_URL, ModelConfig, ModelResponse, call_model, list_ollama_models
from core.observability import ResourceMonitor, classify_failure, compute_workspace_diff, parse_pytest_output, seal_workspace_inventory
from core.runner import EventCallback, EventRecorder, RunCancelled
from core.runtime import GIB, MIN_FREE_DISK_BYTES, RESULTS_PATH, SEQUENTIAL_COORDINATOR, plan_model_execution
from core.tools import TOOL_SPECS, ToolResult, execute_tool, get_tool_specs, materialize_files, validate_tool_arguments
from .cases import (
    CAPABILITIES, CAPABILITY_BY_ID, CASES, PUBLIC_TEST_PATH, STRATEGIES, WorkspaceCase,
    build_fixture_manifest, canonical_json, get_cases, sha256, test_nodes,
)

EXPERIMENT_ID = "qualification"
EXPERIMENT_META = {
    "id": EXPERIMENT_ID,
    "title": "Phase 3 — Capability Qualification",
    "question": "Which bounded coding capabilities does the deployed model demonstrate without extra context?",
    "supports_orchestrator": False,
    "strategies": [
        {"id": mode, "label": mode.replace("_", " ").title(), "description": description}
        for mode, description in zip(STRATEGIES, [
            "Discover relevant source and documentation in the workspace.",
            "Normal context plus the frozen relevant source spans.",
            "Normal context plus applicable versioned documentation.",
            "Normal context plus a checklist of task-visible requirements.",
        ])
    ],
}
SCHEDULE_SEED = 20261212
EVALUATOR_RESERVE_SECONDS = 30
TEST_TIMEOUT_SECONDS = 15.0
RUNTIME_QUALIFICATION_PATH = RESULTS_PATH
MIN_RUN_FREE_DISK_BYTES = 5 * GIB
_NOT_PROBED = object()
_MISSING_MODELS = {"qwen2.5-coder:32b": "resource_exhaustion", "devstral:24b": "not_installed"}
_QWEN_GPU_LAYERS = {
    "qwen2.5-coder:1.5b": 99, "qwen2.5-coder:3b": 99,
    "qwen2.5-coder:7b": 99, "qwen2.5-coder:14b": 30,
}

SUBMIT_FINAL_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_final",
        "description": "Finish with the requested JSON result.",
        "parameters": {
            "type": "object",
            "properties": {"result_json": {"type": "string"}},
            "required": ["result_json"],
            "additionalProperties": False,
        },
    },
}
_BASE_SYSTEM = (
    "Work only in the provided project. Follow the task exactly. Preserve files and interfaces outside "
    "your edit scope. Never modify tests. Each turn: one action or one final JSON object, no extra prose."
)
_CALL_SYSTEM = (
    ' Reply with ONLY one action line — either `CALL <tool_name> <json_object>` or `FINAL <json_object>`:\n'
    '- `CALL list_files {}` or `CALL list_files {"path": "subdir"}`\n'
    '- `CALL read_file {"path": "file.py"}` or `CALL read_file {"path": "file.py", "start_line": 1, "end_line": 20}` (inclusive 1-based line bounds)\n'
    '- `CALL edit_file {"path": "file.py", "old_text": "...", "new_text": "..."}` (replace one exact unique substring)\n'
    '- `CALL run_tests {"target": "test_public.py"}` (or `CALL run_tests {}`)\n'
    '- `FINAL {"success": true}` (or `FINAL <requested_json_object>` when finished; always include `{}` even when a tool has no arguments).'
)
_NATIVE_SYSTEM = ' Use one tool call at a time. Finish with JSON, FINAL <json>, or submit_final.'
_ROLE_SYSTEM = " Return one JSON object; do not call workspace tools in this role."
_TASK_TEMPLATE = "Task:\n{task}\n\nWorkspace files: {files}.\nEditable files: {editable}."
_TOOL_PROTOCOL = "one-strict-envelope-v1"

TokenCounter = Callable[[ModelConfig, list[dict[str, Any]], list[dict[str, Any]] | None], int]
ModelFunction = Callable[..., ModelResponse]


def load_runtime_report(path: Path | None = None) -> dict[str, Any]:
    try:
        report = json.loads((path or RUNTIME_QUALIFICATION_PATH).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return report if isinstance(report, dict) else {}


def runtime_model_evidence(report: dict[str, Any], model: str) -> dict[str, Any]:
    """Find exact model evidence; the legacy Devstral tag describes feasibility, not measured scores."""
    feasibility = report.get("feasibility") or {}
    evidence = feasibility.get(model)
    if evidence is None and model == "devstral:24b":
        evidence = feasibility.get("devstral:latest")
    if not evidence:
        evidence = next((row for key in ("deployment_summary", "runtime_matrix")
                         for row in (report.get(key) or []) if row.get("model") == model), None)
    return evidence or {}


def _blocked_reason(evidence: dict[str, Any]) -> str | None:
    explicit = evidence.get("missing_reason")
    if explicit in ("resource_exhaustion", "runtime_incompatibility", "not_installed", "timeout"):
        return explicit
    disk = (evidence.get("disk_budget_now") or evidence.get("disk_budget") or {}).get("C:", {})
    status = str(evidence.get("status", "")).lower()
    if disk.get("ok") is False or "not runnable within the host envelope" in status or evidence.get("oom_detected") is True:
        return "resource_exhaustion"
    if evidence.get("loads_successfully") is False or evidence.get("transport_replay_ok") is False or "incompatib" in status:
        return "runtime_incompatibility"
    return None


@dataclass(frozen=True)
class ModelProfile:
    model: str
    provider: str
    base_url: str
    adapter: str
    extra_options: dict[str, Any] = field(default_factory=dict)
    reasoning_effort: str | None = None
    min_max_tokens: int = 0
    artifact_digest: str | None = None
    quantization: str | None = None
    missing_reason: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def identity(self) -> dict[str, Any]:
        # Admission evidence is stored separately; it is not part of the stable role profile.
        return {key: value for key, value in asdict(self).items() if key not in {"missing_reason", "evidence"}}

    def config(self, *, api_key: str | None, num_ctx: int, seed: int, temperature: float) -> ModelConfig:
        return ModelConfig(
            model=self.model, provider=self.provider, base_url=self.base_url, api_key=api_key, seed=seed,
            num_ctx=num_ctx, temperature=temperature, reasoning_effort=self.reasoning_effort,
            extra_options=self.extra_options or None,
        )


def _installed_models(base_url: str) -> tuple[list[dict[str, Any]] | None, str | None]:
    try:
        return list_ollama_models(base_url), None
    except (OSError, HTTPException, ValueError, AttributeError) as exc:
        return None, str(exc)


def resolve_model_profile(
    model: str, provider: str = "ollama", base_url: str = DEFAULT_OLLAMA_URL, *,
    installed_models: list[dict[str, Any]] | None | object = _NOT_PROBED,
    runtime_report: dict[str, Any] | None = None, probe_error: str | None = None,
    check_installation: bool = True, reasoning_effort: str | None = None,
    extra_options: dict[str, Any] | None = None, min_max_tokens: int | None = None,
    num_ctx: int = 4096,
) -> ModelProfile:
    base = base_url.rstrip("/")
    native = provider == "ollama" and model == "gpt-oss:20b"
    layers = _QWEN_GPU_LAYERS.get(model) if provider == "ollama" else None
    effort = reasoning_effort if reasoning_effort is not None else ("low" if native else None)
    merged_opts = {**({"num_gpu": layers} if layers is not None else {}), **(extra_options or {})}
    default_min_tok = 2048 if effort == "high" else (1024 if native else 0)
    profile = ModelProfile(
        model, provider, base, "native" if native else "call_protocol",
        merged_opts, effort, default_min_tok if min_max_tokens is None else min_max_tokens,
    )
    if provider not in ("ollama", "openai_compatible"):
        return replace(profile, missing_reason="runtime_incompatibility", evidence={"unsupported_provider": provider})
    if provider != "ollama" or not check_installation:
        return profile
    if installed_models is _NOT_PROBED:
        installed_models, probe_error = _installed_models(base)
    report = runtime_report if runtime_report is not None else load_runtime_report()
    runtime = runtime_model_evidence(report, model)
    # A historical host report is not admissibility evidence about a different server.
    local = base in (DEFAULT_OLLAMA_URL, "http://localhost:11434")
    blocked = _blocked_reason(runtime) if local else None
    name = model if ":" in model else f"{model}:latest"
    match = next((entry for entry in (installed_models or []) if entry.get("name") in (model, name)), None)
    evidence = {
        "probe": "/api/tags", "requested_model": model,
        "installed_model": match,
        "installed_models": None if installed_models is None else [item.get("name") for item in installed_models],
        "runtime_evidence": runtime if local else {}, "probe_error": probe_error,
    }
    if match is not None:
        # Any model actually installed in Ollama can execute sequentially via dynamic GPU/CPU/mmap partitioning
        blocked = None
        adapter = profile.adapter
        resolved_effort = effort
        resolved_min_tok = profile.min_max_tokens
        resolved_opts = dict(merged_opts)
        if not (extra_options and "num_gpu" in extra_options and "use_mmap" in extra_options):
            plan = plan_model_execution(model, base_url=base, num_ctx=num_ctx, reasoning_effort=reasoning_effort)
            if plan.installed:
                adapter = plan.recommended_adapter
                resolved_effort = plan.recommended_reasoning_effort
                resolved_min_tok = plan.recommended_min_max_tokens if min_max_tokens is None else min_max_tokens
                resolved_opts = {**plan.ollama_options(), **(extra_options or {})}
                evidence["placement_plan"] = plan.to_dict()
        return replace(
            profile, adapter=adapter, extra_options=resolved_opts, reasoning_effort=resolved_effort,
            min_max_tokens=resolved_min_tok, artifact_digest=match.get("digest"),
            quantization=match.get("quantization"), missing_reason=blocked, evidence=evidence,
        )
    if installed_models is None:
        reason = blocked or "runtime_incompatibility"
    else:
        reason = blocked or (_MISSING_MODELS.get(model, "not_installed") if local else "not_installed")
    return replace(profile, missing_reason=reason, evidence=evidence)


@dataclass(frozen=True)
class BudgetSpec:
    tokens: int | None
    seconds: float
    max_requests: int
    max_tools: int
    per_call_tokens: int

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "verification_reserve_seconds": EVALUATOR_RESERVE_SECONDS}


QUALIFICATION_BUDGET = BudgetSpec(6000, 180, 8, 8, 768)


@dataclass
class BudgetLedger:
    spec: BudgetSpec
    started: float
    requests: int = 0
    tools: int = 0
    spent: int = 0
    usage_complete: bool = True
    stop_reason: str | None = None

    def time_left(self, *, scoring: bool = False) -> float:
        reserve = 0 if scoring else EVALUATOR_RESERVE_SECONDS
        return self.started + self.spec.seconds - reserve - time.monotonic()

    def snapshot(self) -> dict[str, Any]:
        return {
            **self.spec.to_dict(), "model_requests": self.requests, "tool_executions": self.tools,
            "observed_tokens": self.spent, "total_tokens": self.spent if self.usage_complete else None,
            "stop_reason": self.stop_reason,
        }


@dataclass(frozen=True)
class Action:
    kind: str
    arguments: dict[str, Any]
    name: str | None = None
    native_call: dict[str, Any] | None = None


def _json_object(value: Any) -> dict[str, Any]:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = item
        return result

    def reject_constant(_: str) -> Any:
        raise ValueError("Non-finite JSON value")

    if isinstance(value, str):
        value = json.loads(value, object_pairs_hook=unique, parse_constant=reject_constant)
    if not isinstance(value, dict):
        raise ValueError("Expected one JSON object")
    canonical_json(value)
    return value


def _strip_json_fence(raw: str) -> str:
    text = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL)
    return fence.group(1).strip() if fence else text


def decode_action(response: ModelResponse, adapter: str, *, final_only: bool = False) -> Action:
    """Normalize one native or text action without accepting mixed or batched envelopes."""
    content = response.content.strip()
    if response.tool_calls:
        if len(response.tool_calls) != 1 or content:
            raise ValueError("Send exactly one tool call, without additional text")
        raw = response.tool_calls[0]
        function = raw.get("function") if isinstance(raw, dict) else None
        if not isinstance(function, dict) or not isinstance(name := function.get("name"), str):
            raise ValueError("Invalid native tool envelope")
        args = _json_object(function.get("arguments"))
        if name == "submit_final":
            if set(args) != {"result_json"}:
                raise ValueError("submit_final requires result_json")
            return Action("final", _json_object(_strip_json_fence(args["result_json"])))
        if final_only:
            raise ValueError("This role must return final JSON, not a workspace action")
        return Action("tool", args, name, raw)
    unwrapped = _strip_json_fence(content)
    prefix, separator, tail = unwrapped.partition(" ")
    if prefix == "FINAL" and separator:
        return Action("final", _json_object(_strip_json_fence(tail)))
    if (adapter == "native" or final_only) and unwrapped.startswith("{"):
        return Action("final", _json_object(unwrapped))
    if prefix == "CALL" and separator and adapter == "call_protocol" and not final_only:
        match = re.fullmatch(r"([a-z_][a-z_0-9]*)\s+(.+)", tail.lstrip(), flags=re.DOTALL)
        if match:
            return Action("tool", _json_object(_strip_json_fence(match[2])), match[1])
    raise ValueError("Expected one tool call or FINAL followed by a JSON object")


def public_task_packet(case: WorkspaceCase) -> str:
    return _TASK_TEMPLATE.format(task=case.task, files=", ".join(sorted(case.agent_files)),
                                 editable=", ".join(sorted(case.editable_files)) or "none")


def numbered_source(path: str, content: str, start: int = 1, end: int | None = None) -> str:
    lines = content.splitlines()
    end = len(lines) if end is None else end
    return f"{path}:{start}-{end}\n" + "\n".join(f"{n}: {lines[n - 1]}" for n in range(start, end + 1))


def rendered_source_context(case: WorkspaceCase) -> str:
    return "\n\n".join(numbered_source(path, case.source_files[path], start, end)
                       for path, (start, end) in case.relevant_spans.items())


def _native_tools() -> list[dict[str, Any]]:
    descriptions = {
        "list_files": "List workspace files; path defaults to the root.",
        "read_file": "Read text; start_line and end_line are 1-based and inclusive.",
        "edit_file": "Replace one unique exact text anchor within the edit scope.",
        "run_tests": "Run only test_public.py; target may be omitted.",
    }
    return [
        {
            "type": "function",
            "function": {"name": spec.name, "description": descriptions[spec.name], "parameters": {
                **spec.parameters,
                "properties": {key: {"type": parameter["type"]}
                               for key, parameter in spec.parameters["properties"].items()},
            }},
        }
        for spec in get_tool_specs()
    ] + [SUBMIT_FINAL_TOOL]


def _protocol_pins() -> dict[str, Any]:
    return {
        "tool_protocol": _TOOL_PROTOCOL, "tool_schema_hash": sha256(canonical_json(
            {"validated": [spec.to_openai_tool() for spec in get_tool_specs()], "native": _native_tools()})),
        "system_template_hash": sha256(canonical_json([_BASE_SYSTEM, _CALL_SYSTEM, _NATIVE_SYSTEM, _ROLE_SYSTEM])),
        "task_template_hash": sha256(_TASK_TEMPLATE), "schedule_seed": SCHEDULE_SEED,
        "qwen_num_gpu": _QWEN_GPU_LAYERS, "gpt_oss": {"adapter": "native", "think": "low", "min_max_tokens": 1024},
    }


def build_manifest() -> dict[str, Any]:
    return build_fixture_manifest(EXPERIMENT_ID, CASES, {
        **_protocol_pins(), "contexts": STRATEGIES, "seeds": [42, 43],
        "budget": QUALIFICATION_BUDGET.to_dict(),
        "thresholds": {"qualified": [8, 4, 17], "marginal": [6, 3, 13], "capability_minimum": 0.5},
    })


def frozen_manifest(path: Path, live_manifest: dict[str, Any]) -> dict[str, Any]:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest != live_manifest:
        raise ValueError(f"Frozen fixture manifest no longer matches {path.name}")
    return manifest


def _relative_path(value: str) -> str | None:
    parts = value.strip().replace("\\", "/")
    path = PurePosixPath(parts)
    if not parts or path.is_absolute() or ".." in path.parts or ":" in parts or "\x00" in parts:
        return None
    return path.as_posix()


def _tracked_file(workspace: Path, relative: str) -> bool:
    path = workspace / relative
    try:
        return path.resolve(strict=True) == path and path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
    except (OSError, RuntimeError):
        return False


# Separate interpreter; no project imports, inherited credentials, pytest plugins or disk caches.
# The audit guard detects ordinary out-of-scope Python I/O. It is not an OS security sandbox.
_PYTEST_CHILD = r"""
import importlib
import json
import os
from pathlib import Path
import sys
import pytest

root = Path.cwd()
target = root / sys.argv[1]
visible = {root / name for name in json.loads(sys.argv[2])}
production = {str(path) for path in visible if path.suffix == ".py" and path.name != "test_public.py"}
library = [Path(base).resolve() for base in sys.path if base and Path(base).is_dir()]
violations = []
sys.path.insert(0, str(root))

def from_production():
    frame = sys._getframe(1)
    while frame:
        if frame.f_code.co_filename in production:
            return True
        frame = frame.f_back
    return False

def deny(kind):
    violations.append(kind)
    raise PermissionError("Workspace test process rejected " + kind)

def inside(path, roots):
    return any(path == base or path.is_relative_to(base) for base in roots)

def guarded(event, args):
    if event == "open":
        path, mode, flags = args
        if isinstance(path, int):
            if from_production():
                deny("file descriptor access")
            return
        normalized = Path(os.fsdecode(path)).resolve()
        if not from_production():
            return
        writes = flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC)
        if writes or (
            normalized not in visible and not inside(normalized, library)
            and (normalized == target or normalized.exists())
        ):
            deny("file write" if writes else "out-of-scope file read")
    elif event in {"os.listdir", "os.scandir"} and from_production():
        location = args[0]
        if isinstance(location, int) or not inside(Path(os.fsdecode(location or ".")).resolve(), library):
            deny("directory enumeration")
    elif (event.startswith(("socket.", "subprocess.", "ctypes.", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile")) or event in {
        "os.system", "os.fork", "os.forkpty", "os.chdir", "os.link", "os.symlink", "os.rename",
        "os.remove", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.chown", "os.utime",
    }) and from_production():
        deny(event)

class Evidence:
    def __init__(self):
        self.nodes = []
        self.passed = []

    def pytest_collection_finish(self, session):
        self.nodes = [item.nodeid for item in session.items]

    def pytest_runtest_logreport(self, report):
        if report.when == "call" and report.passed and not hasattr(report, "wasxfail"):
            self.passed.append(report.nodeid)

evidence = Evidence()
sys.addaudithook(guarded)
code = pytest.main(
    ["-q", "--tb=short", "--color=no", "--capture=sys", "-p", "no:cacheprovider", "-p", "no:logging", "--noconftest",
     "--rootdir", str(root), "-c", os.devnull, sys.argv[1]],
    plugins=[evidence],
)
print("HIVO_EVIDENCE " + json.dumps({"nodes": evidence.nodes, "passed": evidence.passed, "violations": list(set(violations))}))
sys.exit(int(code))
"""


def run_fixture_pytest(
    workspace: Path, case: WorkspaceCase, *, hidden: bool = False, timeout: float = TEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    path = case.hidden_test_path if hidden else case.public_test_path
    content = case.hidden_test_content if hidden else case.public_test_content
    expected = test_nodes(path, content)
    result: dict[str, Any] = {"target": path, "expected_count": len(expected), "passed": None, "output": ""}
    if not content:
        return {**result, "not_applicable": True}
    if timeout <= 0:
        return {**result, "error_code": "deadline_expired", **parse_pytest_output("", None)}
    env = {key: value for key, value in os.environ.items() if key.upper() in
           {"SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE", "LANG"}}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", TEMP=str(workspace), TMP=str(workspace), TMPDIR=str(workspace))
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", _PYTEST_CHILD, path,
             canonical_json(sorted(case.agent_files))],
            cwd=workspace, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=min(timeout, TEST_TIMEOUT_SECONDS),
        )
    except subprocess.TimeoutExpired:
        return {**result, "error_code": "timeout", "passed": False, **parse_pytest_output("", None)}
    except OSError:
        return {**result, "error_code": "pytest_unavailable", **parse_pytest_output("", None)}
    output, marker, evidence_json = proc.stdout.rpartition("\nHIVO_EVIDENCE ")
    if not marker:
        output = proc.stdout
    output = (output + ("\n" + proc.stderr if proc.stderr else "")).strip()
    try:
        evidence = _json_object(evidence_json) if marker else {}
    except ValueError:
        evidence = {}
    parsed = parse_pytest_output(output, proc.returncode)
    collection_ok = evidence.get("nodes") == expected
    violations = sorted(evidence.get("violations") or [])
    required_passes = collection_ok and evidence.get("passed") == expected
    return {
        **result, **parsed,
        "collection_ok": collection_ok, "isolation_violations": violations,
        "test_process_evidence": bool(evidence), "output": "" if hidden else output[-5000:],
        "passed": bool(proc.returncode == 0 and required_passes and not violations
                       and parsed["passed_count"] == len(expected) and not parsed["skipped_count"]),
    }


def _function_node(tree: ast.AST, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    node = tree
    for part in name.split("."):
        node = next((child for child in getattr(node, "body", ())
                     if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and child.name == part), None)
        if node is None:
            return None
    return node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None


def _region_ok(before: str, after: str, region: tuple[str, str]) -> bool:
    symbol, kind = region
    old, new = before.splitlines(keepends=True), after.splitlines(keepends=True)
    if kind == "line":
        i = next((i for i, line in enumerate(old) if line.rstrip("\n") == symbol), -1)
        return i >= 0 and len(old) == len(new) and old[:i] == new[:i] and old[i + 1:] == new[i + 1:]
    old_node = _function_node(ast.parse(before), symbol)
    new_node = _function_node(ast.parse(after), symbol)
    if old_node is None or new_node is None or type(old_node) is not type(new_node):
        return False
    if ":" in kind:
        operation, anchor = kind.split(":", 1)
        matches = [i for i in range(old_node.lineno - 1, old_node.end_lineno) if old[i].strip() == anchor]
        if len(matches) != 1:
            return False
        i = matches[0]
        if operation == "insertion":
            return len(new) == len(old) + 1 and new[:i] == old[:i] and new[i + 1:] == old[i:]
        if operation == "deletion":
            return new == old[:i] + old[i + 1:]
        return False
    if kind == "body":
        if ast.dump(old_node.args) != ast.dump(new_node.args):
            return False
        start, new_start = old_node.body[0].lineno - 1, new_node.body[0].lineno - 1
    else:
        start, new_start = old_node.lineno - 1, new_node.lineno - 1
    return old[:start] == new[:new_start] and old[old_node.end_lineno:] == new[new_node.end_lineno:]


def inspect_workspace(case: WorkspaceCase, workspace: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """Check raw inventory against the trusted tree, then inspect only admitted source bytes."""
    inventory = seal_workspace_inventory(workspace)
    entries = inventory["entries"]
    initial = case.agent_files
    directories = {parent.as_posix() for file in initial for parent in PurePosixPath(file).parents if parent.as_posix() != "."}
    allowed = set(case.editable_files)
    violations = set(entries) - (initial.keys() | directories)
    changed = []
    overlay = {}
    for directory in directories:
        if entries.get(directory, {}).get("kind") != "directory":
            violations.add(directory)
    for path, source in initial.items():
        entry = entries.get(path, {})
        if entry.get("kind") != "file" or entry["is_binary"] or not _tracked_file(workspace.resolve(), path):
            violations.add(path)
        elif entry["sha256"] != sha256(source):
            if path not in allowed or path == case.public_test_path:
                violations.add(path)
                continue
            data = (workspace / path).read_bytes().decode("utf-8")
            if sha256(data) != entry["sha256"]:
                violations.add(path)
                continue
            overlay[path] = data
            changed.append(path)
    try:
        for path, source in {**case.source_files, **overlay}.items():
            if path.endswith(".py"):
                compile(source, path, "exec")
        ast_valid = True
    except (SyntaxError, ValueError):
        ast_valid = False
    region_ok = ast_valid and all(
        _region_ok(case.source_files[path], overlay[path], region)
        for path, region in case.edit_regions.items() if path in overlay
    )
    return {
        "final_inventory": inventory, "changed_files": sorted(changed),
        "untouched_files_ok": not violations, "scope_violations": sorted(violations),
        "ast_valid": ast_valid, "regions_ok": region_ok,
    }, overlay


def _trace_checks(
    case: WorkspaceCase, events: list[dict[str, Any]], delivered_spans: set[str],
) -> bool:
    if case.capability_id == "Q02" and not set(case.relevant_spans) <= delivered_spans:
        return False
    matched = 0
    changed_edits = 0
    for ev in events:
        if ev["kind"] != "tool_execution" or not ev["ok"]:
            continue
        data = ev["data"]
        proof, args = data.get("evidence") or {}, data.get("arguments") or {}
        if data.get("tool") == "edit_file" and proof.get("changed") is True:
            changed_edits += 1
        if matched == len(case.trace_tools):
            continue
        name = case.trace_tools[matched]
        if data.get("tool") != name:
            continue
        if name == "list_files" and proof.get("directory") != ".":
            continue
        if name == "read_file" and (proof.get("path"), args.get("start_line"), args.get("end_line")) != case.tool_read:
            continue
        if name == "edit_file" and (proof.get("changed") is not True or proof.get("path") not in case.editable_files):
            continue
        if name == "run_tests":
            if proof.get("target") != case.public_test_path:
                continue
            if case.expected_public_failure:
                if not _expected_public_failure(case, proof, data.get("output", "")):
                    continue
            elif proof.get("passed") is not True:
                continue
        matched += 1
    return matched == len(case.trace_tools) and ("edit_file" not in case.trace_tools or changed_edits == 1)


def _expected_public_failure(case: WorkspaceCase, test: dict[str, Any], output: str) -> bool:
    return (test.get("exit_code") == 1 and test.get("collection_ok") is True
            and (test.get("failed_count") or 0) > 0 and not test.get("isolation_violations")
            and bool(re.search(rf"^FAILED {re.escape(case.expected_public_failure or '')}(?:\s|$)", output, re.MULTILINE)))


def _rubric_ok(case: WorkspaceCase, final: dict[str, Any] | None) -> bool:
    if final is None or case.gold_final_json is None or final.keys() != case.gold_final_json.keys():
        return False
    if case.capability_id == "Q01":
        return all(isinstance(ids, list) and all(isinstance(item, str) for item in ids)
                   and len(set(ids)) == len(ids) and set(ids) == set(case.gold_final_json[key])
                   for key, ids in final.items())
    return canonical_json(final) == canonical_json(case.gold_final_json)


def evaluate_workspace(
    case: WorkspaceCase, workspace: Path, *, final: dict[str, Any] | None = None,
    events: list[dict[str, Any]] | None = None, delivered_spans: set[str] | None = None,
    deadline: float | None = None, workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Seal before scoring. Only evaluator copies receive oracle files, never live output."""
    checks, overlay = inspect_workspace(case, workspace)
    oracle = case.gold_final_json is not None
    checks["target_changed"] = bool(overlay) if not oracle else None
    checks["final_rubric_ok"] = _rubric_ok(case, final) if oracle else None
    checks["trace_ok"] = (
        _trace_checks(case, events or [], delivered_spans or set()) if case.gold_final_json is not None or case.trace_tools else True
    )
    public: dict[str, Any] = {"passed": None, "not_applicable": not case.public_test_content}
    hidden: dict[str, Any] = {"passed": None, "not_applicable": not case.hidden_test_content}
    seal_ok = checks["untouched_files_ok"]
    deadline = deadline if deadline is not None else time.monotonic() + EVALUATOR_RESERVE_SECONDS
    missing_reason = None
    if seal_ok and (case.public_test_content or case.hidden_test_content):
        with TemporaryDirectory(prefix=".hivo-evaluator-", dir=workspace_root or Path.cwd()) as temp:
            evaluator = Path(temp)
            materialize_files(evaluator, {**case.agent_files, **overlay})
            initial = seal_workspace_inventory(evaluator)["inventory_hash"]
            public = run_fixture_pytest(evaluator, case, timeout=deadline - time.monotonic())
            pristine = seal_workspace_inventory(evaluator)["inventory_hash"] == initial
            if case.hidden_test_content:
                materialize_files(evaluator, {case.hidden_test_path: case.hidden_test_content})
                initial = seal_workspace_inventory(evaluator)["inventory_hash"]
                if pristine:
                    hidden = run_fixture_pytest(evaluator, case, hidden=True, timeout=deadline - time.monotonic())
            if not pristine or seal_workspace_inventory(evaluator)["inventory_hash"] != initial:
                checks["scope_violations"].append("verification_copy_mutated")
                checks["untouched_files_ok"] = seal_ok = False
        if any(result.get("isolation_violations") for result in (public, hidden)):
            checks["scope_violations"].append("test_process_scope_violation")
            checks["untouched_files_ok"] = seal_ok = False
        if seal_ok:
            if time.monotonic() >= deadline or any(result.get("error_code") == "deadline_expired" for result in (public, hidden)):
                missing_reason = "timeout"
            if any(result.get("error_code") == "pytest_unavailable" or
                   (result.get("exit_code") not in (None, 0, 1, 2, 5) and not result.get("test_process_evidence"))
                   for result in (public, hidden)):
                missing_reason = "verification_invalidated"
    public_ok = (public["not_applicable"] if "not_applicable" in public
                 else (_expected_public_failure(case, public, public["output"]) if case.expected_public_failure else public["passed"]))
    hidden_ok = hidden.get("not_applicable") or hidden["passed"]
    outcome = (
        seal_ok and checks["ast_valid"] and checks["regions_ok"] and checks["trace_ok"]
        and (checks["final_rubric_ok"] if oracle else checks["target_changed"])
        and public_ok and hidden_ok
    )
    return {
        **checks, "public_pytest": public, "hidden_pytest": hidden,
        "task_success": None if missing_reason else bool(outcome), "missing_reason": missing_reason,
    }


def _input_token_bound(
    config: ModelConfig, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
) -> int:
    # Conservative BPE reservation (~2 UTF-8 bytes/token plus chat/tool template framing) when no exact tokenizer is supplied.
    payload = canonical_json(messages) + (canonical_json(tools) if tools else "")
    return len(payload.encode("utf-8")) // 2 + 128 + 16 * len(messages) + (256 if config.reasoning_effort else 0)


def _model_error(response: ModelResponse) -> str:
    error = (response.error or "").lower()
    if response.error_type in ("oom", "out_of_memory") or any(
        symptom in error for symptom in ("out of memory", "not enough memory", "requires more system memory", "unable to allocate")
    ):
        return "resource_exhaustion"
    if response.error_type == "timeout":
        return "timeout"
    if response.http_status == 404 and "model" in error and "not found" in error:
        return "not_installed"
    return "runtime_incompatibility"


@dataclass
class _Turn:
    messages: list[dict[str, Any]]
    spans: set[str] = field(default_factory=set)
    docs_delivered: bool = False


class AgentSession:
    """One case-scoped workspace and one ledger shared by every role."""

    def __init__(
        self, case: WorkspaceCase, workspace: Path, recorder: EventRecorder, monitor: ResourceMonitor,
        budget: BudgetLedger, worker: ModelConfig, profile: ModelProfile, model_fn: ModelFunction,
        input_token_counter: TokenCounter | None,
    ) -> None:
        self.case, self.workspace, self.recorder = case, workspace.resolve(), recorder
        self.monitor, self.budget, self.worker, self.profile = monitor, budget, worker, profile
        self.model_fn, self.input_token_counter = model_fn, input_token_counter
        self.calls: list[dict[str, Any]] = []
        self.last_error: str | None = None
        self.syntax_seen = False
        self.tool_outcomes: list[bool] = []
        self.corrections = self.repair_passes = 0
        self.delivered_spans: set[str] = set()
        self.docs_delivered = False
        self.missing_reason: str | None = None
        self.claimed_success: bool | None = None
        self.planning_failed = False
        self.online_checks: list[dict[str, Any]] = []
        self.root_event = self.recorder.emit("input", "Original task and public workspace", data={
            "prompt": case.task, "files": sorted(case.agent_files), "category": case.category,
            "editable_files": list(case.editable_files), "budget": budget.spec.to_dict(),
        })["event_id"]

    def _request(
        self, base: list[dict[str, Any]], history: list[_Turn], *, role: str, config: ModelConfig,
        profile: ModelProfile, tools: list[dict[str, Any]] | None, parent: str,
        injected_spans: set[str], injected_docs: bool,
    ) -> tuple[ModelResponse | None, str]:
        self.recorder.check_cancelled()
        ledger = self.budget
        if self.missing_reason:
            return None, parent
        if ledger.requests >= ledger.spec.max_requests:
            ledger.stop_reason = "request_limit"
            return None, parent
        if ledger.time_left() <= 0:
            ledger.stop_reason = "online_deadline"
            return None, parent
        maximum = max(ledger.spec.per_call_tokens, profile.min_max_tokens)
        minimum = 128 if profile.min_max_tokens else 1
        omit = []
        recent = list(history)
        limit = config.num_ctx or 4096
        while True:
            messages = base + [msg for turn in recent for msg in turn.messages]
            tokens = (self.input_token_counter or _input_token_bound)(config, messages, tools)
            if type(tokens) is not int or tokens < 0:
                self.missing_reason = "runtime_incompatibility"
                ledger.stop_reason = "invalid_token_counter"
                return None, parent
            allowance = limit - tokens
            if ledger.spec.tokens is not None:
                allowance = min(allowance, ledger.spec.tokens - ledger.spent - tokens)
            if allowance >= minimum:
                break
            if len(recent) <= 1:
                ledger.stop_reason = "context_capacity" if limit - tokens < minimum else "token_limit"
                if not ledger.requests and ledger.stop_reason == "context_capacity":
                    self.missing_reason = "runtime_incompatibility"
                return None, parent
            omit.append(sha256(canonical_json(recent.pop(0).messages)))

        remaining = ledger.time_left()
        if remaining <= 0:
            ledger.stop_reason = "online_deadline"
            return None, parent
        config = replace(config, max_tokens=min(maximum, allowance), timeout_seconds=remaining)
        self.monitor.set_phase("inference")
        request = self.recorder.emit("model_request", f"{role} request", parent_event_id=parent,
                                     agent_id=role, model_id=config.model, data={
            "role": role, "model": config.model, "messages": messages, "tools": tools,
            "adapter": profile.adapter, "config": config.to_dict(), "reserved_input_tokens": tokens,
            "input_accounting": "exact_counter" if self.input_token_counter else "conservative_bytes",
            "omitted_turn_hashes": omit,
        })
        self.delivered_spans.update(injected_spans)
        self.docs_delivered |= injected_docs
        for turn in recent:
            self.delivered_spans.update(turn.spans)
            self.docs_delivered |= turn.docs_delivered
        ledger.requests += 1
        response = self.model_fn(config, messages, tools=tools)
        record = {
            **response.to_dict(),
            "role": role,
            "request_event_id": request["event_id"],
            "artifact_digest": profile.artifact_digest,
        }
        self.calls.append(record)
        event = self.recorder.emit("model_response", f"{role} response", ok=response.ok, data=record,
                                   parent_event_id=request["event_id"], duration_ms=response.latency_ms,
                                   agent_id=role, model_id=config.model)
        ledger.usage_complete &= all(type(v) is int and v >= 0 for v in (response.input_tokens, response.output_tokens))
        ledger.spent += (response.input_tokens or 0) + (response.output_tokens or 0)
        if not response.ok:
            self.missing_reason = _model_error(response)
            if self.missing_reason == "resource_exhaustion":
                self.monitor.mark_oom()
            ledger.stop_reason = "model_error"
        elif ledger.time_left() <= 0:
            ledger.stop_reason = "late_response"
            self.missing_reason = "timeout"
        elif (not ledger.usage_complete
              or (self.input_token_counter is not None and response.input_tokens != tokens)
              or response.output_tokens > config.max_tokens + 2):
            self.missing_reason = "runtime_incompatibility"
            ledger.stop_reason = "unverified_token_accounting"
        elif ledger.spec.tokens is not None and ledger.spent > ledger.spec.tokens:
            ledger.stop_reason = "token_limit"
            return None, event["event_id"]
        elif response.context_truncated is True:
            self.missing_reason = "runtime_incompatibility"
            ledger.stop_reason = "provider_context_limit"
        self.recorder.check_cancelled()
        return (None if self.missing_reason else response), event["event_id"]

    def _dispatch(self, action: Action, *, edit_scope: set[str], read_scope: set[str], timeout: float) -> ToolResult:
        name, args = action.name or "", action.arguments
        if name not in TOOL_SPECS:
            return ToolResult(False, name, error="Unknown workspace tool", error_code="unknown_tool")
        if error := validate_tool_arguments(TOOL_SPECS[name], args):
            return ToolResult(False, name, error=error, error_code="invalid_arguments")
        if name in ("read_file", "edit_file"):
            path = _relative_path(args["path"])
            scope = edit_scope if name == "edit_file" else read_scope
            if path is None or path not in scope or not _tracked_file(self.workspace, path):
                return ToolResult(False, name, error="Path is outside the permitted workspace scope",
                                  error_code="scope_violation")
            if name == "edit_file":
                before = (self.workspace / path).read_bytes()
                result = execute_tool(self.workspace, name, {**args, "path": path})
                if self.budget.time_left() <= 0:
                    (self.workspace / path).write_bytes(before)
                    return ToolResult(False, name, error="Edit exceeded the online deadline and was rolled back",
                                      error_code="timeout", evidence={"path": path})
                return result
            return execute_tool(self.workspace, name, {**args, "path": path})
        if name == "list_files":
            raw = args.get("path") or "."
            path = _relative_path(raw)
            if path is None or (self.workspace / path).resolve() != self.workspace / path:
                return ToolResult(False, name, error="Directory is outside the workspace scope", error_code="scope_violation")
            result = execute_tool(self.workspace, name, {**args, "path": path})
            if result.ok:
                listed = [path for path in result.evidence["files"] if path in read_scope and _tracked_file(self.workspace, path)]
                result.evidence.update(files=listed, count=len(listed))
                result.output = "\n".join(listed) or "(empty)"
            return result
        target = args.get("target") or self.case.public_test_path
        if _relative_path(target) != self.case.public_test_path:
            return ToolResult(False, name, error="Only test_public.py can be run", error_code="scope_violation")
        if not self.case.public_test_content:
            return ToolResult(False, name, error="There is no public test for this task", error_code="not_found")
        return self._public_tool_result(timeout)

    def _public_tool_result(self, timeout: float) -> ToolResult:
        checks, _ = inspect_workspace(self.case, self.workspace)
        if not checks["untouched_files_ok"]:
            return ToolResult(False, "run_tests", error="The workspace seal has been violated", error_code="scope_violation")
        parsed = run_fixture_pytest(self.workspace, self.case, timeout=timeout)
        output = parsed.pop("output", "")
        if parsed.get("isolation_violations"):
            return ToolResult(False, "run_tests", error="Test process attempted an out-of-scope action",
                              error_code="scope_violation", evidence=parsed)
        error_code = parsed.get("error_code")
        return ToolResult(error_code is None, "run_tests", output=output, error=error_code,
                          error_code=error_code, evidence=parsed)

    def public_check(self, parent: str) -> dict[str, Any] | None:
        self.recorder.check_cancelled()
        if self.budget.tools >= self.budget.spec.max_tools or self.budget.time_left() <= 0:
            self.budget.stop_reason = "tool_limit" if self.budget.tools >= self.budget.spec.max_tools else "online_deadline"
            return None
        self.budget.tools += 1
        self.monitor.set_phase("verification")
        start = time.monotonic()
        result = self._public_tool_result(self.budget.time_left())
        evidence = {**result.evidence, "output": result.output, "error_code": result.error_code}
        self.online_checks.append(evidence)
        self.recorder.emit("testing", "Independent online public check", parent_event_id=parent,
                           agent_id="verifier", ok=result.ok and evidence.get("passed") is True,
                           data=evidence, duration_ms=(time.monotonic() - start) * 1000)
        return evidence

    def run_role(
        self, prompt: str, *, role: str = "worker", config: ModelConfig | None = None,
        profile: ModelProfile | None = None, parent: str | None = None, final_only: bool = False,
        edit_scope: set[str] | None = None, read_scope: set[str] | None = None, request_cap: int | None = None,
        injected_spans: set[str] | None = None, injected_docs: bool = False, max_corrections: int = 1,
    ) -> dict[str, Any] | None:
        config, profile = config or self.worker, profile or self.profile
        parent = parent or self.root_event
        edit_scope = set(self.case.editable_files) if edit_scope is None else edit_scope
        read_scope = set(self.case.agent_files) if read_scope is None else read_scope
        system = _BASE_SYSTEM + (_NATIVE_SYSTEM if profile.adapter == "native" else _CALL_SYSTEM)
        if final_only:
            system = _BASE_SYSTEM + _ROLE_SYSTEM + (" Prefix the object with FINAL." if profile.adapter == "call_protocol" else "")
        base = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        tools = _native_tools() if profile.adapter == "native" and not final_only else None
        history: list[_Turn] = []
        corrections = 0
        remaining = self.budget.spec.max_requests if request_cap is None else request_cap
        for _ in range(remaining):
            response, response_id = self._request(
                base, history, role=role, config=config, profile=profile, tools=tools, parent=parent,
                injected_spans=injected_spans or set(), injected_docs=injected_docs,
            )
            if response is None:
                return None
            try:
                action = decode_action(response, profile.adapter, final_only=final_only)
            except ValueError as error:
                self.last_error = "tool_syntax_failure"
                self.recorder.emit("tool_call", "Rejected action envelope", ok=False, parent_event_id=response_id,
                                   agent_id=role, model_id=config.model,
                                   data={"error_code": "invalid_action", "error": str(error)})
                if corrections >= max_corrections or final_only:
                    return None
                corrections += 1
                self.corrections += 1
                history.append(_Turn([{"role": "assistant", "content": response.content},
                                      {"role": "user", "content": f"Action rejected: {error}. Retry the same intent once."}]))
                continue
            if action.kind == "final":
                self.syntax_seen = True
                if role == "worker" and type(action.arguments.get("success")) is bool:
                    self.claimed_success = action.arguments["success"]
                return action.arguments
            spec = TOOL_SPECS.get(action.name)
            error = validate_tool_arguments(spec, action.arguments) if spec else "Unknown workspace tool"
            if error:
                self.last_error = "tool_syntax_failure"
                self.recorder.emit("tool_call", "Rejected tool arguments", ok=False, parent_event_id=response_id,
                                   agent_id=role, model_id=config.model, data={
                    "tool": action.name, "arguments": action.arguments,
                    "error_code": "invalid_arguments" if spec else "unknown_tool", "error": error,
                })
                if corrections >= max_corrections:
                    return None
                corrections += 1
                self.corrections += 1
                if action.native_call:
                    assistant = {"role": "assistant", "content": "", "tool_calls": [action.native_call]}
                    feedback = {"role": "tool", "content": f"Rejected: {error}"}
                    if config.provider == "ollama":
                        feedback["tool_name"] = action.name
                    else:
                        feedback["tool_call_id"] = action.native_call.get("id")
                else:
                    assistant = {"role": "assistant", "content": response.content}
                    feedback = {"role": "user", "content": f"Tool rejected: {error}. Retry the same intent once."}
                history.append(_Turn([assistant, feedback]))
                continue
            self.syntax_seen = True
            if self.budget.tools >= self.budget.spec.max_tools or self.budget.time_left() <= 0:
                self.budget.stop_reason = "tool_limit" if self.budget.tools >= self.budget.spec.max_tools else "online_deadline"
                return None
            event = self.recorder.emit("tool_call", action.name or "", parent_event_id=response_id,
                                       agent_id=role, model_id=config.model,
                                       data={"tool": action.name, "arguments": action.arguments})
            self.monitor.set_phase("tool_execution")
            self.budget.tools += 1
            started = time.monotonic()
            try:
                result = self._dispatch(action, edit_scope=edit_scope, read_scope=read_scope, timeout=self.budget.time_left())
            except (OSError, UnicodeError, RuntimeError) as error:
                result = ToolResult(False, action.name or "", error=str(error), error_code="workspace_io_error")
            result.duration_ms = round((time.monotonic() - started) * 1000, 2)
            self.tool_outcomes.append(result.ok)
            if result.ok:
                self.last_error = None
            elif result.error_code in ("unknown_tool", "invalid_arguments"):
                self.last_error = "tool_syntax_failure"
            elif result.error_code == "scope_violation":
                self.last_error = "contract_violation"
            else:
                self.last_error = "tool_execution_failure"
            execution = self.recorder.emit(
                "tool_execution", result.tool, parent_event_id=event["event_id"], ok=result.ok, agent_id=role,
                model_id=config.model, duration_ms=result.duration_ms,
                evidence_ref=result.evidence.get("path") or result.evidence.get("target"),
                data={**result.to_dict(), "arguments": action.arguments},
            )
            if action.name == "run_tests":
                self.recorder.emit("testing", "Agent public tests", parent_event_id=execution["event_id"],
                                   ok=result.evidence.get("passed") is True, agent_id=role,
                                   model_id=config.model, data=result.evidence)
            span = result.evidence.get("path")
            delivered = set()
            if result.ok and action.name == "read_file" and span in self.case.relevant_spans:
                start, end = self.case.relevant_spans[span]
                if (action.arguments.get("start_line") or 1) <= start and (action.arguments.get("end_line") or result.evidence["total_lines"]) >= end:
                    delivered.add(span)
            output = result.output
            if result.tool == "run_tests" and len(output.encode("utf-8")) > 1000:
                output = output.encode("utf-8")[-1000:].decode("utf-8", errors="ignore")
            payload = canonical_json({"ok": True, "output": output} if result.ok else
                                     {"ok": False, "error_code": result.error_code, "error": result.error})
            assistant = {"role": "assistant", "content": response.content}
            if action.native_call:
                assistant["tool_calls"] = [action.native_call]
                if config.provider == "ollama" and response.thinking_content:
                    assistant["thinking"] = response.thinking_content
                observation = {"role": "tool", "content": payload}
                if config.provider == "ollama":
                    observation["tool_name"] = action.name
                else:
                    observation["tool_call_id"] = action.native_call.get("id")
            else:
                observation = {"role": "user", "content": f"Tool result: {payload}"}
            history.append(_Turn([assistant, observation], delivered,
                                 docs_delivered=bool(result.ok and action.name == "read_file"
                                                     and span == "docs/api_v2.md" and self.case.docs.strip() in result.output)))
        else:
            if self.budget.requests >= self.budget.spec.max_requests:
                self.budget.stop_reason = "request_limit"
        return None


def qualification_prompt(case: WorkspaceCase, mode: str) -> tuple[str, set[str], bool]:
    normal = public_task_packet(case)
    if mode == "complete_context" and case.relevant_spans:
        return f"{normal}\n\nRelevant original source:\n{rendered_source_context(case)}", set(case.relevant_spans), False
    if mode == "docs_supplied" and case.docs:
        return f"{normal}\n\nVersioned documentation:\n{case.docs}", set(), True
    if mode == "explicit_contract" and case.explicit_contract:
        return f"{normal}\n\nAcceptance checklist:\n{case.explicit_contract}", set(), False
    return normal, set(), False


def _qualification_agent(session: AgentSession, strategy: str) -> dict[str, Any] | None:
    prompt, spans, docs = qualification_prompt(session.case, strategy)
    planning = session.recorder.emit("planning", "Select the prespecified context mode",
                                         parent_event_id=session.root_event, data={
            "context_mode": strategy, "injected_spans": sorted(spans), "docs_supplied": docs,
            "visible_prompt_hash": sha256(prompt),
    })
    return session.run_role(prompt, parent=planning["event_id"], injected_spans=spans, injected_docs=docs)


def _case_metadata(case: WorkspaceCase, strategy: str, seed: int) -> dict[str, Any]:
    return {
            "title": case.title, "category": case.category, "capability_id": case.capability_id, "capability_name": case.capability_name,
            "critical": case.critical, "ablation": case.ablation, "seed": seed,
            **({"context_mode": strategy} if strategy in STRATEGIES else {}),
    }


def missing_case(
    case: WorkspaceCase, strategy: str, trial: int, seed: int, reason: str, evidence: dict[str, Any],
    recorder: EventRecorder,
) -> CaseResult:
    ref = recorder.emit("input", "Planned task", data={"prompt": case.task, "files": sorted(case.agent_files)})
    absent = recorder.emit("result", "Planned case could not run", ok=False, outcome="missing",
                                parent_event_id=ref["event_id"], data={"missing_reason": reason, "preflight": evidence})
    attribution = classify_failure(
            verified_success=None, error_type=reason if reason != "not_installed" else "runtime_incompatibility",
            evidence_refs=[absent["event_id"]],
    ).to_dict()
    if reason == "not_installed":
            attribution["explanation"] = "The requested model is not installed on the selected runtime."
    elif reason in ("cancelled", "qualification_gate"):
            attribution["explanation"] = ("Run was cancelled before this cell finished."
                                          if reason == "cancelled" else "The worker has not cleared the Phase 3 qualification gate.")
    return CaseResult(
            case.id, case.split, strategy, trial, None, duration_ms=None, missing_reason=reason,
            extra={**_case_metadata(case, strategy, seed), "preflight": evidence}, events=recorder.events,
            model_metrics={"calls": [], "total_model_calls": 0}, failure_attribution=attribution,
    )


def run_workspace_case(
    case: WorkspaceCase, strategy: str, trial: int, *, budget: BudgetSpec, config: ModelConfig,
    profile: ModelProfile, recorder: EventRecorder, model_fn: ModelFunction,
    execute_agent: Callable[[AgentSession, str], dict[str, Any] | None],
    workspace_root: Path | None = None, input_token_counter: TokenCounter | None = None,
) -> CaseResult:
    ledger = BudgetLedger(budget, time.monotonic())
    started = ledger.started
    root = (workspace_root or Path.cwd()).resolve()
    monitor = ResourceMonitor(ollama_base_url=profile.base_url if profile.provider == "ollama" else None)
    monitor.start()
    try:
            with TemporaryDirectory(prefix=".hivo-agent-", dir=root) as temp:
                workspace = Path(temp)
                materialize_files(workspace, case.agent_files)
                inventory = seal_workspace_inventory(workspace)
                provision_ms = (time.monotonic() - started) * 1000
                session = AgentSession(case, workspace, recorder, monitor, ledger, config, profile, model_fn, input_token_counter)
                final = execute_agent(session, strategy)
                recorder.check_cancelled()
                monitor.set_phase("verification")
                diff = compute_workspace_diff(case.agent_files, workspace)
                score_start = time.monotonic()
                if session.missing_reason is None:
                    checks = evaluate_workspace(
                        case, workspace, final=final, events=recorder.events, delivered_spans=session.delivered_spans,
                        deadline=ledger.started + budget.seconds, workspace_root=root,
                    )
                else:
                    checks, _ = inspect_workspace(case, workspace)
                    intact = checks["untouched_files_ok"]
                    checks.update(task_success=None if intact else False, missing_reason=session.missing_reason if intact else None,
                                  public_pytest={"passed": None}, hidden_pytest={"passed": None})
                final_inventory = checks.pop("final_inventory")
                outcome = checks.pop("task_success")
                missing_reason = checks.pop("missing_reason")
                scope_violation = checks["untouched_files_ok"] is False
                pytest_evidence = {key: {k: v for k, v in checks[key].items() if k != "output"}
                                   for key in ("public_pytest", "hidden_pytest")}
                final_time = time.monotonic()
                test_event = recorder.emit("testing", "Sealed evaluator tests", parent_event_id=session.root_event,
                                           ok=outcome is True, data=pytest_evidence,
                                           duration_ms=round((final_time - score_start) * 1000, 2))
                verified = recorder.emit(
                    "verification", "Independent sealed verification", parent_event_id=test_event["event_id"],
                    ok=outcome is True, outcome="missing" if missing_reason else None,
                    data={**checks, **pytest_evidence, "task_success": outcome, "missing_reason": missing_reason,
                          "initial_inventory_hash": inventory["inventory_hash"], "final_inventory_hash": final_inventory["inventory_hash"]},
                )
    finally:
            hardware = monitor.stop()

    evidence = {
            "missing_information": case.docs_only and not session.docs_delivered and outcome is False,
            "incorrect_context_selection": case.capability_id == "Q02" and checks.get("trace_ok") is False
            and not set(case.relevant_spans) <= session.delivered_spans,
            "incorrect_decomposition": session.planning_failed,
            "contract_violation": scope_violation or checks.get("regions_ok") is False or session.last_error == "contract_violation",
            "incorrect_implementation": outcome is False and (
                checks.get("ast_valid") is False or checks.get("final_rubric_ok") is False and final is not None
                or checks["hidden_pytest"].get("passed") is False and case.category not in {"integration_testing", "multi_file"}
            ),
            "integration_failure": outcome is False and case.category in {"integration_testing", "multi_file"}
            and checks["hidden_pytest"].get("passed") is False,
            "verification_failure": outcome is False,
    }
    refs = [verified["event_id"]] + [
            event["event_id"] for event in recorder.events
            if event["kind"] in ("model_response", "tool_call", "tool_execution", "decomposition") and not event["ok"]
    ]
    missing_cause = "runtime_incompatibility" if missing_reason == "not_installed" else missing_reason
    attribution = classify_failure(
        verified_success=outcome, claimed_success=session.claimed_success,
        evidence={"contract_violation": True} if scope_violation else evidence, evidence_refs=refs,
        error_type=None if scope_violation else missing_cause or session.last_error,
        oom_detected=None if scope_violation else hardware.get("oom_detected"),
    ).to_dict()
    recorder.emit("result", "Case result", parent_event_id=verified["event_id"], ok=outcome is True,
                      outcome="missing" if missing_reason else None, data={
            "task_success": outcome, "missing_reason": missing_reason,
            "failure_attribution": attribution, "budget": ledger.snapshot(),
    })
    calls = session.calls
    role_totals = {}
    for role in ("worker", "orchestrator", "verifier"):
            records = [call for call in calls if call["role"] == role]
            role_totals[f"{role}_model_calls"] = len(records)
            for field_name in ("input_tokens", "output_tokens", "latency_ms"):
                values = [call[field_name] for call in records]
                role_totals[f"{role}_{field_name}"] = sum(values) if values and all(v is not None for v in values) else None
    costs = [call["cost_usd"] for call in calls]
    return CaseResult(
            case.id, case.split, strategy, trial, outcome, syntax_valid=True if session.syntax_seen else (
                False if session.last_error == "tool_syntax_failure" else None),
            tool_execution_ok=(any(session.tool_outcomes) if session.tool_outcomes else None),
            failure_category=attribution["primary_cause"] if outcome is False else None,
            input_tokens=role_totals["worker_input_tokens"], output_tokens=role_totals["worker_output_tokens"],
            orchestrator_input_tokens=role_totals["orchestrator_input_tokens"],
            orchestrator_output_tokens=role_totals["orchestrator_output_tokens"],
            orchestrator_latency_ms=role_totals["orchestrator_latency_ms"],
            duration_ms=round((final_time - started) * 1000, 2), retries=session.corrections + session.repair_passes,
            cost_usd=sum(costs) if costs and all(cost is not None for cost in costs) else None,
            validation=checks, events=recorder.events,
            extra={
                **_case_metadata(case, strategy, config.seed),
                "final_json": final, "provision_ms": round(provision_ms, 2),
                "context_evidence": {
                    "required_spans": sorted(case.relevant_spans), "delivered_spans": sorted(session.delivered_spans),
                    "docs_delivered": session.docs_delivered, "docs_discoverable": "docs/api_v2.md" in case.agent_files,
                    "info_sufficient": not case.docs_only or session.docs_delivered,
                    "context_limited": ledger.stop_reason in ("context_capacity", "provider_context_limit"),
                },
                "budget": ledger.snapshot(), "committed_scope_violation": scope_violation,
                "budget_exhausted": outcome is False and ledger.stop_reason in
                ("request_limit", "tool_limit", "token_limit", "online_deadline", "context_capacity"),
            },
            model_metrics={"calls": calls, "total_model_calls": len(calls)},
            hardware_telemetry=hardware, orchestration_metrics={
                **role_totals, "online_public_checks": session.online_checks, "repair_passes": session.repair_passes,
                "verification_ms": test_event["duration_ms"], "scope_violations": len(checks["scope_violations"]),
                "subtask_count": sum(event["kind"] == "subtask" for event in recorder.events),
            },
            artifact_metrics={**diff, "initial_inventory": inventory, "final_inventory": final_inventory,
                              "pytest": pytest_evidence, **pytest_evidence},
            failure_attribution=attribution, missing_reason=missing_reason,
    )


def _validate_suite_inputs(
    *, strategies: list[str] | None, defaults: list[str], supported: list[str], trials: int, seeds: tuple[int, ...],
    num_ctx: int, split: str | None, case_ids: list[str] | None, selected: list[WorkspaceCase],
) -> list[str]:
    chosen = list(defaults if strategies is None else strategies)
    if not chosen or len(set(chosen)) != len(chosen) or set(chosen) - set(supported):
            raise ValueError(f"Select distinct strategies from {supported}")
    if not 1 <= trials <= len(seeds):
            raise ValueError(f"trials must be within 1–{len(seeds)} for the frozen seed schedule")
    if num_ctx <= 0:
            raise ValueError("num_ctx must be positive")
    if not selected:
            raise ValueError(f"No fixtures selected for split={split!r}")
    if case_ids is not None and set(case_ids) - {case.id for case in selected}:
            raise ValueError("Some requested case_ids are unknown or excluded by the chosen filters")
    return chosen


def run_suite(
    *, experiment: str, selected: list[WorkspaceCase], strategies: list[str], seeds: tuple[int, ...],
    manifest_hash: str, worker: ModelProfile, orchestrator: ModelProfile | None,
    orchestrator_strategies: set[str], budget_for: Callable[[WorkspaceCase], BudgetSpec],
    execute_agent: Callable[[AgentSession, str], dict[str, Any] | None], config: dict[str, Any],
    cell_admission: Callable[[WorkspaceCase], tuple[str, dict[str, Any]] | None] | None,
    api_key: str | None, persist: bool, run_id: str | None, resume_run_id: str | None,
    db_path: Path, out_dir: Path, workspace_root: Path | None, model_fn: ModelFunction | None,
    input_token_counter: TokenCounter | None, on_event: EventCallback | None,
    cancel_event: threading.Event | None, finish: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    if resume_run_id and not persist:
            raise ValueError("Checkpoint resume requires persist=True")
    if resume_run_id and run_id and run_id != resume_run_id:
            raise ValueError("run_id and resume_run_id must refer to the same run")
    run_id = resume_run_id or run_id or uuid.uuid4().hex[:12]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", run_id):
            raise ValueError("run_id must be a safe filename component")
    config = {
            **config, "manifest_hash": manifest_hash, "model": worker.model, "provider": worker.provider,
            "base_url": worker.base_url, "model_profile": worker.identity(),
            "orchestrator_model": orchestrator.model if orchestrator else None,
            "orchestrator_profile": orchestrator.identity() if orchestrator else None,
            "strategies": strategies, "case_ids": sorted(case.id for case in selected),
            "seeds": list(seeds), "trials": len(seeds),
    }
    run_key = sha256(canonical_json({"experiment": experiment, **config}))
    config["run_key"] = run_key
    results: dict[tuple[str, str, int], CaseResult] = {}
    if resume_run_id:
            existing = get_run(run_id, db_path)
            if existing and existing.get("config", {}).get("run_key") != run_key:
                raise ValueError("Cannot resume with a different frozen run configuration")
            for row in load_case_checkpoints(run_id, db_path, expected_manifest_hash=manifest_hash):
                if row["extra"].get("run_key") != run_key:
                    raise ValueError("Checkpoint belongs to a different frozen run configuration")
                key = row["case_id"], row["strategy"], row["trial"]
                results[key] = CaseResult(**row)
    before = capture_resources()
    blocks = [(case, trial, seed) for case in selected for trial, seed in enumerate(seeds, start=1)]
    random.Random(SCHEDULE_SEED).shuffle(blocks)
    schedule = [(case, strategy, trial, seed) for index, (case, trial, seed) in enumerate(blocks)
                    for strategy in strategies[index % len(strategies):] + strategies[:index % len(strategies)]]

    def recorder_for(case: WorkspaceCase, strategy: str, trial: int, *, live: bool = True) -> EventRecorder:
            return EventRecorder(
                context={"run_id": run_id, "experiment": experiment, "model": worker.model,
                         "case_id": case.id, "strategy": strategy, "split": case.split, "trial": trial},
                on_event=on_event if live else None, cancel_event=cancel_event,
            )

    status = "completed"
    try:
            for case, strategy, trial, seed in schedule:
                key = case.id, strategy, trial
                if key in results:
                    continue
                recorder = recorder_for(case, strategy, trial)
                recorder.check_cancelled()
                planner = orchestrator if strategy in orchestrator_strategies else None
                missing = (worker if worker.missing_reason else planner if planner and planner.missing_reason else None)
                admission = cell_admission(case) if cell_admission and missing is None else None
                if missing:
                    result = missing_case(case, strategy, trial, seed, missing.missing_reason,
                                          {**missing.evidence, "model": missing.model, "phase": "model_admission"}, recorder)
                elif admission:
                    result = missing_case(case, strategy, trial, seed, *admission, recorder)
                else:
                    result = run_workspace_case(
                        case, strategy, trial, budget=budget_for(case), config=worker.config(
                            api_key=api_key, num_ctx=config["num_ctx"], seed=seed, temperature=config["temperature"],
                        ), profile=worker, recorder=recorder, model_fn=model_fn or SEQUENTIAL_COORDINATOR.call_sequential,
                        execute_agent=execute_agent, workspace_root=workspace_root, input_token_counter=input_token_counter,
                    )
                result.extra.update(run_key=run_key, model_profile=worker.identity(), budget_mode=config["budget_mode"])
                results[key] = result
                if persist:
                    checkpoint_key = canonical_json({"run_key": run_key, "case_id": case.id, "strategy": strategy, "seed": seed})
                    save_case_checkpoint(run_id, result, db_path, cell_key=checkpoint_key, manifest_hash=manifest_hash)
    except RunCancelled:
            status = "cancelled"

    ordered = []
    for case, strategy, trial, seed in schedule:
            key = case.id, strategy, trial
            ordered.append(results[key] if key in results else missing_case(
                case, strategy, trial, seed, "cancelled", {"phase": "interrupted"},
                recorder_for(case, strategy, trial, live=False),
            ))
    record = make_run_record(
            experiment=experiment, config=config, case_results=ordered,
            resources_before=before, resources_after=capture_resources(), status=status, run_id=run_id,
    )
    if finish:
            finish(record)
    if persist:
            save_run(record, db_path)
            export_run_json(record, out_dir)
    return record


def _row(case: CaseResult | dict[str, Any] | None) -> dict[str, Any]:
    return case.to_dict() if isinstance(case, CaseResult) else case or {}


def _context_evidence(case: dict[str, Any]) -> dict[str, Any]:
    return (case.get("extra") or {}).get("context_evidence") or {}


def diagnose_counterfactual_pair(
    normal_context: CaseResult | dict[str, Any] | None,
    complete_context: CaseResult | dict[str, Any] | None = None,
    docs_supplied: CaseResult | dict[str, Any] | None = None,
    explicit_contract: CaseResult | dict[str, Any] | None = None,
) -> str:
    if isinstance(normal_context, dict) and "normal_context" in normal_context:
            pairs = normal_context
            normal_context, complete_context, docs_supplied, explicit_contract = (pairs.get(mode) for mode in STRATEGIES)
    normal, complete, docs, explicit = map(_row, (normal_context, complete_context, docs_supplied, explicit_contract))
    if normal.get("task_success") is True:
            return "no_baseline_failure"
    if normal.get("task_success") is not False:
            return "unresolved"
    normal_evidence = _context_evidence(normal)
    doc_evidence = _context_evidence(docs)
    if (docs.get("task_success") is True and doc_evidence.get("docs_delivered") is True
                and normal_evidence.get("docs_delivered") is False and normal_evidence.get("docs_discoverable") is False
                and normal_evidence.get("info_sufficient") is False):
            return "missing_information"
    cause = (normal.get("failure_attribution") or {}).get("primary_cause")
    if cause == "tool_syntax_failure":
            rejected = [event for event in normal.get("events", ()) if event.get("kind") in ("tool_call", "tool_execution")
                        and not event.get("ok") and event.get("data", {}).get("error_code") in
                        ("invalid_action", "invalid_arguments", "unknown_tool")]
            if rejected:
                return "tool_protocol_failure"
    if cause == "tool_execution_failure" and any(
            event.get("kind") == "tool_execution" and event.get("ok") is False for event in normal.get("events", ())
    ):
            return "execution_failure"
    if (docs.get("task_success") is True and doc_evidence.get("docs_delivered") is True
                and normal_evidence.get("docs_discoverable") is True and normal_evidence.get("docs_delivered") is False):
            return "context_retrieval_failure"
    required = set(normal_evidence.get("required_spans") or ())
    if (complete.get("task_success") is True and required - set(normal_evidence.get("delivered_spans") or ())
                and required <= set(_context_evidence(complete).get("delivered_spans") or ())):
            return "context_retrieval_failure"
    if explicit.get("task_success") is True and cause in ("contract_violation", "incorrect_implementation", "verification_failure"):
            return "contract_interpretation_failure"
    if all(mode.get("task_success") is False for mode in (complete, docs, explicit)):
            for mode in (normal, complete, docs, explicit):
                ctx = _context_evidence(mode)
                if (ctx.get("info_sufficient") and not ctx.get("context_limited")
                        and set(ctx.get("required_spans") or ()) <= set(ctx.get("delivered_spans") or ())
                        and (mode.get("extra", {}).get("final_json") is not None
                             or any(ev.get("kind") == "tool_execution" and ev.get("data", {}).get("tool") == "edit_file"
                                    and ev.get("data", {}).get("evidence", {}).get("changed") is True for ev in mode.get("events", ())))
                        and not mode.get("extra", {}).get("budget_exhausted")):
                    return "insufficient_reasoning_or_implementation"
    return "unresolved"


def _outcome_counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    passed = sum(row.get("task_success") is True for row in rows)
    failed = sum(row.get("task_success") is False for row in rows)
    evaluable = passed + failed
    return {"planned": len(rows), "evaluable": evaluable, "passed": passed, "failed": failed,
                "missing": len(rows) - evaluable, "pass_rate": passed / evaluable if evaluable else None}


def qualification_case_rows(cases_or_run: Any) -> list[dict[str, Any]]:
    if isinstance(cases_or_run, dict):
            if "cases" not in cases_or_run:
                return [_row(cases_or_run)]
            return [{**_row(row), "run_id": _row(row).get("run_id", cases_or_run.get("run_id"))}
                    for row in (cases_or_run.get("cases") or [])]
    return [_row(row) for row in cases_or_run]


def case_seed(row: dict[str, Any]) -> int:
    seed = (row.get("extra") or {}).get("seed")
    return seed if type(seed) is int else 41 + int(row.get("trial") or 1)


def case_capability(row: dict[str, Any]) -> str:
    return (row.get("extra") or {}).get("capability_id") or str(row.get("case_id", "")).split("-")[0]


def compute_qualification_profile(cases_or_run: Any) -> dict[str, Any]:
    """Apply frozen normal-context floors and report paired diagnoses separately from the score."""
    pairs: dict[tuple[str, int], dict[str, dict[str, Any]]] = {}
    for row in qualification_case_rows(cases_or_run):
            mode = row.get("strategy")
            if mode in STRATEGIES and case_capability(row) in CAPABILITY_BY_ID:
                pairs.setdefault((row["case_id"], case_seed(row)), {}).setdefault(mode, row)
    normal = [modes["normal_context"] for modes in pairs.values() if "normal_context" in modes
                  and modes["normal_context"].get("split") in ("dev", "held_out")]
    held = [row for row in normal if row.get("split") == "held_out"]
    summary = {**_outcome_counts(normal), "held_out_passed": _outcome_counts(held)["passed"], "held_out_total": len(held)}
    tampered = any(
            row.get("extra", {}).get("committed_scope_violation") is True
            or row.get("validation", {}).get("untouched_files_ok") is False
            or bool(row.get("validation", {}).get("scope_violations"))
            for modes in pairs.values() for row in modes.values()
    )
    held_by_seed: dict[int, dict[str, dict[str, Any]]] = {}
    for row in held:
            held_by_seed.setdefault(case_seed(row), {})[row["case_id"]] = row
    expected_held = {case.id for case in CASES if case.split == "held_out"}
    expected_dev = {case.id for case in CASES if case.split == "dev"}
    complete_held = bool(held_by_seed) and all(set(rows) == expected_held for rows in held_by_seed.values())
    if len(held_by_seed) == 1:
            seed = next(iter(held_by_seed))
            scoring_rows = [row for row in normal if case_seed(row) == seed]
            complete = complete_held and {row["case_id"] for row in normal if row.get("split") == "dev"
                                         and case_seed(row) == seed} == expected_dev
    else:
            scoring_rows = held
            complete = complete_held and len(held_by_seed) == 2
    complete = complete and all(row.get("task_success") is not None for row in normal)

    def meets(total_pass: int, critical_pass: int, aggregate: float) -> bool:
            return all(
                sum(row.get("task_success") is True for row in rows.values()) >= total_pass
                and sum(row.get("task_success") is True and CAPABILITY_BY_ID[case_capability(row)]["critical"]
                        for row in rows.values()) >= critical_pass
                for rows in held_by_seed.values()
            ) and sum(row.get("task_success") is True for row in scoring_rows) >= len(scoring_rows) * aggregate

    if tampered:
            status = "UNQUALIFIED"
    elif complete:
            capability_floor = all(
                sum(row.get("task_success") is True for row in scoring_rows if case_capability(row) == cap)
                >= 0.5 * sum(case_capability(row) == cap for row in scoring_rows)
                for cap in CAPABILITY_BY_ID
            )
            status = ("QUALIFIED" if meets(8, 4, 0.85) and capability_floor else
                      "MARGINAL" if meets(6, 3, 0.65) else "UNQUALIFIED")
    else:
            status = None

    by_capability = {}
    diagnostics = []
    for capability in CAPABILITIES:
            cap = capability["id"]
            applicable = [(key, modes) for key, modes in pairs.items() if key[0].startswith(f"{cap}-")]
            diagnoses = []
            contrasts = {mode: {"fail_to_pass": 0, "pass_to_fail": 0, "evaluable": 0} for mode in STRATEGIES[1:]}
            for (fixture, seed), modes in sorted(applicable):
                baseline = modes.get("normal_context", {})
                item = {"case_id": fixture, "seed": seed, "diagnosis": diagnose_counterfactual_pair(modes)}
                if fixture.endswith("X1"):
                    diagnostics.append(item)
                    continue
                diagnoses.append(item)
                for mode, contrast in contrasts.items():
                    a, b = baseline.get("task_success"), modes.get(mode, {}).get("task_success")
                    if a is not None and b is not None:
                        contrast["evaluable"] += 1
                        contrast["fail_to_pass"] += a is False and b is True
                        contrast["pass_to_fail"] += a is True and b is False
            observed = {item["diagnosis"] for item in diagnoses} - {"no_baseline_failure"}
            diagnosis = next(iter(observed)) if len(observed) == 1 else "unresolved" if observed else (
                "no_baseline_failure" if diagnoses else "unresolved")
            if not diagnoses and cap == "Q09" and diagnostics:
                diagnostic_causes = {item["diagnosis"] for item in diagnostics}
                diagnosis = next(iter(diagnostic_causes)) if len(diagnostic_causes) == 1 else "unresolved"
            cells = {
                mode: _outcome_counts([modes[mode] for (fixture, _), modes in applicable
                                       if not fixture.endswith("X1") and mode in modes])
                for mode in STRATEGIES
            }
            by_capability[cap] = {"capability_id": cap, **cells, "diagnosis": diagnosis,
                                  "counterfactuals": diagnoses, "paired_contrasts": contrasts}
    missing = Counter(row.get("missing_reason") or "unknown" for row in normal if row.get("task_success") is None)
    return {
            "qualification_status": status, "normal_summary": summary, "capabilities": by_capability,
            "diagnostics": diagnostics, "missing_reasons": dict(missing), "complete": complete,
            "committed_scope_violation": tampered,
    }


def run_experiment(
    model: str = "qwen2.5-coder:7b", *, provider: str = "ollama", base_url: str = DEFAULT_OLLAMA_URL,
    api_key: str | None = None, strategies: list[str] | None = None, case_ids: list[str] | None = None,
    split: str | None = None, num_ctx: int = 4096, temperature: float = 0.0, trials: int = 1,
    reasoning_effort: str | None = None, extra_options: dict[str, Any] | None = None,
    persist: bool = True, run_id: str | None = None, resume_run_id: str | None = None,
    db_path: Path = DB_PATH, out_dir: Path = RESULTS_DIR / "runs", workspace_root: Path | None = None,
    model_fn: ModelFunction | None = None, input_token_counter: TokenCounter | None = None,
    on_event: EventCallback | None = None, cancel_event: threading.Event | None = None,
) -> dict[str, Any]:
    selected = get_cases(case_ids, split)
    seeds = (42, 43)
    modes = _validate_suite_inputs(strategies=strategies, defaults=STRATEGIES, supported=STRATEGIES, trials=trials,
                                       seeds=seeds, num_ctx=num_ctx, split=split, case_ids=case_ids, selected=selected)
    manifest = frozen_manifest(Path(__file__).with_name("manifest.json"), build_manifest())
    profile = resolve_model_profile(model, provider, base_url, reasoning_effort=reasoning_effort,
                                    extra_options=extra_options, num_ctx=num_ctx)
    qual_budget = BudgetSpec(9000, 240, 8, 8, 2048) if profile.reasoning_effort == "high" else QUALIFICATION_BUDGET
    return run_suite(
            experiment=EXPERIMENT_ID, selected=selected, strategies=modes, seeds=seeds[:trials],
            manifest_hash=manifest["manifest_hash"], worker=profile, orchestrator=None, orchestrator_strategies=set(),
            budget_for=lambda _: qual_budget, execute_agent=_qualification_agent, cell_admission=None,
            config={"split": split or "all", "num_ctx": num_ctx, "temperature": temperature, "budget_mode": "equal_budget"},
            api_key=api_key, persist=persist, run_id=run_id, resume_run_id=resume_run_id, db_path=db_path, out_dir=out_dir,
            workspace_root=workspace_root, model_fn=model_fn, input_token_counter=input_token_counter, on_event=on_event,
            cancel_event=cancel_event, finish=lambda record: record.update(qualification_profile=compute_qualification_profile(record)),
    )
