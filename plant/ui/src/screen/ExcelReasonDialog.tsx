// 엑셀 내려받기에 사유가 필요할 때(409 reason_required) 띄우는 창. 사유를 받아 부른 쪽이 `_reason`을 붙여 다시 부른다.
import { useState } from "react";
import { reasonProblem, type ReasonRequired } from "../logic/excel";
import { Modal } from "../shell/Dialogs";

export function ExcelReasonDialog({ info, onSubmit, onClose }: { info: ReasonRequired; onSubmit: (reason: string) => Promise<void>; onClose: () => void }) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    const p = reasonProblem(reason, info.minReason);
    if (p) { setErr(p); return; }
    setBusy(true);
    try { await onSubmit(reason.trim()); onClose(); } finally { setBusy(false); }
  }

  return (
    <Modal title="엑셀 내려받기 사유" onClose={onClose} width={520}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" disabled={busy} onClick={() => void submit()}>내려받기</button></>}>
      <div className="flex flex-col gap-2">
        <div style={{ whiteSpace: "pre-wrap" }}>{info.message}</div>
        <div className="text-ink-2">
          대상 {info.rowCount.toLocaleString()}행{info.excludedRows > 0 ? `, 권한이 없어 빠지는 행 ${info.excludedRows.toLocaleString()}행` : ""}
        </div>
        {info.projects.length > 0 && (
          <table className="w-full border-collapse" aria-label="대외비 이상 프로젝트">
            <thead><tr className="bg-head text-left">
              <th className="border border-line-soft px-1.5 py-0.5">프로젝트</th>
              <th className="border border-line-soft px-1.5 py-0.5">등급</th>
              <th className="border border-line-soft px-1.5 py-0.5 text-right">행</th>
              <th className="border border-line-soft px-1.5 py-0.5">내려받기</th>
            </tr></thead>
            <tbody>
              {info.projects.map((p, i) => (
                <tr key={p.pjt_seq ?? i}>
                  <td className="border border-line-soft px-1.5 py-0.5">{[p.pjt_no, p.pjt_name].filter(Boolean).join("  ")}</td>
                  <td className="border border-line-soft px-1.5 py-0.5">{p.grade ?? ""}</td>
                  <td className="border border-line-soft px-1.5 py-0.5 text-right">{p.rows ?? ""}</td>
                  <td className={`border border-line-soft px-1.5 py-0.5 ${p.allowed === false ? "text-danger" : ""}`}>{p.allowed === false ? "빠짐" : "허용"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <label className="flex flex-col gap-1">
          <span className="lbl req">사유{info.minReason > 0 ? ` (${info.minReason}글자 이상)` : ""}</span>
          <textarea className={`inp ${err ? "is-err" : ""}`} rows={3} autoFocus value={reason} aria-label="사유"
            onChange={(e) => { setReason(e.target.value); setErr(""); }} />
        </label>
        {err && <div className="text-danger" role="alert">{err}</div>}
      </div>
    </Modal>
  );
}
