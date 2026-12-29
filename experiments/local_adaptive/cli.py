"""Command line for Experiment 8 (local-only): preflight, Track A probes, end-to-end runs, replay and resume.

Usage: `python -m experiments.local_adaptive <command> [options]` from the repository root.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .types import DB_PATH, DEFAULT_OLLAMA_URL, PROJECT_ROOT, RAW_DIR, SANDBOX_ROOT, assert_local_url

DEFAULT_PLANNER_MODEL = "gpt-oss:20b"
DEFAULT_WORKER_MODEL = "qwen2.5-coder:7b"


def _print(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _opt_float(text: str | None) -> float | None:
    return None if text in (None, "", "default") else float(text)


def _opt_int(text: str | None) -> int | None:
    return None if text in (None, "", "default") else int(text)


def _think(text: str | None) -> str | bool | None:
    if text is None or text.lower() in ("", "none", "na"):
        return None
    if text.lower() in ("true", "on"):
        return True
    if text.lower() in ("false", "off"):
        return False
    return text.lower()


def _require_test_runner() -> dict[str, str]:
    """Fail before any model is loaded when workspace tests cannot run (a host tooling problem)."""
    from .workspace import TestRunnerUnavailable, check_test_runner

    try:
        return check_test_runner()
    except TestRunnerUnavailable as exc:
        raise SystemExit(f"Test runner unavailable, refusing to start: {exc}") from exc


def cmd_preflight(args: argparse.Namespace) -> int:
    from .residency import installed_digests, list_resident
    from .transport import available_ram_mb, gpu_memory_used_mib, ollama_get, ollama_post
    from .workspace import TestRunnerUnavailable, check_test_runner

    base = assert_local_url(args.base_url)
    git = lambda *a: subprocess.run(["git", *a], cwd=PROJECT_ROOT, capture_output=True, text=True).stdout.strip()  # noqa: E731
    models = {}
    for name, digest in sorted(installed_digests(base).items()):
        try:
            show = ollama_post(base, "show", {"model": name}, timeout_s=60)
        except Exception as exc:  # noqa: BLE001
            show = {"error": str(exc)}
        models[name] = {
            "digest": digest,
            "capabilities": show.get("capabilities"),
            "parameters": (show.get("parameters") or "").splitlines(),
            "context_length": next((v for k, v in (show.get("model_info") or {}).items() if k.endswith("context_length")), None),
        }
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        test_runner: dict[str, Any] = check_test_runner()
    except TestRunnerUnavailable as exc:
        test_runner = {"error": str(exc)}
    data = {
        "git_head": git("rev-parse", "HEAD"),
        "git_dirty_entries": len([line for line in git("status", "--short").splitlines() if line.strip()]),
        "ollama_version": ollama_get(base, "version").get("version"),
        "models": models,
        "resident": list_resident(base),
        "ram_available_mb": available_ram_mb(),
        "gpu_used_mib": gpu_memory_used_mib(),
        "sandbox_root": str(SANDBOX_ROOT),
        "sandbox_outside_checkout": PROJECT_ROOT.resolve() not in SANDBOX_ROOT.resolve().parents,
        "db_path": str(DB_PATH),
        "raw_dir": str(RAW_DIR),
        "test_runner": test_runner,
    }
    _print(data)
    return 0 if "error" not in test_runner else 1


def _planner_cfg_from_args(args: argparse.Namespace, *, label: str = "") -> Any:
    from .track_a import planner_config

    placement: dict[str, Any] = {}
    if args.planner_num_gpu is not None:
        placement["num_gpu"] = args.planner_num_gpu
    if args.planner_mmap is not None:
        placement["use_mmap"] = args.planner_mmap == "on"
    return planner_config(
        model=args.planner_model,
        think=args.effort,
        num_ctx=args.num_ctx,
        num_predict=args.num_predict,
        temperature=_opt_float(args.temperature),
        top_p=_opt_float(args.top_p),
        top_k=_opt_int(args.top_k),
        min_p=_opt_float(args.min_p),
        repeat_penalty=_opt_float(args.repeat_penalty),
        seed=_opt_int(args.seed),
        placement=placement,
        stall_timeout_s=args.stall_timeout,
        hard_ceiling_s=getattr(args, "planner_hard_ceiling", None),
        label=label,
    )


def _check_writer_cfg_from_args(args: argparse.Namespace) -> Any:
    """Check writer: the planner's model, context and placement (no reload) at its own effort and output budget."""
    from dataclasses import replace

    from .types import ROLE_CHECK_WRITER

    effort = getattr(args, "check_writer_effort", "off")
    if effort == "off":
        return None
    return replace(_planner_cfg_from_args(args), role=ROLE_CHECK_WRITER, think=effort,
                   num_predict=args.check_writer_predict, label=f"check_writer_{effort}")


def _decider_cfg_from_args(args: argparse.Namespace) -> Any:
    """Decider: the planner's model, context and placement (no reload before a replan) at its own effort, T 0."""
    from dataclasses import replace

    from .types import ROLE_DECIDER, SamplingConfig

    effort = getattr(args, "decider_effort", "off")
    if effort == "off":
        return None
    return replace(_planner_cfg_from_args(args), role=ROLE_DECIDER, think=effort, num_predict=2048,
                   sampling=SamplingConfig(temperature=0.0, seed=42), label=f"decider_{effort}")


