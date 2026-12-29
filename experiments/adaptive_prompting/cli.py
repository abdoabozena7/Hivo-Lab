"""Reproducible command-line interface for Experiment 7 (`python -m experiments.adaptive_prompting`)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import inspect
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
from typing import Any, Callable, Sequence
import uuid

from core.metrics import DB_PATH, capture_resources, get_run, load_case_checkpoints
from core.models import DEFAULT_OLLAMA_URL, list_ollama_models
from core.observability import query_ollama_ps, redact_secrets
from experiments.qualification.cases import canonical_json, sha256

from .analysis import (
    BOOTSTRAP_SEED,
    build_sanitized_evidence_package,
    normalize_arm_id,
    verify_package_checksums,
)
from .types import (
    BUDGET_DOWNSTREAM_MATCHED,
    EXP7_DB_PATH,
    EXP7_MANIFEST_PATH,
    EXP7_PACKAGE_DIR,
    EXP7_RESULTS_DIR,
    PROFILE_FRONTIER_CODEX,
    PROFILE_LOCAL_OLLAMA,
    PROJECT_ROOT,
    STUDY1_ARMS,
    STUDY1_EXPERIMENT_ID,
    STUDY2_EXPERIMENT_ID,
    SUPPORTED_BUDGET_MODES,
    SUPPORTED_PROFILES,
    prompt_template_hashes,
)

DEFAULT_SEEDS: tuple[int, ...] = (42, 43, 44)
DEFAULT_STUDY2_EFFORTS: tuple[str, ...] = ("low", "medium", "high")
DEFAULT_STUDY2_CAPS: tuple[int, ...] = (1536, 4096, 8192)
DEFAULT_STUDY2_FORMATS: tuple[str, ...] = ("natural_language", "strict_json")
DEFAULT_STUDY2_TIMEOUTS: tuple[int, ...] = (150, 600)


def _split_csv_or_list(raw: Sequence[str] | str | None) -> list[str]:
    if raw is None:
        return []
    items = [raw] if isinstance(raw, str) else list(raw)
    out: list[str] = []
    for part in items:
        for token in str(part).split(","):
            cleaned = token.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(redact_secrets(payload), ensure_ascii=True, indent=2))


def _probe_git_state(repo_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    def run_git(*args: str) -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                ["git", "--no-pager", *args],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                timeout=5.0,
                shell=False,
            )
            return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
        except (OSError, subprocess.SubprocessError) as exc:
            return -1, "", str(exc)

    code_rev, rev, err_rev = run_git("rev-parse", "HEAD")
    _, branch, _ = run_git("rev-parse", "--abbrev-ref", "HEAD")
    code_st, status_out, _ = run_git("status", "--porcelain")
    status_lines = [line for line in status_out.splitlines() if line.strip()]
    return {
        "available": code_rev == 0,
        "head_commit": rev or None,
        "branch": branch or None,
        "dirty": bool(status_lines) if code_st == 0 else None,
        "modified_entry_count": len(status_lines) if code_st == 0 else None,
        "error": err_rev or None,
    }


def _probe_ollama(base_url: str = DEFAULT_OLLAMA_URL) -> dict[str, Any]:
    try:
        models = list_ollama_models(base_url)
        reachable = True
        error = None
    except Exception as exc:
        models = []
        reachable = False
        error = str(exc)

    resident = query_ollama_ps(base_url) if reachable else None
    gpt_oss = next((m for m in models if m.get("name") in {"gpt-oss:20b", "gpt-oss:latest"}), None)
    return {
        "base_url": base_url,
        "reachable": reachable,
        "installed_models": [m.get("name") for m in models if m.get("name")],
        "gpt_oss_20b_installed": gpt_oss is not None,
        "gpt_oss_20b_digest": gpt_oss.get("digest") if isinstance(gpt_oss, dict) else None,
        "resident_models": resident,
        "error": error,
    }


def _probe_codex_cli() -> dict[str, Any]:
    binary = shutil.which("codex") or shutil.which("codex.cmd") or shutil.which("codex.exe")
    version: str | None = None
    version_error: str | None = None
    if binary:
        try:
            proc = subprocess.run(
                [binary, "--version"],
                capture_output=True,
                text=True,
                timeout=5.0,
                shell=False,
            )
            if proc.returncode == 0:
                version = (proc.stdout.strip() or proc.stderr.strip()).splitlines()[0]
            else:
                version_error = (proc.stderr.strip() or proc.stdout.strip())[:200] or f"exit_code={proc.returncode}"
        except (OSError, subprocess.SubprocessError) as exc:
            version_error = str(exc)

    codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
    auth_file = codex_home / "auth.json"
    # Boolean presence check ONLY — never read or print credential payloads.
    auth_file_present = False
    try:
        auth_file_present = auth_file.is_file() and auth_file.stat().st_size > 2
    except OSError:
        auth_file_present = False
    env_key_present = bool(os.environ.get("OPENAI_API_KEY"))

    return {
        "binary_found": binary is not None,
        "binary_path": binary,
        "version": version,
        "auth_present": bool(auth_file_present or env_key_present),
        "auth_sources_present": {
            "codex_auth_json": auth_file_present,
            "openai_api_key_env": env_key_present,
        },
        "error": version_error,
    }


def run_preflight(*, ollama_url: str = DEFAULT_OLLAMA_URL) -> dict[str, Any]:
    """Check Git state, Python venv, local hardware, Ollama models, and Codex CLI readiness."""
    pytest_available = True
    try:
        import pytest as _pytest  # noqa: F401
    except ImportError:
        pytest_available = False

    resources = capture_resources().to_dict()
    try:
        disk = shutil.disk_usage(PROJECT_ROOT)
        disk_info = {
            "free_bytes": disk.free,
            "free_gib": round(disk.free / (1024**3), 2),
            "total_gib": round(disk.total / (1024**3), 2),
        }
    except OSError:
        disk_info = {"free_bytes": None, "free_gib": None, "total_gib": None}

    git_state = _probe_git_state(PROJECT_ROOT)
    ollama_state = _probe_ollama(ollama_url)
    codex_state = _probe_codex_cli()

    return redact_secrets(
        {
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "project_root": str(PROJECT_ROOT),
            "python": {
                "executable": sys.executable,
                "version": sys.version.split()[0],
                "in_virtualenv": sys.prefix != getattr(sys, "base_prefix", sys.prefix),
                "pytest_available": pytest_available,
            },
            "git": git_state,
            "hardware": {
                **resources,
                "disk": disk_info,
            },
            "ollama": ollama_state,
            "codex_cli": codex_state,
            "profiles_ready": {
                PROFILE_LOCAL_OLLAMA: bool(ollama_state["reachable"] and ollama_state["gpt_oss_20b_installed"]),
                PROFILE_FRONTIER_CODEX: bool(codex_state["binary_found"] and codex_state["auth_present"]),
            },
            "isolation_paths": {
                "historical_db_path": str(DB_PATH),
                "historical_db_exists": DB_PATH.exists(),
                "exp7_db_path": str(EXP7_DB_PATH),
                "exp7_package_dir": str(EXP7_PACKAGE_DIR),
            },
        }
    )


def _counterbalanced_schedule(
    case_ids: Sequence[str],
    *,
    repeats: int = 3,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    arms: Sequence[str] = STUDY1_ARMS,
    schedule_seed: int = BOOTSTRAP_SEED,
) -> list[dict[str, Any]]:
    rng = random.Random(schedule_seed)
    cells: list[dict[str, Any]] = []
    for repeat_idx in range(1, repeats + 1):
        seed_val = seeds[repeat_idx - 1] if repeat_idx - 1 < len(seeds) else (41 + repeat_idx)
        for case_id in case_ids:
            arm_order = list(arms)
            rng.shuffle(arm_order)
            for order_pos, arm in enumerate(arm_order):
                cells.append(
                    {
                        "case_id": case_id,
                        "trial": repeat_idx,
                        "seed": seed_val,
                        "arm": arm,
                        "block_order": order_pos,
                    }
                )
    return cells


def build_exp7_manifest(
    *,
    repeats: int = 3,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    schedule_seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Compute deterministic Experiment 7 manifest pinning prompts, fixtures, source hashes, budgets, and schedule."""
    pkg_dir = Path(__file__).resolve().parent
    source_hashes = {
        py_file.name: sha256(py_file.read_text(encoding="utf-8"))
        for py_file in sorted(pkg_dir.glob("*.py"))
    }

    fixture_hashes: dict[str, Any] = {}
    dev_ids = ["AP-D01", "AP-D02", "AP-D03"]
    held_out_ids = [f"AP-H{i:02d}" for i in range(1, 13)]

    try:
        from . import cases as cases_mod  # type: ignore[attr-defined]

        all_cases: list[Any] = []
        for attr in ("ADAPTIVE_CASES", "ALL_CASES", "CASES", "STUDY1_CASES"):
            val = getattr(cases_mod, attr, None)
            if isinstance(val, (list, tuple)):
                all_cases = list(val)
                break
        if not all_cases:
            for attr in ("DEV_CASES", "HELD_OUT_CASES"):
                val = getattr(cases_mod, attr, None)
                if isinstance(val, (list, tuple)):
                    all_cases.extend(val)
        if not all_cases and callable(getattr(cases_mod, "get_cases", None)):
            all_cases = list(cases_mod.get_cases())

        if all_cases:
            dev_ids = [c.id for c in all_cases if getattr(c, "split", None) == "dev"] or dev_ids
            held_out_ids = [c.id for c in all_cases if getattr(c, "split", None) == "held_out"] or held_out_ids
            for case in sorted(all_cases, key=lambda c: c.id):
                fixture_hashes[case.id] = {
                    **case.to_metadata(),
                    "agent_files_sha256": sha256(canonical_json(case.agent_files)),
                    "public_test_sha256": sha256(case.public_test_content),
                    "hidden_test_sha256": sha256(case.hidden_test_content),
                    "gold_files_sha256": sha256(canonical_json(case.gold_files)),
                }
    except Exception:
        fixture_hashes = {}

    payload = {
        "experiment_study1": STUDY1_EXPERIMENT_ID,
        "experiment_study2": STUDY2_EXPERIMENT_ID,
        "version": "1.0",
        "prompt_hashes": prompt_template_hashes(),
        "source_hashes": source_hashes,
        "budgets": {
            PROFILE_LOCAL_OLLAMA: {
                "downstream_matched": {
                    "planner_max_tokens": 2048,
                    "planner_timeout_seconds": 120,
                    "executor_tokens": 16000,
                    "executor_max_requests": 24,
                    "executor_max_tool_calls": 24,
                    "executor_online_seconds": 240,
                    "verification_reserve_seconds": 30,
                    "num_ctx": 16384,
                },
                "total_matched": {
                    "shared_total_tokens": 16000,
                    "shared_max_requests": 24,
                    "shared_max_tool_calls": 24,
                    "shared_online_seconds": 240,
                    "verification_reserve_seconds": 30,
                    "num_ctx": 16384,
                },
            },
            PROFILE_FRONTIER_CODEX: {
                "downstream_matched": {
                    "planner_timeout_seconds": 120,
                    "executor_online_seconds": 240,
                    "verification_reserve_seconds": 30,
                },
                "total_matched": {
                    "supported": False,
                    "missing_reason": "provider_token_cap_unsupported",
                },
            },
            "study2_matrix": {
                "model": "gpt-oss:20b",
                "num_ctx": 16384,
                "efforts": list(DEFAULT_STUDY2_EFFORTS),
                "max_tokens": list(DEFAULT_STUDY2_CAPS),
                "formats": list(DEFAULT_STUDY2_FORMATS),
                "timeouts_seconds": list(DEFAULT_STUDY2_TIMEOUTS),
            },
        },
        "schedule": {
            "schedule_seed": schedule_seed,
            "seeds": list(seeds),
            "repeats": repeats,
            "dev": _counterbalanced_schedule(dev_ids, repeats=1, seeds=seeds[:1], schedule_seed=schedule_seed),
            "held_out": _counterbalanced_schedule(held_out_ids, repeats=repeats, seeds=seeds, schedule_seed=schedule_seed),
        },
        "fixtures": fixture_hashes,
    }
    manifest_hash = sha256(canonical_json(payload))
    return json.loads(canonical_json({**payload, "manifest_hash": manifest_hash}))


