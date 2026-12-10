// 반장의 PIN 잠금 해제 (01 7.5절 "잠금 해제", 8.2절 POP.PIN.UNLOCK). 머리 띠의 작업자 메뉴 → [PIN 잠금 해제]가 연다.
// 대상 작업자 고르기 → 반장 자신의 PIN 입력. 자기 작업반 명단만 서버가 내주고 서버가 다시 막는다.
import { useEffect, useState } from "react";
import { BigButton } from "./BigButton";
import { Keypad } from "./Keypad";
import { Modal } from "./Modal";
import { PopApiError, popGet, popPost, type PopLockedWorker } from "./api";

export function PinUnlock({ onClose }: { onClose: () => void }) {
  const [list, setList] = useState<PopLockedWorker[] | null>(null);
  const [target, setTarget] = useState<PopLockedWorker | null>(null);
  const [pin, setPin] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try { setList((await popGet<{ workers: PopLockedWorker[] }>("/auth/pin-locked")).workers); }
    catch (e) { setErr(e instanceof PopApiError ? e.message : "목록을 받지 못했습니다."); }
  };
  useEffect(() => { void load(); }, []);

  const go = async () => {
    if (!target) return;
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await popPost<{ message: string }>("/auth/pin-unlock", { emp_no: target.emp_no, pin });
      setMsg(r.message); setTarget(null); await load();
    } catch (e) { setErr(e instanceof PopApiError ? e.message : "풀지 못했습니다."); }
    finally { setBusy(false); setPin(""); }
  };

  return (
    <Modal title="PIN 잠금 해제" onClose={onClose}>
      <div className="flex flex-col gap-3">
        {list === null && !err && <div>불러오는 중입니다.</div>}
        {list && list.length === 0 && <div>잠긴 작업자가 없습니다.</div>}
        <div className="flex flex-wrap gap-2">
          {(list ?? []).map((w) => (
            <BigButton key={w.emp_no} tone={target?.emp_no === w.emp_no ? "primary" : "neutral"} onClick={() => { setTarget(w); setErr(""); }}>
              {w.name} <span className="font-normal">({w.emp_no})</span>
            </BigButton>
          ))}
        </div>
        {target && (
          <div className="flex flex-col items-center gap-2">
            <Keypad label="반장 PIN" value={pin} onChange={setPin} maxLength={6} mask onEnter={() => void go()} disabled={busy} />
            <BigButton tone="primary" className="w-full max-w-sm" disabled={busy || pin.length < 6} onClick={() => void go()}>
              {target.name} 잠금 해제
            </BigButton>
          </div>
        )}
        {msg && <div role="status" className="font-semibold text-sky-800">{msg}</div>}
        {err && <div role="alert" className="font-semibold text-red-700">{err}</div>}
      </div>
    </Modal>
  );
}
