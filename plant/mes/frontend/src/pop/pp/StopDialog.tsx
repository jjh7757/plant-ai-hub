// P03-04 작업정지 (03 5.5·7.5절). 정지 전: 사유(큰 버튼)★ + 메모 + [정지 시작]. 정지 중: 사유·시작·경과 + [정지 해제].
// 사유에 권하는 호출구분이 있으면(검사대기 → 품질) [관리자호출 품질] 버튼을 함께 보인다.
import { useState } from "react";
import { BigButton } from "../BigButton";
import { Modal } from "../Modal";
import { usePop } from "../context";
import type { PopDialogProps } from "../panels";
import { errMsg, stopEnd, stopStart } from "./ppApi";
import { hm, minText, repText, suggestCallKind } from "./logic";
import { useStopReasons } from "./codesStore";
import { reloadMain, usePpMain } from "./ppStore";
import { ErrorLine, InfoLine, TextField } from "./ui";

export function StopDialog({ onClose }: PopDialogProps) {
  const { openDialog } = usePop();
  const stopReasons = useStopReasons();
  const m = usePpMain();
  const res = m?.selected?.result ?? null;
  const [reason, setReason] = useState("");
  const [memo, setMemo] = useState("");
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);

  if (!res) return <Modal title="작업정지" onClose={onClose}>열린 작업이 없습니다.</Modal>;

  const callKind = suggestCallKind(res.paused ? res.stop_reason_name : reason, stopReasons);
  const callBtn = callKind ? (
    <BigButton tone="primary" onClick={() => openDialog("P03-05", { call_kind_name: callKind, wo_seq: res.wo_seq })}>관리자호출 {callKind}</BigButton>
  ) : null;

  const start = async () => {
    setBusy(true); setErr("");
    try {
      const r = await stopStart(res.result_seq, { stop_reason: reason, memo: memo.trim() || undefined });
      setInfo(`정지를 시작했습니다. (${r.stop_reason_name})`);
      await reloadMain();
      if (!r.suggest_call_kind) onClose();
      else setReason(r.stop_reason_name);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(false); }
  };
  const end = async () => {
    if (res.stop_seq === null) return;
    setBusy(true); setErr("");
    try { await stopEnd(res.stop_seq); await reloadMain(); onClose(); }
    catch (e) { setErr(errMsg(e)); setBusy(false); }
  };

  return (
    <Modal
      title="작업정지"
      wide
      footer={<>
        <BigButton onClick={onClose} disabled={busy}>닫기</BigButton>
        {callBtn}
        {res.paused
          ? <BigButton tone="primary" disabled={busy || res.stop_seq === null} onClick={() => void end()}>정지 해제</BigButton>
          : <BigButton tone="danger" disabled={busy || !reason} onClick={() => void start()}>정지 시작</BigButton>}
      </>}
    >
      <div className="mb-3 text-lg">
        실적 <b>{res.result_no}</b> · 작업지시 {res.erp_wo_no} · 시작 {hm(res.start_at)} · 작업자 {repText(res.rep_name, res.others)}
      </div>
      <ErrorLine msg={err} /><InfoLine msg={info} />
      {res.paused ? (
        <div className="space-y-1 text-xl">
          <div>정지 사유 <b>{res.stop_reason_name}</b></div>
          <div>경과 <b>{minText(res.paused_min)}</b></div>
          <div className="text-base text-slate-500">정지 시간은 작업시간과 공수에서 빠집니다. 정지 중에는 패널 기록과 자재투입이 막힙니다.</div>
        </div>
      ) : (
        <div className="space-y-3">
          <div>
            <div className="mb-1 text-base font-semibold text-slate-600">정지사유 (필수)</div>
            <div className="flex flex-wrap gap-2">
              {stopReasons.map((r) => <BigButton key={r.name} tone={r.name === reason ? "primary" : "neutral"} onClick={() => setReason(r.name)}>{r.name}</BigButton>)}
            </div>
          </div>
          <TextField label="메모" value={memo} onChange={setMemo} />
        </div>
      )}
    </Modal>
  );
}