def _invoke_with_supported_kwargs(fn: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
    sig = inspect.signature(fn)
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()):
        return fn(**kwargs)
    filtered = {k: v for k, v in kwargs.items() if k in sig.parameters}
    return fn(**filtered)


def _resolve_module_callable(module: Any, names: Sequence[str], label: str) -> Callable[..., Any]:
    for name in names:
        fn = getattr(module, name, None)
        if callable(fn):
            return fn
    raise RuntimeError(f"{label} does not expose any of the expected entrypoints: {', '.join(names)}")


def _cmd_preflight(args: argparse.Namespace) -> int:
    summary = run_preflight(ollama_url=args.ollama_url)
    if args.out is not None:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_json(summary)
    return 0


def _cmd_freeze_manifest(args: argparse.Namespace) -> int:
    seeds = [int(s) for s in _split_csv_or_list(args.seeds)] or list(DEFAULT_SEEDS)
    manifest = build_exp7_manifest(repeats=args.repeats, seeds=seeds, schedule_seed=args.schedule_seed)
    target = Path(args.manifest_path)

    if args.verify:
        if not target.is_file():
            _print_json({"ok": False, "error": "manifest_not_found", "manifest_path": str(target)})
            return 1
        recorded = json.loads(target.read_text(encoding="utf-8"))
        matches = recorded.get("manifest_hash") == manifest["manifest_hash"]
        _print_json(
            {
                "ok": matches,
                "manifest_path": str(target),
                "recorded_manifest_hash": recorded.get("manifest_hash"),
                "computed_manifest_hash": manifest["manifest_hash"],
            }
        )
        return 0 if matches else 1

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _print_json(
        {
            "ok": True,
            "manifest_path": str(target),
            "manifest_hash": manifest["manifest_hash"],
            "fixture_count": len(manifest["fixtures"]),
            "source_files_pinned": sorted(manifest["source_hashes"].keys()),
        }
    )
    return 0


