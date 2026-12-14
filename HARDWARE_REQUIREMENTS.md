# Hivo Lab — Hardware Requirements (Phase II runtime qualification)

Evidence labels used throughout: **MEASURED** = observed on this machine on 2026-12-12 (raw numbers in
`results/runtime_qualification.json`), **DERIVED** = arithmetic on measured or registry values, **EVIDENCE-SUPPORTED
INTERPRETATION** = an explanation that fits several measurements but was not isolated by an intervention or a direct
counter (the measurements it rests on are listed next to it), **UNVALIDATED** = projection for hardware that was not
available, `null` = not measured or not runnable (reason given). All speeds use `num_ctx=4096`, temperature 0, seed 42,
128 generated tokens unless stated, models run one at a time. Reproduce with `python -m core.runtime ...` (see
`core/runtime.py`). This file was revised after Gate Audit #1 (pinned-config smoke tests, paired runtime probe, disk
timeline, evidence labels, direct WDDM and thermal measurements); the revision list is in
`meta.revision_history` of the JSON.

## 1. Reference machine (MEASURED)

| Item | Value |
|---|---|
| OS | Windows 11 Pro, 10.0.26300 |
| CPU | AMD Ryzen 7 6800H, 8 cores / 16 threads (llama.cpp used 8 threads, AVX2 `ggml-cpu-haswell`) |
| RAM | 15.25 GiB total. Commit limit **33.86 GiB** (36,359,999,488 B = 36.36 GB decimal, read from `GlobalMemoryStatusEx` `ullTotalPageFile`; the "35.5 GB" in the task notes is the WMI `TotalVirtualMemorySize` value 35,507,812 with its unit, KiB, dropped). Available at the start of the 33 round-1 runs: 3.7 – 9.1 GiB |
| GPU | RTX 3060 Laptop, 6144 MiB, compute 8.6, driver 617.14, CUDA 13.4, PCIe 4.0 **x8** under load. **Usable ≈ 5.8 GiB** (highest dedicated VRAM use: 5,917 – 5,919 MiB) |
| GPU power | enforced limit 129–133 W (max 140 W, default 100 W); 125.6 W mean / 157 W peak draw during the 300 s decode probe. The 138 W in the task brief was not reproduced |
| Disk | `C:` 57.77–57.78 GiB free at Phase 0 start, 54.29 GiB at the round-1 mid-qualification snapshot, 37.6–37.9 GiB after the 14b + gpt-oss pulls (timeline in 1.1); `D:` 95.94 GiB free at start (94.2 GiB now). Sequential read 2.0–2.2 GB/s |
| Network | ≈ 3 MB/s: `qwen2.5-coder:14b` took ~50 min to pull, `gpt-oss:20b` ~78 min |
| Runtime | Ollama 0.40.22 (runs every model through its bundled llama.cpp `llama-server`; mmap disabled on Windows + CUDA) |

Free RAM is not a constant. A run that needs more than is free makes Windows page other processes out (swap reached
3.8 GiB), after which later runs start with 8–11 GiB free. RAM-oversubscribed models therefore speed up after their
first load; every result below records the free RAM at its start.

### 1.1 `C:` free-space timeline (the three headline numbers are three different moments)

| Moment (UTC) | `C:` free | What was happening |
|---|---|---|
| Phase 0 start | **57.78 GiB** (task brief; my first reading 62,035,079,168 B = 57.77) | before any download |
| 12:16:11 — JSON `hardware` snapshot of round 1 | **54.29 GiB** | mid-qualification; the 14b pull was still running (it finished 12:49:25) |
| 12:49:49 — 14b qualification | 51.87 GiB | 14b pulled (12:49:25); the gpt-oss:20b pull ran afterwards |
| 13:17:32 — 1.5b qualification | 46.76 GiB | gpt-oss:20b pull running |
| 14:14:49 — gpt-oss:20b qualification | **37.86 GiB** | both pulls finished (gpt-oss at 14:14:06) |
| 14:33 – 14:41 settled runs, feasibility step | 37.78 – 37.81 GiB | after both pulls |
| 15:52 — this revision | 37.59 GiB | after the probes |

