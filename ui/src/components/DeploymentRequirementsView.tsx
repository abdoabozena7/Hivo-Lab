import React from "react";
import type { DeploymentRow, EvidenceTier, RuntimeQualificationResponse } from "../types";
import {
  NA,
  fmtFixed,
  fmtInt,
  fmtMB,
  fmtMiB,
  fmtMs,
  fmtPct01,
  isRec,
  num,
  pickNum,
  pickStr,
  prettyKey,
  recList,
  str,
  useApi,
  type Rec,
} from "../utils";
import { Badge, Banner, GenericKV, KV, LazyDetails, LoadState, Note, Stat, StatusBadge, TierBadge } from "./common";
import { DualBars, HBars } from "./charts";
import { OffloadCurves } from "./OffloadCurves";

/* Deployment acceptance gates from EXPERIMENT_PROTOCOL.md §6 (targets, not claims that probes met them). */
const GATE_VRAM_MIB = 5888;
const GATE_RAM_MB = 14.25 * 1024;
const DEFAULT_VRAM_MIB = 6144;
const DEFAULT_RAM_MB = 15.25 * 1024;

const TIER_ORDER: Record<EvidenceTier, number> = { MEASURED: 0, UNVALIDATED: 1, NULL: 2 };

function tierOf(row: DeploymentRow): EvidenceTier {
  const t = String(row.evidence_tier ?? "").toUpperCase();
  return t === "MEASURED" || t === "UNVALIDATED" ? t : "NULL";
}

/** Protocol-defined tiers, shown only when the API supplies no tier records. No numbers are invented. */
const PROTOCOL_TIERS: { tier: string; evidence_tier: EvidenceTier; note: string }[] = [
  {
    tier: "6 GiB VRAM / 15.25 GiB physical RAM",
    evidence_tier: "MEASURED",
    note: "This host. Phase 2 has runtime measurements only; deployment gates apply after verified Phase 3/4 observations.",
  },
  {
    tier: "12 GiB VRAM tier (e.g. a 24 GiB RAM workstation)",
    evidence_tier: "UNVALIDATED",
    note: "Projection. Question to test: can 14B stay GPU-resident with useful headroom? Yield, latency, peak memory and stability stay null until measured.",
  },
  {
    tier: "24 GiB VRAM tier (host RAM to be specified)",
    evidence_tier: "UNVALIDATED",
    note: "Projection. Question to test: can 32B or GPT-OSS fit with safe context and KV overhead? No speed or quality extrapolation earns a ranking; rerun the qualification and deployment panel on that hardware.",
  },
];

function EvidenceLegend() {
  return (
    <div className="evidence-legend" role="list" aria-label="Evidence tiers">
      <div className="evidence-tile measured" role="listitem">
        <TierBadge tier="MEASURED" />
        <strong>RTX 3060 6 GiB / 15.25 GiB RAM</strong>
        <p>Observed on this machine. Raw numbers live in results/runtime_qualification.json. Only this tier can win a measured ranking.</p>
      </div>
      <div className="evidence-tile unvalidated" role="listitem">
        <TierBadge tier="UNVALIDATED" />
        <strong>Proposed 12 GiB / 24 GiB tiers</strong>
        <p>Projections for hardware that was not available. Never presented as validated: no speed, quality or stability figure from this tier is a result.</p>
      </div>
      <div className="evidence-tile null" role="listitem">
        <TierBadge tier="NULL" />
        <strong>Not runnable / untested</strong>
        <p>No measurement exists (not downloaded, outside the host envelope, or untested). The reason is recorded; null is not zero.</p>
      </div>
    </div>
  );
}