def _cmd_pilot(args: argparse.Namespace) -> int:
    import importlib

    study1_mod = importlib.import_module("experiments.adaptive_prompting.study1")

    arms = [normalize_arm_id(a) for a in _split_csv_or_list(args.arms)] or list(STUDY1_ARMS)
    cases = _split_csv_or_list(args.cases) or None
    fn = _resolve_module_callable(study1_mod, ("run_pilot", "run_study1", "execute_study1"), "experiments.adaptive_prompting.study1")
    result = _invoke_with_supported_kwargs(
        fn,
        {
            "profile": args.profile,
            "execution_profile": args.profile,
            "split": "dev",
            "arms": arms,
            "strategies": arms,
            "case_ids": cases,
            "repeats": args.repeats,
            "budget_mode": args.budget_mode,
            "run_id": args.run_id,
            "db_path": Path(args.db_path),
        },
    )
    _print_json(result if isinstance(result, dict) else {"result": result})
    return 0


def _cmd_study1(args: argparse.Namespace) -> int:
    import importlib

    study1_mod = importlib.import_module("experiments.adaptive_prompting.study1")

    arms = [normalize_arm_id(a) for a in _split_csv_or_list(args.arms)] or list(STUDY1_ARMS)
    cases = _split_csv_or_list(args.cases) or None
    parsed_seeds = tuple(int(s) for s in _split_csv_or_list(args.seeds)) if getattr(args, "seeds", None) else DEFAULT_SEEDS
    fn = _resolve_module_callable(study1_mod, ("run_study1", "execute_study1"), "experiments.adaptive_prompting.study1")
    result = _invoke_with_supported_kwargs(
        fn,
        {
            "profile": args.profile,
            "execution_profile": args.profile,
            "split": args.split,
            "arms": arms,
            "strategies": arms,
            "case_ids": cases,
            "seeds": parsed_seeds,
            "repeats": args.repeats,
            "trial_offset": getattr(args, "trial_offset", 0),
            "budget_mode": args.budget_mode,
            "run_id": args.run_id,
            "db_path": Path(args.db_path),
        },
    )
    _print_json(result if isinstance(result, dict) else {"result": result})
    return 0


