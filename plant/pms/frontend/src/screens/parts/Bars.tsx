// 누적 막대(세로: 월별, 가로: 부서별·GR 단계별)와 꺾은선(납기 준수율). SVG·CSS만 쓴다.
import { linePath, niceScale, stackSegments, stackTotal } from "../../logic/charts";

export interface BarSeries { key: string; label: string; color: string }
export interface BarRow { key: string; label: string; values: number[]; /** 꺾은선 값(오른쪽 축, %) */ line?: number | null }

export function Legend({ series, extra }: { series: BarSeries[]; extra?: { label: string; color: string; dashed?: boolean }[] }) {
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[11px] text-ink-2">
      {series.map((s) => <span key={s.key} className="inline-flex items-center gap-1"><span className="inline-block h-2.5 w-3" style={{ background: s.color }} />{s.label}</span>)}
      {extra?.map((e) => <span key={e.label} className="inline-flex items-center gap-1"><span className="inline-block w-4" style={{ borderTop: `2px ${e.dashed ? "dashed" : "solid"} ${e.color}` }} />{e.label}</span>)}
    </div>
  );
}

/** 세로 누적 막대 + 선택 꺾은선. 조각을 누르면 `onPick(줄 키, 조각 키)`. */
export function VBars({ rows, series, lineLabel, onPick, canPick, label, height = 190 }: {
  rows: BarRow[]; series: BarSeries[]; lineLabel?: string; label: string; height?: number;
  onPick?: (rowKey: string, seriesKey: string) => void; canPick?: (rowKey: string, seriesKey: string) => boolean;
}) {
  const W = 560, L = 30, R = lineLabel ? 34 : 8, T = 8, B = 22;
  const sc = niceScale(Math.max(0, ...rows.map((r) => stackTotal(r.values))));
  const plotH = height - T - B, plotW = W - L - R;
  const slot = rows.length ? plotW / rows.length : plotW;
  const bw = Math.min(26, slot * 0.62);
  const y = (v: number) => T + plotH - (v / sc.max) * plotH;
  const lineMax = Math.max(100, ...rows.map((r) => r.line ?? 0));
  const yl = (v: number) => T + plotH - (v / lineMax) * plotH;
  const lx = (i: number) => L + slot * i + slot / 2;
  return (
    <svg viewBox={`0 0 ${W} ${height}`} width="100%" style={{ maxHeight: height }} role="img" aria-label={label}>
      {sc.ticks.map((t) => (
        <g key={t}><line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke="#e4e6e9" /><text x={L - 4} y={y(t) + 3} textAnchor="end" fontSize={10} fill="#5b6168">{t}</text></g>
      ))}
      {rows.map((r, i) => (
        <g key={r.key}>
          {stackSegments(r.values).map((s) => {
            const ser = series[s.series];
            if (!ser || s.to <= s.from) return null;
            const ok = !!onPick && (canPick ? canPick(r.key, ser.key) : true);
            return (
              <rect key={ser.key} x={lx(i) - bw / 2} y={y(s.to)} width={bw} height={y(s.from) - y(s.to)} fill={ser.color} stroke="#fff" strokeWidth={0.5}
                style={{ cursor: ok ? "pointer" : "default" }} onClick={ok ? () => onPick!(r.key, ser.key) : undefined}>
                <title>{`${r.label} ${ser.label} ${s.to - s.from}건`}</title>
              </rect>
            );
          })}
          <text x={lx(i)} y={height - 8} textAnchor="middle" fontSize={10} fill="#5b6168">{r.label}</text>
        </g>
      ))}
      {lineLabel && (
        <g>
          <path d={linePath(rows.map((r, i) => ({ x: lx(i), y: r.line == null ? null : yl(r.line) })))} fill="none" stroke="#1f2328" strokeWidth={1.5} />
          {rows.map((r, i) => r.line == null ? null : <circle key={r.key} cx={lx(i)} cy={yl(r.line)} r={2.5} fill="#1f2328"><title>{`${r.label} ${lineLabel} ${r.line}%`}</title></circle>)}
          {[0, 50, 100].map((t) => <text key={t} x={W - R + 4} y={yl(t * lineMax / 100) + 3} fontSize={10} fill="#5b6168">{t}%</text>)}
        </g>
      )}
    </svg>
  );
}

