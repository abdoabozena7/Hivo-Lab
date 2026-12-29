# Hivo Lab · Experiment 7 · Adaptive prompt generation

You are the lead coding agent in the Hivo Lab repository. Use your multi-agent capabilities to implement this experiment, run it, independently check the results, and return a review package. Start by inspecting the repository and the available runtimes. Continue through execution and reporting without waiting for a review of the plan.

## The workflow to reproduce

I give ChatGPT a software task and tell it I have a coding agent that supports multiple agents. ChatGPT writes one tailored prompt. I paste it into the coding agent, which explores the repository, decides how to delegate, implements, tests, and corrects its work. I want to know whether this helps me get more correct solutions with less supervision, and what it costs.

**The primary test is the handoff from a task-only planner to an autonomous coding agent.** The planner writes instructions in ordinary language. It has no repository access, tools, file list, examples from the benchmark, or test feedback. The coding agent owns all execution decisions. Give it the generated prompt verbatim. No JSON conversion, manual cleanup, model-written permissions, or mandatory team structure.

Answer three questions separately.

1. Does a tailored prompt improve verified completion over the original task and a strong reusable prompt?
2. Does giving the planner a small amount of public repository context help further?
3. Why did high reasoning produce no usable plans in Experiment 6? Test the effects of effort, output format, generation limit, and timeout before drawing conclusions about planning ability.

## How to use your frontier agents

Split independent work across fresh agents as capacity allows. Give each one a clear file boundary and a deliverable. You own integration, the frozen protocol, scheduling, and the final report.

| Workstream | Assignment |
|---|---|
| Method and fixtures | Design balanced tasks, public workspaces, sealed tests, golden solutions and scoring rules. Keep held-out material isolated from developers tuning prompts. |
| Planner and executor | Implement the five conditions below, plain-text handoff, and a shared executor with real multi-agent capabilities. |
| Runtime and diagnostics | Inspect effective provider settings, build the reasoning study and collect timing, usage, stop reasons and resource data. |
| Evaluation and reporting | Implement paired comparisons, failure attribution, trace views or static reports, and reproducible exports. |
| Independent audit | Have a fresh agent check isolation, prompt fidelity, configuration, scoring and arithmetic from raw records. Keep it independent of the implementation being audited. |

Separate the agents **building the lab** from the agents **being evaluated**. Never give an evaluated agent the lab checkout, this document, previous attempts, scoring code, hidden tests, answers, or the parent's conversation history. Verify what a fresh child actually inherits. If the native agent system cannot isolate a trial, use a clean external runner or label the result an exploratory demonstration.

## Start from the existing project

- Record the starting Git revision and working tree. Read `README.md`, `ORGANIZATION_DESIGN_PROTOCOL.md`, `ORGANIZATION_DESIGN_REPORT.md` and `EXP6_INDEPENDENT_AUDIT_REPORT.md`.
- Inspect `experiments/organization_design/{experiment,engine,schema}.py`, the qualification evaluator, and `core/{models,runtime,metrics,runner,observability,tools}.py`. Check for hard-coded model names, context overrides, per-call caps and retry paths.
- Keep Experiments 1–6, their frozen manifests and historical evidence intact. Prefer additive code under `experiments/adaptive_prompting/` with tests and an isolated results directory. Reuse verified infrastructure where it preserves the workflow.
- Inventory accessible planner and executor models, agent delegation tools, context limits, usage telemetry, local hardware and any approved cost limits. Use already authorized resources. Do not buy credits, obtain new credentials, upload private repositories, or change global model settings.

## Study 1 · Does the user's workflow work?

### Execution profiles

Prioritize a genuine frontier planner and a coding agent with native delegation when available. Use fresh, isolated planner and executor sessions even if both use the same model. Record exact model IDs, versions if available, environment, allowed tools and capabilities. Call a run a ChatGPT reproduction only when that is the actual planner used.

Also run a separate local comparison with `gpt-oss:20b` through Ollama when available. Keep local and frontier results separate. A local approximation cannot establish what a frontier coding agent would do. If one profile is unavailable, run the other and explain the gap. A local executor may schedule real agent roles sequentially on one GPU. Identify logical delegation and physical concurrency separately.

### Five conditions

Use the same downstream coding agent, access to public files, delegation capability, tools, verification rules, and execution settings across A–D. Direct input still allows delegation. Do not force a single-agent baseline.