def _cmd_study2(args: argparse.Namespace) -> int:
    import importlib

    study2_mod = importlib.import_module("experiments.adaptive_prompting.study2")

    cohorts = _split_csv_or_list(args.cohorts) or None
    cases = _split_csv_or_list(args.cases) or None
    efforts = _split_csv_or_list(args.efforts) or list(DEFAULT_STUDY2_EFFORTS)
    caps = [int(c) for c in _split_csv_or_list(args.caps)] or list(DEFAULT_STUDY2_CAPS)
    formats = _split_csv_or_list(args.formats) or list(DEFAULT_STUDY2_FORMATS)
    timeouts = [int(t) if float(t).is_integer() else float(t) for t in _split_csv_or_list(args.timeouts)]
    # An explicit deadline overrides calibration, so only fall back to the default deadlines without it.
    if not timeouts and not args.run_calibration:
        timeouts = list(DEFAULT_STUDY2_TIMEOUTS)

    kwargs: dict[str, Any] = {
        "cohorts": cohorts,
        "cases": cases,
        "case_ids": cases,
        "efforts": efforts,
        "reasoning_efforts": efforts,
        "caps": caps,
        "max_tokens_list": caps,
        "max_tokens_grid": caps,
        "formats": formats,
        "run_id": args.run_id,
        "export_blinded": args.export_blinded,
        "db_path": Path(args.db_path),
    }
    if timeouts:
        kwargs["timeouts"] = timeouts
    if args.run_calibration:
        kwargs["run_calibration"] = True
    if args.temperature is not None:
        kwargs["temperature"] = args.temperature

    # Prefer the CLI-compatible wrapper: the strict engine signature would silently drop caps/timeouts.
    fn = _resolve_module_callable(
        study2_mod,
        ("run_study2", "run_study2_reasoning", "execute_study2"),
        "experiments.adaptive_prompting.study2",
    )
    result = _invoke_with_supported_kwargs(fn, kwargs)
    _print_json(result if isinstance(result, dict) else {"result": result})
    return 0


