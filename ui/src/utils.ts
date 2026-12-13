import { useCallback, useEffect, useRef, useState } from "react";
import type { RefObject } from "react";

export type Rec = Record<string, unknown>;

/** Rendered for any value that is `null`/missing: unmeasured is never shown as zero. */
export const NA = "—";

/* ------------------------------------------------------------------ */
/* Safe accessors for loosely-typed API payloads                       */
/* ------------------------------------------------------------------ */

export function isRec(v: unknown): v is Rec {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

export function num(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

export function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() !== "" ? v : null;
}

export function bool(v: unknown): boolean | null {
  return typeof v === "boolean" ? v : null;
}

export function recList(v: unknown): Rec[] {
  return Array.isArray(v) ? v.filter(isRec) : [];
}

export function strList(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
}

export function pickNum(r: unknown, ...keys: string[]): number | null {
  if (!isRec(r)) return null;
  for (const k of keys) {
    const n = num(r[k]);
    if (n !== null) return n;
  }
  return null;
}

export function pickStr(r: unknown, ...keys: string[]): string | null {
  if (!isRec(r)) return null;
  for (const k of keys) {
    const s = str(r[k]);
    if (s !== null) return s;
  }
  return null;
}

export function pickBool(r: unknown, ...keys: string[]): boolean | null {
  if (!isRec(r)) return null;
  for (const k of keys) {
    const b = bool(r[k]);
    if (b !== null) return b;
  }
  return null;
}

/** Breadth-first lookup of `key` inside nested plain objects (arrays are not traversed). */
export function deepFind(obj: unknown, key: string, maxDepth = 3): unknown {
  const queue: Array<[unknown, number]> = [[obj, 0]];
  while (queue.length > 0) {
    const [cur, depth] = queue.shift() as [unknown, number];
    if (!isRec(cur)) continue;
    if (key in cur && cur[key] !== undefined) return cur[key];
    if (depth < maxDepth) {
      for (const v of Object.values(cur)) {
        if (isRec(v)) queue.push([v, depth + 1]);
      }
    }
  }
  return undefined;
}

export function safeJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2) ?? String(value);
  } catch {
    return String(value);
  }
}

export function prettyKey(key: string): string {
  return key.replace(/_/g, " ").replace(/\s+/g, " ").trim();
}

/* ------------------------------------------------------------------ */
/* Formatters                                                          */
/* ------------------------------------------------------------------ */

const intFmt = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });

export function fmtInt(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v) ? NA : intFmt.format(Math.round(v));
}

export function fmtFixed(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return NA;
  return v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Fraction (0..1) → percent string. */
export function fmtPct01(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return NA;
  return `${(v * 100).toFixed(digits)}%`;
}

/** Already-a-percent value → string with suffix. */
export function fmtPct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return NA;
  return `${v.toFixed(digits)}%`;
}

export function fmtSigned(v: number | null | undefined, digits = 1, suffix = ""): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return NA;
  const body = v.toFixed(digits);
  return `${v > 0 ? "+" : ""}${body}${suffix}`;
}

export function fmtMs(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return NA;
  if (v >= 60_000) {
    const minutes = Math.floor(v / 60_000);
    const seconds = Math.round((v % 60_000) / 1000);
    return `${minutes}m ${seconds}s`;
  }
  if (v >= 1000) return `${(v / 1000).toFixed(2)} s`;
  return `${v.toFixed(v < 10 ? 2 : 0)} ms`;
}

export function fmtMiB(v: number | null | undefined): string {
  return v === null || v === undefined ? NA : `${fmtInt(v)} MiB`;
}

export function fmtMB(v: number | null | undefined): string {
  return v === null || v === undefined ? NA : `${fmtInt(v)} MB`;
}

export function fmtTps(v: number | null | undefined): string {
  return v === null || v === undefined || !Number.isFinite(v) ? NA : `${fmtFixed(v, 1)} tok/s`;
}

export function fmtGiB(v: number | null | undefined, digits = 2): string {
  return v === null || v === undefined || !Number.isFinite(v) ? NA : `${v.toFixed(digits)} GiB`;
}

export function fmtBytesGiB(bytes: number | null | undefined, digits = 2): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return NA;
  return `${(bytes / 1024 ** 3).toFixed(digits)} GiB`;
}

export function fmtBool(v: boolean | null | undefined, yes = "yes", no = "no"): string {
  return v === null || v === undefined ? NA : v ? yes : no;
}

export function shortId(id: string | null | undefined, len = 8): string {
  if (!id) return NA;
  return id.length > len ? id.slice(0, len) : id;
}

/* ------------------------------------------------------------------ */
/* Hooks                                                               */
/* ------------------------------------------------------------------ */

export interface ApiState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

export function useApi<T>(url: string | null): ApiState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(url !== null);
  const [tick, setTick] = useState<number>(0);

  useEffect(() => {
    if (url === null) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    fetch(url, { signal: controller.signal })
      .then(async (res) => {
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}${res.statusText ? ` ${res.statusText}` : ""} for ${url}`);
        }
        return (await res.json()) as T;
      })
      .then((json) => {
        setData(json);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });
    return () => controller.abort();
  }, [url, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

/** Tracks the rendered pixel width of an element so SVG charts keep readable text at any size. */
export function useElementWidth<T extends HTMLElement>(fallback = 640): [RefObject<T>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState<number>(fallback);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      const w = el.getBoundingClientRect().width;
      if (w > 0) setWidth(Math.round(w));
    };
    update();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", update);
      return () => window.removeEventListener("resize", update);
    }
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return [ref, width];
}
