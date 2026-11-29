import { useEffect, useMemo, useRef, useState } from "react";
import type { TrendDay } from "../api/client";
import { compact } from "./ui";
import { niceScale } from "../lib/chartKit";

const SALES = "#1b5a54";
const EXPENSES = "#c4730b";
const PREV = "#8c968f";

type Bucket = "day" | "week" | "month";
const day = (iso: string, bucket: Bucket = "day") => {
  const d = new Date(iso + "T00:00:00");
  if (bucket === "month") return d.toLocaleDateString("en-KE", { month: "short", year: "numeric" });
  const s = d.toLocaleDateString("en-KE", { day: "numeric", month: "short" });
  return bucket === "week" ? `Week of ${s}` : s;
};

/** Daily sales and expenses for the period, with the previous period's sales as a faint reference line.
 *  Drawn at real pixel width so text stays readable on phones. `unfinished` is the calendar's word, not the data's: when the
 *  period ends today (period.includes_today) its last point is still growing, so the last step is dashed and labelled "so far";
 *  a finished day with no sales is a real zero and is drawn as one. */
export function TrendChart({ current, previous, bucket = "day", height: heightProp, unfinished = false }: { current: TrendDay[]; previous: TrendDay[]; bucket?: Bucket; height?: number; unfinished?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(Math.max(280, el.clientWidth)));
    ro.observe(el); setW(Math.max(280, el.clientWidth));
    return () => ro.disconnect();
  }, []);

  const height = heightProp ?? (w < 520 ? 300 : 380);
  const geo = useMemo(() => {
    const padL = 52, padR = 28, padT = 30, padB = 30;
    const n = current.length;
    const sc = niceScale(0, Math.max(1, ...current.map((d) => Math.max(d.sales, d.expenses)), ...previous.map((d) => d.sales)), 4);
    const max = sc.max;
    const x = (i: number) => padL + (n <= 1 ? 0 : (i * (w - padL - padR)) / (n - 1));
    const y = (v: number) => padT + (1 - v / max) * (height - padT - padB);
    const line = (vals: number[]) => vals.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join("");
    return { padL, padR, padT, padB, n, max, ticks: sc.ticks, x, y, line };
  }, [current, previous, w, height]);

  const { padL, padR, padT, padB, n, ticks, x, y, line } = geo;
  const live = unfinished && n > 1;                                       // the last point is still in progress
  const upTo = live ? n - 1 : n;                                          // points drawn as finished history
  const part = (vals: number[]) => line(vals.slice(0, upTo));
  const tail = (vals: number[]) => `M${x(n - 2).toFixed(1)} ${y(vals[n - 2]).toFixed(1)}L${x(n - 1).toFixed(1)} ${y(vals[n - 1]).toFixed(1)}`;
  const salesPath = line(current.map((d) => d.sales));
  const area = `${salesPath}L${x(n - 1).toFixed(1)} ${y(0)}L${x(0).toFixed(1)} ${y(0)}Z`;
  const total = current.reduce((s, d) => s + d.sales, 0);
  const hd = hover != null ? current[hover] : null;
  const few = n <= 8;
  const sv = current.map((d) => d.sales);
  const hi = sv.indexOf(Math.max(...sv)), lo = sv.indexOf(Math.min(...sv));
  const labelled = new Set(few ? current.map((_, i) => i) : [hi, lo, n - 1]);
  const xTicks = few ? current.map((_, i) => i) : [0, 1, 2, 3, 4, 5].map((k) => Math.round((k * (n - 1)) / 5)).filter((v, i, a) => a.indexOf(v) === i);

  function move(e: React.PointerEvent<SVGSVGElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    const px = e.clientX - r.left;
    const i = Math.round(((px - padL) / Math.max(1, w - padL - padR)) * (n - 1));
    setHover(Math.max(0, Math.min(n - 1, i)));
  }

  return (
    <div ref={ref} className="relative">
      <svg width={w} height={height} role="img" aria-label={`Sales and spending by ${bucket}, ${n} ${bucket}s shown. Total sales ${Math.round(total).toLocaleString("en-KE")}.`}
        onPointerMove={move} onPointerLeave={() => setHover(null)} className="block touch-pan-y">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={padL} x2={w - padR} y1={y(t)} y2={y(t)} stroke={t === 0 ? "#a9b2a8" : "#e2e6df"} strokeWidth="1" />
            <text x={padL - 8} y={y(t) + 4} textAnchor="end" fontSize="12.5" fill="#46524d">{compact(t)}</text>
          </g>
        ))}
        {xTicks.map((i) => (
          <text key={i} x={x(i)} y={height - 8} textAnchor="middle" fontSize="12.5" fill="#46524d">{day(current[i].date, bucket === "week" ? "day" : bucket)}</text>
        ))}
        <path d={area} fill={SALES} opacity="0.08" />
        <path d={line(previous.map((d) => d.sales))} fill="none" stroke={PREV} strokeWidth="1.5" strokeDasharray="4 4" />
        <path d={part(current.map((d) => d.expenses))} fill="none" stroke={EXPENSES} strokeWidth="2" strokeLinejoin="round" />
        <path d={part(current.map((d) => d.sales))} fill="none" stroke={SALES} strokeWidth="2.75" strokeLinejoin="round" strokeLinecap="round" pathLength={1} className="draw" />
        {live && <path d={tail(current.map((d) => d.expenses))} fill="none" stroke={EXPENSES} strokeWidth="2" strokeDasharray="3 3" />}
        {live && <path d={tail(current.map((d) => d.sales))} fill="none" stroke={SALES} strokeWidth="2.75" strokeDasharray="3 3" strokeLinecap="round" />}
        {current.map((d, i) => {
          if (!labelled.has(i) || (hover != null && hover === i)) return null;
          const salesOnTop = d.sales >= d.expenses;
          const tag = (v: number, color: string, above: boolean, bold: boolean, key: string) => (
            <g key={key}>
              <circle cx={x(i)} cy={y(v)} r={bold ? 4 : 3.5} fill={color} stroke="#fff" strokeWidth="2" />
              <text x={x(i)} y={y(v) + (above ? -11 : 19)} textAnchor="middle" fontSize={bold ? 13 : 12} fontWeight={bold ? 700 : 600} fill={color} stroke="#fff" strokeWidth="3.5" paintOrder="stroke" strokeLinejoin="round">{compact(v)}</text>
            </g>
          );
          return <g key={i}>{tag(d.sales, SALES, salesOnTop, true, "s")}{(few || i === n - 1) && tag(d.expenses, EXPENSES, !salesOnTop, false, "e")}</g>;
        })}
        {hd && hover != null && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={padT} y2={height - padB} stroke="#16211e" strokeOpacity="0.25" />
            <circle cx={x(hover)} cy={y(hd.sales)} r="4.5" fill={SALES} stroke="#fff" strokeWidth="2" />
            <circle cx={x(hover)} cy={y(hd.expenses)} r="4" fill={EXPENSES} stroke="#fff" strokeWidth="2" />
          </g>
        )}
      </svg>
      {hd && hover != null && (
        <div className="pointer-events-none absolute top-1 z-10 rounded-sm border border-border bg-panel px-3 py-2 text-xs shadow-sm"
          style={{ left: Math.min(Math.max(x(hover) + 12, 8), w - 168) }}>
          <div className="font-semibold text-ink-text mb-1">{day(hd.date, bucket)}{live && hover === n - 1 ? " (so far)" : ""}</div>
          <div className="flex justify-between gap-6"><span style={{ color: SALES }}>Sales</span><span className="kpi-figure">{Math.round(hd.sales).toLocaleString("en-KE")}</span></div>
          <div className="flex justify-between gap-6"><span style={{ color: EXPENSES }}>Spending</span><span className="kpi-figure">{Math.round(hd.expenses).toLocaleString("en-KE")}</span></div>
        </div>
      )}
      <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-ink-muted mt-2 pl-[52px]">
        <span className="inline-flex items-center gap-1.5"><span className="inline-block w-4 h-[3px] rounded" style={{ background: SALES }} />Sales</span>
        <span className="inline-flex items-center gap-1.5"><span className="inline-block w-4 h-[2px] rounded" style={{ background: EXPENSES }} />Spending</span>
        {live && <span className="inline-flex items-center gap-1.5"><span className="inline-block w-4 border-t-2 border-dashed" style={{ borderColor: SALES }} />Still in progress</span>}
        {previous.length > 0 && <span className="inline-flex items-center gap-1.5"><span className="inline-block w-4 border-t-2 border-dashed" style={{ borderColor: PREV }} />Sales in the period before</span>}
      </div>
    </div>
  );
}