def _cmd_resume(args: argparse.Namespace) -> int:
    db_path = Path(args.db_path)
    archived = get_run(args.run_id, db_path=db_path)
    checkpoints = load_case_checkpoints(args.run_id, db_path=db_path)
    if archived is None and not checkpoints and args.study == "auto":
        _print_json(
            {
                "ok": False,
                "error": "run_not_found",
                "run_id": args.run_id,
                "db_path": str(db_path),
            }
        )
        return 1

    target_study = args.study
    if target_study == "auto":
        exp = (archived or {}).get("experiment")
        if exp == STUDY2_EXPERIMENT_ID:
            target_study = "study2"
        elif exp == STUDY1_EXPERIMENT_ID:
            target_study = "study1"
        elif checkpoints and any(
            "study2_cell" in (cp.get("extra") or {}) or "format_kind" in (cp.get("extra") or cp)
            for cp in checkpoints
        ):
            target_study = "study2"
        else:
            target_study = "study1"

    config = dict((archived or {}).get("config") or {})
    if target_study == "study2":
        import importlib

        study2_mod = importlib.import_module("experiments.adaptive_prompting.study2")

        fn = _resolve_module_callable(
            study2_mod,
            ("resume_study2", "run_study2_reasoning", "run_study2", "execute_study2"),
            "experiments.adaptive_prompting.study2",
        )
        s2_kwargs: dict[str, Any] = {
            **config,
            "run_id": args.run_id,
            "resume": True,
            "db_path": db_path,
        }
        result = _invoke_with_supported_kwargs(fn, s2_kwargs)
    else:
        import importlib

        study1_mod = importlib.import_module("experiments.adaptive_prompting.study1")

        fn = _resolve_module_callable(
            study1_mod,
            ("resume_study1", "run_study1", "execute_study1"),
            "experiments.adaptive_prompting.study1",
        )
        cp_extra = (checkpoints[0].get("extra") or {}) if checkpoints else {}
        profile = (
            config.get("model_profile")
            or config.get("execution_profile")
            or config.get("profile")
            or cp_extra.get("model_profile")
            or PROFILE_LOCAL_OLLAMA
        )
        seeds_cfg = config.get("seeds")
        s1_kwargs: dict[str, Any] = {
            **config,
            "profile": profile,
            "execution_profile": profile,
            "seeds": tuple(seeds_cfg) if isinstance(seeds_cfg, list) else (seeds_cfg or DEFAULT_SEEDS),
            "run_id": args.run_id,
            "resume_run_id": args.run_id,
            "resume": True,
            "db_path": db_path,
        }
        result = _invoke_with_supported_kwargs(fn, s1_kwargs)

    _print_json(result if isinstance(result, dict) else {"run_id": args.run_id, "study": target_study, "result": result})
    return 0


