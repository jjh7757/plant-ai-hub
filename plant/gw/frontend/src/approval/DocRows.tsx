// 결재 문서 목록(03 5절 "목록 한 줄"): 상태 배지·제목·양식 이름표·문서번호·기안자·부서·일시.
// 03-01, 03-02, 03-09가 같이 쓴다. 넓은 화면은 표, 좁은 화면(md 미만)은 한 줄 카드로 쌓는다(개요 3절).
import type { ReactNode } from "react";
import { Badge } from "../parts/Badge";
import { StatusBadge } from "../parts/StatusBadge";
import { fmtDateTime } from "../lib/format";
import type { BoxRow } from "./types";

export const GradeBadge = ({ grade }: { grade?: string | null }) =>
  grade === "대외비" ? <Badge tone="warn">대외비</Badge> : grade === "통제기술" ? <Badge tone="danger">통제기술</Badge> : null;

const ERP_TONE: Record<string, "ok" | "danger" | "neutral" | "warn"> = { 확정성공: "ok", 확정실패: "danger", 확정취소: "neutral", "회신 대기": "warn" };

/** 제목 칸: 제목 + 양식 이름표 + 첨부 표시 + 등급 + (대결) + ERP 표시 */
export function TitleCell({ row, extra }: { row: BoxRow; extra?: ReactNode }) {
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5">
      {row.unread && <span className="text-accent" title="미확인" aria-label="미확인">●</span>}
      <span className="min-w-0 break-all font-semibold">{row.title}</span>
      <span className="whitespace-nowrap rounded-sm border border-line px-1 text-[11px] text-ink-2">{row.form_name}</span>
      {row.has_attach && <span title="첨부 있음" aria-label="첨부 있음">📎</span>}
      <GradeBadge grade={row.sec_grade} />
      {row.via_delegate && row.orig_label && <span className="whitespace-nowrap text-[12px] text-ink-2">대결({row.orig_label})</span>}
      {row.erp_mark && <Badge tone={ERP_TONE[row.erp_mark] ?? "neutral"}>{row.erp_mark}</Badge>}
      {extra}
    </span>
  );
}

// `drafter_label`에 부서가 이미 들어 있으면(`김도윤 대리 / PM팀`) 다시 붙이지 않는다.
const person = (r: BoxRow) => (r.dept_name && !(r.drafter_label ?? "").includes(r.dept_name) ? [r.drafter_label, r.dept_name] : [r.drafter_label]).filter(Boolean).join(" / ");

export function DocRows({ rows, onOpen, empty = "문서가 없습니다.", atLabel = "일시", select }: {
  rows: BoxRow[];
  onOpen?: (row: BoxRow) => void;
  empty?: string;
  atLabel?: string;
  /** 03-09처럼 줄 앞에 선택 칸을 둘 때 */
  select?: { checked: (r: BoxRow) => boolean; toggle: (r: BoxRow) => void; disabled?: (r: BoxRow) => boolean };
}) {
  const key = (r: BoxRow) => r.doc_id ?? `draft-${r.doc_seq}`;
  const open = (r: BoxRow) => { if (onOpen) onOpen(r); };
  const click = onOpen ? "cursor-pointer hover:bg-[#f7f8f9]" : "";
  if (rows.length === 0) return <div className="border border-line bg-panel px-2 py-6 text-center text-ink-2">{empty}</div>;
  return (
    <>
      <div className="hidden overflow-x-auto border border-line bg-panel md:block">
        <table className="w-full border-collapse text-left">
          <thead>
            <tr className="bg-head">
              {select && <th className="w-8 border-b border-line px-2 py-[5px]"><span className="sr-only">선택</span></th>}
              {["문서상태", "문서번호", "문서명", "결재자", "기안자", atLabel].map((h) => <th key={h} scope="col" className="whitespace-nowrap border-b border-line px-2 py-[5px] font-semibold">{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={key(r)} className={`border-b border-line-soft ${click}`} onClick={() => open(r)}>
                {select && (
                  <td className="px-2" onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" aria-label={`${r.title} 선택`} checked={select.checked(r)} disabled={select.disabled?.(r)} onChange={() => select.toggle(r)} />
                  </td>
                )}
                <td className="whitespace-nowrap px-2 py-[5px]"><StatusBadge status={r.status_badge} /></td>
                <td className="whitespace-nowrap px-2 py-[5px] text-ink-2">{r.doc_no ?? ""}</td>
                <td className="px-2 py-[5px]"><TitleCell row={r} /></td>
                <td className="whitespace-nowrap px-2 py-[5px]">{r.approver_label ?? ""}</td>
                <td className="whitespace-nowrap px-2 py-[5px]">{person(r)}</td>
                <td className="whitespace-nowrap px-2 py-[5px] text-ink-2">{fmtDateTime(r.at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="border border-line bg-panel md:hidden">
        {rows.map((r) => (
          <li key={key(r)} className={`flex gap-2 border-b border-line-soft px-2 py-2 ${click}`} onClick={() => open(r)}>
            {select && <input type="checkbox" className="mt-1" aria-label={`${r.title} 선택`} checked={select.checked(r)} disabled={select.disabled?.(r)}
              onClick={(e) => e.stopPropagation()} onChange={() => select.toggle(r)} />}
            <div className="min-w-0 flex-1">
              <div className="mb-1 flex flex-wrap items-center gap-1.5"><StatusBadge status={r.status_badge} /><span className="text-[12px] text-ink-2">{r.doc_no ?? ""}</span></div>
              <TitleCell row={r} />
              <div className="mt-1 text-[12px] text-ink-2">
                {person(r)}{r.approver_label ? ` · 결재자 ${r.approver_label}` : ""} · {fmtDateTime(r.at)}
              </div>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}

/** 줄을 눌렀을 때 갈 주소(03 5.2절 "줄 누르기"). 임시저장은 작성 화면, 나머지는 문서 보기. */
export const rowPath = (r: BoxRow, from = "box") =>
  r.is_draft || !r.doc_id ? `/approval/compose/${r.doc_seq}` : `/approval/docs/${encodeURIComponent(r.doc_id)}?from=${from}`;