def _resolve_request(task: str | None, request_file: str | None) -> tuple[str, str]:
    if request_file:
        return Path(request_file).stem, Path(request_file).read_text(encoding="utf-8")
    if task is None:
        raise SystemExit("Provide --task or --request-file")
    if task.startswith("AP-"):
        from .track_a import ap_task_request

        return task, ap_task_request(task)
    from .check_bench import BENCH_TASKS
    from .fixtures_dev import get_dev_fixture

    if task not in BENCH_TASKS:  # probes are development tools: confirmation tasks are refused
        raise SystemExit(f"Track A probes only accept development tasks {BENCH_TASKS}, not {task!r}")
    return task, (get_dev_fixture(task) if task.startswith("DEV-") else get_task(task)).request


def cmd_track_a(args: argparse.Namespace) -> int:
    from .track_a import planner_v1_messages, positive_control_config, positive_control_messages, qualify_placement, run_probe

    if args.track_a_command == "positive-control":
        overrides: dict[str, Any] = {}
        cfg = positive_control_config()
        if args.top_p is not None or args.seed is not None:
            from dataclasses import replace

            sampling = replace(cfg.sampling, top_p=_opt_float(args.top_p) if args.top_p is not None else cfg.sampling.top_p,
                               seed=_opt_int(args.seed) if args.seed is not None else cfg.sampling.seed)
            overrides["sampling"] = sampling
            cfg = replace(cfg, **overrides)
        run_probe(args.label, cfg, positive_control_messages(), note="positive-control replay via Exp 8 transport")
        return 0
    cfg = _planner_cfg_from_args(args, label=args.label)
    if args.track_a_command == "qualify":
        qualify_placement(cfg, label=args.label)
        return 0
    task_id, request = _resolve_request(args.task, args.request_file)
    messages = planner_v1_messages(request, args.prompt_version)
    run_probe(args.label, cfg, messages, note=f"task={task_id} prompt={args.prompt_version}")
    return 0


def _add_planner_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--planner-model", default=DEFAULT_PLANNER_MODEL)
    p.add_argument("--effort", default="high", help="gpt-oss reasoning effort: low | medium | high")
    p.add_argument("--num-ctx", type=int, default=32768)
    p.add_argument("--num-predict", type=int, default=16384)
    p.add_argument("--temperature", default="1.0", help="number or 'default' (omit; Modelfile default applies)")
    p.add_argument("--top-p", default=None)
    p.add_argument("--top-k", default=None)
    p.add_argument("--min-p", default=None)
    p.add_argument("--repeat-penalty", default=None)
    p.add_argument("--seed", default="42", help="number or 'default'")
    p.add_argument("--planner-num-gpu", type=int, default=10)
    p.add_argument("--planner-mmap", choices=("on", "off"), default="on")
    p.add_argument("--stall-timeout", type=float, default=900.0)
    p.add_argument("--planner-hard-ceiling", type=float, default=None,
                   help="absolute wall-clock limit per planner-model call in seconds (default: the transport's "
                        "ceiling, the output budget at 2 tokens/s plus the stall timeout)")
    p.add_argument("--planner-resamples", type=int, default=0,
                   help="re-send a plan or replan call that stopped at its output budget or returned no visible "
                        "answer, with the seed moved by 1000 per attempt, up to this many times (0: keep the first)")


