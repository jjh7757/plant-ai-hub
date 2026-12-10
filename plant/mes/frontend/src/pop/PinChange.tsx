// P01-03 PIN 변경 (01 5.37절). 현재 PIN, 새 PIN, 새 PIN 확인 — 키패드, 가림.
import { useState } from "react";
import { BigButton } from "./BigButton";
import { Keypad } from "./Keypad";
import { PopApiError, popPost } from "./api";

interface Props {
  /** 임시 PIN 로그인 뒤 강제로 연 경우 true: 취소 버튼이 없다 */
  forced?: boolean;
  onDone: () => void;
  onCancel?: () => void;
}

const STEPS = [
  { key: "current", label: "현재 PIN" },
  { key: "next", label: "새 PIN" },
  { key: "again", label: "새 PIN 확인" },
] as const;

export function PinChange({ forced, onDone, onCancel }: Props) {
  const [step, setStep] = useState(0);
  const [vals, setVals] = useState({ current: "", next: "", again: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const len = 6; // pop.pin_len. 모양 규칙(연속·반복·사번 끝자리·최근 PIN)은 서버가 검사한다(7.5절).
  const cur = STEPS[step]!;
  const value = vals[cur.key];

  const advance = async () => {
    setErr("");
    if (step < 2) { setStep(step + 1); return; }
    if (vals.next !== vals.again) { setErr("새 PIN이 서로 다릅니다."); setVals({ ...vals, again: "" }); return; }
    setBusy(true);
    try {
      await popPost("/auth/pin", { current_pin: vals.current, new_pin: vals.next });
      onDone();
    } catch (e) {
      setErr(e instanceof PopApiError ? e.message : "PIN을 바꾸지 못했습니다.");
      setVals({ current: "", next: "", again: "" }); setStep(0);
    } finally { setBusy(false); }
  };

  return (
    <div className="flex h-full flex-col items-center justify-center gap-4 p-6">
      <div className="text-3xl font-bold">PIN 변경</div>
      {forced && <div className="text-xl text-slate-600">임시 PIN입니다. 새 PIN으로 바꾸세요.</div>}
      <div className="flex gap-2 text-lg">
        {STEPS.map((s, i) => (
          <span key={s.key} className={`rounded px-3 py-1 ${i === step ? "bg-sky-700 text-white" : "bg-slate-200 text-slate-600"}`}>{s.label}</span>
        ))}
      </div>
      <Keypad
        label={cur.label}
        value={value}
        onChange={(v) => { setErr(""); setVals({ ...vals, [cur.key]: v }); }}
        maxLength={len}
        mask
        disabled={busy}
      />
      {err && <div role="alert" className="text-xl font-semibold text-red-700">{err}</div>}
      <div className="flex w-full max-w-sm gap-2">
        {step > 0 && <BigButton className="flex-1" disabled={busy} onClick={() => { setErr(""); setStep(step - 1); }}>이전</BigButton>}
        {!forced && <BigButton className="flex-1" disabled={busy} onClick={onCancel}>취소</BigButton>}
        <BigButton tone="primary" className="flex-1" disabled={busy || value.length < len} onClick={() => void advance()}>
          {step < 2 ? "다음" : "변경"}
        </BigButton>
      </div>
    </div>
  );
}
