// 간트 막대 그리기(Gantt View). 외부 라이브러리 없이 div와 SVG로 그린다. 위치 계산은 logic/ganttRows.ts.
import type { ReactNode } from "react";
import type { BarTone } from "../../logic/assign";
import { depPath, type DepLine, type GBar } from "../../logic/ganttRows";
import { xOfDay, parseDay, type Axis, type Seg } from "../../logic/timeline";

export const ROW_H = 26;
export const HEAD_H = 20;
const TONE: Record<BarTone, string> = { late: "#c0392b", done: "#2c6fbb", wait: "#9aa0a6", run: "#1f8a8a" };
const HATCH = "repeating-linear-gradient(135deg, #c0392b 0 3px, #f3c9c4 3px 6px)";

export interface Marker { key: string; rowKey: string; date: string; label: string; title: string }
export interface DueMarker { date: string; label: string }

export function WbsChart({ axis, top, bottom, width, bars, lines, rowKeys, dim, selected, today, gates, dues, onSelect, offsetLabel }: {
  axis: Axis; top: Seg[]; bottom: Seg[]; width: number;
  bars: GBar[]; lines: DepLine[]; rowKeys: string[];
  /** 필터에 안 맞는 행(흐리게) */
  dim: ReadonlySet<string>; selected: string; today: string | null;
  gates: Marker[]; dues: DueMarker[];
  onSelect: (key: string) => void;
  /** 템플릿 편집처럼 날짜가 아니라 상대 일수를 보일 때 눈금 글자를 바꾼다 */
  offsetLabel?: (s: Seg) => string;
}) {
  const h = rowKeys.length * ROW_H;
  const rowIdx = new Map(rowKeys.map((k, i) => [k, i]));
  const lab = (s: Seg) => (offsetLabel ? offsetLabel(s) : s.label);
  const seg = (s: Seg, i: number, y: number, strong?: boolean): ReactNode => {
    const w = (s.to - s.from) * axis.px;
    return (
      <div key={`${y}-${i}`} className="absolute overflow-hidden whitespace-nowrap border-r border-line-soft text-center text-[11px]"
        style={{ left: xOfDay(axis, s.from), width: w, top: y, height: HEAD_H, lineHeight: `${HEAD_H - 1}px`, fontWeight: strong ? 600 : 400 }}>{w >= 14 ? lab(s) : ""}</div>
    );
  };
  const todayX = today && parseDay(today) >= axis.start && parseDay(today) <= axis.end ? xOfDay(axis, parseDay(today)) + axis.px / 2 : null;

  return (
    <div style={{ width, minWidth: "100%" }}>
      <div className="sticky top-0 z-[5] border-b border-line bg-head" style={{ height: HEAD_H * 2, width }}>
        <div className="relative" style={{ height: HEAD_H * 2 }}>
          {top.map((s, i) => seg(s, i, 0, true))}
          {bottom.map((s, i) => seg(s, i, top.length ? HEAD_H : HEAD_H / 2))}
        </div>
      </div>
      <div className="relative" style={{ width, height: h }} role="img" aria-label="간트 차트">
        {/* 행 바탕: 줄무늬와 선택 */}
        {rowKeys.map((k, i) => (
          <div key={k} className={`absolute left-0 right-0 border-b border-line-soft ${k === selected ? "bg-accent-soft" : ""}`}
            style={{ top: i * ROW_H, height: ROW_H, width, opacity: dim.has(k) ? 0.4 : 1 }} onClick={() => onSelect(k)} />
        ))}
        {/* 납기 표식 */}
        {dues.map((d, i) => {
          if (parseDay(d.date) < axis.start || parseDay(d.date) > axis.end) return null;
          const x = xOfDay(axis, parseDay(d.date)) + axis.px / 2;
          return (
            <div key={`due${i}`} className="pointer-events-none absolute top-0" style={{ left: x, height: h, borderLeft: "1px dashed #c77700" }}>
              <span className="absolute left-0.5 top-0 whitespace-nowrap bg-warn-soft px-1 text-[10px]" style={{ color: "#8a5200" }}>{d.label}</span>
            </div>
          );
        })}
        {/* 막대 */}
        {bars.map((b, i) => {
          const y = i * ROW_H;
          const tone = TONE[b.tone];
          const dimmed = dim.has(b.key) ? 0.4 : 1;
          if (b.kind === "none") return null;
          if (b.kind === "milestone") {
            return <div key={b.key} className="absolute" style={{ left: b.x - 6, top: y + 7, width: 12, height: 12, background: b.critical ? "#b3261e" : "#222", transform: "rotate(45deg) scale(0.75)", opacity: dimmed }} title="마일스톤" onClick={() => onSelect(b.key)} />;
          }
          if (b.kind === "summary") {
            return (
              <div key={b.key} className="absolute" style={{ left: b.x, width: b.w, top: y + 9, height: 7, background: "#222", opacity: dimmed }} onClick={() => onSelect(b.key)}>
                <div className="absolute" style={{ left: 0, top: 7, borderLeft: "5px solid #222", borderRight: "5px solid transparent", borderTop: "4px solid #222" }} />
                <div className="absolute" style={{ right: 0, top: 7, borderRight: "5px solid #222", borderLeft: "5px solid transparent", borderTop: "4px solid #222" }} />
              </div>
            );
          }
          const col = b.critical ? "#b3261e" : tone;
          return (
            <div key={b.key} style={{ opacity: dimmed }}>
              {b.done > 0 && b.w > 26 && <span className="absolute whitespace-nowrap text-[10px] text-ink-2" style={{ left: b.x - 26, top: y + 6, width: 24, textAlign: "right" }}>{Math.round(b.done)}%</span>}
              <div className="absolute" style={{ left: b.x, width: b.w, top: y + 7, height: 12, background: `${col}33`, border: `1px solid ${col}` }}
                title={`완료율 ${b.done}%`} onClick={() => onSelect(b.key)}>
                <div style={{ width: b.doneW, height: "100%", background: col }} />
              </div>
              {b.fcX !== undefined && <div className="absolute" style={{ left: b.fcX, width: b.fcW, top: y + 10, height: 6, background: HATCH, opacity: 0.85 }} title="예상 일정(계획완료 이후)" />}
              {b.label && <span className="absolute whitespace-nowrap text-[11px] text-ink-2" style={{ left: b.x + b.w + 4 + (b.fcX !== undefined ? (b.fcW ?? 0) + axis.px : 0), top: y + 5 }}>{b.label}</span>}
            </div>
          );
        })}
        {/* 게이트 표식 */}
        {gates.map((g) => {
          const i = rowIdx.get(g.rowKey);
          if (i === undefined || parseDay(g.date) < axis.start || parseDay(g.date) > axis.end) return null;
          return <span key={g.key} className="absolute z-[1] whitespace-nowrap border px-0.5 text-[10px] font-semibold" title={g.title}
            style={{ left: xOfDay(axis, parseDay(g.date)) + axis.px, top: i * ROW_H + 1, background: "#efe6fb", borderColor: "#7b4fb3", color: "#4b2a80" }}>{g.label}</span>;
        })}
        {/* 연결선 */}
        <svg className="pointer-events-none absolute left-0 top-0" width={width} height={h} aria-hidden>
          <defs>
            <marker id="dep-arrow" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6 z" fill="#5b6168" /></marker>
            <marker id="dep-arrow-crit" markerWidth="6" markerHeight="6" refX="5" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6 z" fill="#b3261e" /></marker>
          </defs>
          {lines.map((l) => (
            <path key={`${l.from}>${l.to}`} d={depPath(l, ROW_H)} fill="none" stroke={l.critical ? "#b3261e" : "#5b6168"} strokeWidth={l.critical ? 1.5 : 1}
              markerEnd={`url(#${l.critical ? "dep-arrow-crit" : "dep-arrow"})`} />
          ))}
        </svg>
        {/* Today 선 */}
        {todayX !== null && <div className="pointer-events-none absolute top-0 z-[2] w-px bg-danger" style={{ left: todayX, height: h }} title={`Today ${today}`} />}
      </div>
    </div>
  );
}