def _add_worker_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--worker", default=DEFAULT_WORKER_MODEL, help="local worker model tag")
    p.add_argument("--worker-think", default=None, help="only for models with a native thinking control (true/false)")
    p.add_argument("--worker-num-ctx", type=int, default=16384)
    p.add_argument("--worker-num-predict", type=int, default=4096)
    p.add_argument("--worker-temperature", default="0.2")
    p.add_argument("--worker-top-p", default="0.9")
    p.add_argument("--worker-seed", default=None)
    p.add_argument("--worker-num-gpu", type=int, default=None, help="default: Ollama auto placement")
    p.add_argument("--worker-mmap", choices=("on", "off"), default="off",
                   help="memory-map the worker's weights, so they are not committed a second time in RAM")
    p.add_argument("--fresh-worker-sessions", choices=("on", "off"), default="off",
                   help="reload the worker's model before each session to empty the server's prompt cache")
    p.add_argument("--worker-stall-timeout", type=float, default=300.0)
    p.add_argument("--worker-hard-ceiling", type=float, default=None,
                   help="absolute wall-clock limit per worker call in seconds (default: the transport's ceiling, "
                        "the reply limit at 2 tokens/s plus the stall timeout; a slow host can exceed it)")
    p.add_argument("--max-turns", type=int, default=30)
    p.add_argument("--max-attempts", type=int, default=2)
    p.add_argument("--worker-prompt", default="w3")
    p.add_argument("--feedback", default="f2", help="worker test-feedback format: f1 | f2 | f3 | f4 | f5")
    p.add_argument("--stagnation-limit", type=int, default=3, help="0 disables the stagnation guard")
    p.add_argument("--stagnation-revisits", choices=("on", "off"), default="off",
                   help="count a WRITE that restores an earlier version of the file as no progress (oscillation)")
    p.add_argument("--stagnation-outcome-revisits", choices=("on", "off"), default="off",
                   help="count a test run whose outcome was already seen in the session as no progress")
    p.add_argument("--escalate-temperature", default="off",
                   help="worker temperature while a session makes no progress (needs the stagnation guard); "
                        "retries start at it; 'off' keeps the configured sampling")
    p.add_argument("--escalate-after", type=int, default=2,
                   help="consecutive no-progress turns before the escalation temperature applies")
    p.add_argument("--escalate-top-p", default="off",
                   help="top_p while escalated (the runtime applies top-p before temperature); 'off' keeps top_p")
    p.add_argument("--done-check", choices=("on", "off", "scoped", "public", "given"), default="on",
                   help="on: refuse the first DONE once while tests fail; scoped: refuse while failing tests use "
                        "the worker's own files; public: like scoped, but only given tests count, because a test "
                        "written during the run can be wrong")
    p.add_argument("--spec-review", choices=("off", "on", "s1", "s2", "t1"), default="off",
                   help="at the first accepted DONE, quote request paragraphs about the worker's code once "
                        "(s1: paragraphs mentioning it; s2: paragraphs defining it; on = s1; t1: a worker that wrote "
                        "code but no test file must write one from its brief and the request first)")
    p.add_argument("--scope-policy", choices=("none", "plan_owns", "plan_owns_shared"), default="plan_owns",
                   help="plan_owns: each assignment may change the existing files its brief owns; plan_owns_shared: "
                        "also the existing files no assignment owns")
    p.add_argument("--plan-checks", choices=("on", "off"), default="off",
                   help="save the planner's pytest blocks as protected test files and gate integration on them")
    p.add_argument("--team-tests", choices=("on", "off"), default="off",
                   help="integration also runs the test files workers created and requires them to pass")
    p.add_argument("--decider-effort", choices=("off", "low", "medium", "high"), default="off",
                   help="judge failing team tests with the planner model at this effort: a test judged wrong leaves the "
                        "gate, a confirmed bug goes straight to a worker (needs --team-tests on)")
    p.add_argument("--max-decision-fixes", type=int, default=2,
                   help="worker rounds for confirmed bugs before a planner replan is used")
    p.add_argument("--request-tests", choices=("off", "q1", "q2"), default="off",
                   help="before the gate opens, let the decider's model write tests from the request alone; a difference "
                        "the blind decider confirms goes to a worker (needs --decider-effort)")
    p.add_argument("--replan-on", choices=("any", "given"), default="any",
                   help="given: only failing given tests can lead to a planner replan; other findings go to a worker once")
    p.add_argument("--retry-unfinished", choices=("on", "off"), default="off",
                   help="with --done-check given: next attempt for a worker that finishes while a given test that uses "
                        "only its files still fails")
    p.add_argument("--diagnose", choices=("on", "off"), default="off",
                   help="when given tests fail, let the decider's model name the faulty lines in words for the fix worker "
                        "and the replanner (needs --decider-effort)")
    p.add_argument("--stop-on-repeat", choices=("on", "off"), default="off",
                   help="end a worker session at the first reply that only re-sends code it already sent")
    p.add_argument("--public-fixes", type=int, default=0,
                   help="at most this many rounds after each plan send failing given tests to one worker before a planner "
                        "replan; after the first, only while the previous one made more of them pass")
    p.add_argument("--undo-regressions", choices=("on", "off"), default="off",
                   help="restore the files of a worker session after which fewer public tests pass than before it")
    p.add_argument("--check-writer-effort", choices=("off", "low", "medium", "high"), default="off",
                   help="write each code-changing assignment's checks with one extra call to the planner model at "
                        "this reasoning effort (implies --plan-checks on)")
    p.add_argument("--check-writer-predict", type=int, default=8192)
    p.add_argument("--check-writer-version", default="k2", help="check writer prompt version: k1 | k2")
    p.add_argument("--output-budget", choices=("fixed", "fit"), default="fixed",
                   help="fit: cap each planner-model call's output budget at the context left after its prompt")
    p.add_argument("--runtime-retries", type=int, default=0,
                   help="re-send a model call after a transient runtime failure (out of memory, crashed runner)")
    p.add_argument("--runtime-retry-wait", type=float, default=30.0, help="seconds to wait before such a retry")


def _worker_cfg_from_args(args: argparse.Namespace) -> Any:
    from .roles import worker_config

    placement: dict[str, Any] = {"num_gpu": args.worker_num_gpu} if args.worker_num_gpu is not None else {}
    if getattr(args, "worker_mmap", "off") == "on":
        placement["use_mmap"] = True
    return worker_config(model=args.worker, think=_think(args.worker_think), num_ctx=args.worker_num_ctx,
                         num_predict=args.worker_num_predict, temperature=_opt_float(args.worker_temperature),
                         top_p=_opt_float(args.worker_top_p), seed=_opt_int(args.worker_seed), placement=placement,
                         stall_timeout_s=args.worker_stall_timeout,
                         hard_ceiling_s=getattr(args, "worker_hard_ceiling", None))