function Check({ tier, v }: { tier: EvidenceTier; v: boolean | null | undefined }) {
  if (v === null || v === undefined || tier === "NULL") {
    return (
      <span className="na" title={tier === "NULL" ? "Not runnable / untested" : "Not measured (null)"}>
        {NA}
      </span>
    );
  }
  if (tier === "UNVALIDATED") {
    return (
      <span className="proj" title="UNVALIDATED projection, not measured">
        {v ? "yes" : "no"}†
      </span>
    );
  }
  return <span className={v ? "ok-text" : "err-text"}>{v ? "✓ yes" : "✗ no"}</span>;
}

function Val({ tier, v, fmt }: { tier: EvidenceTier; v: number | null | undefined; fmt: (n: number | null) => string }) {
  if (v === null || v === undefined || tier === "NULL") {
    return (
      <span className="na" title={tier === "NULL" ? "Not runnable / untested" : "Not measured (null)"}>
        {NA}
      </span>
    );
  }
  if (tier === "UNVALIDATED") {
    return (
      <span className="proj" title="UNVALIDATED projection, not measured">
        {fmt(v)}†
      </span>
    );
  }
  return <>{fmt(v)}</>;
}

function HostCard({ host }: { host: Rec }) {
  const gpu = isRec(host.gpu) ? host.gpu : {};
  const disks = recList(host.disks);
  const gib = (b: number | null) => (b === null ? null : `${(b / 1024 ** 3).toFixed(2)} GiB`);
  const cpu = pickStr(host, "cpu_model");
  const cores = pickNum(host, "cpu_physical_cores");
  const threads = pickNum(host, "cpu_logical_threads");
  const os = [pickStr(host, "os_name"), pickStr(host, "os_version"), pickStr(host, "os_edition")].filter(Boolean).join(" ");
  const items: [string, string | null][] = [
    ["OS", os || null],
    ["CPU", cpu ? `${cpu}${cores !== null && threads !== null ? ` · ${cores} cores / ${threads} threads` : ""}` : null],
    ["RAM total", gib(pickNum(host, "ram_total_bytes"))],
    ["RAM available at capture", gib(pickNum(host, "ram_available_bytes"))],
    ["Commit limit", gib(pickNum(host, "commit_limit_bytes"))],
    ["GPU", pickStr(gpu, "name")],
    ["Driver / CUDA", pickStr(gpu, "driver_version") ? `${pickStr(gpu, "driver_version")} / ${pickStr(gpu, "cuda_version") ?? NA}` : null],
    ["Dedicated VRAM", pickNum(gpu, "vram_total_mib") !== null ? `${fmtInt(pickNum(gpu, "vram_total_mib"))} MiB` : null],
    [
      "GPU power limit",
      pickNum(gpu, "power_limit_w") !== null
        ? `${fmtFixed(pickNum(gpu, "power_limit_w"), 0)} W enforced · ${fmtFixed(pickNum(gpu, "power_max_limit_w"), 0)} W max`
        : null,
    ],
    ["Disk free", disks.length ? disks.map((d) => `${pickStr(d, "drive") ?? "?"} ${gib(pickNum(d, "free_bytes")) ?? NA}`).join(" · ") : null],
    ["Captured", pickStr(host, "captured_at")],
  ];
  const known = items.filter(([, v]) => v !== null);
  return (
    <div className="card tier-card tier-measured">
      <div className="exp-card-head" style={{ marginBottom: 8 }}>
        <h3 className="section-title" style={{ margin: 0 }}>
          Reference host
        </h3>
        <TierBadge tier="MEASURED" />
      </div>
      {known.length > 0 ? (
        <div className="kv-grid">
          {known.map(([k, v]) => (
            <KV key={k} label={k} value={v} wide={(v ?? "").length > 40} />
          ))}
        </div>
      ) : Object.keys(host).length > 0 ? (
        <GenericKV record={host} />
      ) : (
        <div className="brand-sub">No host snapshot was provided by the API.</div>
      )}
    </div>
  );
}

