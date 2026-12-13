import React, { useMemo, useState } from "react";
import { NA, useElementWidth } from "../utils";

/* ------------------------------------------------------------------ */
/* Scale helpers                                                       */
/* ------------------------------------------------------------------ */

function niceStep(raw: number): number {
  if (!(raw > 0) || !Number.isFinite(raw)) return 1;
  const exp = Math.floor(Math.log10(raw));
  const f = raw / Math.pow(10, exp);
  const nf = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return nf * Math.pow(10, exp);
}

export function niceScale(maxValue: number, count = 4): { max: number; ticks: number[] } {
  const safe = maxValue > 0 && Number.isFinite(maxValue) ? maxValue : 1;
  const step = niceStep(safe / count);
  const top = Math.ceil(safe / step - 1e-9) * step;
  const ticks: number[] = [];
  for (let v = 0; v <= top + step / 2; v += step) ticks.push(Number(v.toFixed(10)));
  return { max: top, ticks };
}

function defaultYFormat(v: number): string {
  if (Math.abs(v) >= 1000) return `${(v / 1000).toFixed(v % 1000 === 0 ? 0 : 1)}k`;
  if (Number.isInteger(v)) return String(v);
  return v.toFixed(1);
}

function defaultXFormat(v: number): string {
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

/* ------------------------------------------------------------------ */
/* Phase colours shared by Hardware Monitor charts and legends         */
/* ------------------------------------------------------------------ */

export const SAMPLE_PHASES: { id: string; label: string; color: string }[] = [
  { id: "model_load", label: "Model load", color: "#c98a1b" },
  { id: "inference", label: "Inference", color: "#0f6e56" },
  { id: "tool_execution", label: "Tool execution", color: "#2b5f8a" },
  { id: "verification", label: "Verification", color: "#7a4fa3" },
  { id: "idle", label: "Idle", color: "#9aa59d" },
];

export function phaseColor(phase: string): string {
  return SAMPLE_PHASES.find((p) => p.id === phase)?.color ?? "#9aa59d";
}

export function PhaseLegend({ phases }: { phases?: string[] }) {
  const shown = phases ? SAMPLE_PHASES.filter((p) => phases.includes(p.id)) : SAMPLE_PHASES;
  return (
    <div className="legend-row" aria-label="Phase colours">
      {shown.map((p) => (
        <span key={p.id} className="legend-item">
          <span className="legend-swatch band" style={{ background: p.color }} />
          {p.label}
        </span>
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* XY line / area chart                                                */
/* ------------------------------------------------------------------ */

export interface XYPoint {
  x: number;
  y: number | null;
}

export interface XYSeries {
  id: string;
  label: string;
  color: string;
  points: XYPoint[];
  dashed?: boolean;
  area?: boolean;
  markers?: boolean;
}

export interface XYBand {
  x0: number;
  x1: number;
  color: string;
  label: string;
}

export interface XYRef {
  y: number;
  label: string;
  color?: string;
}

interface XYChartProps {
  title: string;
  subtitle?: string;
  series: XYSeries[];
  bands?: XYBand[];
  refs?: XYRef[];
  xLabel?: string;
  yUnit?: string;
  xFormat?: (v: number) => string;
  yFormat?: (v: number) => string;
  yMax?: number;
  height?: number;
  emptyText?: string;
  /** Put x ticks on whole numbers only (call index, layer count). */
  xInteger?: boolean;
  /** Extra room, in x units, on both sides of the data. */
  xPad?: number;
}

const MARGIN = { l: 50, r: 12, t: 10, b: 30 };

/**
 * Responsive SVG line/area chart. The SVG is rendered at the measured pixel width, so text keeps a
 * constant size from desktop down to a 390px viewport. Null values break the line (gaps are not filled).
 */
export function XYChart({
  title,
  subtitle,
  series,
  bands = [],
  refs = [],
  xLabel,
  yUnit = "",
  xFormat = defaultXFormat,
  yFormat = defaultYFormat,
  yMax,
  height = 220,
  emptyText = "No data points recorded.",
  xInteger = false,
  xPad = 0,
}: XYChartProps) {
  const [wrapRef, width] = useElementWidth<HTMLDivElement>(560);
  const [hoverX, setHoverX] = useState<number | null>(null);

  const geometry = useMemo(() => {
    const allPoints = series.flatMap((s) => s.points.filter((p) => p.y !== null) as { x: number; y: number }[]);
    if (allPoints.length === 0) return null;
    const xsAll = [...allPoints.map((p) => p.x), ...bands.flatMap((b) => [b.x0, b.x1])];
    let xMin = Math.min(...xsAll) - xPad;
    let xMax = Math.max(...xsAll) + xPad;
    if (xMax - xMin < 1e-9) {
      xMin -= 0.5;
      xMax += 0.5;
    }
    const yTop = Math.max(...allPoints.map((p) => p.y), ...refs.map((r) => r.y), yMax ?? 0);
    const scale = niceScale(yTop);
    const hoverXs = Array.from(new Set(allPoints.map((p) => p.x))).sort((a, b) => a - b);
    return { xMin, xMax, scale, hoverXs };
  }, [series, bands, refs, yMax, xPad]);

  const plotW = Math.max(width - MARGIN.l - MARGIN.r, 40);
  const plotH = height - MARGIN.t - MARGIN.b;

  if (!geometry) {
    return (
      <div className="chart-card">
        <h3>{title}</h3>
        <div className="empty-state compact">{emptyText}</div>
      </div>
    );
  }

  const { xMin, xMax, scale, hoverXs } = geometry;
  const sx = (x: number) => MARGIN.l + ((x - xMin) / (xMax - xMin)) * plotW;
  const sy = (y: number) => MARGIN.t + plotH - (y / scale.max) * plotH;

  const maxXTicks = Math.max(2, Math.min(7, Math.floor(plotW / 80)));
  let xTicks: number[];
  if (xInteger) {
    const lo = Math.ceil(xMin - 1e-9);
    const hi = Math.floor(xMax + 1e-9);
    const step = Math.max(1, Math.ceil((hi - lo) / (maxXTicks - 1)));
    xTicks = [];
    for (let v = lo; v <= hi; v += step) xTicks.push(v);
    if (xTicks.length === 0) xTicks = [Math.round((xMin + xMax) / 2)];
  } else {
    xTicks = Array.from({ length: maxXTicks }, (_, i) => xMin + ((xMax - xMin) * i) / (maxXTicks - 1));
  }

  function segments(points: XYPoint[]): { x: number; y: number }[][] {
    const out: { x: number; y: number }[][] = [];
    let cur: { x: number; y: number }[] = [];
    for (const p of points) {
      if (p.y === null) {
        if (cur.length) out.push(cur);
        cur = [];
      } else {
        cur.push({ x: p.x, y: p.y });
      }
    }
    if (cur.length) out.push(cur);
    return out;
  }

  function onMove(evt: React.PointerEvent<SVGRectElement>) {
    const rect = evt.currentTarget.getBoundingClientRect();
    const px = ((evt.clientX - rect.left) / Math.max(rect.width, 1)) * plotW;
    const dataX = xMin + (px / plotW) * (xMax - xMin);
    let best = hoverXs[0];
    for (const hx of hoverXs) if (Math.abs(hx - dataX) < Math.abs(best - dataX)) best = hx;
    setHoverX(best);
  }

  const hoverValues =
    hoverX === null
      ? []
      : series.map((s) => {
          let best: XYPoint | null = null;
          for (const p of s.points) {
            if (p.y === null) continue;
            if (best === null || Math.abs(p.x - hoverX) < Math.abs(best.x - hoverX)) best = p;
          }
          const exact = best !== null && Math.abs(best.x - hoverX) < 1e-9;
          return { s, value: exact && best ? best.y : null };
        });
  const hoverBand = hoverX === null ? null : (bands.find((b) => hoverX >= b.x0 && hoverX <= b.x1) ?? null);
  const hoverPct = hoverX === null ? 0 : (sx(hoverX) / width) * 100;

  return (
    <div className="chart-card">
      <h3>{title}</h3>
      {subtitle && <div className="chart-sub">{subtitle}</div>}
      <div className="chart-box" ref={wrapRef}>
        <svg
          width="100%"
          height={height}
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label={title}
          onPointerLeave={() => setHoverX(null)}
        >
          <title>{title}</title>
          <rect x={MARGIN.l} y={MARGIN.t} width={plotW} height={plotH} fill="#fbfcfb" stroke="#e4e8e3" />
          {bands.map((b, i) => (
            <rect
              key={`band-${i}`}
              x={sx(b.x0)}
              y={MARGIN.t}
              width={Math.max(sx(b.x1) - sx(b.x0), 1)}
              height={plotH}
              fill={b.color}
              opacity={0.16}
            >
              <title>{b.label}</title>
            </rect>
          ))}
          {scale.ticks.map((t) => (
            <g key={`yt-${t}`}>
              <line x1={MARGIN.l} x2={MARGIN.l + plotW} y1={sy(t)} y2={sy(t)} stroke="#e4e8e3" strokeWidth={1} />
              <text x={MARGIN.l - 6} y={sy(t) + 3.5} fontSize={10} fontFamily="monospace" fill="#525e55" textAnchor="end">
                {yFormat(t)}
              </text>
            </g>
          ))}
          {xTicks.map((t, i) => {
            const px = sx(t);
            const anchor = px < MARGIN.l + 14 ? "start" : px > MARGIN.l + plotW - 14 ? "end" : "middle";
            return (
              <text key={`xt-${i}`} x={px} y={height - 12} fontSize={10} fontFamily="monospace" fill="#525e55" textAnchor={anchor}>
                {xFormat(t)}
              </text>
            );
          })}
          {xLabel && (
            <text x={MARGIN.l + plotW / 2} y={height - 1} fontSize={10} fontFamily="monospace" fill="#8a948c" textAnchor="middle">
              {xLabel}
            </text>
          )}
          {refs.map((r, i) => (
            <g key={`ref-${i}`}>
              <line
                x1={MARGIN.l}
                x2={MARGIN.l + plotW}
                y1={sy(r.y)}
                y2={sy(r.y)}
                stroke={r.color ?? "#b83227"}
                strokeDasharray="5 4"
                strokeWidth={1.2}
              />
              <text x={MARGIN.l + plotW - 4} y={sy(r.y) - 4} fontSize={10} fontFamily="monospace" fill={r.color ?? "#b83227"} textAnchor="end">
                {r.label}
              </text>
            </g>
          ))}
          {series.map((s) =>
            segments(s.points).map((seg, i) => {
              const path = seg.map((p, k) => `${k === 0 ? "M" : "L"}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join(" ");
              const first = seg[0];
              const last = seg[seg.length - 1];
              return (
                <g key={`${s.id}-${i}`}>
                  {s.area && seg.length > 1 && (
                    <path
                      d={`${path} L${sx(last.x).toFixed(1)},${sy(0).toFixed(1)} L${sx(first.x).toFixed(1)},${sy(0).toFixed(1)} Z`}
                      fill={s.color}
                      opacity={0.18}
                    />
                  )}
                  {seg.length > 1 && (
                    <path
                      d={path}
                      fill="none"
                      stroke={s.color}
                      strokeWidth={1.8}
                      strokeDasharray={s.dashed ? "5 3" : undefined}
                      strokeLinejoin="round"
                    />
                  )}
                  {(s.markers || seg.length === 1 || seg.length <= 40) &&
                    seg.map((p, k) => <circle key={k} cx={sx(p.x)} cy={sy(p.y)} r={seg.length === 1 ? 4 : 2.6} fill={s.color} />)}
                </g>
              );
            })
          )}
          {hoverX !== null && (
            <line x1={sx(hoverX)} x2={sx(hoverX)} y1={MARGIN.t} y2={MARGIN.t + plotH} stroke="#161b17" strokeWidth={1} opacity={0.55} />
          )}
          <rect
            x={MARGIN.l}
            y={MARGIN.t}
            width={plotW}
            height={plotH}
            fill="transparent"
            onPointerMove={onMove}
            onPointerDown={onMove}
            style={{ touchAction: "pan-y" }}
          />
        </svg>
        {hoverX !== null && (
          <div className="chart-tip" style={{ left: `${Math.min(Math.max(hoverPct, 18), 82)}%` }}>
            <div className="chart-tip-head">
              {xFormat(hoverX)}
              {hoverBand ? ` · ${hoverBand.label}` : ""}
            </div>
            {hoverValues.map(({ s, value }) => (
              <div key={s.id} className="chart-tip-row">
                <span className="legend-swatch" style={{ background: s.color }} />
                {s.label}: <strong>{value === null ? NA : `${yFormat(value)}${yUnit ? ` ${yUnit}` : ""}`}</strong>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="legend-row">
        {series.map((s) => (
          <span key={s.id} className="legend-item">
            <span className="legend-swatch" style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
        {refs.map((r, i) => (
          <span key={`ref-${i}`} className="legend-item">
            <span className="legend-swatch dashed" style={{ borderColor: r.color ?? "#b83227" }} />
            {r.label}
          </span>
        ))}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Horizontal bars (CSS based, naturally responsive)                    */
/* ------------------------------------------------------------------ */

export interface HBarRow {
  id: string;
  label: string;
  value: number | null;
  display?: string;
  color?: string;
  sub?: string;
  title?: string;
  ghost?: number | null;
  marker?: number | null;
  markerLabel?: string;
  onClick?: () => void;
  emphasis?: boolean;
}

export function HBars({
  rows,
  max,
  ariaLabel,
  stacked = false,
}: {
  rows: HBarRow[];
  max?: number;
  ariaLabel: string;
  /** Label and value above, bar below: for narrow containers such as cards. */
  stacked?: boolean;
}) {
  const ceiling = Math.max(
    max ?? 0,
    ...rows.map((r) => r.value ?? 0),
    ...rows.map((r) => r.ghost ?? 0),
    ...rows.map((r) => r.marker ?? 0),
    1e-9
  );
  const pct = (v: number | null | undefined) => `${Math.min(100, Math.max(0, ((v ?? 0) / ceiling) * 100))}%`;

  return (
    <div className={`hbars ${stacked ? "stacked" : ""}`} role="list" aria-label={ariaLabel}>
      {rows.map((r) => {
        const body = (
          <>
            <div className="hbar-label">
              <span className="hbar-label-main">{r.label}</span>
              {r.sub && <span className="hbar-sub">{r.sub}</span>}
            </div>
            <div className="hbar-track">
              {r.ghost !== undefined && r.ghost !== null && <div className="hbar-ghost" style={{ width: pct(r.ghost) }} />}
              {r.value !== null && r.value > 0 && (
                <div className="hbar-fill" style={{ width: pct(r.value), background: r.color }} />
              )}
              {r.marker !== undefined && r.marker !== null && (
                <div className="hbar-marker" style={{ left: pct(r.marker) }} title={r.markerLabel} />
              )}
            </div>
            <div className="hbar-value">{r.display ?? (r.value === null ? NA : String(r.value))}</div>
          </>
        );
        return r.onClick ? (
          <button
            key={r.id}
            type="button"
            role="listitem"
            className={`hbar-row clickable ${r.emphasis ? "emphasis" : ""}`}
            title={r.title}
            onClick={r.onClick}
          >
            {body}
          </button>
        ) : (
          <div key={r.id} role="listitem" className={`hbar-row ${r.emphasis ? "emphasis" : ""}`} title={r.title}>
            {body}
          </div>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Grouped (A vs B) bars and diverging bars                              */
/* ------------------------------------------------------------------ */

export interface DualBarRow {
  id: string;
  label: string;
  sub?: string;
  a: number | null;
  b: number | null;
  aDisplay: string;
  bDisplay: string;
  note?: string;
  noteTone?: "ok" | "err" | "neutral";
}

export function DualBars({
  rows,
  max,
  aLabel,
  bLabel,
  aColor = "#6b7a70",
  bColor = "#0f6e56",
  ariaLabel,
}: {
  rows: DualBarRow[];
  max?: number;
  aLabel: string;
  bLabel: string;
  aColor?: string;
  bColor?: string;
  ariaLabel: string;
}) {
  const ceiling = Math.max(max ?? 0, ...rows.map((r) => Math.max(r.a ?? 0, r.b ?? 0)), 1e-9);
  const w = (v: number | null) => `${v === null ? 0 : Math.min(100, (v / ceiling) * 100)}%`;
  return (
    <div className="dual-bars" role="list" aria-label={ariaLabel}>
      <div className="legend-row">
        <span className="legend-item">
          <span className="legend-swatch" style={{ background: aColor }} />
          {aLabel}
        </span>
        <span className="legend-item">
          <span className="legend-swatch" style={{ background: bColor }} />
          {bLabel}
        </span>
      </div>
      {rows.map((r) => (
        <div key={r.id} className="dual-row" role="listitem">
          <div className="dual-label">
            <span className="hbar-label-main">{r.label}</span>
            {r.sub && <span className="hbar-sub">{r.sub}</span>}
            {r.note && <span className={`dual-note ${r.noteTone ?? "neutral"}`}>{r.note}</span>}
          </div>
          <div className="dual-bars-body">
            <div className="dual-line">
              <div className="hbar-track thin">
                <div className="hbar-fill" style={{ width: w(r.a), background: aColor }} />
              </div>
              <span className="hbar-value">{r.aDisplay}</span>
            </div>
            <div className="dual-line">
              <div className="hbar-track thin">
                <div className="hbar-fill" style={{ width: w(r.b), background: bColor }} />
              </div>
              <span className="hbar-value">{r.bDisplay}</span>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

export interface DivergingRow {
  id: string;
  label: string;
  sub?: string;
  values: { id: string; value: number | null; display: string; color?: string }[];
}

/** Bars growing left (negative) or right (positive) from a shared zero line. */
export function DivergingBars({
  rows,
  seriesLegend,
  ariaLabel,
  positiveIsGood = true,
}: {
  rows: DivergingRow[];
  seriesLegend?: { id: string; label: string; color: string }[];
  ariaLabel: string;
  positiveIsGood?: boolean;
}) {
  const maxAbs = Math.max(...rows.flatMap((r) => r.values.map((v) => Math.abs(v.value ?? 0))), 1e-9);
  return (
    <div className="diverging" role="list" aria-label={ariaLabel}>
      {seriesLegend && (
        <div className="legend-row">
          {seriesLegend.map((s) => (
            <span key={s.id} className="legend-item">
              <span className="legend-swatch" style={{ background: s.color }} />
              {s.label}
            </span>
          ))}
        </div>
      )}
      {rows.map((r) => (
        <div key={r.id} className="dual-row" role="listitem">
          <div className="dual-label">
            <span className="hbar-label-main">{r.label}</span>
            {r.sub && <span className="hbar-sub">{r.sub}</span>}
          </div>
          <div className="dual-bars-body">
            {r.values.map((v) => {
              const frac = v.value === null ? 0 : Math.min(1, Math.abs(v.value) / maxAbs) * 50;
              const positive = (v.value ?? 0) >= 0;
              const good = positive === positiveIsGood;
              return (
                <div key={v.id} className="dual-line">
                  <div className="div-track">
                    <div className="div-zero" />
                    {v.value !== null && (
                      <div
                        className="div-fill"
                        style={{
                          width: `${frac}%`,
                          left: positive ? "50%" : `${50 - frac}%`,
                          background: v.color ?? (good ? "#157a49" : "#b83227"),
                        }}
                      />
                    )}
                  </div>
                  <span className="hbar-value">{v.display}</span>
                </div>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}
