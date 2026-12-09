// 06-02 구역 E: 작업배정 현황(06-08의 트리를 이번 달·다음 달만 줄인 것). 이름 · 완료율 · 기간 막대. 작업 막대를 누르면 작업 상세.

import { barTone, pct, type AssignRow, type BarTone } from "../../logic/assign";
import { spanPercent } from "../../logic/charts";
import { Empty } from "./Section";

const TONE: Record<BarTone, string> = { late: "#c0392b", done: "#2c6fbb", wait: "#9aa0a6", run: "#1f8a8a" };


export function AssignMini({ rows, from, to, today, onPickTask, canPick }: {
  rows: AssignRow[]; from?: string | null; to?: string | null; today?: string | null;
  onPickTask?: (row: AssignRow) => void; canPick?: (row: AssignRow) => boolean;
}) {
  if (!rows.length || !from || !to) return <Empty />;
  const tp = today ? spanPercent(today, today, from, to) : null;
  return (
    <div className="overflow-auto" style={{ maxHeight: 280 }} role="table" aria-label="작업배정 현황">
      <div className="flex border-b border-line bg-head text-[11px] font-semibold">
        <div className="w-[260px] shrink-0 px-1">이름</div><div className="w-[44px] shrink-0 text-right pr-1">완료율</div>
        <div className="min-w-[300px] flex-1 px-1">{from} ~ {to}</div>
      </div>
      {rows.map((r) => {
        const b = r.bar;
        const sp = b ? spanPercent(b.from, b.to, from, to) : null;
        const tone = TONE[barTone(b?.status)];
        const ok = !!onPickTask && r.task_seq != null && (canPick ? canPick(r) : true);
        return (
          <div key={r.row_id} className="flex items-center border-b border-line-soft" style={{ height: 24 }} role="row">
            <div className="w-[260px] shrink-0 truncate px-1" style={{ paddingLeft: 4 + r.level * 12, fontWeight: r.level < 2 ? 600 : 400 }} title={r.name}>{r.name}</div>
            <div className="w-[44px] shrink-0 pr-1 text-right">{r.task_seq != null ? `${Math.round(pct(r.done_rate))}%` : ""}</div>
            <div className="relative min-w-[300px] flex-1 self-stretch">
              {sp && (
                <div className="absolute" style={{ left: `${sp.left}%`, width: `${sp.width}%`, top: 6, height: 11, background: `${tone}33`, border: `1px solid ${tone}`, cursor: ok ? "pointer" : "default" }}
                  title={`${b!.from} ~ ${b!.to}`} onClick={ok ? () => onPickTask!(r) : undefined} role={ok ? "button" : undefined}>
                  <div style={{ width: `${pct(b!.done_rate)}%`, height: "100%", background: tone }} />
                </div>
              )}
              {tp && <div className="pointer-events-none absolute top-0 h-full w-px bg-danger" style={{ left: `${tp.left}%` }} />}
            </div>
          </div>
        );
      })}
    </div>
  );
}