def _settings_from_args(args: argparse.Namespace, arm: str) -> Any:
    from .orchestrator import RunSettings
    from .worker import WorkerSettings

    return RunSettings(arm=arm, prompt_version=getattr(args, "prompt_version", "v2"),
                       replan_version=getattr(args, "replan_version", "r2"),
                       max_replans=args.max_replans, generic_repair_rounds=args.max_replans,
                       max_attempts_per_assignment=args.max_attempts,
                       forced_min_workers=getattr(args, "forced_min_workers", None),
                       scope_policy=args.scope_policy, replay_dispatch=getattr(args, "dispatch", "host"),
                       plan_checks=args.plan_checks == "on" or getattr(args, "check_writer_effort", "off") != "off",
                       check_writer_version=getattr(args, "check_writer_version", "k2"),
                       team_tests=getattr(args, "team_tests", "off") == "on",
                       output_budget=getattr(args, "output_budget", "fixed"),
                       runtime_retries=getattr(args, "runtime_retries", 0),
                       runtime_retry_wait_s=getattr(args, "runtime_retry_wait", 30.0),
                       planner_resamples=getattr(args, "planner_resamples", 0),
                       undo_regressions=getattr(args, "undo_regressions", "off") == "on",
                       max_decision_fixes=getattr(args, "max_decision_fixes", 2),
                       request_tests=getattr(args, "request_tests", "off"),
                       replan_on=getattr(args, "replan_on", "any"),
                       retry_unfinished=getattr(args, "retry_unfinished", "off") == "on",
                       public_fixes=getattr(args, "public_fixes", 0),
                       diagnose=getattr(args, "diagnose", "off") == "on",
                       fresh_worker_sessions=getattr(args, "fresh_worker_sessions", "off") == "on",
                       worker=WorkerSettings(max_turns=args.max_turns, system_prompt_version=args.worker_prompt,
                                             feedback_version=args.feedback, stagnation_limit=args.stagnation_limit,
                                             stagnation_revisits=args.stagnation_revisits == "on",
                                             stagnation_outcome_revisits=args.stagnation_outcome_revisits == "on",
                                             stop_on_repeat=getattr(args, "stop_on_repeat", "off") == "on",
                                             done_check=args.done_check != "off",
                                             done_check_mode=args.done_check if args.done_check in ("scoped", "public", "given") else "once",
                                             spec_review={"on": "s1"}.get(args.spec_review, args.spec_review),
                                             escalation_temperature=(None if args.escalate_temperature == "off"
                                                                     else float(args.escalate_temperature)),
                                             escalation_after=args.escalate_after,
                                             escalation_top_p=(None if args.escalate_top_p == "off"
                                                               else float(args.escalate_top_p))))


def _settings_from_dict(data: dict[str, Any]) -> Any:
    from .orchestrator import RunSettings
    from .worker import WorkerSettings

    worker = data.get("worker")
    return RunSettings(**{k: v for k, v in data.items() if k != "worker"},
                       worker=WorkerSettings(**worker) if worker else None)


def get_task(task_id: str) -> Any:
    from .fixtures_dev import DEV_FIXTURE_IDS, get_dev_fixture

    if task_id in DEV_FIXTURE_IDS:
        return get_dev_fixture(task_id)
    if task_id.startswith("HO2-"):  # second sealed held-out set (authored independently, never read by the researcher)
        try:
            from .fixtures_heldout2 import get_heldout2_fixture  # type: ignore[import-not-found]
        except ImportError as exc:
            raise SystemExit(f"Unknown task {task_id!r}") from exc
        return get_heldout2_fixture(task_id)
    if task_id.startswith("HO3-"):  # third sealed held-out set (authored independently, never read by the researcher)
        try:
            from .fixtures_heldout3 import get_heldout3_fixture  # type: ignore[import-not-found]
        except ImportError as exc:
            raise SystemExit(f"Unknown task {task_id!r}") from exc
        return get_heldout3_fixture(task_id)
    if task_id.startswith("HO4-"):  # fourth sealed held-out set (authored independently, never read by the researcher)
        try:
            from .fixtures_heldout4 import get_heldout4_fixture  # type: ignore[import-not-found]
        except ImportError as exc:
            raise SystemExit(f"Unknown task {task_id!r}") from exc
        return get_heldout4_fixture(task_id)
    try:
        from .fixtures_heldout import get_heldout_fixture  # type: ignore[import-not-found]
    except ImportError as exc:
        raise SystemExit(f"Unknown task {task_id!r}") from exc
    return get_heldout_fixture(task_id)


