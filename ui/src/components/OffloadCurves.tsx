import React, { useMemo } from "react";
import { NA, fmtFixed, fmtInt, isRec, pickNum, str, strList, type Rec } from "../utils";
import { Badge } from "./common";
import { HBars, XYChart, type XYSeries } from "./charts";

export interface SweepRow {
  model: string;
  group: string;
  label: string;
  status: string | null;
  ngl: number | null;
  gpuLayers: number | null;
  totalLayers: number | null;
  nCtx: number | null;
  loadMode: string | null;
  extra: string;
  vramMiB: number | null;
  serverRssGiB: number | null;
  evalTps: number | null;
  promptTps: number | null;
}

const SERIES_COLORS = ["#0f6e56", "#2b5f8a", "#c98a1b", "#7a4fa3", "#a8567a"];

function looksLikeRow(r: Rec): boolean {
  const hasLayerKey = ["n_gpu_layers", "ngl", "gpu_layers", "layers_offloaded"].some((k) => k in r);
  const hasPerf = ["warm_eval_tok_s", "eval_tok_s", "eval_tps", "warm", "cold", "vram_delta_mib", "vram_mib", "post_load"].some((k) => k in r);
  return hasLayerKey && hasPerf;
}

/** Extra llama-server flags minus the fixed reasoning-effort pin, e.g. `--n-cpu-moe 17`. */
function extraFlags(args: string[]): string {
  const out: string[] = [];
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--reasoning-effort") {
      i += 1;
      continue;
    }
    out.push(args[i]);
  }
  return out.join(" ");
}

function toRow(r: Rec, ctx: { model: string; group: string }): SweepRow {
  const layers = isRec(r.layers_offloaded) ? r.layers_offloaded : null;
  const warm = isRec(r.warm) ? r.warm : null;
  const post = isRec(r.post_load) ? r.post_load : null;
  const ngl = pickNum(r, "n_gpu_layers", "ngl", "gpu_layers");
  const extra = extraFlags(strList(r.extra_args));
  const rssBytes = post ? pickNum(post, "server_rss_bytes") : null;
  const label = [ngl !== null ? `-ngl ${ngl}` : "", extra].filter(Boolean).join(" ") || "default";
  return {
    model: str(r.model) ?? ctx.model,
    group: str(r.group) ?? ctx.group,
    label,
    status: str(r.status),
    ngl,
    gpuLayers: (layers ? pickNum(layers, "gpu") : null) ?? pickNum(r, "layers_on_gpu"),
    totalLayers: (layers ? pickNum(layers, "total") : null) ?? pickNum(r, "total_layers"),
    nCtx: pickNum(r, "n_ctx", "num_ctx"),
    loadMode: str(r.load_mode),
    extra,
    vramMiB: pickNum(r, "vram_delta_mib", "vram_mib", "peak_vram_mib") ?? (post ? pickNum(post, "vram_delta_mib") : null),
    serverRssGiB: pickNum(r, "server_rss_gib") ?? (rssBytes !== null ? rssBytes / 1024 ** 3 : null),
    evalTps:
      pickNum(r, "warm_eval_tok_s", "eval_tok_s", "eval_tps", "eval_tokens_per_s") ?? (warm ? pickNum(warm, "eval_tokens_per_s", "eval_tok_s") : null),
    promptTps:
      pickNum(r, "warm_prompt_tok_s", "prompt_tok_s", "prompt_tps", "prompt_tokens_per_s") ?? (warm ? pickNum(warm, "prompt_tokens_per_s", "prompt_tok_s") : null),
  };
}

/**
 * Accepts the sweep payload in any of its plausible shapes: a flat `sweep_table` list, an object keyed
 * by model (then by group) of raw llama-server runs, or a plain array of rows.
 */
