# Hivo Lab · Experiment 8 · Local GPT-OSS planning and sequential Qwen workers

Copilot, own this as an iterative engineering investigation. Build the system, run it locally, inspect what it actually did, change what failed, and run it again. Deliver working code, reproducible runs and evidence for review. A benchmark table alone does not complete the assignment.

## Who does what

**Copilot and its frontier agents are the researchers and software developers. Hivo runs entirely on local models.** Use your strongest available agents to inspect the implementation, build the harness, diagnose failures, improve generic prompts and audit the evidence. Use independent workstreams for runtime, orchestration, fixtures and verification, then integrate their work.

During every measured Hivo trial, use only already installed local models through the local Ollama service or another explicitly local, verified runtime using the installed weights. No hosted planner, executor, reviewer, judge, fallback or frontier comparison. Do not let Copilot solve the task, write the measured plan, supply a patch, or coach a worker mid-trial. Researcher changes happen **between** trials. Do not send trial data to cloud inference or invoke Codex CLI as an experimental subject.

## The product I want to see working

I give Hivo a normal software request. Local `gpt-oss:20b` with **High reasoning** writes a task-specific plan in natural language. Hivo saves the plan, unloads GPT-OSS, loads a smaller Qwen coding model and dispatches the work to separate worker sessions, one at a time on my GPU. Workers implement, integrate, test and repair. If the team needs a different plan, Hivo can switch back to the local planner with public evidence, then resume the workers. I should not need to supervise the run.

**Prove feasibility first.** Time, token usage and model swaps are diagnostics. Do not optimize them at the expense of a working demonstration. Separate these claims in the report.

1. **High can plan** when a verified local High request returns a complete, useful, task-specific, actionable plan.
2. **Adaptive execution works** when different tasks get appropriate divisions of work, at least two independent small-model sessions do substantive work on a genuinely decomposable task, and their integrated result passes independent tests.
3. **The combined system works** when both happen in the same fresh end-to-end run with no manual rescue. Prove that the High plan caused the actual dispatch. A Medium plan, cached plan, hard-coded team or planner-written implementation cannot count as this result.
4. **Repeatability and comparative advantage** are separate questions. One success proves possibility. It does not prove reliability or superiority.

## Start with the failure we already have

Read `EXPERIMENT_7_REPORT.md`, `EXPERIMENT_7_AUDIT.md`, the relevant traces from `results/adaptive_prompting/exp7.db` in read-only mode, and the actual code. Record the current Git revision, local changes and model inventory. Preserve old experiments, databases and frozen manifests. Build Experiment 8 separately, preferably under `experiments/local_adaptive/`, with its own ignored raw results, checkpoints and database. Reuse proven components where appropriate.

- In Experiment 7, inspect `experiments/adaptive_prompting/executor.py` at `run_local_planner`, `_exec_delegate_agent`, and the C/D execution path. The same local worker profile was passed into planning and execution. Separate planner identity, worker identity, sampling, context, deadlines and turn settings all the way down to the actual request.
- Replay the **development diagnostic** from `exp7_s1_local_heldout_s42`, `AP-H08`, `arm_c_task_only`. The saved local plan called for warehouse and license work followed by checkout integration. One child was actually launched, used five turns, and changed no files. Find the first broken step. Use this known case for debugging only. Inspect the default five-turn child limit and eight-turn clamp, parent limits, tool adapters and shared ledgers.
- In Experiment 7, High at temperature zero gave no visible answer in 24 attempts. One exploratory High call at temperature 1 returned a plan after 7,806 generated tokens and about 838 seconds on AP-D03. Reuse the exact successful public input and effective request as a positive-control replay. Recover it from `exp7_study2_exploratory_high_t1_nl`. Reproduce its actual settings before varying them. The original run left `top_p` at the runtime default.
- Check `core/models.py`, `core/runtime.py`, `experiments/organization_design/engine.py` and `experiments/adaptive_prompting/study2.py` for hidden overrides. Verify actual model IDs, context, thinking mode, sampling, generation limits and timeouts on the final request. Test CLI settings through to the transport. A requested setting that never reached the runtime is an invalid comparison.

## Work like an experimental scientist

Run this loop autonomously on development tasks. Do not wait for me to read a report and tell you what to try next.

1. State one failure, the first point where behavior diverged from the goal, and a falsifiable explanation. Inspect the actual planner prompt, visible plan, task assignments, tool calls, edits and test results.
2. Choose the smallest discriminating change. Version the prompt or code, record the diff and prediction, then immediately rerun the same public task from a clean workspace. Hold other settings fixed where practical.
3. Compare with the previous run. If behavior changes, repeat and check another task before generalizing. Keep both failures and successes. If a change fails, revise or revert it and test a different explanation.
4. Distinguish model failure, prompt failure, orchestration failure, tooling failure, budget exhaustion, runtime incompatibility and scoring defects. Change the component implicated by evidence. Never change a task's acceptance criteria to create a pass.
5. Keep a short experiment journal with run IDs, hypothesis, changed variable, observed outcome and decision. Maintain the best working configuration separately from exploratory variants.