| Arm | What the coding agent receives |
|---|---|
| A · Direct | The original task exactly as supplied. |
| B · Static | The fixed instructions below followed by the original task. No planner call. |
| C · Task-only adaptive **(primary)** | The exact text produced by the planner below. The planner sees only the fixed capability description and the original task. |
| D · Context-aware adaptive | The same planner and instructions as C, plus a deterministic, size-capped public repository snapshot. Record its selection rule and hash. |
| E · Strict organization | A matched reference using the Experiment 6 executable JSON design, validation and scheduling path. Hold the worker model and tools fixed where possible. Report runtime differences and treat E as a system comparison when execution differs. |

**Freeze this reusable instruction for B.**

> Complete the task below autonomously. Inspect the repository and its conventions first. Delegate independent work when useful, coordinate shared interfaces, integrate the changes, run relevant tests, and correct problems you find. Preserve existing behavior outside the requested scope. Report what changed, what you verified and any unresolved issues. Ask for help only when genuinely blocked.

**Use this exact planner prompt for C.** Replace only the task placeholder. Use a matching, truthful capability description across all tasks in each profile.

```text
I have a coding agent that can inspect a repository, edit files, run tests,
and delegate work to multiple agents.

Read my task and write the single best prompt I can paste into that coding
agent so it can complete the work correctly with minimal supervision.

Choose a strategy that fits this particular task. Decide when one agent is
enough and when multiple agents would help. Where useful, explain who should
own what, what can happen in parallel, what depends on other work, and how
to integrate and verify the result. Let the coding agent adapt after it
inspects the repository or encounters unexpected evidence.

Preserve all requirements and constraints. Do not invent repository details.
Do not solve the task, write code, or ask me questions.
Return only the ready-to-paste prompt in natural language.

My task follows.
{task}
```

For D, append the public snapshot in a clearly delimited block. For C and D save the planner input, visible answer, and actual executor input. Verify the handoff with a byte-for-byte comparison. Keep common runtime instructions identical and log them separately. Do not append a second copy of the task to rescue a bad generated prompt. Measure lost requirements, invented constraints and missing verification steps.

The host enforces workspace permissions, budgets, credentials and test isolation. Keep those rules outside the planner's responsibilities. The executor can choose a single agent, create specialists, reassign work, resolve conflicts and run repairs as evidence warrants. Record what actually happened. A prompt proposing three agents is no evidence that three agents ran.

### Tasks and fair comparisons

1. Use a small development pilot covering a simple bug, a multi-file change and a coordination-heavy task. Confirm all arms work technically. Include a deliberately failed public check to exercise recovery. Keep pilot scores separate.
2. Prepare 12 fresh held-out tasks, three each for localized fixes, multi-file contracts, independent workstreams requiring integration, and debugging or regression-sensitive changes. Include realistic tasks where passing the public tests alone is insufficient. Verify that the baseline fails the intended requirement and the gold solution passes. Existing Experiment 6 tasks may be used for diagnostics only.
3. Before held-out execution, save a versioned protocol and manifest with hashes of fixtures, prompts, model settings, budgets, scoring code, schedule, retry rules and primary comparisons. Keep hidden tests outside all model-visible workspaces. Use fresh state for every arm and trial. Never tune against held-out scores.
4. Target three repeats per task and arm, using seeds 42, 43 and 44 where supported. Otherwise record independent trial IDs and lack of seed control. Counterbalance arm order within each task and repeat. The full five-arm design is 180 executions per profile. Estimate runtime and cost from the pilot before scaling. If capacity is limited, prioritize complete paired A/B/C blocks across tasks, then D/E and repetitions. Freeze the reduced schedule before scoring and state what remains untested.
5. For the main user-workflow comparison, give A–D identical downstream execution limits. Account separately for every planner call and include it in total cost and wall time. For a second matched-total-budget comparison, charge planning to the same end-to-end allowance as execution. Rerun those cells under the actual limits and report both designs separately. If provider accounting cannot support this comparison, mark it unavailable.
6. Require zero human corrections during scored attempts. Log requests for help, blockers and any intervention. Track automatic repairs separately. Keep safety boundaries intact. Do not silently fall back to a different model, prompt or arm.

## Study 2 · Diagnose reasoning effort and budget

Experiment 6 recorded 13 length stops and 11 planning timeouts across 24 high-effort attempts, with no visible plan and no worker execution. The designer had a 1,536-token generation cap and a 150-second call deadline. The 600-second whole-task setting retained both limits. Verify these findings against available traces. If the ignored local database is absent, distinguish report-derived facts from independently reproduced observations.

Use `gpt-oss:20b` and matched public development tasks. Run planning only first so execution quality cannot mask planning failures.

