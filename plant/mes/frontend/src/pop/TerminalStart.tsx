// P01-01 단말 시작 (01 5.35절)
import { useState } from "react";
import { BigButton } from "./BigButton";
import { TextKeys } from "./Keypad";
import { PopApiError, popPost, type PopTerminal } from "./api";

interface Props {
  companyName: string;
  /** 정지 단말이면 그 작업반 코드(서버가 403 term_stopped 본문에 실어 준다) */
  stopped?: { crewCd?: string } | null;
  onEnrolled: (t: PopTerminal) => void;
}

export function TerminalStart({ companyName, stopped, onEnrolled }: Props) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const enroll = async () => {
    setBusy(true); setErr("");
    try {
      onEnrolled(await popPost<PopTerminal>("/terminal/enroll", { code }));
    } catch (e) {
      setErr(e instanceof PopApiError ? e.message : "등록하지 못했습니다.");
    } finally { setBusy(false); }
  };

  if (stopped) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 p-6 text-center">
        <div className="text-2xl text-slate-500">{companyName}</div>
        <div className="text-4xl font-bold text-red-700">
          사용이 정지된 단말입니다{stopped.crewCd ? ` (작업반 ${stopped.crewCd})` : ""}
        </div>
        <div className="text-xl text-slate-600">관리자에게 알리세요.</div>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col items-center justify-center gap-5 p-6">
      <div className="text-2xl text-slate-500">{companyName}</div>
      <div className="text-4xl font-bold">이 단말은 등록되지 않았습니다</div>
      <div className="w-full max-w-xl">
        <div className="mb-1 text-lg font-semibold text-slate-600">등록 코드</div>
        <div aria-label="등록 코드" className="flex h-20 items-center justify-center rounded-lg border-2 border-slate-400 bg-white text-5xl tracking-[0.3em]">{code}</div>
      </div>
      {err && <div role="alert" className="text-xl font-semibold text-red-700">{err}</div>}
      <TextKeys value={code} onChange={setCode} maxLength={8} disabled={busy} />
      <BigButton tone="primary" className="h-16 w-72" disabled={busy || code.length === 0} onClick={() => void enroll()}>등록</BigButton>
    </div>
  );
}