def _find_archived_cell(
    run_id: str,
    *,
    case_id: str,
    arm: str,
    seed: int | None,
    trial: int,
    db_path: Path,
) -> dict[str, Any] | None:
    archived = get_run(run_id, db_path=db_path)
    candidates = list((archived or {}).get("cases") or [])
    if not candidates:
        candidates = load_case_checkpoints(run_id, db_path=db_path)
    for row in candidates:
        if not isinstance(row, dict):
            continue
        row_arm = normalize_arm_id(row.get("arm") or row.get("strategy"))
        if row.get("case_id") != case_id or row_arm != arm:
            continue
        extra = row.get("extra") or {}
        row_seed = row.get("seed", extra.get("seed"))
        if seed is not None and row_seed == seed:
            return row
        if row.get("trial") == trial:
            return row
    return None


def _cmd_replay(args: argparse.Namespace) -> int:
    import importlib

    study1_mod = importlib.import_module("experiments.adaptive_prompting.study1")

    arm = normalize_arm_id(args.arm)
    db_path = Path(args.db_path)
    # Ephemeral workspace strictly under PROJECT_ROOT (never /tmp).
    ephemeral_dir = EXP7_RESULTS_DIR / "raw" / "_ephemeral_replay" / f"replay_{uuid.uuid4().hex[:10]}"
    ephemeral_dir.mkdir(parents=True, exist_ok=True)
    try:
        fn = _resolve_module_callable(
            study1_mod,
            ("replay_study1_trial", "replay_trial", "run_single_trial", "run_study1"),
            "experiments.adaptive_prompting.study1",
        )
        replay_out = _invoke_with_supported_kwargs(
            fn,
            {
                "case_id": args.case_id,
                "case_ids": [args.case_id],
                "arm": arm,
                "arms": [arm],
                "strategies": [arm],
                "profile": args.profile,
                "execution_profile": args.profile,
                "seed": args.seed,
                "seeds": (args.seed,) if args.seed is not None else DEFAULT_SEEDS,
                "trial": args.trial,
                "repeats": 1 if args.seed is not None else args.trial,
                "budget_mode": args.budget_mode,
                "persist": False,
                "workspace_root": ephemeral_dir,
                "out_dir": ephemeral_dir / "runs",
                "db_path": ephemeral_dir / "ephemeral.db",
            },
        )
    finally:
        shutil.rmtree(ephemeral_dir, ignore_errors=True)

    replay_dict = replay_out.to_dict() if hasattr(replay_out, "to_dict") else (replay_out if isinstance(replay_out, dict) else {"result": replay_out})
    if isinstance(replay_dict.get("cases"), list) and replay_dict["cases"]:
        chosen_case = replay_dict["cases"][-1]
        replay_verdict = chosen_case.get("task_success") if isinstance(chosen_case, dict) else getattr(chosen_case, "task_success", None)
    else:
        replay_verdict = replay_dict.get("task_success")

    archived_cell = (
        _find_archived_cell(
            args.run_id,
            case_id=args.case_id,
            arm=arm,
            seed=args.seed,
            trial=args.trial,
            db_path=db_path,
        )
        if args.run_id
        else None
    )
    archived_verdict = archived_cell.get("task_success") if archived_cell is not None else None
    verdict_match = (replay_verdict == archived_verdict) if archived_cell is not None else None

    _print_json(
        {
            "persist": False,
            "case_id": args.case_id,
            "arm": arm,
            "profile": args.profile,
            "seed": args.seed,
            "trial": args.trial,
            "budget_mode": args.budget_mode,
            "replay_task_success": replay_verdict,
            "archived_run_id": args.run_id,
            "archived_cell_found": archived_cell is not None if args.run_id else None,
            "archived_task_success": archived_verdict,
            "verdict_match": verdict_match,
            "replay_detail": replay_dict,
        }
    )
    return 0


def _load_optional_blinded_reviews(path: Path | None) -> Any:
    if path is None:
        return None
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


