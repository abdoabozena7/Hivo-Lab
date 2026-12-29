"""Generate Experiment 8 batch specs for the Track C dev matrix and the held-out evaluation.

Usage: python experiments/local_adaptive/batches/make_batches.py
Edit CANDIDATE (the frozen worker/planner flags) before generating; specs are written next to this file.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from experiments.local_adaptive.freeze import CANDIDATE_FLAGS  # noqa: E402


def _without(flags: list[str], *names: str) -> list[str]:
    pairs = zip(flags[::2], flags[1::2], strict=True)
    return [part for pair in pairs if pair[0] not in names for part in pair]


# Frozen candidate configuration (planner + worker flags shared by every arm that uses them); identical to
# freeze.CANDIDATE_FLAGS except --max-replans and --effort, which run_item / the arms set explicitly.
CANDIDATE = {
    "planner": ["--prompt-version", "v3", "--replan-version", "r3", "--check-writer-effort", "medium",
                "--check-writer-version", "k2"],
    "worker": ["--worker", "qwen2.5-coder:14b", "--worker-prompt", "w3", "--feedback", "f4", "--done-check", "scoped",
               "--stagnation-limit", "3", "--stagnation-revisits", "on", "--stagnation-outcome-revisits", "on",
               "--spec-review", "off", "--scope-policy", "plan_owns"],
}
# Candidate 2 (journal J30 + runtime retries; same flags as freeze.CANDIDATE_FLAGS["2"] minus --effort/--max-replans).
_WORKER_COMMON = ["--worker", "qwen2.5-coder:14b", "--worker-prompt", "w3", "--feedback", "f4", "--done-check",
                  "scoped", "--stagnation-limit", "3", "--stagnation-revisits", "on", "--stagnation-outcome-revisits",
                  "on", "--spec-review", "off"]
CANDIDATE_2 = {
    "planner": ["--prompt-version", "v3", "--replan-version", "r3", "--num-predict", "30720", "--output-budget", "fit"],
    "worker": [*_WORKER_COMMON, "--scope-policy", "plan_owns_shared", "--runtime-retries", "2",
               "--escalate-temperature", "0.7", "--escalate-after", "2", "--escalate-top-p", "1.0", "--team-tests", "on"],
}
# Candidate 3 = candidate 2 with room for High replans (49,152-token planner context, fitted budget up to 45,056;
# journal J49-J53), one planner resample when a plan or replan stops at its budget or returns no visible answer, and
# hard ceilings that fit this host's slowest observed speeds (J48). Same flags as freeze.CANDIDATE_FLAGS["3"] minus
# --effort/--max-replans. dev_c3_1..dev_c3_3 and the confirmation use these flags.
CANDIDATE_3 = {
    "planner": ["--prompt-version", "v3", "--replan-version", "r3", "--num-ctx", "49152", "--num-predict", "45056",
                "--output-budget", "fit", "--planner-hard-ceiling", "60000", "--planner-resamples", "1"],
    "worker": [*CANDIDATE_2["worker"], "--worker-hard-ceiling", "9000"],
}
# Candidate 3 with host-enforced test writing (spec review t1), tried end to end in dev_c3_4 and rejected (J58-J60).
_C3_T1_WORKER = list(CANDIDATE_3["worker"])
_C3_T1_WORKER[_C3_T1_WORKER.index("--spec-review") + 1] = "t1"
CANDIDATE_3_T1 = {"planner": CANDIDATE_3["planner"], "worker": _C3_T1_WORKER}
# Candidate 4 = candidate 3 plus the changes of J77-J86: freeze.CANDIDATE_FLAGS["4"] minus --effort/--max-replans.
# Read from the one definition: a copy here kept outdated flags (J86).
CANDIDATE_4 = {"planner": _without(CANDIDATE_FLAGS["4"]["planner"], "--effort", "--max-replans"),
               "worker": list(CANDIDATE_FLAGS["4"]["worker"])}
DEV_TASKS = ("DEV-BILLING", "DEV-IMPORT", "DEV-DEBUG", "DEV-CONTROL")
HELDOUT_TASKS = ("HO-A", "HO-B", "HO-C", "HO-D", "HO-CONTROL")
# Candidate-2 confirmation: the untouched reserve, the second sealed set (authored after candidate 1's held-out round;
# never read by the researcher) and HO-CONTROL (candidate 1 passed it with seed 42; nothing was changed because of
# it), each with a seed no candidate has used on it.
CONFIRMATION_TASKS = (("HO-R1", 42), ("HO2-A", 42), ("HO2-B", 42), ("HO2-C", 42), ("HO2-CONTROL", 42),
                      ("HO-CONTROL", 43))
GOOD_PLAN_PROBE = "A13_v3_high_DEV-BILLING_s42"


def short(task: str) -> str:
    return task.split("-", 1)[1]


def run_item(label: str, run_id: str, task: str, arm: str, *extra: str, planner: bool = True,
             candidate: dict | None = None) -> dict:
    """Candidate flags first, item-specific flags last (argparse keeps the last occurrence of a repeated option)."""
    flags = candidate or CANDIDATE
    args = ["run", "--task", task, "--arm", arm, "--run-id", run_id, "--max-replans", "2"]
    if planner:
        args += flags["planner"]
    return {"label": label, "args": args + flags["worker"] + list(extra)}


def replay_item(label: str, run_id: str, worker: str, *extra: str) -> dict:
    """Plan-only replay of the saved v3 High plan (no check writer), with `worker` overriding the candidate's worker.
    Runtime retries only re-send a call after a transient runtime failure (no effect on a healthy run)."""
    args = ["replay-plan", "--from-probe", GOOD_PLAN_PROBE, "--task", "DEV-BILLING", "--run-id", run_id,
            "--max-replans", "0"]
    return {"label": label, "args": args + CANDIDATE["worker"] + ["--worker", worker, "--runtime-retries", "2"]
            + list(extra)}


def host_arms() -> dict:
    """Planner-independent Track C cells (same Qwen 7B worker settings): request alone and fixed generic team."""
    items = [{"label": "A13_v3_high_DEV-BILLING_s42",
              "args": ["track-a", "probe", "--label", "A13_v3_high_DEV-BILLING_s42", "--task", "DEV-BILLING",
                       "--prompt-version", "v3", "--effort", "high"]}]
    for task in DEV_TASKS:
        items.append(run_item(f"direct_{short(task)}", f"exp8_c_direct_{short(task)}_q7b_r1", task, "direct",
                              planner=False))
        items.append(run_item(f"generic_{short(task)}", f"exp8_c_generic_{short(task)}_q7b_r1", task,
                              "generic_team", planner=False))
    return {"id": "trackc_hostarms_1", "continue_on_error": True, "items": items}


def effort_probes() -> list[dict]:
    """Track A: planner-only v3 probes at Low and Medium on every dev task (High: A13 for BILLING, the adaptive
    High runs for CONTROL and IMPORT, and one High probe for DEBUG), for plan-quality comparison."""
    items = []
    for effort in ("low", "medium"):
        for task in DEV_TASKS:
            label = f"A14_v3_{effort}_{task}_s42"
            items.append({"label": label, "args": ["track-a", "probe", "--label", label, "--task", task,
                                                   "--prompt-version", "v3", "--effort", effort]})
    label = "A14_v3_high_DEV-DEBUG_s42"
    items.append({"label": label, "args": ["track-a", "probe", "--label", label, "--task", "DEV-DEBUG",
                                           "--prompt-version", "v3", "--effort", "high"]})
    return items


def dev_matrix() -> dict:
    """Compact Track C on development tasks with the frozen candidate (Qwen 14B worker unless stated)."""
    items = effort_probes()
    # Does planning help? Same 14B worker: request alone / fixed generic team / adaptive High. (Adaptive High on
    # DEV-BILLING is exp8_dev_e2e_BILLING_high_q14b_ck2_r1.)
    for task in ("DEV-BILLING", "DEV-CONTROL"):
        items.append(run_item(f"direct_{short(task)}", f"exp8_c_direct_{short(task)}_q14b_r1", task, "direct",
                              planner=False))
        items.append(run_item(f"generic_{short(task)}", f"exp8_c_generic_{short(task)}_q14b_r1", task,
                              "generic_team", planner=False))
    for task in ("DEV-CONTROL", "DEV-IMPORT"):  # adaptivity: the breakdown should differ by task
        items.append(run_item(f"adaptive_high_{short(task)}", f"exp8_c_adaptive_high_{short(task)}_q14b_r1", task,
                              "adaptive", "--effort", "high"))
    # Does effort matter? Same worker and inputs; only the planner's reasoning effort changes.
    for effort in ("low", "medium"):
        items.append(run_item(f"adaptive_{effort}_BILLING", f"exp8_c_adaptive_{effort}_BILLING_q14b_r1",
                              "DEV-BILLING", "adaptive", "--effort", effort))
    # Which worker is sufficient? Plan-only replays of the saved v3 High plan (7B and 14B already measured:
    # exp8_dev_replayA13_BILLING_q7b_r1, exp8_dev_replayA13_BILLING_q14b_r1). Qwen3.5 is a thinking model and runs
    # with its own Modelfile sampling (low temperature can loop its reasoning).
    qwen35 = ("--worker-temperature", "default", "--worker-top-p", "default")
    for label, worker, extra in (("q1_5b", "qwen2.5-coder:1.5b", ()), ("q3b", "qwen2.5-coder:3b", ()),
                                 ("qwen35_2b_nothink", "qwen3.5:2b-q4_K_M", ("--worker-think", "false", *qwen35)),
                                 ("qwen35_2b_think", "qwen3.5:2b-q4_K_M", ("--worker-think", "true", *qwen35))):
        items.append(replay_item(f"replay_A13_{label}", f"exp8_c_replayA13_BILLING_{label}_r1", worker, *extra))
    # Is the plan followed? Same saved plan and worker: free delegation by one root worker vs host dispatch.
    items.append(replay_item("replay_A13_q14b_free_delegation", "exp8_c_replayA13_BILLING_q14b_freedeleg_r1",
                             "qwen2.5-coder:14b", "--dispatch", "free_delegation"))
    # Forced multi-worker diagnostic (dispatch separated from planner choice), labelled forced.
    items.append(run_item("forced_team_CONTROL", "exp8_c_forced3_CONTROL_q14b_r1", "DEV-CONTROL", "forced_team",
                          "--effort", "high", "--forced-min-workers", "3"))
    # Does replanning help? A weaker worker (7B) produces real public/check failures; High replans with evidence.
    items.append(run_item("replan_demo_BILLING_q7b", "exp8_c_replan_BILLING_high_q7b_r1", "DEV-BILLING", "adaptive",
                          "--effort", "high", "--worker", "qwen2.5-coder:7b"))
    return {"id": "trackc_dev_2", "continue_on_error": True, "items": items}


def heldout(repeats: int = 2) -> dict:
    """Frozen candidate on the sealed held-out tasks: every task once (seed 42), then the repeat (seed 43), then the
    same worker alone (direct) as a reference. Interleaved so partial completion still covers every task."""
    items = []
    for repeat in range(1, repeats + 1):
        seed = str(41 + repeat)  # High is deterministic for a fixed seed; repeats need independent planner samples
        for task in HELDOUT_TASKS:
            items.append(run_item(f"ho_adaptive_high_{short(task)}_r{repeat}",
                                  f"exp8_ho_adaptive_high_{short(task)}_q14b_r{repeat}", task, "adaptive",
                                  "--effort", "high", "--seed", seed))
    for task in HELDOUT_TASKS:  # same worker, request alone, for reference on the held-out tasks
        items.append(run_item(f"ho_direct_{short(task)}", f"exp8_ho_direct_{short(task)}_q14b_r1", task, "direct",
                              planner=False))
    return {"id": "heldout_1", "continue_on_error": True, "items": items}


def dev_candidate2() -> dict:
    """Candidate 2 on HO-A, HO-B and HO-D (moved to development after candidate 1's first held-out round: their traces
    informed the changes), with the seed of candidate 1's attempts. High is deterministic for a fixed seed, so HO-A
    shows whether the 16,384-token cap alone stopped the plan, and HO-B / HO-D get the same first plans with the
    High check writer, shared unowned files and worker sampling escalation."""
    items = [run_item(f"dev_c2_{short(task)}_r1", f"exp8_dev_c2_{short(task)}_q14b_r1", task, "adaptive",
                      "--effort", "high", "--seed", "42", candidate=CANDIDATE_2) for task in ("HO-D", "HO-B", "HO-A")]
    return {"id": "dev_c2_1", "continue_on_error": True, "items": items}


def dev_candidate2b() -> dict:
    """Candidate 2 with the escalation top_p fix (J34) on HO-B and HO-A (seed 42); exp8_dev_c2_B/A were superseded
    before they started."""
    items = [run_item(f"dev_c2b_{short(task)}_r1", f"exp8_dev_c2b_{short(task)}_q14b_r1", task, "adaptive",
                      "--effort", "high", "--seed", "42", candidate=CANDIDATE_2) for task in ("HO-B", "HO-A")]
    return {"id": "dev_c2_2", "continue_on_error": True, "items": items}


def dev_candidate2c() -> dict:
    """Candidate 2 with the check-writer headroom (J35) on HO-B and HO-A (seed 42); exp8_dev_c2b_B was stopped in its
    first plan and exp8_dev_c2b_A never started."""
    items = [run_item(f"dev_c2c_{short(task)}_r1", f"exp8_dev_c2c_{short(task)}_q14b_r1", task, "adaptive",
                      "--effort", "high", "--seed", "42", candidate=CANDIDATE_2) for task in ("HO-B", "HO-A")]
    return {"id": "dev_c2_3", "continue_on_error": True, "items": items}


def confirmation_candidate2() -> dict:
    """Frozen candidate 2 on tasks that informed no change: every task once, then the same worker alone (direct) on
    the same tasks as the matched reference. Run ids carry the full task tag (ho_r1, ho2_a, ...)."""
    items = [_confirmation_item(task, seed, 1) for task, seed in CONFIRMATION_TASKS]
    for task, _ in CONFIRMATION_TASKS:
        items.append(run_item(f"c2_direct_{_tag(task)}", f"exp8_c2_direct_{_tag(task)}_q14b_r1", task, "direct",
                              planner=False, candidate=CANDIDATE_2))
    return {"id": "confirm_c2_1", "continue_on_error": True, "items": items}


def confirmation_candidate2_repeats() -> dict:
    """Second attempt of frozen candidate 2 on every confirmation task with the next seed (repeatability)."""
    items = [_confirmation_item(task, seed + 1, 2) for task, seed in CONFIRMATION_TASKS]
    return {"id": "confirm_c2_2", "continue_on_error": True, "items": items}


def _tag(task: str) -> str:
    return task.lower().replace("-", "_")


def _confirmation_item(task: str, seed: int, repeat: int) -> dict:
    return run_item(f"c2_adaptive_high_{_tag(task)}_r{repeat}", f"exp8_c2_adaptive_high_{_tag(task)}_q14b_r{repeat}",
                    task, "adaptive", "--effort", "high", "--seed", str(seed), candidate=CANDIDATE_2)


BENCH_RUNS = ("exp8_dev_e2e_BILLING_high_q14b_ck2_r1", "exp8_ho_adaptive_high_B_q14b_r1", "exp8_ho_adaptive_high_C_q14b_r1",
              "exp8_ho_adaptive_high_D_q14b_r1", "exp8_dev_c2_D_q14b_r1", "exp8_dev_c2c_B_q14b_r1")


def check_bench_batch() -> dict:
    """The check writer alone on the 18 development briefs it received in earlier runs, scored against the reference
    solutions: k3 (grounded) vs k2 at medium with the same seed, then k3 with a second seed (sampling variance)."""
    def bench(label: str, *extra: str) -> dict:
        return {"label": label, "args": ["check-bench", "--label", label, "--runs", *BENCH_RUNS,
                                         "--check-writer-predict", "8192", *extra]}

    return {"id": "check_bench_1", "continue_on_error": True, "items": [
        bench("bench_medium_k3_s42", "--check-writer-effort", "medium", "--check-writer-version", "k3"),
        bench("bench_medium_k2_s42", "--check-writer-effort", "medium", "--check-writer-version", "k2"),
        bench("bench_medium_k3_s43", "--check-writer-effort", "medium", "--check-writer-version", "k3", "--seed", "43"),
    ]}


def check_bench_batch_2() -> dict:
    """k4 (no computed expected values) on the same 18 briefs: medium with two seeds, low, and High on the four briefs
    where High k2 ran out of budget or medium k2/k3 wrote wrong checks."""
    def bench(label: str, *extra: str, predict: str = "8192") -> dict:
        return {"label": label, "args": ["check-bench", "--label", label, "--runs", *BENCH_RUNS,
                                         "--check-writer-predict", predict, *extra]}

    hard = ["exp8_dev_c2c_B_q14b_r1@checkwrite:0:0", "exp8_ho_adaptive_high_D_q14b_r1@checkwrite:0:3",
            "exp8_dev_c2_D_q14b_r1@checkwrite:1:0", "exp8_ho_adaptive_high_B_q14b_r1@checkwrite:0:1"]
    return {"id": "check_bench_2", "continue_on_error": True, "items": [
        bench("bench_medium_k4_s42", "--check-writer-effort", "medium", "--check-writer-version", "k4"),
        bench("bench_medium_k4_s43", "--check-writer-effort", "medium", "--check-writer-version", "k4", "--seed", "43"),
        bench("bench_low_k4_s42", "--check-writer-effort", "low", "--check-writer-version", "k4"),
        bench("bench_high_k4_s42_hard4", "--check-writer-effort", "high", "--check-writer-version", "k4", "--steps",
              *hard, predict="16384"),
    ]}


def dev_candidate2d() -> dict:
    """Final candidate 2 (no planner checks, J37) end to end on HO-B (seed 42) before freezing."""
    items = [run_item("dev_c2d_B_r1", "exp8_dev_c2d_B_q14b_r1", "HO-B", "adaptive", "--effort", "high",
                      "--seed", "42", candidate=CANDIDATE_2)]
    return {"id": "dev_c2_4", "continue_on_error": True, "items": items}


def dev_candidate2e() -> dict:
    """Candidate 2 with the team-test gate (J39) end to end on HO-B (seed 42)."""
    items = [run_item("dev_c2e_B_r1", "exp8_dev_c2e_B_q14b_r1", "HO-B", "adaptive", "--effort", "high",
                      "--seed", "42", candidate=CANDIDATE_2)]
    return {"id": "dev_c2_5", "continue_on_error": True, "items": items}


def hoa_plan_probe() -> dict:
    """Track A: candidate 1's failed first plan on HO-A (length at 16,384, J29) with candidate 2's planner budget."""
    label = "A16_v3_high_HO-A_s42_p30720"
    return {"id": "trackA_hoa_1", "continue_on_error": True, "items": [
        {"label": label, "args": ["track-a", "probe", "--label", label, "--task", "HO-A", "--prompt-version", "v3",
                                  "--effort", "high", "--num-predict", "30720"]}]}


def trackc_candidate2() -> dict:
    """Compact Track C on development tasks after candidate 2 (Qwen 14B unless stated), cheapest cells first.

    Plan-only replays keep candidate 1's worker flags so they match the 7B (15/24) and 14B (23/24) replays of the
    same saved plan; planner-driven cells use candidate 2. Track A effort probes share one generous budget."""
    items: list[dict] = []
    qwen35 = ("--worker-temperature", "default", "--worker-top-p", "default")
    for label, worker, extra in (("q1_5b", "qwen2.5-coder:1.5b", ()), ("q3b", "qwen2.5-coder:3b", ()),
                                 ("qwen35_2b_nothink", "qwen3.5:2b-q4_K_M", ("--worker-think", "false", *qwen35)),
                                 ("qwen35_2b_think", "qwen3.5:2b-q4_K_M", ("--worker-think", "true", *qwen35))):
        items.append(replay_item(f"tc_replay_A13_{label}", f"exp8_tc_replayA13_BILLING_{label}_r1", worker, *extra))
    for probe in effort_probes():  # Low / Medium on every dev task and High on DEV-DEBUG, same 30,720 budget
        label = probe["label"].replace("A14_", "A15_")
        args = [label if a == probe["label"] else a for a in probe["args"]]
        items.append({"label": label, "args": [*args, "--num-predict", "30720"]})
    for task in ("DEV-BILLING", "DEV-CONTROL"):  # does planning help? request alone / generic team / adaptive High
        items.append(run_item(f"tc_direct_{short(task)}", f"exp8_tc_direct_{short(task)}_q14b_r1", task, "direct",
                              planner=False, candidate=CANDIDATE_2))
        items.append(run_item(f"tc_generic_{short(task)}", f"exp8_tc_generic_{short(task)}_q14b_r1", task,
                              "generic_team", planner=False, candidate=CANDIDATE_2))
        # DEV-BILLING seed 42 is the combined success (exp8_dev_e2e_BILLING_high_q14b_ck2_r1); seed 43 samples anew.
        seed = "43" if task == "DEV-BILLING" else "42"
        items.append(run_item(f"tc_adaptive_high_{short(task)}", f"exp8_tc_adaptive_high_{short(task)}_q14b_s{seed}",
                              task, "adaptive", "--effort", "high", "--seed", seed, candidate=CANDIDATE_2))
    for effort in ("low", "medium"):  # does effort matter? only the planner's effort changes
        items.append(run_item(f"tc_adaptive_{effort}_BILLING", f"exp8_tc_adaptive_{effort}_BILLING_q14b_r1",
                              "DEV-BILLING", "adaptive", "--effort", effort, candidate=CANDIDATE_2))
    items.append(replay_item("tc_replay_A13_q14b_free_delegation", "exp8_tc_replayA13_BILLING_q14b_freedeleg_r1",
                             "qwen2.5-coder:14b", "--dispatch", "free_delegation"))
    items.append(run_item("tc_forced_team_CONTROL", "exp8_tc_forced3_CONTROL_q14b_r1", "DEV-CONTROL", "forced_team",
                          "--effort", "high", "--forced-min-workers", "3", candidate=CANDIDATE_2))
    items.append(run_item("tc_replan_demo_BILLING_q7b", "exp8_tc_replan_BILLING_high_q7b_r1", "DEV-BILLING", "adaptive",
                          "--effort", "high", "--worker", "qwen2.5-coder:7b", candidate=CANDIDATE_2))
    items.append(run_item("tc_adaptive_high_IMPORT", "exp8_tc_adaptive_high_IMPORT_q14b_r1", "DEV-IMPORT", "adaptive",
                          "--effort", "high", candidate=CANDIDATE_2))
    return {"id": "trackc_c2_1", "continue_on_error": True, "items": items}


# Candidate 3. Development: the candidate-2 confirmation tasks whose replans failed (development since J47).
# Confirmation: the third sealed set (authored independently on 12-18, 06:41-07:13, while candidate 2's confirmation was
# still running; never read by the researcher), first attempts with direct references, then repeats with the next seed.
DEV_C3_TASKS = ("HO2-B", "HO2-A")
CONFIRMATION_C3_TASKS = (("HO3-A", 42), ("HO3-B", 42), ("HO3-C", 42), ("HO3-CONTROL", 42))


def dev_candidate3() -> dict:
    items = [run_item(f"dev_c3_{_tag(task)}", f"exp8_dev_c3_{_tag(task)}_q14b_r1", task, "adaptive", "--effort", "high",
                      "--seed", "42", candidate=CANDIDATE_3) for task in DEV_C3_TASKS]
    return {"id": "dev_c3_1", "continue_on_error": True, "items": items}


def dev_candidate3_worker_prompt() -> dict:
    """Worker prompt w4 (w3 + write the brief's checks and the request's examples as a test file before DONE; the
    request wins over a brief that contradicts it) on the same saved plan as w3, round 0 only (journal J56): the
    plan of exp8_dev_c3_ho2_b_q14b_r1, where no worker wrote tests, the team-test gate had nothing to run, the
    public gate passed and 4 of 27 hidden tests failed. A second w3 replay estimates replay-to-replay variance."""
    items = []
    for prompt in ("w4", "w3"):
        args = ["replay-plan", "--from-run", "exp8_dev_c3_ho2_b_q14b_r1", "--run-id",
                f"exp8_dev_c3_replay_ho2_b_{prompt}_r1", "--max-replans", "0", *CANDIDATE_3["worker"],
                "--worker-prompt", prompt]
        items.append({"label": f"dev_c3_replay_ho2_b_{prompt}", "args": args})
    return {"id": "dev_c3_2", "continue_on_error": True, "items": items}


def dev_candidate3_test_review() -> dict:
    """Host-enforced test writing (worker spec review "t1", journal J58) on the same saved plan, round 0 only: w4's
    prompt-only checking rule was ignored by 14B (no worker wrote a test file)."""
    args = ["replay-plan", "--from-run", "exp8_dev_c3_ho2_b_q14b_r1", "--run-id", "exp8_dev_c3_replay_ho2_b_t1_r1",
            "--max-replans", "0", *CANDIDATE_3["worker"], "--spec-review", "t1"]
    return {"id": "dev_c3_3", "continue_on_error": True, "items": [{"label": "dev_c3_replay_ho2_b_t1", "args": args}]}


def dev_candidate3_end_to_end() -> dict:
    """Candidate 3 with t1, end to end before freezing (journal J59): HO2-B, where no worker wrote tests and the gate
    passed early (J56), and DEV-BILLING, the first combined success, to check that t1 does not break a passing case."""
    items = [run_item(f"dev_c3t1_{_tag(task)}", f"exp8_dev_c3t1_{_tag(task)}_q14b_r1", task, "adaptive", "--effort",
                      "high", "--seed", "42", candidate=CANDIDATE_3_T1) for task in ("HO2-B", "DEV-BILLING")]
    return {"id": "dev_c3_4", "continue_on_error": True, "items": items}


def _c3_item(task: str, seed: int, repeat: int) -> dict:
    return run_item(f"c3_adaptive_high_{_tag(task)}_r{repeat}", f"exp8_c3_adaptive_high_{_tag(task)}_q14b_r{repeat}",
                    task, "adaptive", "--effort", "high", "--seed", str(seed), candidate=CANDIDATE_3)


def confirmation_candidate3() -> dict:
    items = [_c3_item(task, seed, 1) for task, seed in CONFIRMATION_C3_TASKS]
    for task, _ in CONFIRMATION_C3_TASKS:
        items.append(run_item(f"c3_direct_{_tag(task)}", f"exp8_c3_direct_{_tag(task)}_q14b_r1", task, "direct",
                              planner=False, candidate=CANDIDATE_3))
    return {"id": "confirm_c3_1", "continue_on_error": True, "items": items}


def confirmation_candidate3_repeats() -> dict:
    return {"id": "confirm_c3_2", "continue_on_error": True,
            "items": [_c3_item(task, seed + 1, 2) for task, seed in CONFIRMATION_C3_TASKS]}


def trackc_candidate3() -> dict:
    """Track C under the final candidate: trackc_c2_1's cells with new run ids (exp8_tc3_). Run cells swap candidate
    2's flag block for candidate 3's and keep their item-specific flags; plan replays keep their fixed worker flags
    (comparable with the earlier 7B and 14B replays of the same plan); the candidate-independent Track A effort
    probes keep their labels (a recorded probe is skipped)."""
    items = []
    for item in trackc_candidate2()["items"]:
        args = list(item["args"])
        if args[0] == "track-a":
            items.append(item)
            continue
        args = [a.replace("exp8_tc_", "exp8_tc3_") for a in args]
        if args[0] == "run":
            start = args.index("--max-replans") + 2
            planner_used = args[start:start + len(CANDIDATE_2["planner"])] == CANDIDATE_2["planner"]
            block = (CANDIDATE_2["planner"] if planner_used else []) + CANDIDATE_2["worker"]
            assert args[start:start + len(block)] == block, f"unexpected trackc_c2_1 item layout: {item['label']}"
            args = args[:start] + (CANDIDATE_3["planner"] if planner_used else []) + CANDIDATE_3["worker"] + \
                args[start + len(block):]
        items.append({"label": item["label"].replace("tc_", "tc3_", 1), "args": args})
    return {"id": "trackc_c3_1", "continue_on_error": True, "items": items}


# Candidate 4. Development: the task whose High run took 26.8 hours under candidate 3 (J72), then the second sealed set's
# development tasks. Confirmation: the fourth sealed set (authored independently on 12-26; never read by the researcher).
DEV_C4_TASKS = ("HO2-B", "DEV-BILLING", "HO2-A")
CONFIRMATION_C4_TASKS = ("HO4-A", "HO4-B", "HO4-C", "HO4-CONTROL")


def dev_candidate4() -> dict:
    """Repeat 4: repeats 1 to 3 ran on earlier versions of candidate 4 (J80, J83, J87-J88)."""
    return {"id": "dev_c4_4", "continue_on_error": True, "items": [
        run_item(f"dev_c4_{_tag(task)}_r4", f"exp8_dev_c4_{_tag(task)}_q14b_r4", task, "adaptive", "--effort", "high",
                 "--seed", "42", candidate=CANDIDATE_4) for task in DEV_C4_TASKS]}


def confirmation_candidate4(repeat: int = 1) -> dict:
    """First attempts (seed 42) with direct references, or the repeats with the next seed."""
    items = [run_item(f"c4_adaptive_high_{_tag(task)}_r{repeat}", f"exp8_c4_adaptive_high_{_tag(task)}_q14b_r{repeat}",
                      task, "adaptive", "--effort", "high", "--seed", str(41 + repeat), candidate=CANDIDATE_4)
             for task in CONFIRMATION_C4_TASKS]
    if repeat == 1:
        items += [run_item(f"c4_direct_{_tag(task)}", f"exp8_c4_direct_{_tag(task)}_q14b_r1", task, "direct",
                           planner=False, candidate=CANDIDATE_4) for task in CONFIRMATION_C4_TASKS]
    return {"id": f"confirm_c4_{repeat}", "continue_on_error": True, "items": items}


if __name__ == "__main__":
    import sys

    wanted = set(sys.argv[1:]) or {"trackc_dev_2"}
    for spec in (host_arms(), dev_matrix(), heldout(), dev_candidate2(), dev_candidate2b(), dev_candidate2c(),
                 confirmation_candidate2(), confirmation_candidate2_repeats(), trackc_candidate2(), check_bench_batch(),
                 check_bench_batch_2(), hoa_plan_probe(), dev_candidate2d(), dev_candidate2e(), dev_candidate3(),
                 dev_candidate3_worker_prompt(), dev_candidate3_test_review(), dev_candidate3_end_to_end(),
                 confirmation_candidate3(), confirmation_candidate3_repeats(), trackc_candidate3(),
                 dev_candidate4(), confirmation_candidate4(), confirmation_candidate4(2)):
        if spec["id"] not in wanted:
            continue
        path = HERE / f"{spec['id']}.json"
        path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {path} ({len(spec['items'])} items)")