def brief_summary(summary: dict[str, Any]) -> dict[str, Any]:
    sealed = summary.get("sealed") or {}
    return {
        "run_id": summary.get("run_id"),
        "status": summary.get("status"),
        "failure": summary.get("failure"),
        "arm": summary.get("arm"),
        "task_id": summary.get("task_id"),
        "planner_effort": summary.get("planner_effort"),
        "worker_model": summary.get("worker_model"),
        "rounds": [
            {"prompt_version": r.get("prompt_version"), "usable": r.get("usable"), "failure": r.get("failure"),
             "assignments": r.get("assignments"), "dispatch_order": r.get("dispatch_order"),
             "parse_method": r.get("parse_method")}
            for r in summary.get("rounds") or []
        ],
        "sessions": [
            {"session_id": s.get("session_id"), "heading": s.get("heading"), "status": s.get("status"),
             "turns": s.get("turns_used"), "changed_files": s.get("changed_files")}
            for s in summary.get("sessions") or []
        ],
        "integration": [{"round": i.get("round"), "all_passed": i.get("all_passed"), "passed": i.get("passed"),
                         "failed": i.get("failed"), "errors": i.get("errors"), "gate_passed": i.get("gate_passed"),
                         "plan_checks": ({k: (i.get("plan_checks") or {}).get(k) for k in ("passed", "failed", "errors")}
                                         if i.get("plan_checks") else None),
                         "team_tests": ({k: (i.get("team_tests") or {}).get(k) for k in ("passed", "failed", "errors")}
                                        if i.get("team_tests") else None)}
                        for i in summary.get("integration") or [] if i],
        "replans_used": summary.get("replans_used"),
        "runtime_failures": len(summary.get("runtime_failures") or []),
        "sealed_passed": sealed.get("passed") if sealed else None,
        "sealed_hidden": {k: (sealed.get("hidden") or {}).get(k) for k in ("passed", "failed", "errors", "collected")} if sealed else None,
        "phase_wall_s": summary.get("phase_wall_s"),
        "workspace_path": summary.get("workspace_path"),
    }


def cmd_run(args: argparse.Namespace) -> int:
    from .evaluator import evaluate_sealed
    from .orchestrator import PLANNER_ARMS, run_task
    from .store import ExperimentStore

    task = get_task(args.task)
    _require_test_runner()
    planner = _planner_cfg_from_args(args) if args.arm in PLANNER_ARMS else None
    summary = run_task(task, planner_cfg=planner, worker_cfg=_worker_cfg_from_args(args),
                       settings=_settings_from_args(args, args.arm), store=ExperimentStore(), run_id=args.run_id,
                       evaluate_fn=None if args.no_eval else evaluate_sealed,
                       check_writer_cfg=_check_writer_cfg_from_args(args),
                       decider_cfg=_decider_cfg_from_args(args))
    _print(brief_summary(summary))
    return 0


def _stored_parsed_plan(store: Any, run_id: str, round_: int) -> Any:
    from .plan_reader import parsed_plan_from_dict

    for key in (f"parse:{round_}:clarified", f"parse:{round_}"):
        step = store.get_step(run_id, key)
        if step and step.get("status") == "done" and (step.get("payload") or {}).get("parsed"):
            return parsed_plan_from_dict(step["payload"]["parsed"])
    raise SystemExit(f"No parsed plan for round {round_} in run {run_id!r}")


def cmd_replay_plan(args: argparse.Namespace) -> int:
    from .evaluator import evaluate_sealed
    from .orchestrator import run_task
    from .store import ExperimentStore
    from .types import ARM_PLAN_REPLAY

    store = ExperimentStore()
    if args.from_probe:
        from .plan_reader import parse_plan
        from .track_a import TRACK_A_DIR

        probe = json.loads((TRACK_A_DIR / f"{args.from_probe}.json").read_text(encoding="utf-8"))
        if not probe.get("usable"):
            raise SystemExit(f"Probe {args.from_probe!r} has no usable plan")
        plan = parse_plan(probe["result"]["content"])
        source_task = args.task
        source_ref = {"from_probe": args.from_probe, "probe_role_config": probe.get("role_config")}
    else:
        if not args.from_run:
            raise SystemExit("Provide --from-run or --from-probe")
        source = store.get_run(args.from_run)
        if source is None:
            raise SystemExit(f"Unknown run {args.from_run!r}")
        plan = _stored_parsed_plan(store, args.from_run, args.round)
        source_task = args.task or source["task_id"]
        source_ref = {"from_run": args.from_run, "round": args.round}
    if not source_task:
        raise SystemExit("Provide --task")
    task = get_task(source_task)
    _require_test_runner()
    from .orchestrator import _default_run_id

    run_id = args.run_id or _default_run_id(ARM_PLAN_REPLAY, task.id)
    # Written before the run so an interrupted replay can be resumed.
    store.write_raw_json(run_id, "replay_source.json", {**source_ref, "parsed": plan.to_dict()})
    summary = run_task(task, planner_cfg=None, worker_cfg=_worker_cfg_from_args(args),
                       settings=_settings_from_args(args, ARM_PLAN_REPLAY), store=store, run_id=run_id,
                       evaluate_fn=None if args.no_eval else evaluate_sealed, replay_plan=plan,
                       check_writer_cfg=_check_writer_cfg_from_args(args),
                       decider_cfg=_decider_cfg_from_args(args))
    _print(brief_summary(summary))
    return 0


