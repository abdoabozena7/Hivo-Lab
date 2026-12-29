"""Freeze records for the Experiment 8 candidate configurations (held-out evaluation must run on these exact files).

Usage: python experiments/local_adaptive/freeze.py write | verify [--candidate 1|2|3|4]
       python experiments/local_adaptive/freeze.py verify-archive --candidate 1|2|3|4 --dir <folder with the archived modules>
A record holds the newline-normalized SHA-256 of every package module, the prompt versions in use with their
hashes, the exact CLI flags of the candidate and the raw hashes of the sealed held-out files (never read by the
researcher). Candidate 1 -> FROZEN_CANDIDATE.json, candidates 2 and 3 -> FROZEN_CANDIDATE_2/3.json: their evaluations
predate later changes, so they no longer verify against the package; `verify-archive` checks the archived copy of
their modules (results/local_adaptive/raw/frozen_sources/candidate<N>/). Candidate 4 -> FROZEN_CANDIDATE_4.json.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RECORDS = {"1": HERE / "FROZEN_CANDIDATE.json", "2": HERE / "FROZEN_CANDIDATE_2.json", "3": HERE / "FROZEN_CANDIDATE_3.json",
           "4": HERE / "FROZEN_CANDIDATE_4.json"}
SEALED = {"1": ("fixtures_heldout.py",), "2": ("fixtures_heldout.py", "fixtures_heldout2.py"),
          "3": ("fixtures_heldout.py", "fixtures_heldout2.py", "fixtures_heldout3.py"),
          "4": ("fixtures_heldout.py", "fixtures_heldout2.py", "fixtures_heldout3.py", "fixtures_heldout4.py")}
# Sealed sets are hashed by their own raw digests (authored independently, never read by the researcher).
SKIP = {"fixtures_heldout.py", "fixtures_heldout2.py", "fixtures_heldout3.py", "fixtures_heldout4.py"}

_WORKER_FLAGS = ["--worker", "qwen2.5-coder:14b", "--worker-prompt", "w3", "--feedback", "f4", "--done-check",
                 "scoped", "--stagnation-limit", "3", "--stagnation-revisits", "on", "--stagnation-outcome-revisits",
                 "on", "--spec-review", "off"]
_C2_WORKER_FLAGS = [*_WORKER_FLAGS, "--scope-policy", "plan_owns_shared", "--runtime-retries", "2",
                    "--escalate-temperature", "0.7", "--escalate-after", "2", "--escalate-top-p", "1.0",
                    "--team-tests", "on"]
CANDIDATE_FLAGS = {
    "1": {
        "planner": ["--effort", "high", "--prompt-version", "v3", "--replan-version", "r3", "--max-replans", "2",
                    "--check-writer-effort", "medium", "--check-writer-version", "k2"],
        "worker": [*_WORKER_FLAGS, "--scope-policy", "plan_owns"],
    },
    # Candidate 2 = candidate 1 plus the changes registered in journal J30-J35 (planner output headroom fitted to the
    # loaded context; files no assignment owns stay writable), transient runtime retries (J31) and worker sampling
    # escalation while a session makes no progress (J32, J34), without planner checks (the check bench, J36-J37,
    # showed medium/low check writers write wrong gating checks in 5-10 of 18 development briefs and High rarely
    # answers complex briefs within budget) and with the team's own tests in the integration gate (J39).
    "2": {
        "planner": ["--effort", "high", "--prompt-version", "v3", "--replan-version", "r3", "--max-replans", "2",
                    "--num-predict", "30720", "--output-budget", "fit"],
        "worker": _C2_WORKER_FLAGS,
    },
    # Candidate 3 = candidate 2 with room for High replans: a 49,152-token planner context (fitted output budget up to
    # 45,056; on the replan bench, J49-J53, this turned 2 of 3 over-budget replans into answers), one planner resample
    # when a plan or replan stops at its budget or returns no visible answer, hard ceilings that fit this host's
    # slowest observed speeds (J48), and the plan-reader fixes for bold brief-field sub-sections and colon-less files
    # labels (J51). Host-enforced test writing (spec review t1) was tried and rejected (J58-J60): 14B's own checks were
    # wrong in 24-44% of cases and the done-check trapped owners on them.
    "3": {
        "planner": ["--effort", "high", "--prompt-version", "v3", "--replan-version", "r3", "--max-replans", "2",
                    "--num-ctx", "49152", "--num-predict", "45056", "--output-budget", "fit",
                    "--planner-hard-ceiling", "60000", "--planner-resamples", "1"],
        "worker": [*_C2_WORKER_FLAGS, "--worker-hard-ceiling", "9000"],
    },
    # Candidate 4 = candidate 3 plus the decision step (decider.py; J77-J79): gpt-oss Low works out the value a failing
    # worker-written test should expect; a test judged wrong leaves the gate and a confirmed bug goes to a worker before
    # a High replan is spent. Before the gate opens, gpt-oss Low also writes tests from the request alone, and a
    # difference the blind decider confirms is a bug (request_tests.py; J80-J82). Workers are held to the given tests only (the
    # wrong tests of J72-J76 trapped them), and a session that breaks passing public tests is undone and retried (J69).
    # Failing given tests get a diagnosis in words from gpt-oss Low and cheap fix rounds before a High replan; a session
    # that only repeats itself ends; the worker's model is reloaded before each session, because the server's prompt cache
    # pushed it out of memory (diagnosis.py; J83-J86). Only failing given tests can lead to a High replan; every other
    # finding goes to a worker once, and a session that breaks a rule the code already followed is undone (J87-J88).
    "4": {
        "planner": ["--effort", "high", "--prompt-version", "v3", "--replan-version", "r3", "--max-replans", "2",
                    "--num-ctx", "49152", "--num-predict", "45056", "--output-budget", "fit",
                    "--planner-hard-ceiling", "60000", "--planner-resamples", "1", "--decider-effort", "low",
                    "--max-decision-fixes", "2", "--request-tests", "q1", "--public-fixes", "3", "--diagnose", "on",
                    "--replan-on", "given"],
        "worker": [*_C2_WORKER_FLAGS, "--worker-hard-ceiling", "9000", "--done-check", "given",
                   "--undo-regressions", "on", "--feedback", "f5", "--retry-unfinished", "on", "--stop-on-repeat", "on",
                   "--fresh-worker-sessions", "on", "--worker-mmap", "on", "--worker-num-gpu", "18"],
    },
}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def module_digests(folder: Path) -> dict[str, str]:
    return {p.name: _digest(p) for p in sorted(Path(folder).glob("*.py")) if p.name not in SKIP}


def snapshot(candidate: str = "1") -> dict:
    sys.path.insert(0, str(HERE.parents[1]))
    from experiments.local_adaptive.planner import CHECK_WRITER_PROMPTS, PLANNER_PROMPTS, REPLAN_PROMPTS
    from experiments.local_adaptive.types import sha256_text
    from experiments.local_adaptive.worker import WORKER_SYSTEM_PROMPTS

    def raw(name: str) -> str | None:
        path = HERE / name
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None

    data = {
        "files": module_digests(HERE),
        "heldout_fixtures_sha256_raw": raw("fixtures_heldout.py"),
        "prompts": {"planner_v3": sha256_text(PLANNER_PROMPTS["v3"]), "replan_r3": sha256_text(REPLAN_PROMPTS["r3"]),
                    "check_writer_k2": sha256_text(CHECK_WRITER_PROMPTS["k2"]),
                    "worker_w3": sha256_text(WORKER_SYSTEM_PROMPTS["w3"])},
        "flags": CANDIDATE_FLAGS[candidate],
    }
    if "fixtures_heldout2.py" in SEALED[candidate]:
        data["heldout2_fixtures_sha256_raw"] = raw("fixtures_heldout2.py")
    if "fixtures_heldout3.py" in SEALED[candidate]:
        data["heldout3_fixtures_sha256_raw"] = raw("fixtures_heldout3.py")
    if "fixtures_heldout4.py" in SEALED[candidate]:
        data["heldout4_fixtures_sha256_raw"] = raw("fixtures_heldout4.py")
    return data


def _option(argv: list[str], name: str, default: str | None = None) -> str | None:
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def main(argv: list[str]) -> int:
    candidate = _option(argv, "--candidate", "1") or "1"
    if candidate not in RECORDS:
        print(f"unknown candidate {candidate!r}; expected one of {sorted(RECORDS)}")
        return 2
    record = RECORDS[candidate]
    if argv[:1] == ["write"]:
        record.write_text(json.dumps(snapshot(candidate), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {record}")
        return 0
    stored = json.loads(record.read_text(encoding="utf-8"))
    if argv[:1] == ["verify-archive"]:
        folder = _option(argv, "--dir")
        if not folder:
            print("verify-archive needs --dir")
            return 2
        current_files = module_digests(Path(folder))
        changed = sorted(k for k in set(stored["files"]) | set(current_files)
                         if stored["files"].get(k) != current_files.get(k))
        print(json.dumps({"ok": not changed, "candidate": candidate, "archive": folder, "changed_files": changed}))
        return 0 if not changed else 1
    current = snapshot(candidate)
    changed = sorted(k for k in set(stored["files"]) | set(current["files"])
                     if stored["files"].get(k) != current["files"].get(k))
    keys = ("heldout_fixtures_sha256_raw", "heldout2_fixtures_sha256_raw", "heldout3_fixtures_sha256_raw",
            "heldout4_fixtures_sha256_raw", "prompts", "flags")
    other = [k for k in keys if (k in stored or k in current) and stored.get(k) != current.get(k)]
    print(json.dumps({"ok": not changed and not other, "candidate": candidate, "changed_files": changed,
                      "changed": other}))
    return 0 if not changed and not other else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