export function normalizeSweeps(raw: unknown): SweepRow[] {
  const out: SweepRow[] = [];
  const seen = new Set<object>();

  function walk(node: unknown, ctx: { model: string; group: string }, depth: number): void {
    if (depth > 6 || node === null || typeof node !== "object" || seen.has(node)) return;
    seen.add(node);
    if (Array.isArray(node)) {
      for (const item of node) {
        if (isRec(item) && looksLikeRow(item)) out.push(toRow(item, ctx));
        else walk(item, ctx, depth + 1);
      }
      return;
    }
    const rec = node as Rec;
    if (Array.isArray(rec.sweep_table) && rec.sweep_table.length > 0) {
      walk(rec.sweep_table, ctx, depth + 1);
      return;
    }
    for (const [key, value] of Object.entries(rec)) {
      const next = { ...ctx };
      if (key.includes(":") || /qwen|gpt-oss|llama|devstral|mistral/i.test(key)) next.model = key;
      else next.group = key;
      walk(value, next, depth + 1);
    }
  }

  walk(raw, { model: "unknown model", group: "" }, 0);
  return out;
}

function mostCommon(values: number[]): number | null {
  if (values.length === 0) return null;
  const counts = new Map<number, number>();
  values.forEach((v) => counts.set(v, (counts.get(v) ?? 0) + 1));
  return Array.from(counts.entries()).sort((a, b) => b[1] - a[1] || a[0] - b[0])[0][0];
}

function averageByX(points: { x: number; y: number }[]): { x: number; y: number }[] {
  const buckets = new Map<number, number[]>();
  points.forEach((p) => buckets.set(p.x, [...(buckets.get(p.x) ?? []), p.y]));
  return Array.from(buckets.entries())
    .map(([x, ys]) => ({ x, y: ys.reduce((a, b) => a + b, 0) / ys.length }))
    .sort((a, b) => a.x - b.x);
}