def cmd_submit(args: argparse.Namespace) -> int:
    from .orchestrator import load_user_task, run_task
    from .store import ExperimentStore
    from .types import ARM_ADAPTIVE

    request = Path(args.request_file).read_text(encoding="utf-8") if args.request_file else args.request
    if not request:
        raise SystemExit("Provide --request or --request-file")
    task = load_user_task(Path(args.repo), request)
    _require_test_runner()
    store = ExperimentStore()
    from .orchestrator import _default_run_id

    run_id = args.run_id or _default_run_id(ARM_ADAPTIVE, task.id)
    # Written before the run so an interrupted submission can be resumed.
    store.write_raw_json(run_id, "user_task.json",
                         {"id": task.id, "request": task.request, "files": task.files,
                          "public_test_paths": list(task.public_test_paths), "protected_paths": list(task.protected_paths)})
    summary = run_task(task, planner_cfg=_planner_cfg_from_args(args), worker_cfg=_worker_cfg_from_args(args),
                       settings=_settings_from_args(args, ARM_ADAPTIVE), store=store, run_id=run_id,
                       check_writer_cfg=_check_writer_cfg_from_args(args),
                       decider_cfg=_decider_cfg_from_args(args))
    _print(brief_summary(summary))
    print(f"Final workspace: {summary.get('workspace_path')}")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    from .evaluator import evaluate_sealed
    from .orchestrator import UserTask, run_task
    from .store import ExperimentStore
    from .types import RoleConfig

    store = ExperimentStore()
    run = store.get_run(args.run_id)
    if run is None:
        raise SystemExit(f"Unknown run {args.run_id!r}")
    _require_test_runner()
    config = run["config"]
    if config["task"]["kind"] == "fixture":
        task = get_task(config["task"]["id"])
        evaluate_fn = evaluate_sealed
    else:
        data = json.loads(store.raw_path(args.run_id, "user_task.json").read_text(encoding="utf-8"))
        task = UserTask(id=data["id"], request=data["request"], files=data["files"],
                        public_test_paths=tuple(data["public_test_paths"]), protected_paths=tuple(data["protected_paths"]))
        evaluate_fn = None
    replay = None
    if config.get("replay_plan_sha256"):
        from .plan_reader import parsed_plan_from_dict

        replay = parsed_plan_from_dict(json.loads(store.raw_path(args.run_id, "replay_source.json")
                                                  .read_text(encoding="utf-8"))["parsed"])
    summary = run_task(task, planner_cfg=RoleConfig.from_dict(config["planner"]) if config.get("planner") else None,
                       worker_cfg=RoleConfig.from_dict(config["worker"]), settings=_settings_from_dict(config["settings"]),
                       store=store, run_id=args.run_id, evaluate_fn=evaluate_fn, replay_plan=replay, resume=True,
                       check_writer_cfg=RoleConfig.from_dict(config["check_writer"]) if config.get("check_writer") else None,
                       decider_cfg=RoleConfig.from_dict(config["decider"]) if config.get("decider") else None)
    _print(brief_summary(summary))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from .analysis import summarize_run
    from .store import ExperimentStore

    run = ExperimentStore().get_run(args.run_id)
    if run is None:
        raise SystemExit(f"Unknown run {args.run_id!r}")
    summary = run.get("summary") or {}
    data = brief_summary(summary)
    task_files = None
    if (run.get("config") or {}).get("task", {}).get("kind") == "fixture":
        task_files = dict(get_task(run["task_id"]).files)
    data["analysis"] = summarize_run(summary, task_files=task_files, final_files=summary.get("final_files"),
                                     category=summary.get("task_category"))
    _print(data)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    from .store import ExperimentStore

    rows = []
    for run in ExperimentStore().list_runs(limit=args.limit):
        summary = run.get("summary") or {}
        sealed = summary.get("sealed") or {}
        rows.append({"run_id": run["run_id"], "status": run.get("status"), "arm": run.get("arm"),
                     "task": run.get("task_id"), "effort": summary.get("planner_effort"),
                     "worker": summary.get("worker_model"), "sealed": sealed.get("passed") if sealed else None})
    _print(rows)
    return 0


def cmd_batch(args: argparse.Namespace) -> int:
    from .batch import run_batch

    results = run_batch(Path(args.spec), dry_run=args.dry_run)
    return 0 if all(r.get("exit_code", 0) == 0 for r in results) else 1


def _require_idle_runtime() -> None:
    """Benches load models of their own, which would unload the model of a running experiment (audit B11)."""
    from .residency import other_experiment_processes

    busy = other_experiment_processes()
    if busy:
        raise SystemExit(f"{busy} other Exp 8 process(es) are running; benches need the local runtime alone")


def cmd_check_bench(args: argparse.Namespace) -> int:
    from .check_bench import bench_items, run_bench, score_recorded
    from .orchestrator import fit_output_budget
    from .residency import ModelSwitcher
    from .store import ExperimentStore

    _require_test_runner()
    items = bench_items(ExperimentStore(), args.runs)
    if args.steps:
        wanted = set(args.steps)  # bare step keys, or run-qualified "<run_id>@<step_key>"
        items = [item for item in items
                 if item["step_key"] in wanted or f"{item['run_id']}@{item['step_key']}" in wanted]
    if not items:
        raise SystemExit("no check-writer steps found in the given runs")
    if args.recorded:
        summary = score_recorded(args.label, items, get_task=get_task)
    else:
        cfg = _check_writer_cfg_from_args(args)
        if cfg is None:
            raise SystemExit("--check-writer-effort must be low, medium or high for new calls")
        _require_idle_runtime()
        summary = run_bench(args.label, cfg, args.check_writer_version, items, get_task=get_task,
                            switcher=ModelSwitcher(cfg.base_url, foreign_policy="wait", foreign_wait_s=120.0),
                            budget=fit_output_budget if args.output_budget == "fit" else None)
    _print(summary["summary"])
    return 0