function DeploymentCard({ row, maxEval, vramLimit, ramLimit }: { row: DeploymentRow; maxEval: number; vramLimit: number; ramLimit: number }) {
  const tier = tierOf(row);
  const measured = tier === "MEASURED";
  const activeParams =
    row.active_parameters && row.active_parameters !== row.parameters ? ` (${row.active_parameters} active)` : "";
  const detail = [row.architecture, row.parameters && `${row.parameters}${activeParams}`, row.quantization]
    .filter(Boolean)
    .join(" · ");
  return (
    <div className={`deploy-card tier-card tier-${tier.toLowerCase()}`}>
      <div className="deploy-card-head">
        <div>
          <div className="mono deploy-model">{row.model}</div>
          <div className="brand-sub">{detail || NA}</div>
        </div>
        <TierBadge tier={tier} />
      </div>
      {measured ? (
        <>
          <HBars
            ariaLabel={`${row.model} memory and speed`}
            max={1}
            stacked
            rows={[
              {
                id: "vram",
                label: "Peak VRAM",
                value: num(row.peak_vram_mib) === null ? null : (num(row.peak_vram_mib) as number) / vramLimit,
                marker: GATE_VRAM_MIB / vramLimit,
                markerLabel: `gate ≤ ${fmtInt(GATE_VRAM_MIB)} MiB`,
                display: fmtMiB(num(row.peak_vram_mib)),
                color: (num(row.peak_vram_mib) ?? 0) > GATE_VRAM_MIB ? "#b83227" : "#2b5f8a",
              },
              {
                id: "ram",
                label: "Peak RAM",
                value: num(row.peak_ram_mb) === null ? null : (num(row.peak_ram_mb) as number) / ramLimit,
                marker: GATE_RAM_MB / ramLimit,
                markerLabel: `gate ≤ ${fmtInt(GATE_RAM_MB)} MB`,
                display: fmtMB(num(row.peak_ram_mb)),
                color: (num(row.peak_ram_mb) ?? 0) > GATE_RAM_MB ? "#b83227" : "#c98a1b",
              },
              {
                id: "eval",
                label: "Decode",
                value: num(row.eval_tps) === null ? null : (num(row.eval_tps) as number) / (maxEval || 1),
                display: num(row.eval_tps) === null ? NA : `${fmtFixed(num(row.eval_tps), 1)} tok/s`,
                color: "#0f6e56",
              },
            ]}
          />
          <div className="deploy-flags">
            <span>
              loads <Check tier={tier} v={row.loads_successfully} />
            </span>
            <span>
              stable <Check tier={tier} v={row.inference_stable} />
            </span>
            <span>
              multi-step <Check tier={tier} v={row.multistep_practical} />
            </span>
          </div>
          <div className="mini-grid">
            <KV label="median / p95" value={`${fmtMs(num(row.median_latency_ms))} / ${fmtMs(num(row.p95_latency_ms))}`} />
            <KV label="verified success" value={fmtPct01(num(row.verified_success_rate), 0)} />
            <KV label="weights" value={num(row.weights_gib) === null ? NA : `${fmtFixed(num(row.weights_gib), 2)} GiB`} />
            <KV label="prefill" value={num(row.prompt_tps) === null ? NA : `${fmtFixed(num(row.prompt_tps), 0)} tok/s`} />
          </div>
          <div className="deploy-status">
            <StatusBadge status={row.qualification_status} />
          </div>
        </>
      ) : (
        <div className={`deploy-void ${tier.toLowerCase()}`}>
          {tier === "UNVALIDATED" ? (
            <>
              <strong>Projection only — not validated.</strong>
              <p>No measurement exists for this configuration; any figure shown in the table is marked † and is never ranked against MEASURED rows.</p>
            </>
          ) : (
            <>
              <strong>Not runnable / untested.</strong>
              <p>No measurement exists. Null is not zero and is not an inferior result.</p>
            </>
          )}
        </div>
      )}
      {row.notes && (
        <div className="deploy-notes">
          <Note text={row.notes} limit={150} />
        </div>
      )}
    </div>
  );
}