1. Replay the original strict designer prompt and original settings as a control. Include low, medium and high. Capture the **effective** provider request after all wrappers and overrides.
2. Cross reasoning effort `low / medium / high` with generation caps `1536 / 4096 / 8192` for both a natural-language prompt and strict JSON. Give both formats the same task and public context for this diagnostic. Hold model artifact, sampling, seed, placement and context constant where technically possible. This diagnostic is separate from task-only C.
3. Set a common context window that fits the complete input plus the largest generation allowance and overhead. Verify actual capacity. Calibrate a generous per-call deadline from measured throughput and keep it constant for the token sweep. Compare the original 150-second deadline with the generous deadline at the same 1,536-token cap. Report confounds if changing context also changes placement or throughput.
4. Start with two development cases of different complexity. Expand matched blocks if feasible. For every cell record requested and effective limits, time to first visible answer if observable, completion time, token counts, visible output length, stop reason, validity, semantic usefulness and whether execution could begin. Keep unavailable counters null. Do not collect private reasoning or infer its exact token count from silence.
5. Score plan quality against a frozen, format-independent rubric covering requirement preservation, appropriate delegation, dependencies, integration, verification and recovery. Score JSON validity and admission separately. Have a blinded reviewer assess useful content without seeing effort labels or final coding outcomes.

The key diagnostic is whether high effort begins returning useful answers when limits are relaxed, and whether the same constraints affect plain text and JSON differently. If a cap is silently clipped, the larger-budget condition was not tested. Do not infer that high reasoning is intrinsically worse from incomplete responses.

## Evidence and decision rules

The primary outcome is **verified task completion without human intervention**. Use the same independent sealed evaluator for all arms, including hidden behavioral tests, regression checks, protected-file checks and task-specific acceptance criteria. Never use an agent's success claim as the verdict.

Report C versus A and C versus B first. C versus B tests whether tailoring adds value beyond a strong generic prompt. Report D versus C and comparisons to E separately. Break results down by task complexity and execution profile.

- Report planned, attempted, evaluable, passed, failed, unavailable and unrun counts. Distinguish enforced timeouts, empty answers, invalid plans, worker failures, failed integration and failed verification. Keep missing infrastructure measurements separate from observed failures.
- Show paired wins, losses, both-pass and both-fail counts on the same task and repeat. Include planned yield, matched success rates, percentage-point differences and uncertainty clustered by task. Report practical limits of small samples. Never select the best repeat or pool profiles.
- Measure planner and worker time, tokens, cost where known, total wall time, successful tasks per hour, actual agents spawned, handoffs, revisions, automated repairs and help requests. Include failed attempts in cost totals.
- Show at least one improvement and one regression when present. For each, include the original task, exact generated prompt, actual delegation, decisive execution evidence, final diff and independent verdict. If no such case exists, say so.
- A result where C beats A but ties B supports better instructions. Evidence for task-specific tailoring requires C to improve on B. Treat faster completion, reduced supervision and higher correctness as distinct outcomes. If evidence is mixed, report it as inconclusive.

## What to deliver for review

1. Working code, automated tests and copyable commands for preflight, pilot, full run, resume, replay and report generation. Test handoff fidelity, effort propagation, cap and timeout enforcement, data isolation, scoring, cancellation and checkpoint recovery.
2. `EXPERIMENT_7_PROTOCOL.md` and the frozen manifest. Include the exact models and capabilities used, budget definitions, deviations and reproducible schedule.
3. `EXPERIMENT_7_REPORT.md` with a one-page verdict, paired results, reasoning matrix, cost and autonomy comparisons, failure breakdown and case walkthroughs.
4. A sanitized local evidence package with a run index, per-trial JSON or JSONL, summary CSV, generated prompts, traces, diffs and checksums. Exclude secrets and hidden test contents. Keep large raw artifacts separate from source control.
5. `EXPERIMENT_7_AUDIT.md` from an independent reviewer who recomputes scores from raw evidence, checks for leakage, verifies exact prompt handoffs, and replays a representative pass and failure where available.

Run the existing regression suite and any relevant frontend build. Preserve existing research records by using an isolated test database and export directory. Report exact commands and outcomes. If a provider or runtime is unavailable, complete all independent work and provide the specific blocker, missing cells and resume command. Never present simulated or projected outcomes as empirical results.

Finish with a concise review brief explaining whether the user's actual workflow was reproduced, which strategy worked best on which tasks, what the reasoning study established, how much supervision was needed and what is still uncertain. Link the evidence. Leave any Mini Hivo integration or change of defaults for our review.