def cmd_replan_bench(args: argparse.Namespace) -> int:
    from .orchestrator import fit_output_budget
    from .planner import REPLAN_PROMPTS
    from .replan_bench import bench_items, messages_for, run_bench
    from .residency import ModelSwitcher
    from .store import ExperimentStore
    from .types import canonical_json, sha256_text

    if args.replan_version not in REPLAN_PROMPTS:
        raise SystemExit(f"unknown replan prompt version {args.replan_version!r}")
    items = bench_items(ExperimentStore(), args.runs, args.steps)
    if not items:
        raise SystemExit("no stored replan inputs found in the given runs")
    cfg = _planner_cfg_from_args(args, label=f"replan_bench_{args.replan_version}")
    budget = fit_output_budget if args.output_budget == "fit" else None
    if args.dry_run:
        for item in items:
            task = get_task(item["task_id"])
            recorded = item["recorded"]
            same = sha256_text(canonical_json(messages_for(task, item, recorded["version"]))) == \
                recorded["messages_sha256"]
            messages = messages_for(task, item, args.replan_version)
            sent = budget(cfg, messages)[0] if budget is not None else cfg
            _print({"run_id": item["run_id"], "step_key": item["step_key"], "recorded_version": recorded["version"],
                    "reconstruction_ok": same, "prompt_chars": len(messages[0]["content"]),
                    "num_predict": sent.num_predict})
        return 0
    _require_idle_runtime()
    summary = run_bench(args.label, cfg, args.replan_version, items, get_task=get_task,
                        switcher=ModelSwitcher(cfg.base_url, foreign_policy="wait", foreign_wait_s=120.0),
                        budget=budget)
    _print(summary)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m experiments.local_adaptive",
                                     description="Experiment 8: local GPT-OSS planning with sequential local Qwen workers.")
    parser.add_argument("--base-url", default=DEFAULT_OLLAMA_URL)
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("preflight", help="Record git state, local model inventory, residency and host resources.")
    p_pre.set_defaults(handler=cmd_preflight)

    p_a = sub.add_parser("track-a", help="Planner-only probes (Track A).")
    sub_a = p_a.add_subparsers(dest="track_a_command", required=True)
    p_pc = sub_a.add_parser("positive-control", help="Replay the Exp 7 AP-D03 High T=1 input through the Exp 8 transport.")
    p_pc.add_argument("--label", required=True)
    p_pc.add_argument("--top-p", default=None)
    p_pc.add_argument("--seed", default=None)
    p_pc.set_defaults(handler=cmd_track_a)
    p_q = sub_a.add_parser("qualify", help="Load the planner with its real context/placement and time a short generation.")
    p_q.add_argument("--label", required=True)
    _add_planner_args(p_q)
    p_q.set_defaults(handler=cmd_track_a)
    p_probe = sub_a.add_parser("probe", help="One planner call on a public task with the chosen prompt version.")
    p_probe.add_argument("--label", required=True)
    p_probe.add_argument("--task", default=None, help="Exp 8 dev fixture id (e.g. DEV-IMPORT) or Exp 7 dev id (AP-D01/AP-D03)")
    p_probe.add_argument("--request-file", default=None)
    p_probe.add_argument("--prompt-version", default="v1")
    _add_planner_args(p_probe)
    p_probe.set_defaults(handler=cmd_track_a)

    from .types import ARMS

    p_run = sub.add_parser("run", help="End-to-end run of one fixture task (plan -> host dispatch -> sealed evaluation); "
                                       "--preset candidate3 selects the evaluated configuration.")
    p_run.add_argument("--task", required=True)
    p_run.add_argument("--arm", choices=[a for a in ARMS if a != "plan_replay"], default="adaptive")
    p_run.add_argument("--run-id", default=None)
    p_run.add_argument("--prompt-version", default="v2")
    p_run.add_argument("--replan-version", default="r2")
    p_run.add_argument("--max-replans", type=int, default=2)
    p_run.add_argument("--forced-min-workers", type=int, default=None)
    p_run.add_argument("--no-eval", action="store_true")
    _add_planner_args(p_run)
    _add_worker_args(p_run)
    p_run.set_defaults(handler=cmd_run)

    p_rep = sub.add_parser("replay-plan", help="Dispatch a saved parsed plan to a (different) local worker model (diagnostic).")
    p_rep.add_argument("--from-run", default=None)
    p_rep.add_argument("--from-probe", default=None, help="label of a Track A probe whose visible plan is replayed")
    p_rep.add_argument("--round", type=int, default=0)
    p_rep.add_argument("--task", default=None)
    p_rep.add_argument("--run-id", default=None)
    p_rep.add_argument("--max-replans", type=int, default=0)
    p_rep.add_argument("--dispatch", choices=("host", "free_delegation"), default="host",
                       help="host: one session per assignment; free_delegation: one root worker gets the whole plan "
                            "and may DELEGATE")
    p_rep.add_argument("--no-eval", action="store_true")
    _add_planner_args(p_rep)  # used only to build the check writer (same model, context and placement)
    _add_worker_args(p_rep)
    p_rep.set_defaults(handler=cmd_replay_plan)

    p_sub = sub.add_parser("submit", help="Submit a new request against a local repository (adaptive arm, no hidden "
                                          "tests); --preset candidate3 selects the evaluated configuration.")
    p_sub.add_argument("--repo", required=True)
    p_sub.add_argument("--request", default=None)
    p_sub.add_argument("--request-file", default=None)
    p_sub.add_argument("--run-id", default=None)
    p_sub.add_argument("--prompt-version", default="v2")
    p_sub.add_argument("--replan-version", default="r2")
    p_sub.add_argument("--max-replans", type=int, default=2)
    _add_planner_args(p_sub)
    _add_worker_args(p_sub)
    p_sub.set_defaults(handler=cmd_submit)

    p_res = sub.add_parser("resume", help="Resume an interrupted run from its checkpoints.")
    p_res.add_argument("--run-id", required=True)
    p_res.set_defaults(handler=cmd_resume)

    p_show = sub.add_parser("show", help="Show a run summary and its analysis.")
    p_show.add_argument("--run-id", required=True)
    p_show.set_defaults(handler=cmd_show)

    p_list = sub.add_parser("list", help="List recent runs.")
    p_list.add_argument("--limit", type=int, default=30)
    p_list.set_defaults(handler=cmd_list)

    p_batch = sub.add_parser("batch", help="Run a JSON list of commands sequentially; finished runs are skipped and "
                                           "interrupted ones resumed.")
    p_batch.add_argument("--spec", required=True)
    p_batch.add_argument("--dry-run", action="store_true")
    p_batch.set_defaults(handler=cmd_batch)

    p_cb = sub.add_parser("check-bench", help="Score the check writer on development briefs from stored runs, against "
                                              "the reference solutions (recorded outputs or new local calls).")
    p_cb.add_argument("--label", required=True)
    p_cb.add_argument("--runs", nargs="+", required=True, help="runs on development tasks whose check-writer briefs "
                                                               "are benched")
    p_cb.add_argument("--steps", nargs="*", default=None,
                      help="only these checkwrite steps: bare keys (checkwrite:0:1) or <run_id>@<step key>")
    p_cb.add_argument("--recorded", action="store_true", help="score the outputs recorded in the runs (no model call)")
    _add_planner_args(p_cb)  # the check writer runs on the planner model, context and placement
    p_cb.add_argument("--check-writer-effort", choices=("off", "low", "medium", "high"), default="medium")
    p_cb.add_argument("--check-writer-predict", type=int, default=8192)
    p_cb.add_argument("--check-writer-version", default="k3")
    p_cb.add_argument("--output-budget", choices=("fixed", "fit"), default="fixed")
    p_cb.set_defaults(handler=cmd_check_bench)

    p_rb = sub.add_parser("replan-bench", help="Send the High replan inputs stored in development runs again under a "
                                               "chosen replan prompt, seed and planner context (one local call each).")
    p_rb.add_argument("--label", required=True)
    p_rb.add_argument("--runs", nargs="+", required=True, help="runs on development tasks whose replans are benched")
    p_rb.add_argument("--steps", nargs="*", default=None, help="only these replans: <run_id>@replan:<round>")
    p_rb.add_argument("--replan-version", default="r3", help="replan prompt version, e.g. r3 or r5")
    p_rb.add_argument("--output-budget", choices=("fixed", "fit"), default="fit")
    p_rb.add_argument("--dry-run", action="store_true", help="rebuild and check the inputs only (no model call)")
    _add_planner_args(p_rb)
    p_rb.set_defaults(handler=cmd_replan_bench)
    return parser