Do not stop after the first failed sweep, a predetermined retry count, or one lucky answer. If a strategy plateaus, have an independent researcher review the traces and try a materially different approach. Stop on a substantiated technical blocker only after completing other useful work. Checkpoint long runs so an interruption can resume without losing prior evidence.

## Track A · Make local High return a useful plan

Current local inventory includes `gpt-oss:20b` MXFP4, Qwen2.5-Coder 1.5B, 3B, 7B and 14B, and `qwen3.5:2b-q4_K_M`. Recheck installed tags, digests, templates, runtime version and supported capabilities. The host has a 6 GiB laptop GPU and roughly 15 GiB system RAM. Qualify the actual placement before long generations.

- First replay the known High positive control, then use the new task-only planner prompt. Start new High trials with generous room. If feasible, try 16,384 generation tokens inside a 32,768-token context. If this placement cannot run, use the largest verified fit allowing for the entire templated input and output. Raise the working envelope incrementally as evidence warrants. An advertised model context is not proof of host capacity.
- Remove inherited 120/150-second planning deadlines, 1,536/2,048-token output clamps, and 600/900-second ceilings from this feasibility path. Use measured long-run throughput and actual progress. Allow long healthy generations to finish. A timeout should diagnose a genuine stall or transport failure. Watch memory, disk, service health and cancellation. Never leave a hung call spinning indefinitely.
- If a generation ends at `length` with no useful output, check actual context, stop reason and provider settings. Increase headroom where feasible and retest. If repeatedly blank even with ample room, change the hypothesis. Compare temperature 0 and 1, runtime defaults versus explicit `top_p=1`, independent seeds, simpler prompts, and the native local chat template. Change one variable per diagnostic comparison. Check raw final-channel events against the parser and verify the application did not discard a valid answer. Record counts and timings only for private reasoning, never its text.
- If needed, test the same weights through an already available compatible local runtime, with equivalent settings and verified High support. Report runtime changes separately. Never relabel a fallback as High.
- Compare Low, Medium and High on the same public tasks with enough headroom for each. Measure visible completion, requirement preservation, useful decomposition, coherent dependencies, verification and recovery. Keep planning quality separate from whether workers managed to implement the plan.
- Develop the worker pipeline with a real local Low or Medium plan while diagnosing High. Continue High research until the combined goal is met or a reproducible blocker is isolated.

## Track B · Make the plan drive the workers

Use this as **planner prompt v1**. It is deliberately editable during development. Give the planner the user task and real worker capabilities only. The planner owns work allocation. Host code owns scheduling, file permissions, resource controls, validation and model switches.

```text
You are the lead planner for a local team of small coding agents.
I will give you a software request. Write the actual assignments the team
should execute so the task can be completed without my supervision.

Design the team for this specific problem. Find responsibilities that can
be owned independently, shared contracts and dependencies. For work with
separable components, give each component a distinct owner and assign
integration and verification explicitly. Workers run one after another
and have separate memories. They can inspect files, edit code and run tests.

Give each worker a short, self-contained natural-language brief. Explain
the goal, relevant constraints, what to inspect, what it owns, what it needs
from others, what to hand off, and how to check its result. Include a
recovery strategy if the repository differs from assumptions or tests fail.
Preserve all user requirements. Mark unknown details for discovery.
Do not implement the solution or invent repository facts.

Use a short Markdown heading for each assignment, followed by its brief.
Finish with the integration order and acceptance checks.
Return only the plan.

User request
{task}
```