function TierCard({ rec }: { rec: Rec }) {
  const explicit = pickStr(rec, "evidence_tier", "evidence", "tier_evidence", "status", "category");
  const upper = (explicit ?? JSON.stringify(rec)).toUpperCase();
  const tier: EvidenceTier = upper.includes("UNVALIDATED") ? "UNVALIDATED" : upper.includes("MEASURED") ? "MEASURED" : "NULL";
  const title = pickStr(rec, "name", "tier", "label", "title", "hardware") ?? "Hardware tier";
  const note = pickStr(rec, "note", "notes", "description", "use_in_decision");
  return (
    <div className={`deploy-card tier-card tier-${tier.toLowerCase()}`}>
      <div className="deploy-card-head">
        <div className="mono deploy-model">{title}</div>
        <TierBadge tier={tier} />
      </div>
      {tier === "UNVALIDATED" && (
        <div className="analysis-caveat">Projection for hardware that was not available. Not validated; do not read any figure here as a result.</div>
      )}
      {note && (
        <div className="deploy-notes">
          <Note text={note} limit={150} />
        </div>
      )}
      <GenericKV record={rec} skip={["name", "tier", "label", "title", "note", "notes", "description", "evidence_tier", "evidence", "hardware"]} />
    </div>
  );
}

/* ------------------------------ AirLLM ------------------------------ */

function firstNumberByKey(node: unknown, pattern: RegExp, depth = 0): { key: string; value: number } | null {
  if (depth > 6 || !isRec(node)) return null;
  for (const [k, v] of Object.entries(node)) {
    if (pattern.test(k) && typeof v === "number" && Number.isFinite(v)) return { key: k, value: v };
  }
  for (const v of Object.values(node)) {
    const hit = firstNumberByKey(v, pattern, depth + 1);
    if (hit) return hit;
  }
  return null;
}