PRESET_COMMANDS = ("run", "submit")


def expand_preset(argv: list[str]) -> list[str]:
    """`--preset candidate1|candidate2|candidate3|candidate4` on run/submit: the evaluated candidate's flags
    (`freeze.CANDIDATE_FLAGS`), inserted right after the command, so flags given explicitly still win (argparse keeps
    the last occurrence)."""
    if "--preset" not in argv:
        return argv
    index = argv.index("--preset")
    name = argv[index + 1] if index + 1 < len(argv) else None
    key = {"candidate1": "1", "candidate2": "2", "candidate3": "3", "candidate4": "4"}.get(name or "")
    if key is None:
        raise SystemExit(f"unknown preset {name!r}; expected candidate1 to candidate4")
    rest = argv[:index] + argv[index + 2:]
    command = next((i for i, arg in enumerate(rest) if arg in PRESET_COMMANDS), None)
    if command is None:
        raise SystemExit("--preset is only valid for the run and submit commands")
    from .freeze import CANDIDATE_FLAGS

    flags = [*CANDIDATE_FLAGS[key]["planner"], *CANDIDATE_FLAGS[key]["worker"]]
    return rest[:command + 1] + flags + rest[command + 1:]


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(expand_preset(list(sys.argv[1:] if argv is None else argv)))
    return int(args.handler(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