/** 가로 누적 막대(줄마다 이름·막대·합계). 막대를 누르면 `onPick(줄 키)`. */
export function HBars({ rows, series, onPick, canPick, label }: {
  rows: BarRow[]; series: BarSeries[]; label: string; onPick?: (rowKey: string) => void; canPick?: (rowKey: string) => boolean;
}) {
  const max = Math.max(1, ...rows.map((r) => stackTotal(r.values)));
  return (
    <ul className="flex flex-col gap-1" aria-label={label}>
      {rows.map((r) => {
        const total = stackTotal(r.values);
        const ok = !!onPick && (canPick ? canPick(r.key) : true);
        const bar = (
          <span className="flex h-4 min-w-0 flex-1 items-center">
            <span className="flex h-full" style={{ width: `${(total / max) * 100}%` }}>
              {r.values.map((v, i) => v > 0 && series[i] ? <span key={series[i]!.key} className="h-full" style={{ width: `${(v / total) * 100}%`, background: series[i]!.color }} title={`${r.label} ${series[i]!.label} ${v}건`} /> : null)}
            </span>
            <span className="ml-1 font-semibold">{total}</span>
          </span>
        );
        return (
          <li key={r.key}>
            {ok
              ? <button className="flex w-full items-center gap-2 text-left hover:bg-accent-soft" onClick={() => onPick!(r.key)}><span className="w-24 shrink-0 truncate" title={r.label}>{r.label}</span>{bar}</button>
              : <div className="flex items-center gap-2"><span className="w-24 shrink-0 truncate" title={r.label}>{r.label}</span>{bar}</div>}
          </li>
        );
      })}
    </ul>
  );
}

/** 꺾은선(월별 납기 준수율)과 목표선. 점을 누르면 `onPick(index)`. */
export function LineChart({ points, target, label, onPick, canPick, height = 170 }: {
  points: { label: string; value: number | null }[]; target?: number | null; label: string; height?: number;
  onPick?: (i: number) => void; canPick?: (i: number) => boolean;
}) {
  const W = 360, L = 30, R = 8, T = 8, B = 22;
  const plotH = height - T - B, plotW = W - L - R;
  const slot = points.length > 1 ? plotW / (points.length - 1) : 0;
  const x = (i: number) => (points.length > 1 ? L + slot * i : L + plotW / 2);
  const y = (v: number) => T + plotH - (Math.min(Math.max(v, 0), 100) / 100) * plotH;
  return (
    <svg viewBox={`0 0 ${W} ${height}`} width="100%" style={{ maxHeight: height }} role="img" aria-label={label}>
      {[0, 25, 50, 75, 100].map((t) => <g key={t}><line x1={L} x2={W - R} y1={y(t)} y2={y(t)} stroke="#e4e6e9" /><text x={L - 4} y={y(t) + 3} textAnchor="end" fontSize={10} fill="#5b6168">{t}</text></g>)}
      {target != null && <g><line x1={L} x2={W - R} y1={y(target)} y2={y(target)} stroke="#c0392b" strokeDasharray="4 3" /><text x={W - R} y={y(target) - 3} textAnchor="end" fontSize={10} fill="#c0392b">목표 {target}%</text></g>}
      <path d={linePath(points.map((p, i) => ({ x: x(i), y: p.value == null ? null : y(p.value) })))} fill="none" stroke="#2c6fbb" strokeWidth={1.8} />
      {points.map((p, i) => {
        const ok = !!onPick && (canPick ? canPick(i) : true);
        return (
          <g key={i}>
            {p.value != null && <circle cx={x(i)} cy={y(p.value)} r={3.2} fill="#2c6fbb" style={{ cursor: ok ? "pointer" : "default" }} onClick={ok ? () => onPick!(i) : undefined}><title>{`${p.label} ${p.value}%`}</title></circle>}
            {(points.length <= 6 || i % 2 === 0) && <text x={x(i)} y={height - 8} textAnchor="middle" fontSize={10} fill="#5b6168">{p.label}</text>}
          </g>
        );
      })}
    </svg>
  );
}