function AirLLMPanel({ data }: { data: Rec }) {
  const verdictRec = isRec(data.verdict) ? data.verdict : null;
  const verdictText = typeof data.verdict === "string" ? data.verdict : null;
  const spt = firstNumberByKey(data.executions ?? data, /seconds_per_token/);
  const exec = isRec(data.executions) ? Object.values(data.executions).find(isRec) : null;
  const projections = isRec(data.projections_derived_not_measured) ? data.projections_derived_not_measured : null;
  const projValues: [string, number][] = [];
  if (projections && isRec(projections.values)) {
    for (const [name, rec] of Object.entries(projections.values)) {
      const v = pickNum(rec, "min_seconds_per_token_disk_bound");
      if (v !== null) projValues.push([name, v]);
    }
  }
  const llamaValues: [string, number][] = [];
  if (projections && isRec(projections.measured_llama_cpp_for_comparison_seconds_per_token)) {
    for (const [name, v] of Object.entries(projections.measured_llama_cpp_for_comparison_seconds_per_token)) {
      if (typeof v === "number" && v > 0) llamaValues.push([name, v]);
    }
  }
  const notRun = recList(data.not_run);
  const structured = Boolean(verdictRec || verdictText || spt || projValues.length || notRun.length);

  const all = [...projValues, ...llamaValues].map((x) => x[1]).filter((v) => v > 0);
  const min = all.length ? Math.min(...all) : 1;
  const max = all.length ? Math.max(...all) : 1;
  const width = (v: number) => Math.log10(v / min) + 0.25;

  return (
    <div>
      {(verdictRec || verdictText) && (
        <div className="verdict-box">
          {verdictText && <p>{verdictText}</p>}
          {verdictRec &&
            Object.entries(verdictRec).map(([k, v]) => (
              <div key={k} className={`verdict-row ${k === "recommendation" ? "reco" : ""}`}>
                <div className="kv-k">{prettyKey(k)}</div>
                <div>{String(v)}</div>
              </div>
            ))}
        </div>
      )}

      {spt && (
        <div className="stat-grid" style={{ marginTop: 12 }}>
          <Stat
            label="Measured decode (AirLLM)"
            tone="ok"
            value={`${fmtFixed(spt.value, 2)} s/token`}
            sub={`${fmtFixed(1 / spt.value, 2)} tok/s${exec && pickStr(exec, "model") ? ` · ${pickStr(exec, "model")}` : ""}`}
          />
          {exec && pickNum(exec, "layers_streamed_per_token") !== null && (
            <Stat label="Layers re-streamed per token" value={fmtInt(pickNum(exec, "layers_streamed_per_token"))} sub="every layer, every token" />
          )}
          {exec && pickStr(exec, "device_requested") && <Stat label="Device" value={pickStr(exec, "device_requested") ?? NA} sub="CPU surrogate, not the target checkpoint" />}
        </div>
      )}

      {projValues.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <div className="kv-k" style={{ marginBottom: 4 }}>
            Seconds per token (log scale)
          </div>
          <HBars
            ariaLabel="AirLLM disk-bound lower bound versus measured llama.cpp seconds per token"
            max={Math.log10(max / min) + 0.25}
            rows={[
              ...projValues.map(([name, v]) => ({
                id: `air-${name}`,
                label: name,
                sub: "AirLLM disk-bound lower bound · DERIVED, not measured",
                value: width(v),
                display: `≥ ${fmtFixed(v, 1)} s/token`,
                color: "#c98a1b",
              })),
              ...llamaValues.map(([name, v]) => ({
                id: `llama-${name}`,
                label: name,
                sub: "llama.cpp · MEASURED",
                value: width(v),
                display: `${fmtFixed(v, v < 0.1 ? 3 : 2)} s/token`,
                color: "#0f6e56",
              })),
            ]}
          />
          <div className="brand-sub" style={{ marginTop: 4 }}>
            Lower bound = bytes re-read per token ÷ sequential disk read speed; it ignores PCIe, dequantization and compute, so real values are higher. No
            7B+ AirLLM run was executed.
          </div>
        </div>
      )}

      {notRun.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <div className="kv-k" style={{ marginBottom: 6 }}>
            Not run <Badge tone="null">NULL</Badge>
          </div>
          <ul className="notrun-list">
            {notRun.map((n, i) => (
              <li key={i}>
                <strong>{pickStr(n, "what") ?? `Item ${i + 1}`}</strong>
                <div className="brand-sub">{pickStr(n, "reason") ?? NA}</div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {!structured && <GenericKV record={data} />}
      {structured && (
        <LazyDetails summary="Raw AirLLM record">
          {() => <pre className="code-block">{JSON.stringify(data, null, 2)}</pre>}
        </LazyDetails>
      )}
    </div>
  );
}

/* --------------------------- Paired backend probe --------------------------- */

interface ProbePair {
  pair: number;
  ollama: number | null;
  llama: number | null;
  ratio: number | null;
  wall: number | null;
}

function findPairs(node: unknown, depth = 0): ProbePair[] {
  if (depth > 6) return [];
  if (Array.isArray(node)) {
    const rows = node.filter(isRec).filter((p) => isRec(p.ollama) && isRec(p.llama_server));
    if (rows.length > 0) {
      return rows.map((p, i) => ({
        pair: num(p.pair) ?? i + 1,
        ollama: pickNum(p.ollama, "eval_tokens_per_s", "eval_tps", "eval_tok_s"),
        llama: pickNum(p.llama_server, "eval_tokens_per_s", "eval_tps", "eval_tok_s"),
        ratio: num(p.ratio_eval_tok_s),
        wall: num(p.ratio_wall_latency),
      }));
    }
    for (const item of node) {
      const hit = findPairs(item, depth + 1);
      if (hit.length) return hit;
    }
    return [];
  }
  if (isRec(node)) {
    for (const v of Object.values(node)) {
      const hit = findPairs(v, depth + 1);
      if (hit.length) return hit;
    }
  }
  return [];
}

function findString(node: unknown, key: string, depth = 0): string | null {
  if (depth > 6 || !isRec(node)) return null;
  const direct = str(node[key]);
  if (direct) return direct;
  for (const v of Object.values(node)) {
    const hit = findString(v, key, depth + 1);
    if (hit) return hit;
  }
  return null;
}

function medianOf(values: number[]): number | null {
  if (!values.length) return null;
  const s = [...values].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function PairedProbePanel({ data }: { data: Rec }) {
  const pairs = findPairs(data);
  const ratios = pairs.map((p) => p.ratio).filter((v): v is number => v !== null);
  const walls = pairs.map((p) => p.wall).filter((v): v is number => v !== null);
  const summaryRatio = firstNumberByKey(data, /median.*eval.*ratio/)?.value ?? medianOf(ratios);
  const summaryWall = firstNumberByKey(data, /median.*wall.*ratio/)?.value ?? medianOf(walls);
  const verdict = findString(data, "verdict");
  return (
    <div>
      {pairs.length > 0 && (
        <>
          <div className="stat-grid">
            <Stat label="Paired warm probes" value={pairs.length} sub="runtime order alternated" />
            <Stat label="Median decode ratio" value={summaryRatio === null ? NA : fmtFixed(summaryRatio, 4)} sub="Ollama ÷ llama-server" />
            <Stat label="Median wall-latency ratio" value={summaryWall === null ? NA : fmtFixed(summaryWall, 3)} sub="Ollama ÷ llama-server" />
          </div>
          <DualBars
            ariaLabel="Decode speed per pair, llama-server versus Ollama"
            aLabel="llama-server"
            bLabel="Ollama"
            aColor="#2b5f8a"
            bColor="#0f6e56"
            rows={pairs.map((p) => ({
              id: `pair-${p.pair}`,
              label: `Pair ${p.pair}`,
              a: p.llama,
              b: p.ollama,
              aDisplay: p.llama === null ? NA : `${fmtFixed(p.llama, 1)} tok/s`,
              bDisplay: p.ollama === null ? NA : `${fmtFixed(p.ollama, 1)} tok/s`,
              note: p.ratio === null ? undefined : `ratio ${fmtFixed(p.ratio, 3)}`,
            }))}
          />
        </>
      )}
      {verdict && (
        <div className="verdict-box">
          <div className="kv-k">Verdict</div>
          <p>{verdict}</p>
        </div>
      )}
      {pairs.length === 0 && !verdict && <GenericKV record={data} />}
    </div>
  );
}

/* ------------------------------ View ------------------------------ */

export function DeploymentRequirementsView() {
  const { data, error, loading, reload } = useApi<RuntimeQualificationResponse>("/api/runtime-qualification");

  const rows = [...(data?.deployment_summary ?? [])].sort((a, b) => TIER_ORDER[tierOf(a)] - TIER_ORDER[tierOf(b)]);
  const host = isRec(data?.host) ? (data?.host as Rec) : {};
  const gpu = isRec(host.gpu) ? host.gpu : {};
  const vramLimit = pickNum(gpu, "vram_total_mib") ?? DEFAULT_VRAM_MIB;
  const ramBytes = pickNum(host, "ram_total_bytes");
  const ramLimit = ramBytes === null ? DEFAULT_RAM_MB : ramBytes / 1024 ** 2;
  const measuredRows = rows.filter((r) => tierOf(r) === "MEASURED");
  const maxEval = Math.max(0, ...measuredRows.map((r) => num(r.eval_tps) ?? 0));
  const tiers = recList(data?.hardware_tiers);
  const airllm = isRec(data?.airllm) ? (data?.airllm as Rec) : {};
  const probe = isRec(data?.paired_backend_probe) ? (data?.paired_backend_probe as Rec) : {};

  return (
    <div className="main-stack">
      <div className="card">
        <div className="view-head">
          <div>
            <h2 className="view-title">Deployment &amp; Hardware Requirements</h2>
            <p className="view-sub">
              What a local team needs to run each model, with every figure labelled by how it is known. Rows below are grouped by evidence tier and are never blended.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={reload} disabled={loading}>
            Refresh
          </button>
        </div>
        <EvidenceLegend />
      </div>

      <LoadState loading={loading && !data} error={error} what="runtime qualification" onRetry={reload} />

      {data && <HostCard host={host} />}

      {data && (
        <div className="card">
          <h3 className="section-title">Measured deployment comparison</h3>
          {rows.length === 0 ? (
            <div className="empty-state compact">No deployment rows were provided by the API.</div>
          ) : (
            <>
              <div className="deploy-grid">
                {rows.map((r, i) => (
                  <DeploymentCard key={`${r.model}-${i}`} row={r} maxEval={maxEval} vramLimit={vramLimit} ramLimit={ramLimit} />
                ))}
              </div>
              <div className="brand-sub" style={{ margin: "8px 0" }}>
                Bar markers show the frozen deployment gates: peak ≤ {fmtInt(GATE_VRAM_MIB)} MiB dedicated VRAM and ≤ 14.25 GiB physical RAM, leaving headroom for the host.
                They are acceptance targets, not claims that any probe met them.
              </div>
              <div className="table-scroll">
                <table className="deploy-table">
                  <thead>
                    <tr>
                      <th>Model</th>
                      <th>Evidence</th>
                      <th>Architecture</th>
                      <th>Params (active)</th>
                      <th>Quant</th>
                      <th>Weights</th>
                      <th>Loads</th>
                      <th>Stable</th>
                      <th>Multi-step</th>
                      <th>Peak RAM</th>
                      <th>Peak VRAM</th>
                      <th>Decode tok/s</th>
                      <th>Prefill tok/s</th>
                      <th>Median</th>
                      <th>p95</th>
                      <th>Qualification</th>
                      <th>Verified success</th>
                      <th>Notes</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r, i) => {
                      const tier = tierOf(r);
                      return (
                        <tr key={`${r.model}-${i}`} className={`tier-row tier-${tier.toLowerCase()}`}>
                          <td className="mono">
                            <strong>{r.model}</strong>
                          </td>
                          <td>
                            <TierBadge tier={tier} />
                          </td>
                          <td>{r.architecture || NA}</td>
                          <td className="mono">
                            {r.parameters || NA}
                            {r.active_parameters && r.active_parameters !== r.parameters ? ` (${r.active_parameters})` : ""}
                          </td>
                          <td className="mono">{r.quantization ?? NA}</td>
                          <td className="mono">
                            <Val tier={tier} v={r.weights_gib} fmt={(n) => (n === null ? NA : `${fmtFixed(n, 2)} GiB`)} />
                          </td>
                          <td>
                            <Check tier={tier} v={r.loads_successfully} />
                          </td>
                          <td>
                            <Check tier={tier} v={r.inference_stable} />
                          </td>
                          <td>
                            <Check tier={tier} v={r.multistep_practical} />
                          </td>
                          <td className="mono">
                            <Val tier={tier} v={r.peak_ram_mb} fmt={(n) => fmtMB(n)} />
                          </td>
                          <td className="mono">
                            <Val tier={tier} v={r.peak_vram_mib} fmt={(n) => fmtMiB(n)} />
                          </td>
                          <td className="mono">
                            <Val tier={tier} v={r.eval_tps} fmt={(n) => fmtFixed(n, 1)} />
                          </td>
                          <td className="mono">
                            <Val tier={tier} v={r.prompt_tps} fmt={(n) => fmtFixed(n, 0)} />
                          </td>
                          <td className="mono">
                            <Val tier={tier} v={r.median_latency_ms} fmt={(n) => fmtMs(n)} />
                          </td>
                          <td className="mono">
                            <Val tier={tier} v={r.p95_latency_ms} fmt={(n) => fmtMs(n)} />
                          </td>
                          <td>{tier === "MEASURED" ? <StatusBadge status={r.qualification_status} /> : <span className="na">{NA}</span>}</td>
                          <td className="mono">
                            <Val tier={tier} v={r.verified_success_rate} fmt={(n) => fmtPct01(n, 0)} />
                          </td>
                          <td className="notes-cell">
                            <Note text={r.notes} limit={110} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <div className="brand-sub" style={{ marginTop: 6 }}>
                † UNVALIDATED values are projections for hardware that was not available. They are shown for planning only and are never ranked against MEASURED rows. A dash is
                null: not measured or not runnable, never zero.
              </div>
            </>
          )}
        </div>
      )}

      {data && (
        <div className="card">
          <h3 className="section-title">Hardware tiers</h3>
          {tiers.length > 0 ? (
            <div className="deploy-grid">
              {tiers.map((t, i) => (
                <TierCard key={i} rec={t} />
              ))}
            </div>
          ) : (
            <>
              <div className="brand-sub" style={{ marginBottom: 8 }}>
                The API sent no tier records; these are the tiers defined in the frozen protocol (§6). They contain no measurements.
              </div>
              <div className="deploy-grid">
                {PROTOCOL_TIERS.map((t) => (
                  <div key={t.tier} className={`deploy-card tier-card tier-${t.evidence_tier.toLowerCase()}`}>
                    <div className="deploy-card-head">
                      <div className="mono deploy-model">{t.tier}</div>
                      <TierBadge tier={t.evidence_tier} />
                    </div>
                    <div className="deploy-notes">{t.note}</div>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {data && (
        <div className="card">
          <div className="exp-card-head" style={{ marginBottom: 6 }}>
            <div>
              <h3 className="section-title" style={{ margin: 0 }}>
                llama.cpp CPU/GPU offload curves
              </h3>
              <div className="brand-sub">
                Measured with <span className="mono">-ngl</span> sweeps at 4,096 context: how decode speed and dedicated VRAM change as layers move between CPU and GPU (7B, 14B,
                gpt-oss:20b).
              </div>
            </div>
            <Badge tone="measured">MEASURED</Badge>
          </div>
          <OffloadCurves data={data.offload_sweeps} vramLimitMiB={vramLimit} />
        </div>
      )}

      {data && (
        <div className="card">
          <div className="exp-card-head" style={{ marginBottom: 6 }}>
            <h3 className="section-title" style={{ margin: 0 }}>
              AirLLM layer streaming
            </h3>
            <Badge tone="measured" wrap>
              MEASURED · 0.5B surrogate
            </Badge>
          </div>
          {Object.keys(airllm).length > 0 ? <AirLLMPanel data={airllm} /> : <div className="empty-state compact">No AirLLM findings were provided.</div>}
        </div>
      )}

      {data && (
        <div className="card">
          <div className="exp-card-head" style={{ marginBottom: 6 }}>
            <div>
              <h3 className="section-title" style={{ margin: 0 }}>
                Ollama vs standalone llama-server (paired probe)
              </h3>
              <div className="brand-sub">Same artifact and layer split; one runtime loaded at a time; order alternated.</div>
            </div>
            <Badge tone="measured">MEASURED</Badge>
          </div>
          {Object.keys(probe).length > 0 ? <PairedProbePanel data={probe} /> : <div className="empty-state compact">No paired backend probe was provided.</div>}
        </div>
      )}

      {data && (
        <Banner tone="info" title="How to read this page">
          Only MEASURED rows describe this machine. Throughput from a smoke probe is not a verified-yield or latency result for a coding workload; the deployment gates (yield,
          latency, memory, stability) apply once verified benchmark runs exist.
        </Banner>
      )}
    </div>
  );
}