def _cmd_package(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    db_path = Path(args.db_path)
    blinded = _load_optional_blinded_reviews(Path(args.blinded_reviews)) if args.blinded_reviews else None

    package_result = build_sanitized_evidence_package(
        out_dir=out_dir,
        db_path=db_path,
        blinded_reviews=blinded,
        raise_on_violation=args.strict,
    )
    verification = verify_package_checksums(out_dir)
    summary = {
        "ok": verification["ok"],
        "out_dir": str(out_dir),
        "db_path": str(db_path),
        "files_written_count": len(package_result["files_written"]),
        "study1_trials_count": package_result["study1_trials_count"],
        "study2_cells_count": package_result["study2_cells_count"],
        "sanitization_violations_count": len(package_result["sanitization_violations"]),
        "sanitization_violations": package_result["sanitization_violations"],
        "checksum_verification": verification,
    }
    _print_json(summary)
    return 0 if verification["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level Experiment 7 CLI parser without importing sibling run engines."""
    parser = argparse.ArgumentParser(
        prog="python -m experiments.adaptive_prompting",
        description="Experiment 7 -- Adaptive Natural-Language Prompt Generation & Reasoning Diagnostics CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # preflight
    p_pre = subparsers.add_parser("preflight", help="Check Git state, Ollama models & hardware, Codex CLI, and Python venv.")
    p_pre.add_argument("--ollama-url", default=DEFAULT_OLLAMA_URL, help="Local Ollama HTTP base URL.")
    p_pre.add_argument("--out", type=Path, default=None, help="Optional JSON output path.")
    p_pre.set_defaults(handler=_cmd_preflight)

    # freeze-manifest
    p_freeze = subparsers.add_parser("freeze-manifest", help="Write or verify experiments/adaptive_prompting/manifest.json.")
    p_freeze.add_argument("--manifest-path", type=Path, default=EXP7_MANIFEST_PATH, help="Manifest JSON path.")
    p_freeze.add_argument("--verify", action="store_true", help="Verify existing manifest without overwriting.")
    p_freeze.add_argument("--repeats", type=int, default=3, help="Held-out target repeats per task and arm.")
    p_freeze.add_argument("--seeds", default="42,43,44", help="Comma-separated target seeds.")
    p_freeze.add_argument("--schedule-seed", type=int, default=BOOTSTRAP_SEED, help="Counterbalancing PRNG seed.")
    p_freeze.set_defaults(handler=_cmd_freeze_manifest)

    # pilot
    p_pilot = subparsers.add_parser("pilot", help="Run Study 1 development pilot (split='dev').")
    p_pilot.add_argument("--profile", choices=SUPPORTED_PROFILES, default=PROFILE_LOCAL_OLLAMA, help="Execution profile.")
    p_pilot.add_argument("--arms", nargs="*", default=list(STUDY1_ARMS), help="Arms to execute (comma-separated or space-separated).")
    p_pilot.add_argument("--cases", nargs="*", default=None, help="Optional dev case filter.")
    p_pilot.add_argument("--repeats", type=int, default=1, help="Pilot repeats per task.")
    p_pilot.add_argument("--budget-mode", choices=SUPPORTED_BUDGET_MODES, default=BUDGET_DOWNSTREAM_MATCHED, help="Budget design.")
    p_pilot.add_argument("--run-id", default=None, help="Optional explicit run ID.")
    p_pilot.add_argument("--db-path", type=Path, default=EXP7_DB_PATH, help="Experiment 7 SQLite DB path.")
    p_pilot.set_defaults(handler=_cmd_pilot)

    # study1
    p_s1 = subparsers.add_parser("study1", help="Run Study 1 multi-arm adaptive prompting evaluation.")
    p_s1.add_argument("--profile", choices=SUPPORTED_PROFILES, default=PROFILE_LOCAL_OLLAMA, help="Execution profile.")
    p_s1.add_argument("--split", choices=("dev", "held_out", "all"), default="held_out", help="Dataset split.")
    p_s1.add_argument("--arms", nargs="*", default=list(STUDY1_ARMS), help="Arms to execute (comma-separated or space-separated).")
    p_s1.add_argument("--cases", nargs="*", default=None, help="Optional case IDs filter.")
    p_s1.add_argument("--seeds", default=None, help="Optional comma-separated seeds for local profile (e.g. 42,43).")
    p_s1.add_argument("--repeats", type=int, default=3, help="Repeats per task and arm.")
    p_s1.add_argument("--trial-offset", type=int, default=0, help="0-based trial index offset for supplementary repeat cohorts.")
    p_s1.add_argument("--budget-mode", choices=SUPPORTED_BUDGET_MODES, default=BUDGET_DOWNSTREAM_MATCHED, help="Budget design.")
    p_s1.add_argument("--run-id", default=None, help="Optional explicit run ID.")
    p_s1.add_argument("--db-path", type=Path, default=EXP7_DB_PATH, help="Experiment 7 SQLite DB path.")
    p_s1.set_defaults(handler=_cmd_study1)

    # study2
    p_s2 = subparsers.add_parser("study2", help="Run Study 2 reasoning effort, format, cap, and timeout diagnostics.")
    p_s2.add_argument("--cohorts", nargs="*", default=None, help="Study 2 diagnostic cohorts.")
    p_s2.add_argument("--cases", nargs="*", default=None, help="Development case IDs.")
    p_s2.add_argument("--efforts", nargs="*", default=list(DEFAULT_STUDY2_EFFORTS), help="Reasoning efforts (low, medium, high).")
    p_s2.add_argument("--caps", nargs="*", default=[str(c) for c in DEFAULT_STUDY2_CAPS], help="Generation caps (1536, 4096, 8192).")
    p_s2.add_argument("--formats", nargs="*", default=list(DEFAULT_STUDY2_FORMATS), help="Output formats (natural_language, strict_json).")
    p_s2.add_argument(
        "--timeouts",
        nargs="*",
        default=None,
        help="Call timeouts in seconds; the largest value above 150 s sets the generous sweep deadline (default: 150 600).",
    )
    p_s2.add_argument(
        "--run-calibration",
        action="store_true",
        help="Measure num_ctx placement/throughput first and derive the generous deadline unless --timeouts is given.",
    )
    p_s2.add_argument("--temperature", type=float, default=None, help="Sampling temperature override (default: 0.0).")
    p_s2.add_argument("--run-id", default=None, help="Optional explicit run ID.")
    p_s2.add_argument(
        "--export-blinded",
        nargs="?",
        const=True,
        default=False,
        help="Export anonymized visible outputs for blinded reviewer scoring (flag or output file path).",
    )
    p_s2.add_argument("--db-path", type=Path, default=EXP7_DB_PATH, help="Experiment 7 SQLite DB path.")
    p_s2.set_defaults(handler=_cmd_study2)

    # resume
    p_res = subparsers.add_parser("resume", help="Resume an interrupted Study 1 or Study 2 run by --run-id.")
    p_res.add_argument("--run-id", required=True, help="Interrupted run ID to resume.")
    p_res.add_argument("--study", choices=("auto", "study1", "study2"), default="auto", help="Target study override.")
    p_res.add_argument("--db-path", type=Path, default=EXP7_DB_PATH, help="Experiment 7 SQLite DB path.")
    p_res.set_defaults(handler=_cmd_resume)

    # replay
    p_rep = subparsers.add_parser("replay", help="Replay a single trial in an ephemeral workspace (persist=False) and compare verdict.")
    p_rep.add_argument("--case-id", "--case", dest="case_id", required=True, help="Task case ID to replay.")
    p_rep.add_argument("--arm", required=True, help="Arm ID (e.g. arm_c_task_only).")
    p_rep.add_argument("--profile", choices=SUPPORTED_PROFILES, default=PROFILE_LOCAL_OLLAMA, help="Execution profile.")
    p_rep.add_argument("--seed", type=int, default=None, help="Optional deterministic seed.")
    p_rep.add_argument("--trial", type=int, default=1, help="Trial number (default: 1).")
    p_rep.add_argument("--budget-mode", choices=SUPPORTED_BUDGET_MODES, default=BUDGET_DOWNSTREAM_MATCHED, help="Budget design.")
    p_rep.add_argument("--run-id", default=None, help="Archived run ID to compare independent verdict against.")
    p_rep.add_argument("--db-path", type=Path, default=EXP7_DB_PATH, help="Experiment 7 SQLite DB path.")
    p_rep.set_defaults(handler=_cmd_replay)

    # package
    p_pkg = subparsers.add_parser("package", help="Analyze runs, build sanitized evidence package, and verify SHA256SUMS.txt.")
    p_pkg.add_argument("--db-path", type=Path, default=EXP7_DB_PATH, help="Experiment 7 SQLite DB path.")
    p_pkg.add_argument("--out-dir", type=Path, default=EXP7_PACKAGE_DIR, help="Output package directory.")
    p_pkg.add_argument("--blinded-reviews", type=Path, default=None, help="Optional blinded reviewer JSON/JSONL file.")
    p_pkg.add_argument("--strict", action="store_true", help="Fail if any raw record required sanitization scrubbing.")
    p_pkg.set_defaults(handler=_cmd_package)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.handler(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
