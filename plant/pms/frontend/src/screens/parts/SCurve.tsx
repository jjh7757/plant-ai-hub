// S-Curve: 계획선(기준선)·실적선·예상선과 오늘 세로선, 변경계획 저장일 표식. 가로축 눈금은 달 첫날.
import { scurveGeom, type CurvePoint } from "../../logic/charts";
import { pctText } from "../../logic/dash";

export interface CurveMarker { date: string; bl_no?: string; bl_name?: string; reason_text?: string | null }

export function SCurve({ points, markers = [], today, onPickDot, canPick, summary, forecastEnd }: {
  points: CurvePoint[]; markers?: CurveMarker[]; today?: string | null; summary?: string | null; forecastEnd?: string | null;
  /** 점을 눌렀을 때(날짜). 없으면 누를 수 없다 */
  onPickDot?: (date: string) => void; canPick?: boolean;
}) {
  const box = { w: 640, h: 230, l: 34, r: 12, t: 10, b: 24 };
  const g = scurveGeom(points, box, today);
  if (!g) return <div className="py-4 text-center text-ink-2" role="status">자료 없음</div>;
  const todayDot = g.dots.find((d) => d.date === today);
  const ok = !!onPickDot && canPick !== false;
  return (
    <div>
      {summary && <div className="mb-1 font-semibold" data-testid="scurve-text">{summary}</div>}
      <svg viewBox={`0 0 ${box.w} ${box.h}`} width="100%" style={{ maxHeight: box.h }} role="img" aria-label={`S-Curve. ${summary ?? ""}`}>
        {g.yTicks.map((t) => <g key={t.v}><line x1={g.plot.l} x2={g.plot.r} y1={t.y} y2={t.y} stroke="#e4e6e9" /><text x={g.plot.l - 4} y={t.y + 3} textAnchor="end" fontSize={10} fill="#5b6168">{t.v}%</text></g>)}
        {g.xTicks.map((t) => <g key={t.label}><line x1={t.x} x2={t.x} y1={g.plot.t} y2={g.plot.b} stroke="#f0f1f3" /><text x={t.x} y={box.h - 8} textAnchor="middle" fontSize={10} fill="#5b6168">{t.label}</text></g>)}
        {markers.filter((m) => m.date).map((m, i) => {
          const x = g.xOf(m.date);
          if (x < g.plot.l || x > g.plot.r) return null;
          return <g key={`${m.bl_no}${i}`}><line x1={x} x2={x} y1={g.plot.t} y2={g.plot.b} stroke="#7a5fb0" strokeDasharray="2 3" /><text x={x + 2} y={g.plot.t + 9} fontSize={9} fill="#7a5fb0">{m.bl_no}<title>{`${m.bl_name ?? ""} ${m.date}${m.reason_text ? ` · ${m.reason_text}` : ""}`}</title></text></g>;
        })}
        <path d={g.paths.plan} fill="none" stroke="#9aa0a6" strokeWidth={2} />
        <path d={g.paths.forecast} fill="none" stroke="#c77700" strokeWidth={2} strokeDasharray="5 3" />
        <path d={g.paths.actual} fill="none" stroke="#1f8a8a" strokeWidth={2.4} />
        {g.todayX != null && <g><line x1={g.todayX} x2={g.todayX} y1={g.plot.t} y2={g.plot.b} stroke="#b3261e" /><text x={g.todayX + 3} y={g.plot.b - 4} fontSize={10} fill="#b3261e">오늘</text></g>}
        {todayDot && todayDot.actual != null && <circle cx={todayDot.x} cy={g.yOf(todayDot.actual)} r={4} fill="#1f8a8a" stroke="#fff" />}
        {g.dots.map((d) => (
          <rect key={d.date} x={d.x - 3} y={g.plot.t} width={6} height={g.plot.b - g.plot.t} fill="transparent" style={{ cursor: ok ? "pointer" : "default" }}
            onClick={ok ? () => onPickDot!(d.date) : undefined}>
            <title>{`${d.date}  계획 ${pctText(d.plan)}  실적 ${pctText(d.actual)}${d.forecast != null ? `  예상 ${pctText(d.forecast)}` : ""}`}</title>
          </rect>
        ))}
      </svg>
      <div className="flex flex-wrap gap-x-4 text-[11px] text-ink-2">
        <span className="inline-flex items-center gap-1"><span className="inline-block w-4" style={{ borderTop: "2px solid #9aa0a6" }} />계획</span>
        <span className="inline-flex items-center gap-1"><span className="inline-block w-4" style={{ borderTop: "2px solid #1f8a8a" }} />실적</span>
        <span className="inline-flex items-center gap-1"><span className="inline-block w-4" style={{ borderTop: "2px dashed #c77700" }} />예상</span>
        <span className="inline-flex items-center gap-1"><span className="inline-block w-4" style={{ borderTop: "1px solid #b3261e" }} />오늘</span>
        {markers.length > 0 && <span className="inline-flex items-center gap-1"><span className="inline-block w-4" style={{ borderTop: "1px dashed #7a5fb0" }} />변경계획 저장일</span>}
        {forecastEnd && <span>예상 완료 {forecastEnd}</span>}
      </div>
    </div>
  );
}