Arithmetic: 62,035,079,168 − 8,988,124,298 (14b) − 13,793,441,566 (gpt-oss:20b) = 39,253,513,304 B = **36.56 GiB** expected
after both pulls, 37.86 GiB observed, so `C:` ended **1.30 GiB higher** than the pull sizes predict. The data cannot
attribute that (system-managed page file, temp and cache files on `C:` move by a few GiB). The 3.48 GiB drop at the
12:16 snapshot (57.77 → 54.29) is consistent with the partial 14b blob written by then (~3 MB/s over the ~17 minutes
since the pull started ≈ 2.8 GiB; DERIVED, not isolated). `C:` never came near the 20 GiB floor.

## 2. Model ladder (MEASURED)

| Model | Weights | Arch / quant | Ollama default | Best measured configuration | Notes |
|---|---|---|---|---|---|
| qwen2.5-coder:1.5b | 0.92 GiB | Dense, Q4_K_M | 100% GPU, 191 tok/s | same | VRAM 1.2 GiB; all 3 tool protocols fail |
| qwen2.5-coder:3b | 1.80 GiB | Dense, Q4_K_M | 100% GPU, 126 tok/s | same | VRAM 2.1 GiB |
| qwen2.5-coder:7b | 4.36 GiB | Dense, Q4_K_M | 25/29 layers (81%), **33 tok/s** | pinned `options={num_gpu: 99, num_ctx: 4096}`: **64.6–65.2 tok/s** (3 warm runs, 100% on GPU); `llama-server -ngl 99`: 65 | VRAM 4.6 GiB; free RAM ≥ 5 GiB; tool smoke test passed on the pinned config (section 5.1) |
| qwen2.5-coder:14b | 8.37 GiB | Dense, Q4_K_M | 20/49 layers (43%), **5.4–5.8 tok/s** | pinned Ollama `options={num_gpu: 30, num_ctx: 4096}`: **7.2–7.6 tok/s** (3 warm runs, 60.6% of bytes on GPU); `llama-server -ngl 30`: **8.3–8.4 tok/s** | VRAM 5.8 GiB, RSS ≈ 4.3 GiB; free RAM fell to 0.2 GiB under default and to 0.42 GiB on the pinned config; tool smoke test passed on the pinned config (section 5.1) |
| gpt-oss:20b | 12.85 GiB | MoE (32 experts, 4 used), MXFP4 | 29% of bytes on GPU; first load 82 s and 2.2–2.6 tok/s under memory pressure; **settled: 19 s load, 16–20 tok/s** | `llama-server -ngl 99 -lm mmap --n-cpu-moe 17`: **24.6 tok/s** at 5.5 GiB VRAM | runner needs ≈ 8–10 GiB physical RAM; free RAM ≈ 0.06–0.15 GiB at peak |
| qwen2.5-coder:32b | 18.49 GiB | Dense, Q4_K_M | `null` | `null` | not downloaded; not runnable within the host envelope (section 6) |
| devstral (24B) | 13.35 GiB | Dense | `null` | `null` | not downloaded; disk floor would hold, RAM fit untested (section 6) |

