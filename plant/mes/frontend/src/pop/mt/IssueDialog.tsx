// [식별표 발행] 창(5.10절): 수량을 나눠 여러 장으로 발행한다. 수량 합은 미식별 수량 이하여야 한다(서버가 다시 확인한다).
import { useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { NumPad } from "./NumPad";
import { errMsg, issueTags, type IssueRow } from "./mtApi";

const num = (v: string) => { const n = Number(v); return Number.isFinite(n) ? n : 0; };

export function IssueDialog({ issue, onClose, onDone }: { issue: IssueRow; onClose: () => void; onDone: (tagNos: string[]) => void }) {
  const [qtys, setQtys] = useState<string[]>([String(num(issue.untagged_qty))]);
  const [active, setActive] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const remain = num(issue.untagged_qty);
  const sum = qtys.reduce((a, q) => a + num(q), 0);
  const over = sum > remain + 1e-9;
  const bad = qtys.some((q) => num(q) <= 0);

  const submit = async () => {
    setBusy(true); setErr("");
    try { const r = await issueTags(issue.issue_seq, qtys.map((q) => String(num(q)))); onDone(r.tags.map((t) => t.tag_no)); }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  };

  return (
    <Modal
      title="식별표 발행"
      wide
      footer={<>
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        <BigButton tone="primary" disabled={busy || over || bad || qtys.length === 0} onClick={() => void submit()}>{qtys.length}장 발행</BigButton>
      </>}
    >
      <div className="mb-3 text-lg">
        <b>{issue.item_name}</b> {issue.spec} · LotNo {issue.lot_no} · 출고 {issue.erp_out_no}-{issue.erp_out_serl}
        <div>미식별 수량 <b>{issue.untagged_qty} {issue.unit_cd}</b> · 발행 수량 합 <b className={over ? "text-red-700" : ""}>{sum} {issue.unit_cd}</b></div>
      </div>
      <div className="flex flex-wrap gap-6">
        <div className="min-w-64 flex-1">
          <div className="mb-1 text-base font-semibold text-slate-600">식별표마다 수량 (눌러서 고르고 오른쪽 키패드로 넣습니다)</div>
          <ul className="flex flex-col gap-2">
            {qtys.map((q, i) => (
              <li key={i} className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setActive(i)}
                  className={`flex h-14 flex-1 items-center justify-between rounded-lg border-2 px-4 text-2xl ${i === active ? "border-sky-600 bg-sky-50" : "border-slate-300 bg-white"}`}
                >
                  <span className="text-base text-slate-500">{i + 1}번째</span><span>{q || "0"} {issue.unit_cd}</span>
                </button>
                {qtys.length > 1 && (
                  <BigButton tone="ghost" className="min-h-14" onClick={() => { setQtys(qtys.filter((_, j) => j !== i)); setActive(0); }}>빼기</BigButton>
                )}
              </li>
            ))}
          </ul>
          <div className="mt-2 flex gap-2">
            <BigButton onClick={() => { setQtys([...qtys, ""]); setActive(qtys.length); }}>장 추가</BigButton>
            <BigButton tone="ghost" onClick={() => setQtys(qtys.map((q, i) => (i === active ? String(Math.max(remain - (sum - num(q)), 0)) : q)))}>남은 수량 전부</BigButton>
          </div>
        </div>
        <NumPad value={qtys[active] ?? ""} onChange={(v) => setQtys(qtys.map((q, i) => (i === active ? v : q)))} />
      </div>
      {over && <div role="alert" className="mt-3 text-red-700">수량 합이 미식별 수량을 넘습니다.</div>}
      {err && <div role="alert" className="mt-3 text-red-700">{err}</div>}
    </Modal>
  );
}