function ModelSweep({ model, rows, vramLimitMiB }: { model: string; rows: SweepRow[]; vramLimitMiB: number }) {
  const ok = rows.filter((r) => r.status === null || r.status === "ok");
  const primaryCtx = mostCommon(ok.map((r) => r.nCtx).filter((v): v is number => v !== null));
  const main = ok.filter((r) => primaryCtx === null || r.nCtx === primaryCtx);
  const withSpeed = main.filter((r) => r.evalTps !== null);

  const seriesMap = new Map<string, SweepRow[]>();
  for (const r of withSpeed) {
    const key = `${r.loadMode ? `load ${r.loadMode}` : "default"}${r.extra ? ` · ${r.extra.replace(/-ngl \d+\s*/g, "")}` : ""}`;
    seriesMap.set(key, [...(seriesMap.get(key) ?? []), r]);
  }
  const seriesList = Array.from(seriesMap.entries()).sort((a, b) => b[1].length - a[1].length);
  const biggest = seriesList[0]?.[1] ?? [];
  const xOf = (r: SweepRow) => r.gpuLayers ?? r.ngl;
  const distinctX = new Set(biggest.map(xOf).filter((v): v is number => v !== null));
  const curve = distinctX.size >= 3;

  const buildSeries = (metric: (r: SweepRow) => number | null): XYSeries[] =>
    seriesList
      .map(([key, list], i): XYSeries => {
        const pts = averageByX(
          list
            .map((r) => ({ x: xOf(r), y: metric(r) }))
            .filter((p): p is { x: number; y: number } => p.x !== null && p.y !== null)
        );
        return {
          id: key,
          label: key,
          color: SERIES_COLORS[i % SERIES_COLORS.length],
          dashed: i > 0,
          markers: true,
          points: pts,
        };
      })
      .filter((s) => s.points.length >= 1);

  const totalLayers = biggest.find((r) => r.totalLayers !== null)?.totalLayers ?? null;
  const contextRows = ok.filter((r) => primaryCtx !== null && r.nCtx !== null && r.nCtx !== primaryCtx);

  return (
    <div className="offload-model">
      <div className="offload-head">
        <h4 className="mono">{model}</h4>
        <Badge tone="measured">MEASURED</Badge>
        {totalLayers !== null && <span className="brand-sub">{totalLayers} layers in total · context {primaryCtx ?? NA}</span>}
      </div>
      {curve ? (
        <div className="charts-grid">
          <XYChart
            title="Decode speed vs layers on GPU"
            series={buildSeries((r) => r.evalTps)}
            xLabel="layers offloaded to GPU"
            yUnit="tok/s"
            yFormat={(v) => (Number.isInteger(v) ? String(v) : v.toFixed(1))}
            xInteger
            height={210}
          />
          <XYChart
            title="Dedicated VRAM vs layers on GPU"
            series={buildSeries((r) => r.vramMiB)}
            refs={[{ y: vramLimitMiB, label: `${fmtInt(vramLimitMiB)} MiB card`, color: "#b83227" }]}
            xLabel="layers offloaded to GPU"
            yUnit="MiB"
            xInteger
            height={210}
          />
        </div>
      ) : (
        <div>
          <div className="brand-sub" style={{ marginBottom: 6 }}>
            Layer count is not the swept variable for this model (e.g. MoE expert placement), so configurations are listed by measured decode speed.
          </div>
          <HBars
            ariaLabel={`${model} configurations by decode speed`}
            rows={[...withSpeed]
              .sort((a, b) => (b.evalTps ?? 0) - (a.evalTps ?? 0))
              .map((r, i) => ({
                id: `${r.label}-${i}`,
                label: r.label,
                sub: r.loadMode ? `load ${r.loadMode}` : undefined,
                value: r.evalTps,
                display: `${fmtFixed(r.evalTps, 1)} tok/s · ${r.vramMiB === null ? NA : `${fmtInt(r.vramMiB)} MiB`}`,
                color: "#0f6e56",
              }))}
          />
        </div>
      )}
      {contextRows.length > 0 && (
        <div className="brand-sub" style={{ marginTop: 6 }}>
          Context scaling (not on the curve):{" "}
          {contextRows
            .map((r) => `${fmtInt(r.nCtx)} ctx → ${fmtFixed(r.evalTps, 1)} tok/s, ${r.vramMiB === null ? NA : `${fmtInt(r.vramMiB)} MiB`}`)
            .join(" · ")}
        </div>
      )}
      <details>
        <summary>All {rows.length} measured configurations for {model}</summary>
        <div className="table-scroll">
          <table className="dense">
            <thead>
              <tr>
                <th>Config</th>
                <th>Layers on GPU</th>
                <th>Context</th>
                <th>Load mode</th>
                <th>VRAM</th>
                <th>Server RSS</th>
                <th>Decode tok/s</th>
                <th>Prefill tok/s</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={`${r.label}-${i}`}>
                  <td className="mono">{r.label}</td>
                  <td className="mono">{r.gpuLayers === null ? NA : `${r.gpuLayers}${r.totalLayers ? `/${r.totalLayers}` : ""}`}</td>
                  <td className="mono">{fmtInt(r.nCtx)}</td>
                  <td className="mono">{r.loadMode ?? NA}</td>
                  <td className="mono">{r.vramMiB === null ? NA : `${fmtInt(r.vramMiB)} MiB`}</td>
                  <td className="mono">{r.serverRssGiB === null ? NA : `${fmtFixed(r.serverRssGiB, 2)} GiB`}</td>
                  <td className="mono">{fmtFixed(r.evalTps, 1)}</td>
                  <td className="mono">{fmtFixed(r.promptTps, 1)}</td>
                  <td className="mono">{r.status ?? NA}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

/** Measured `llama.cpp` CPU/GPU offload curves for every model present in the sweep payload. */
export function OffloadCurves({ data, vramLimitMiB = 6144 }: { data: unknown; vramLimitMiB?: number }) {
  const rows = useMemo(() => {
    try {
      return normalizeSweeps(data);
    } catch {
      return [];
    }
  }, [data]);
  const models = useMemo(() => {
    const map = new Map<string, SweepRow[]>();
    rows.forEach((r) => map.set(r.model, [...(map.get(r.model) ?? []), r]));
    return Array.from(map.entries());
  }, [rows]);

  if (models.length === 0) {
    return (
      <div className="empty-state compact">
        No offload sweep rows were found in the runtime qualification payload.
        {data !== undefined && data !== null && (
          <details>
            <summary>Show raw payload shape</summary>
            <pre className="code-block">{JSON.stringify(data, null, 2).slice(0, 4000)}</pre>
          </details>
        )}
      </div>
    );
  }

  return (
    <div className="offload-wrap">
      {models.map(([model, list]) => (
        <ModelSweep key={model} model={model} rows={list} vramLimitMiB={vramLimitMiB} />
      ))}
    </div>
  );
}
