// 사유를 적어 확인하는 창(부재 취소·대결 거절 등). 사유가 비면 [확인]이 눌리지 않는다.
import { Modal } from "@plant/ui";
import { useState } from "react";
import { errMsg } from "../lib/format";

export function ReasonDialog({ title, description, label = "사유", okLabel = "확인", danger, onSubmit, onClose }: {
  title: string; description?: string; label?: string; okLabel?: string; danger?: boolean;
  /** 던지면 창을 닫지 않고 문구를 보인다 */
  onSubmit: (reason: string) => Promise<void>;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function ok() {
    setBusy(true); setErr("");
    try { await onSubmit(reason.trim()); onClose(); } catch (e) { setErr(errMsg(e)); setBusy(false); }
  }
  return (
    <Modal title={title} onClose={onClose} width={400}
      footer={<>
        <button className="btn" onClick={onClose}>닫기</button>
        <button className={`btn ${danger ? "btn-danger" : "btn-primary"}`} disabled={busy || !reason.trim()} onClick={() => void ok()}>{okLabel}</button>
      </>}>
      {description && <p className="mb-2 text-ink-2">{description}</p>}
      <label className="block">
        <span className="lbl req mb-1 block">{label}</span>
        <textarea className="inp" rows={3} autoFocus maxLength={200} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      {err && <div className="mt-2 text-danger" role="alert">{err}</div>}
    </Modal>
  );
}