- Use a lightweight reader for the assignment headings and natural-language briefs. Preserve the planner's words. A different heading format should trigger tolerant parsing or a logged local clarification. Do not require the model to author a large JSON organization schema. Never silently manufacture assignments or silently collapse a team to one worker.
- Map each actual assignment to a fresh local worker session. Dispatch from the host instead of hoping a small executor will spontaneously call `delegate_agent`. Save the original plan, parsed assignments, delivered briefs and observed outputs. Show a trace from plan section to worker ID, model digest, tool evidence, patch, test outcome and handoff.
- Start with `qwen2.5-coder:7b` as the primary worker. Separate sessions of the same smaller model can serve different roles. The machine should load only one model at a time. Save state, use the sequential coordinator, check actual unload and residency, batch compatible worker calls, and preserve the workspace and handoffs across switches. Don't evict unrelated live user workloads. Keep logical work independence separate from hardware parallelism.
- Workers receive the original requirements, their brief, relevant public source, dependencies and concise evidence. Avoid resending unrelated history. Give workers enough turns to inspect, edit, test and repair. Use resumable progress and context compaction. Remove Experiment 7's cumulative 16k-token and short wall-time cutoffs from the feasibility path. A tool error or exhausted turn allowance calls for diagnosis and recovery.
- If the plan recommends one agent on every complex task, inspect the prompt immediately. Remove single-agent anchors, ask for ownership boundaries, try a decomposition-first prompt, and rerun. If the plan has multiple assignments but only one executes, debug dispatch. If all roles run but edits fail, inspect tool arguments, source access, context and task granularity. If integration fails, feed the public failure and completed work back to the local planner for a revised plan. Preserve valid contributions.
- Test a deliberately required multi-worker condition to diagnose dispatch separately from planner choice. Label it forced. A genuine adaptive result must also show that the planner varies the work breakdown with the task without a prewritten role graph or fixed agent count. Use simple tasks as controls. Multiple names, idle agents or duplicate work do not establish successful delegation.

## Track C · Compare only the models I can deploy

Once a real plan reaches real workers, build a compact local comparison. Prioritize the combined High → Qwen 7B path before expanding the matrix.

| Question | Matched comparison |
|---|---|
| Does planning help? | Same Qwen worker and tasks, original request alone versus fixed generic team instructions versus GPT-OSS adaptive assignments. |
| Does effort matter? | GPT-OSS Low, Medium and High as planner with the same Qwen worker, common public inputs and generous verified limits. |
| Which worker is sufficient? | Replay the same saved good plan with Qwen2.5-Coder 1.5B, 3B, 7B and 14B, plus Qwen3.5 2B where supported. Then run fresh end-to-end confirmation on promising pairs. |
| Is the plan being followed? | Compare free delegation against host dispatch of the same plan. Record intended assignments, workers actually run, meaningful contributions and successful integration. |
| Does replanning help? | Introduce a real public integration failure on development fixtures. Verify the local planner changes an assignment and the team fixes it without losing completed work. |

Probe supported reasoning modes per model. Qwen2.5-Coder did not advertise thinking on this host. Mark it N/A unless verified otherwise. For Qwen3.5 test the native controls it actually supports. Do not invent Low/Medium/High labels for models without those controls. Keep failed, incompatible, skipped and unrun cells visible. Never pool diagnostic plan replays with fresh end-to-end outcomes.

## Demonstrate, then validate

Use realistic feature requests written like user goals. Include at least one task with independent components and a shared integration contract, one cross-module debugging task and a simple control. Example development request — add resumable background imports with duplicate protection, progress reporting and recovery after a worker crash. Keep the public brief free of a ready-made decomposition. Build independent acceptance tests and check baseline and reference solutions before running models.

Tune freely on development cases. Once the combined pipeline works, freeze that candidate and evaluate it on fresh tasks that the prompt authors did not tune against. Aim for at least three distinct complex tasks with repeat attempts and a simple control. Use clean workspaces, isolated tools, protected tests and a sealed evaluator. Report every first attempt, retry, failure and verified pass. If a held-out case informs the next modification, move it to development and use new cases for confirmation.

In the report distinguish a planner that answered, a useful plan, real worker contributions, successful integration, and independent acceptance. Evaluate scope compliance, regressions, human interventions, observed corrections and help requests. Measure latency and tokens without ranking a correct solution below a failed one for being slow. Use targeted tests for model identity, effort propagation, generation limits, state preservation, dispatch, recovery, isolation and resume. Run regressions against disposable results storage to protect historical records.

## Deliverables for our review

- A runnable local-only pipeline, tests and exact commands for a quick demonstration, a High end-to-end run, comparisons, replay and resume. Include a simple way to submit a new user task.
- `EXPERIMENT_8_JOURNAL.md` with the successive failures, prompt versions, measured changes and reasons for retaining or rejecting each change.
- `EXPERIMENT_8_REPORT.md` with a local-only comparison table and a clear verdict for each goal. Walk through one complete real High → Qwen run from the original task through the actual plan, worker briefs, switches, edits, failures, repairs and sealed test results. If it never succeeded, show the closest attempt and exact remaining blocker.
- `EXPERIMENT_8_AUDIT.md` with independent evidence checks for genuine High, zero hosted inference inside Hivo, real worker identities, fair scoring and no hidden-test leakage. Include local sanitized traces, configs, hashes and per-attempt outcomes. Report any unverifiable claim as such.
- Finish with a short Egyptian Arabic summary of what now works on my machine, what you changed to make it work, what still fails, and which local configuration I can actually use. Leave Mini Hivo integration for our review.
