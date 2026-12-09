// 03-04 `결재선` 구역: 결재 줄(칸 머리 `역할: 상태`, 도장, 이름 직급, 처리 일시, 대결 표시), 수신 줄, 열람 줄, 작은 글씨(03 5.4절, 4.3·4.4절).
// 넓은 화면은 칸을 가로로, 좁은 화면(md 미만)은 세로 목록으로 놓고 차례 전 칸의 머리는 짧게 `대기`로 보인다.
import { useState } from "react";
import { fmtDateTime } from "../lib/format";
import type { DocOpen, LineCell } from "./types";

function stampClass(c: LineCell): string {
  if (c.skipped || c.ended) return "border-line text-ink-2";
  if (c.status === "반려") return "border-danger text-danger";
  if (c.status === "보류") return "border-[#c98a00] text-[#8a5a00]";
  if (c.status === "결재대기" || c.status === "협조대기") return "border-accent text-accent";
  if (c.status === "대기") return "border-line text-ink-2";
  return "border-[#1b7f3b] text-[#1b7f3b]";
}

function Cell({ c, on, onToggle }: { c: LineCell; on: boolean; onToggle: () => void }) {
  const idle = c.status === "대기";
  const cls = c.skipped
    ? "bg-[repeating-linear-gradient(135deg,#f1f2f4,#f1f2f4_6px,#e4e6e9_6px,#e4e6e9_7px)] text-ink-2"
    : c.ended ? "bg-ro text-ink-2" : c.is_current ? "bg-accent-soft" : "bg-panel";
  return (
    <button type="button" aria-expanded={on} onClick={onToggle}
      className={`flex w-full flex-row items-center gap-3 border border-line p-0 text-left md:min-w-[104px] md:flex-1 md:flex-col md:gap-0 ${cls}`}>
      <span className="w-[92px] shrink-0 whitespace-nowrap border-r border-line bg-head px-2 py-1 text-center text-[12px] font-semibold md:w-full md:border-b md:border-r-0">
        <span className="hidden md:inline">{c.head}</span>
        <span className="md:hidden">{idle ? "대기" : c.head}</span>
      </span>
      <span className="flex min-w-0 flex-1 flex-row items-center gap-2 px-2 py-2 md:w-full md:flex-col md:gap-1">
        {c.stamp && !idle && (
          <span className={`inline-block rotate-[-6deg] rounded-sm border-2 px-2 py-[1px] text-[13px] font-bold ${stampClass(c)}`}>{c.stamp}</span>
        )}
        <span className="min-w-0 text-center">
          <span className="block font-semibold">{c.delegate_pending ? c.delegate_pending.text : c.name}</span>
          {c.acting && <span className="block text-[12px] text-ink-2">{c.acting.text}</span>}
          {c.acted_at && <span className="block text-[12px] text-ink-2">{fmtDateTime(c.acted_at)}</span>}
        </span>
      </span>
    </button>
  );
}

export function LinesView({ doc }: { doc: DocOpen }) {
  const [open, setOpen] = useState<number | null>(null);
  const sel = doc.lines.find((l) => l.line_no === open);
  const h = doc.head;
  return (
    <div>
      <div className="flex flex-col gap-1 md:flex-row md:gap-0 md:overflow-x-auto">
        {doc.lines.map((c) => <Cell key={c.line_no} c={c} on={open === c.line_no} onToggle={() => setOpen(open === c.line_no ? null : c.line_no)} />)}
      </div>
      {sel && (
        <div className="mt-1 border border-line bg-panel px-3 py-2 text-[12px]" role="region" aria-label="칸 정보">
          <div><b>{sel.name}</b> · {[sel.dept_name, sel.duty_name].filter(Boolean).join(" / ")} <span className="text-ink-2">(처리 당시 값)</span></div>
          {sel.arrived_at && <div className="text-ink-2">차례가 온 때 {fmtDateTime(sel.arrived_at)}</div>}
          {sel.acting && <div>{sel.acting.text} (원 결재자 {sel.name})</div>}
          {sel.delegate_pending && (
            <div>대결 예고 {sel.delegate_pending.text}{sel.delegate_pending.from_date ? ` · 부재 ${sel.delegate_pending.from_date} ~ ${(sel.delegate_pending.to_date ?? "").slice(5)}` : ""}</div>
          )}
          {sel.coop_opinion && <div>협조 의견 {sel.coop_opinion}</div>}
          {sel.replaced_from_emp_no && <div className="text-ink-2">결재관리자가 바꾼 칸입니다(원래 {sel.replaced_from_emp_no}).</div>}
        </div>
      )}
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        <dt className="font-semibold">수신</dt>
        <dd>
          {doc.recv.empty ? <span className="text-ink-2">미지정</span> : doc.recv.items.map((r, i) => (
            <span key={i} className="mr-3 inline-block">
              <span className={r.status ? "" : "text-ink-2"}>{r.label}</span>
              {r.status && <span className="ml-1 text-[12px] text-ink-2">{r.status}</span>}
              {r.note && <span className="ml-1 text-[12px] text-ink-2">({r.note})</span>}
            </span>
          ))}
        </dd>
        <dt className="font-semibold">열람</dt>
        <dd>{doc.viewers.empty ? <span className="text-ink-2">미지정</span> : doc.viewers.items.map((v, i) => <span key={i} className="mr-3 inline-block">{v.label}</span>)}</dd>
      </dl>
      <p className="mt-2 text-[12px] text-ink-2">
        {h.submitted_at && <>기안 {fmtDateTime(h.submitted_at)}</>}
        {h.ended_at && <> · 완료 {fmtDateTime(h.ended_at)}</>}
        {h.reg?.reg_rev ? <> · 전결 규정 {h.reg.reg_rev}판{doc.final_approve?.band_label ? ` · ${doc.final_approve.band_label}` : ""}</> : null}
        {h.reg?.line_diff_cnt ? <> · 추천과 다른 곳 {h.reg.line_diff_cnt}곳</> : null}
        {h.reg?.retain_until && <> · 보존 기한 {h.reg.retain_until}</>}
      </p>
    </div>
  );
}
