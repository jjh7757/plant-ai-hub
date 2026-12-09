// 03-03 `결재선` 표: 세로 머리 `결재선`, 칸 `기안`(이름, 부서) 다음에 결재·협조 칸(칸 머리 `결재`·`협조`, 이름, 부서), 칸 아래 작은 표시(03 5.3절).
// 표에서 직접 지우지 않는다. 바꾸는 길은 02-07 창 하나다.
import type { LineSet } from "./types";

export function LineTable({ drafter, dept, lines }: { drafter: string; dept: string; lines: LineSet }) {
  return (
    <div className="flex border border-line bg-panel">
      <div className="flex w-8 shrink-0 items-center justify-center border-r border-line bg-head font-semibold [writing-mode:vertical-rl]" aria-hidden="true">결재선</div>
      <ol className="flex min-w-0 flex-1 flex-wrap" aria-label="결재선">
        <li className="w-[110px] border-r border-line-soft">
          <div className="border-b border-line-soft bg-head px-2 py-[2px] text-center text-[12px] font-semibold">기안</div>
          <div className="px-2 py-1 text-center"><div className="font-semibold">{drafter}</div><div className="text-[12px] text-ink-2">{dept}</div></div>
        </li>
        {lines.steps.map((s) => (
          <li key={s.emp_no} className="w-[110px] border-r border-line-soft">
            <div className="border-b border-line-soft bg-head px-2 py-[2px] text-center text-[12px] font-semibold">{s.line_kind}</div>
            <div className="px-2 py-1 text-center">
              <div className="font-semibold">{s.label.replace(/\(.+\)$/, "")}</div>
              <div className="text-[12px] text-ink-2">{s.dept_name}</div>
              {s.tags && s.tags.length > 0 && <div className="mt-[2px] text-[11px] text-accent">{s.tags.join(" · ")}</div>}
            </div>
          </li>
        ))}
        {lines.steps.length === 0 && <li className="px-3 py-3 text-ink-2">결재선이 없습니다. [결재선 지정]을 누르세요.</li>}
      </ol>
    </div>
  );
}