gpt-oss:20b profile (GGUF metadata): 20.91 B parameters, **4.19 B active** per token when both embedding tables are
counted (3.61 B without the input-embedding lookup; the publisher's model card says 21 B / 3.6 B), MXFP4 expert
tensors, 131,072-token native context, capabilities `completion, tools, thinking`. KV cache is tiny
(96 MiB + 18 MiB at 4096 tokens). Dense qwen2.5-coder KV at 4096 tokens: 224 MiB (7b), 768 MiB (14b).

## 3. Offload curves (MEASURED, `llama-server`, `-fit off`, 4096 ctx)

**qwen2.5-coder:7b** (weights read into RAM):

| `-ngl` | Layers on GPU | VRAM (MiB) | Server RSS (GiB) | Eval tok/s | Prompt tok/s |
|---|---|---|---|---|---|
| 99 | 29/29 | 4,657 | 0.72 | 65.3 | 2,283 |
| 26 (Ollama's choice ≈ 25) | 26/29 | 4,245 | 1.16 | 38.2 | 1,581 |
| 20 | 20/29 | 3,429 | 1.96 | 19.5 | 771 |
| 12 | 12/29 | 2,297 | 3.06 | 10.9 | 439 |
| 0 | 0/29 | 285 | 4.94 | 8.15 (free RAM 0.19 GiB) | 296 |

Context scaling at `-ngl 99`: 8K → 4,885 MiB, 65.1 tok/s; 16K → 5,341 MiB, 65.0 tok/s; **32K → 5,889 MiB and
46.1 tok/s** (−29%). The 32K run holds 445 MiB of shared system memory beyond its pinned host buffers while the 4K and
16K runs hold none (section 3.1); that this overflow causes the slowdown is an **EVIDENCE-SUPPORTED INTERPRETATION**.

**qwen2.5-coder:14b**:

| `-ngl` | VRAM (MiB) | Server RSS (GiB) | Eval tok/s | Prompt tok/s |
|---|---|---|---|---|
| 99 (49/49) | 5,905 | 4.04 | **4.06** | 178 |
| 30 | 5,903 | 4.07 | **8.27 – 8.44** (two runs) | 358 – 365 |
| 29 | 5,739 | 4.23 | 8.02 | 364 |
| 28 | 5,557 | 4.41 | 7.67 | 330 |
| 26 | 5,225 | 4.73 | 7.23 | 313 |
| 24 | 4,879 | 5.07 | 6.70 | 299 |
| 20 | 4,205 | 5.73 | 5.78 | 269 |
| 12 | 2,839 | 6.93 | 4.78 | 214 |
| 20 / 12 / 0 with `-lm mmap` | 4,205 / 2,839 / 261 | 6.6 / 6.6 / 7.1 | 5.63 / 4.33 → **1.28** / **0.30** | 205 / 148 / 16 |

`-ngl 99` does not fail when the model is larger than VRAM: it loads, reports 49/49 layers on the GPU, `nvidia-smi`
dedicated VRAM stays pinned at its ≈ 5.8 GiB ceiling, and decode runs at half the speed of `-ngl 30` (4.06 vs
8.27–8.44 tok/s, prompt processing 178 vs 358–365). With RAM exhausted, mmap runs collapse (0.30 tok/s with 45 KB free).

**gpt-oss:20b** (`-ngl 99 -lm mmap`, experts moved to the CPU):

| Setting | VRAM (MiB) | Eval tok/s | Prompt tok/s |
|---|---|---|---|
| `--cpu-moe` (all experts on CPU) | 2,769 | 17.3 | 147 |
| `--n-cpu-moe 20` | 4,385 | 20.3 | 161 |
| `--n-cpu-moe 17` (max that fits) | 5,599 | **24.6** | 203 |
| `-ngl 0` (CPU only) | 307 | 7.1 | 20 |

Each expert layer on the GPU costs ≈ 0.39 GiB on top of a 2.7 GiB base (predicted 5.5 GiB for 7 layers, measured 5.47).

**DERIVED bandwidth model** (fits the 12 partial-offload points above with 2.9% mean error): GPU ≈ 306 GB/s, CPU ≈
34 GB/s effective. Seconds per token = (1−f)·bytes/34 GB/s + f·bytes/306 GB/s, f = share of layers on the GPU. It
does not apply to MoE models or to configurations that page.

### 3.1 Why `-ngl 99` is slow: shared-memory overflow (WDDM counters MEASURED; causal role EVIDENCE-SUPPORTED INTERPRETATION)

Round 1 explained the slowdown as the driver "spilling into shared memory" from `nvidia-smi` alone. This revision
measured it directly with the Windows WDDM per-process counters (`GPU Process Memory` Dedicated / Shared Usage, polled
with `typeperf`) next to llama.cpp's own buffer sizes (`python -m core.runtime wddm`, port 18081, PID verified):

| Case (`-ngl 99` unless noted) | llama.cpp allocated on CUDA0 | Dedicated VRAM peak | WDDM shared usage | …of which beyond pinned `CUDA_Host` buffers | Decode tok/s (sampled run) |
|---|---|---|---|---|---|
| 7b, 4K ctx | 4,535 MiB | 4,662 MiB | 406 MiB | 81 MiB (noise) | 64.1 |
| 7b, 16K ctx | 5,219 MiB | 5,346 MiB | 418 MiB | 81 MiB (noise) | 63.8 |
| 7b, **32K ctx** | 6,131 MiB | 5,894 MiB (ceiling) | 798 MiB | **445 MiB** | 43.8 |
| 14b, **`-ngl 99`** | 9,041 MiB | 5,916 MiB (ceiling) | 3,804 MiB | **3,342 MiB** | **4.04** |
| 14b, `-ngl 30` (control) | 5,783 MiB | 5,914 MiB | 3,536 MiB | 80 MiB (noise) | 8.35 |

Reading it: the overflow itself is measured. For 14b `-ngl 99` llama.cpp allocated 9,041 MiB on the device but
dedicated VRAM never exceeds ≈ 5.9 GiB, and 3,342 MiB of shared memory beyond llama.cpp's pinned host buffers appear
(3,125 MiB is the allocation beyond dedicated VRAM; the ~0.2 GiB difference is unaccounted, CUDA-context / driver overhead
being the likely but unmeasured cause). The
`-ngl 30` control shows the same ≈ 3.5 GiB of shared usage but it is the pinned CPU-layer buffers (3,456 MiB), not an
overflow, and it decodes twice as fast. The **causal** claim, that streaming the overflow over PCIe is what halves
decode speed, is an **EVIDENCE-SUPPORTED INTERPRETATION**: it rests on the dose-response across the five rows and the
control, plus a DERIVED consistency check (3,125 MiB per token in the measured 247 ms/token implies ≈ 14 GB/s, against
15.75 GB/s theoretical for the PCIe 4.0 x8 link that `nvidia-smi` reports under load). It was not isolated by an
intervention, and which allocations (weights, KV, scratch) were demoted was not observed. Tok/s in this table come from
runs that also poll `typeperf`; the unsampled figures are in the sweep tables above (the 14b rows agree within 1%).

### 3.2 Sustained load and clocks (MEASURED; the explanation of the small throughput cost is an EVIDENCE-SUPPORTED INTERPRETATION)

Round 1 said "no throttling visible (8.44 vs 8.27 tok/s)", inferred from tok/s alone. A 300 s back-to-back decode of
qwen2.5-coder:7b (`-ngl 99`, 54 × 512 tokens, 1 Hz `nvidia-smi` telemetry, `python -m core.runtime thermal`) shows that
statement was wrong about the *presence* of throttling and right about its *cost*:

| Quantity | Measured |
|---|---|
| GPU utilization / power | 95% mean; 125.6 W mean, 157 W peak |
| Temperature | 48 °C at start, 84.6 °C mean, **87 °C** max |
| SM clock | 1,766 MHz mean (84% of the 2,100 MHz boost), 1,657 MHz minimum |
| Driver throttle flags (`clocks_throttle_reasons.active`) | thermal slowdown in **70%** of samples, software power cap in **31%** |
| Decode tok/s per minute | 64.63 → 64.33 → 64.03 → 63.84 → 63.68 → 63.58 (**−1.6%**); 63.5–65.0 per request |

Interpretation (**EVIDENCE-SUPPORTED**, not isolated): decode at this size is limited by VRAM bandwidth rather than SM
clocks, so clock throttling costs about 2%. Compute-bound phases (prompt processing) may be more sensitive; their
per-minute rate was not recorded (`null`). Telemetry was sampled in this one probe only; the 14b partial offload,
gpt-oss:20b and the Ollama qualification runs have none (`null`).

## 4. Runtimes compared

| Runtime | Verdict | Evidence |
|---|---|---|
| **Ollama 0.40.22** | Works for every candidate; auto-fit is conservative (keeps ≥ 1 GiB VRAM free), so 7b and 14b run 30–50% slower than possible. `options.num_gpu` overrides it per request. Without `num_ctx` the server used **32768** (not the 16384 in the client environment), which inflates KV and pushes layers to the CPU. | sections 2–3 |
| **llama.cpp `llama-server.exe`** (Ollama's own binary, started from `lib\ollama\cuda_v13` on port 18081) | Best control: exact `-ngl`, `--n-cpu-moe`, `-lm none/mmap`, OpenAI-compatible endpoint. | section 3 |
| **AirLLM 4.0.1** | **Not viable here.** HF safetensors only (no GGUF), writes a second copy of the model, re-streams every layer for each token: 4.16 s/token for a 0.5B Qwen2 on CPU. Its generic path streams a tiny random GptOss exactly (logits identical to transformers), but a checkpoint in the real MXFP4 layout fails with `No module named 'triton'`. | `airllm` in the JSON |

AirLLM derived lower bounds (disk-bound at 2.1 GB/s, ignoring PCIe and compute): 7b bf16 7.3 s/token, 14b 14 s/token,
32b 31 s/token, gpt-oss MXFP4 6.6 s/token, against 0.015 / 0.12 / — / 0.04 s/token measured with llama.cpp.
Not run: CUDA torch (2.7 GB wheel, bandwidth) and any 7B+ HF checkpoint.

### 4.1 Ollama versus standalone llama-server (MEASURED, paired probe)

qwen2.5-coder:7b, Ollama `options={num_gpu: 99, num_ctx: 4096}` versus `llama-server -ngl 99 -c 4096 -fit off -lm none`,
six pairs of warm 32-token generations. One runtime at a time: Ollama unloaded (`keep_alive: 0`, confirmed through
`/api/ps`) before llama-server starts; llama-server's spawned PID verified as the port owner, its process tree
(`llama-server.exe` + its console host) stopped and the port released before Ollama loads again. The order alternates;
each runtime gets a discarded 8-token warm-up and the same unique prompt within a pair.

| Pair | First | Ollama tok/s | llama-server tok/s | Eval ratio | Wall-latency ratio |
|---|---|---|---|---|---|
| 1 | Ollama | 66.83 | 64.80 | 1.0313 | 0.981 |
| 2 | llama-server | 66.98 | 65.24 | 1.0267 | 1.018 |
| 3 | Ollama | 67.13 | 65.26 | 1.0287 | 1.057 |
| 4 | llama-server | 67.10 | 64.73 | 1.0366 | 1.009 |
| 5 | Ollama | 67.22 | 65.29 | 1.0296 | 0.991 |
| 6 | llama-server | 67.21 | 64.98 | 1.0343 | 1.014 |
| **Median** | | | | **1.0305** (1.0267–1.0366) | **1.011** (0.981–1.057) |

Ollama decodes about 3% faster at the same layer split; end-to-end latency for a short request is equal within noise.
An identical run a few minutes earlier gave a median of 1.028 (1.0228–1.0317); order has no visible effect (llama-server-first
median 1.0343, Ollama-first 1.0296). Why Ollama is faster was not isolated (**EVIDENCE-SUPPORTED INTERPRETATION** at
best: both servers log `flash_attn = auto` (enabled) and `n_ubatch = 512`; they differ in `-b` (Ollama 512, standalone
2048, which affects prompt processing rather than decode) and in chat-template handling (`--no-jinja --chat-template
chatml`), so no flag explains the 3% decode gap). Consequence: there is no speed reason to prefer standalone
llama-server for a fully GPU-resident 7b; keep it for the controls Ollama does not expose (`--n-cpu-moe`, `-lm mmap`,
an exact `-ngl` per run).

## 5. Tool calling and reasoning (MEASURED, 2-turn read → fix task, fix verified by running pytest)

| Model | native `tools` | structured JSON (`format`) | `CALL` text protocol |
|---|---|---|---|
| qwen2.5-coder 1.5b | fail | fail | fail |
| qwen2.5-coder 3b / 7b / 14b | fail (model prints the call as JSON text; recoverable) | **pass** | **pass** |
| gpt-oss:20b on Ollama | **pass** (2/2 turns) | fail (answer arrives via the native tool channel, `content` empty) | fail (same) |
| gpt-oss:20b on llama-server `/v1` | fail (JSON text) | **pass** | fail (invalid arguments) |

gpt-oss:20b reasoning in Ollama: `think` accepts `true`, `false`, `"low"`, `"medium"`, `"high"` but reasoning cannot be
turned off (`false` ≈ `"low"`: ~20 tokens for 17×23, default ~65, `"high"` ~97). The token budget covers thinking **and**
the answer: a coding prompt at default effort with `num_predict` 32 or 128 ends with `done_reason=length` and **empty
content**; with `think="low"` 32 tokens already give partial code and 128–384 a full answer. `format` JSON schema works
for direct prompts. Thinking arrives in `message.thinking` (native) / `message.reasoning` (`/v1`).

### 5.1 Pinned Phase 3/4 configurations and the three admission verdicts (MEASURED)

Every qualification record carries three separate verdicts (definitions in `meta.verdict_fields` of the JSON):
`generation_ok` (the cold and every warm request returned a valid completion; an HTTP-200 payload carrying an `error`
field is a failure; prompt and completion tokens counted, decode speed reported), `transport_replay_ok` (a scripted,
canned two-step tool history in the message shapes of the pinned protocol is accepted and answered by this exact
adapter and option set; it does not depend on the model's tool skill) and `model_tool_smoke_ok` (the model itself
solved the read → edit → pytest task with at least one protocol). `unload_confirmed` records that `/api/ps` stopped
listing the model after `keep_alive: 0` (polled up to 15 s). A failed cold or warm request makes the qualification
`status` `failed`, and replay and smoke tests then do not run.

| Pinned configuration | `generation_ok` | `transport_replay_ok` (pinned: structured JSON) | `model_tool_smoke_ok` | native `tools` | structured JSON | `CALL` text |
|---|---|---|---|---|---|---|
| qwen2.5-coder:7b, Ollama `options={num_gpu: 99, num_ctx: 4096}` | true | true (native and `CALL` replays pass too) | **true** | fail | **pass**, 2/2 turns, 1.4 s | **pass**, 2/2 turns, 0.9 s |
| qwen2.5-coder:14b, Ollama `options={num_gpu: 30, num_ctx: 4096}` | true | true (native and `CALL` replays pass too) | **true** | fail | **pass**, 2/2 turns, 11.3 s | **pass**, 2/2 turns, 7.5 s |

Both rows: cold + 3 warm runs, tool smoke test on all three protocols with the fix verified by running pytest on an
untouched test file, unload confirmed. The round-1 Ollama records (1.5b, 3b, 7b and 14b defaults, gpt-oss:20b with
`think="low"` and native tools pinned) were back-filled with the same verdicts: `generation_ok` re-derived under the
stricter definition, replay run afterwards on the same options (true for all five), `model_tool_smoke_ok` from their
smoke tests (1.5b false; the others true). The gpt-oss replay used a 48-token budget, so its first step ended inside the
thinking (`done_reason=length`, no content): that proves the roundtrip is accepted, not that the answer is good.
The llama.cpp sweep rows pre-date the replay (`transport_replay_ok` is `null` there).

## 6. Not runnable or not measured (`null`)

| Item | Status |
|---|---|
| qwen2.5-coder:32b (19.85 GB, 18.49 GiB) | **`null`: not runnable within the host envelope (20 GiB `C:` floor / 15.25 GiB physical RAM).** Not downloaded: a pull to `C:` would leave 19.29 GiB (< the 20 GiB floor); ~1.8 h at 3 MB/s; its ≈ 14.4 GB CPU share exceeds the free RAM seen at run starts (3.7–9.1 GiB). The nearest measurement (14b CPU-only, RAM exhausted) is 0.3 tok/s. |
| devstral:latest (14.33 GB), devstral-small-2 (15.18 GB) | **`null`: not downloaded** (optional; ~1.3–1.4 h of bandwidth each). The 20 GiB `C:` floor would hold (24.4 and 23.6 GiB would remain), so disk does not exclude them; whether the ≈ 8.2 GiB CPU share (8.8 GB) fits next to Windows is untested (3.7–9.1 GiB free at run starts), so they are neither shown runnable nor unrunnable. DERIVED ≈ 3.6 tok/s if the share fits (UNVALIDATED). |
| gpt-oss:120b (65.4 GB, 60.9 GiB) | **`null`: not runnable here** because it exceeds the disk and commit bounds: `C:` has 37.8 GiB free (it would go negative), the commit limit is 33.86 GiB and RAM + VRAM is 21.25 GiB. Only a disk-paging-bound mmap run is conceivable (analogue: 14b CPU-only mmap, 0.30 tok/s); not attempted. |
| True cold-from-disk load | `null`: the Windows file cache cannot be flushed; `load_ms` is process-cold only |
| GPU temperature / clocks / power / throttle flags | measured once (section 3.2, 7b 300 s decode); `null` for the 14b partial offload, gpt-oss:20b and every Ollama qualification run |
| Prompt-processing speed under thermal throttling | `null`: the probe recorded decode tok/s only |
| WDDM shared-memory counters for gpt-oss:20b and Ollama-launched runners | `null`: measured for standalone llama-server on qwen2.5-coder 7b / 14b only |
| `transport_replay_ok` for the llama.cpp sweep rows | `null`: the round-1 sweeps pre-date the scripted replay |

## 7. Hardware tiers

| Tier | Status | What fits (arithmetic from measured sizes) |
|---|---|---|
| **6 GB VRAM / 16 GB RAM (this machine)** | MEASURED | 1.5b–7b fully on GPU (7b up to 16K ctx at 65 tok/s). 14b needs a 30/49 split and ≈ 2 GiB free RAM (7.2–8.4 tok/s). gpt-oss:20b works only because it is MoE and needs ≈ 8–10 GiB RAM (16–25 tok/s). 32B is `null`: not runnable within this envelope. |
| **12 GB VRAM** | UNVALIDATED | 14b Q4_K_M ≈ 8.4 GiB weights + 0.75 GiB KV + ~0.2 GiB compute ≈ 9.3 GiB: fits fully. 7b fits with 32K ctx (≈ 4.4 + 1.75 GiB KV). gpt-oss:20b: ≈ 20 of 24 expert layers on the GPU (2.7 + 20 × 0.39 GiB). tok/s `null`. |
| **24 GB VRAM** | UNVALIDATED | 32B Q4_K_M ≈ 18.5 GiB + ~1 GiB KV: fits. gpt-oss:20b fits entirely (12.85 GiB + small KV). tok/s `null`. |
| System RAM | DERIVED recommendation | ≥ 16 GiB for 7b/14b partial offload; ≥ 32 GiB for gpt-oss:20b or any 20B+ run alongside an IDE and browser (the gpt-oss runner alone peaked at 7.7–8.2 GiB resident). |

## 8. Operating rules for the next phases

1. Send `num_ctx` explicitly on every Ollama call (default here is 32768).
2. Run models one at a time and unload with `keep_alive: 0` between runs, confirming through `/api/ps` that the model is gone (`unload_confirmed`); log free RAM and VRAM at the start of each run.
3. 7b: `num_gpu=99`. 14b: `num_gpu=30` (or llama-server `-ngl 30`). Do not use `-ngl 99` for models above ~5.4 GB of weights: the overflow lives in shared system memory and decode halves (section 3.1).
4. For RAM-oversubscribed models (gpt-oss:20b, 14b) repeat the warm benchmark before quoting tok/s.
5. For qwen2.5-coder use the structured-JSON or `CALL` protocol (measured on both pinned configs, section 5.1); for gpt-oss:20b on Ollama use native tools with `think="low"` and a budget ≥ 512 tokens.
6. Admit a configuration only when `generation_ok`, `transport_replay_ok` (for its pinned protocol) and `unload_confirmed` are true; use `model_tool_smoke_ok` per protocol to choose the protocol. A response with an `error` field is a failure even at HTTP 200.
7. Sustained decode runs at 84–87 °C with the driver reporting thermal slowdown and a power cap; quote speeds from warm runs of at least a minute (decode drifted −1.6% over 5 minutes) and re-check prompt-processing speed under load (not measured).
8. Do not use AirLLM for the main research.

## 9. Phase 8 Empirical Memory Findings & Hardware-Agnostic Sequential Placement Engine

### 9.1 Windows Pagefile Expansion vs `use_mmap=True` on `gpt-oss:20b` (MEASURED)

During sustained 84-case execution of `gpt-oss:20b` under Ollama's default Windows CUDA settings (`use_mmap` disabled), private commit memory expanded `C:\pagefile.sys` to **29,236 MiB (`PeakUsage = 11,793 MiB`)**, temporarily pushing `C:` free space below 20 GiB (`run_id=d1c5e4bcf93f`) until `keep_alive=0` released the model and restored `C:` to **27.17–28.26 GiB**.

Passing `options={"use_mmap": True, "num_gpu": 10..11}` on the exact same installed GGUF blob reduced Ollama's `/api/ps` resident footprint from **13.8 GB** to **6.41–6.86 GiB** (`5.29–5.74 GiB` in dedicated VRAM + `1.12 GiB` file-backed RAM), stabilized `C:` free space at **27.16–28.26 GiB** across >4 hours of multi-turn runs (`42113d8887d0`, `2177526d8f14`, `e5f3a542f689`, `a4150b1cc40d`), and sustained **16.8–18.6 tok/s** even with `think="high"`.

### 9.2 Hardware-Agnostic Dynamic Sequential Placement & Time Estimator (`core/runtime.py`)

Instead of relying on static per-laptop constants, Hivo Lab implements a general pre-execution calculator and runtime coordinator (`compute_model_placement_plan`, `plan_model_execution`, `plan_experiment_execution`, and `SequentialOllamaCoordinator`):
1. **Live Hardware & Model Geometry Inspection**: Queries live GPU VRAM, CPU RAM, and `/api/show` GGUF metadata (`block_count`, `attention.head_count_kv`, `key_length`, `value_length`, `Dense` vs `MoE` `expert_used_count/expert_count`, and `file_size_bytes`).
2. **Exact KV Cache & Safe `num_gpu` Partitioning**: Subtracts exact FP16 KV cache bytes at `num_ctx`, non-Ollama desktop VRAM, and compute buffers while reclaiming VRAM held by idle Ollama models (`reclaimable_ollama_vram_mib`) to select the highest `num_gpu` that fits without WDDM shared-memory spill.
3. **File-Backed `use_mmap=True` & Sequential Eviction**: Automatically enables `use_mmap=True` and evicts competing Ollama models via `/api/ps` (`keep_alive=0`) before switching models so any user-installed Ollama model runs sequentially (`full_gpu`, `hybrid_gpu_cpu`, `hybrid_moe_mmap`, or `mmap_layer_streaming`) without OOM rejections, exposing live pre-run tok/s and duration estimates via `python -m core.runtime plan` and `GET /api/execution-plan`.
