// 모니터링과 대시보드의 패널들: 숫자, 시간대별 상태, 시계열. 치수는 Grafana의 패널·축·상태 타임라인에서 옮겼다(THIRD_PARTY.md).
import { createContext, useContext, useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { label } from "../lib/status";
import { clockAt, colorsFor, duration, splitGaps, stateColor, timeTicks, valueAt, valueTicks, type Point } from "../lib/monitor";

/** 세로선은 모든 패널에서 같은 시각을 가리킨다. `who`는 설명 상자를 띄울 패널. */
interface Hover { t: number | null; who: string; set: (t: number | null, who: string) => void }
const HoverCtx = createContext<Hover>({ t: null, who: "", set: () => {} });
export function SharedHover({ children }: { children: ReactNode }) {
  const [h, setH] = useState<{ t: number | null; who: string }>({ t: null, who: "" });
  return <HoverCtx.Provider value={{ ...h, set: (t, who) => setH({ t, who }) }}>{children}</HoverCtx.Provider>;
}

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const ro = new ResizeObserver(([e]) => setW(Math.floor(e!.contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

export const Panel = ({ title, to, w, h, half, scroll, children }: { title: ReactNode; to?: string; w: number; h?: number; half?: boolean; scroll?: boolean; children: ReactNode }) => (
  <section className={`gf-panel ${half ? "gf-half" : ""}`} style={{ "--w": w, height: h } as CSSProperties}>
    <h2>{to ? <Link to={to}>{title}</Link> : title}</h2>
    <div className={`gf-body ${scroll ? "gf-scroll" : ""}`}>{children}</div>
  </section>
);

export const State = ({ level }: { level: string }) => <span className="whitespace-nowrap"><i className="gf-dot" style={{ background: stateColor(level) }} />{label(level)}</span>;

/** 큰 숫자 하나. 색은 그 구역의 상태일 때만 쓴다. */
export function Stat({ title, to, value, unit, sub, level, spark, w = 4 }: { w?: number; title: string; to?: string; value: string; unit?: string; sub?: string; level?: string; spark?: Point[] }) {
  const color = level ? stateColor(level) : "var(--gf-max)";
  const pts = spark ?? [];
  const max = Math.max(1, ...pts.map((p) => p[1]));
  const lo = pts[0]?.[0] ?? 0, hi = pts[pts.length - 1]?.[0] ?? 1;
  const line = pts.map(([t, v]) => `${((t - lo) / Math.max(1, hi - lo)) * 100},${29 - (v / max) * 26}`);
  return (
    <section className="gf-panel gf-stat" style={{ "--w": w } as CSSProperties}>
      <h2>{to ? <Link to={to}>{title}</Link> : title}</h2>
      <div className="v" style={{ color }}>{value}{unit && <small>{unit}</small>}</div>
      {sub && <div className="s" title={sub}>{sub}</div>}
      {line.length > 1 && (
        <svg viewBox="0 0 100 30" preserveAspectRatio="none" aria-hidden="true">
          <polygon points={`0,30 ${line.join(" ")} 100,30`} fill="#5794F2" opacity={0.15} />
          <polyline points={line.join(" ")} fill="none" stroke="#5794F2" strokeWidth={1} vectorEffect="non-scaling-stroke" />
        </svg>
      )}
    </section>
  );
}

const Tip = ({ x, width, top, children }: { x: number; width: number; top: number; children: ReactNode }) => (
  <div className="gf-tip" style={{ top, left: 8 + x, transform: x > width * 0.6 ? "translateX(calc(-100% - 12px))" : "translateX(12px)" }}>{children}</div>
);

/** 마우스·화살표 → 시각. */
function useCursor(id: string, left: number, right: number, width: number, end: number, step: number) {
  const { t, who, set } = useContext(HoverCtx);
  const px = Math.max(1, width - left - right);
  return {
    t, mine: who === id,
    x: (s: number) => left + (s / end) * px,
    on: {
      tabIndex: 0,
      onPointerMove: (e: PointerEvent<SVGSVGElement>) => {
        const s = ((e.clientX - e.currentTarget.getBoundingClientRect().left - left) / px) * end;
        set(s >= 0 && s <= end ? s : null, id);
      },
      onPointerLeave: () => set(null, ""),
      onBlur: () => set(null, ""),
      onKeyDown: (e: KeyboardEvent) => {
        const d = e.key === "ArrowLeft" ? -1 : e.key === "ArrowRight" ? 1 : 0;
        if (!d) return;
        e.preventDefault();
        set(Math.min(end, Math.max(0, (who === id && t !== null ? t : end) + d * step)), id);
      },
    },
  };
}

export interface TimelineRow { key: string; label: string; spans: [number, number, string][]; note?: string }

/** 시간대별 상태(State timeline). 빈칸은 점검이 없던 때다. */
export function Timeline({ start, end, rows }: { start: string; end: number; rows: TimelineRow[] }) {
  const [ref, W] = useWidth();
  const L = 92, R = 8, RH = 28, BH = Math.round(RH * 0.9), H = rows.length * RH + 22;
  const c = useCursor("timeline", L, R, W, end, end / 96);
  const [row, setRow] = useState<number | null>(null);
  const cur = c.mine && c.t !== null && row !== null ? rows[row] : undefined;
  const hit = cur?.spans.find(([a, b]) => a <= c.t! && c.t! < b);
  return (
    <div ref={ref}>
      {W > 0 && (
        <svg width={W} height={H} role="img" aria-label="시간대별 상태. 화살표로 시각과 줄을 옮깁니다." className="block" {...c.on}
          onPointerMove={(e) => {
            c.on.onPointerMove(e);
            const i = Math.floor((e.clientY - e.currentTarget.getBoundingClientRect().top) / RH);
            setRow(i < rows.length ? i : null);
          }}
          onFocus={() => setRow((v) => v ?? 0)}
          onKeyDown={(e) => {
            const d = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
            if (d) { e.preventDefault(); setRow((v) => Math.min(rows.length - 1, Math.max(0, (v ?? 0) + d))); }
            c.on.onKeyDown(e);
          }}>
          {timeTicks(start, end, W - L - R).map((k) => (
            <g key={k.t}>
              <line x1={c.x(k.t)} x2={c.x(k.t)} y1={0} y2={rows.length * RH} stroke="var(--gf-grid)" />
              {c.x(k.t) < W - 18 && <text x={c.x(k.t)} y={H - 5} textAnchor="middle">{k.text}</text>}
            </g>
          ))}
          {rows.map((r, i) => (
            <g key={r.key}>
              <text x={L - 10} y={i * RH + BH / 2 + 4} textAnchor="end">{r.label}</text>
              {r.spans.map(([a, b, level]) => {
                const x = c.x(a), w = Math.max(1, c.x(b) - x);
                return (
                  <g key={a}>
                    <rect x={x} y={i * RH} width={w} height={BH} fill={stateColor(level)} fillOpacity={cur === r && hit?.[0] === a ? 0.9 : 0.7} />
                  </g>
                );
              })}
              {r.spans.length === 0 && <text className="dim" x={L + 6} y={i * RH + BH / 2 + 4}>{r.note ?? "이 기간에 수집한 기록이 없습니다"}</text>}
            </g>
          ))}
          {c.t !== null && <line x1={c.x(c.t)} x2={c.x(c.t)} y1={0} y2={rows.length * RH} stroke="var(--color-ink-2)" strokeDasharray="3 3" pointerEvents="none" />}
        </svg>
      )}
      {cur && c.t !== null && !cur.note && (
        <Tip x={c.x(c.t)} width={W} top={(row ?? 0) * RH + 40}>
          <div className="h">{cur.label}</div>
          {hit
            ? <><div className="r"><State level={hit[2]} /><b>{duration(hit[1] - hit[0])}</b></div><div>{clockAt(start, hit[0])} ~ {clockAt(start, hit[1])}</div></>
            : <div>{clockAt(start, c.t)} 수집 중단</div>}
        </Tip>
      )}
      <div className="gf-legend">
        {["정상", "하", "중", "상"].map((s) => <State key={s} level={s} />)}
        <span><i className="gf-dot" style={{ border: "1px solid var(--color-line)" }} />수집 중단</span>
      </div>
    </div>
  );
}

export interface Chart { bucket_sec: number; lines: { name: string; points: Point[] }[] }

/** 시계열. `bars`는 세는 값(쌓음), 아니면 선. 아래 표에 마지막(또는 합계)과 최대를 둔다. */
export function TimeSeries({ id, start, end, chart, unit, bars, max, limit }: {
  id: string; start: string; end: number; chart?: Chart; unit: string; bars?: boolean; max?: number; limit?: number;
}) {
  const [ref, W] = useWidth();
  const bucket = chart?.bucket_sec ?? 300, lines = chart?.lines ?? [];
  const H = 168, L = 44, R = 10, T = 8, B = 22;
  const c = useCursor(id, L, R, W, end, Math.max(bucket, end / 240));
  if (lines.length === 0) return <div className="gf-none" ref={ref}>데이터가 없습니다</div>;
  const colors = colorsFor(lines.length);
  const total = new Map<number, number>();
  if (bars) for (const l of lines) for (const [t, v] of l.points) total.set(t, (total.get(t) ?? 0) + v);
  const top = Math.max(0, ...(bars ? [...total.values()] : lines.flatMap((l) => l.points.map((p) => p[1]))));
  const ticks = max ? [0, max / 4, max / 2, (max * 3) / 4, max] : valueTicks(top);
  const y = (v: number) => T + (H - T - B) * (1 - v / ticks[ticks.length - 1]!);
  const mid = (t: number) => c.x(Math.min(end, t + bucket / 2));
  const fmt = (v: number) => `${v.toLocaleString("ko-KR")}${unit}`;
  const base = new Map<number, number>();
  return (
    <div ref={ref}>
      {W > 0 && (
        <svg width={W} height={H} role="img" aria-label={lines.map((l) => `${l.name} 마지막 ${fmt(l.points[l.points.length - 1]![1])}`).join(", ")} className="block" {...c.on}>
          {ticks.map((t) => (
            <g key={t}>
              <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke="var(--gf-grid)" />
              <text x={L - 8} y={y(t) + 4} textAnchor="end">{t.toLocaleString("ko-KR")}</text>
            </g>
          ))}
          {timeTicks(start, end, W - L - R).map((k) => (
            <g key={k.t}>
              <line x1={c.x(k.t)} x2={c.x(k.t)} y1={T} y2={y(0)} stroke="var(--gf-grid)" />
              {c.x(k.t) < W - 18 && <text x={c.x(k.t)} y={H - 5} textAnchor="middle">{k.text}</text>}
            </g>
          ))}
          {limit !== undefined && <line x1={L} x2={W - R} y1={y(limit)} y2={y(limit)} stroke={stateColor("중")} strokeDasharray="6 4" />}
          {lines.map((l, i) => (
            <g key={l.name}>
              {bars
                ? l.points.map(([t, v]) => {
                  if (!v) return null;
                  const b = base.get(t) ?? 0;
                  base.set(t, b + v);
                  const x = Math.max(L, c.x(t));
                  return <rect key={t} x={x} y={y(b + v)} width={Math.max(1, Math.min(W - R, c.x(t + bucket)) - x - 1)} height={Math.max(1, y(b) - y(b + v) - (b ? 1 : 0))} fill={colors[i]} fillOpacity={0.85} />;
                })
                : splitGaps(l.points, bucket).map((seg) => (seg.length > 1
                  ? <polyline key={seg[0]![0]} points={seg.map(([t, v]) => `${mid(t)},${y(v)}`).join(" ")} fill="none" stroke={colors[i]} strokeWidth={1.5} strokeLinejoin="round" />
                  : <circle key={seg[0]![0]} cx={mid(seg[0]![0])} cy={y(seg[0]![1])} r={2.5} fill={colors[i]} />))}
            </g>
          ))}
          {c.t !== null && <line x1={c.x(c.t)} x2={c.x(c.t)} y1={T} y2={y(0)} stroke="var(--color-ink-2)" strokeDasharray="3 3" pointerEvents="none" />}
        </svg>
      )}
      {c.mine && c.t !== null && (
        <Tip x={c.x(c.t)} width={W} top={20}>
          <div className="h">{clockAt(start, c.t)}</div>
          {lines.map((l, i) => {
            const p = valueAt(l.points, c.t!, bucket);
            return <div className="r" key={l.name}><span><i className="gf-key" style={{ background: colors[i] }} />{l.name}</span><b>{p ? fmt(p[1]) : "–"}</b></div>;
          })}
        </Tip>
      )}
      <table className="tbl">
        <thead><tr><th>이름</th><th className="n">{bars ? "합계" : "마지막"}</th><th className="n">최대</th></tr></thead>
        <tbody>{lines.map((l, i) => {
          const v = l.points.map((p) => p[1]);
          return (
            <tr key={l.name}>
              <td className="whitespace-nowrap"><i className="gf-key" style={{ background: colors[i] }} />{l.name}</td>
              <td className="n">{fmt(bars ? v.reduce((a, b) => a + b, 0) : v[v.length - 1]!)}</td><td className="n">{fmt(Math.max(...v))}</td>
            </tr>
          );
        })}</tbody>
      </table>
    </div>
  );
}
