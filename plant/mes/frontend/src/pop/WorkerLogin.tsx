// P01-02 작업자 로그인 (01 5.36절)
import { useState } from "react";
import { BigButton } from "./BigButton";
import { Keypad, TextKeys } from "./Keypad";
import { Modal } from "./Modal";
import { PopHeaderBase } from "./PopHeader";
import { PopApiError, popPost, type LoginResp, type PopTerminal, type PopWorker } from "./api";

interface Props {
  terminal: PopTerminal;
  /** 로그인 성공. mustChangePin이면 틀이 P01-03을 연다 */
  onLoggedIn: (worker: PopWorker) => void;
}

export function WorkerLogin({ terminal, onLoggedIn }: Props) {
  const [empNo, setEmpNo] = useState("");
  const [pin, setPin] = useState("");
  const [focus, setFocus] = useState<"emp" | "pin">("emp");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [confirmOther, setConfirmOther] = useState(false);
  const pinLen = 6; // pop.pin_len (서버 설정 기본값). 서버가 PIN 모양을 검사한다.

  const submit = async (otherCrewOk = false) => {
    setBusy(true); setErr("");
    try {
      const r = await popPost<LoginResp>("/auth/login", { emp_no: empNo, pin, confirm_other_crew: otherCrewOk });
      if (r.next === "confirm_other_crew") { setConfirmOther(true); return; }
      onLoggedIn(r.worker);
    } catch (e) {
      // 실패 문구는 서버가 결과마다 짧게 준다(PIN오류는 남은 횟수 포함)
      setErr(e instanceof PopApiError ? e.message : "로그인하지 못했습니다.");
      setPin("");
    } finally { setBusy(false); }
  };

  const pick = (no: string) => { setEmpNo(no); setPin(""); setErr(""); setFocus("pin"); };
  const shift = terminal.shift;

  return (
    <div className="flex h-full flex-col">
      <PopHeaderBase terminal={terminal}>
        {shift && (
          <span>조업 <b>{shift.kind}</b>{shift.start_time ? ` · 시작 ${shift.start_time}` : ""}{typeof shift.elapsed_min === "number" ? ` · 진행 ${shift.elapsed_min}분` : ""}</span>
        )}
      </PopHeaderBase>

      <main className="grid min-h-0 flex-1 grid-cols-[1fr_auto] gap-6 overflow-auto p-5">
        <section className="flex min-w-0 flex-col gap-3">
          <div className="text-xl font-semibold text-slate-600">작업반 명단</div>
          <div className="flex flex-wrap gap-2">
            {terminal.roster.length === 0 && <span className="text-lg text-slate-500">오늘 명단이 없습니다. 사번을 입력하세요.</span>}
            {terminal.roster.map((m) => (
              <BigButton key={m.emp_no} tone={m.emp_no === empNo ? "primary" : "neutral"} className="h-16 text-lg" onClick={() => pick(m.emp_no)}>
                {m.name} <span className="font-normal">({m.emp_no})</span>
              </BigButton>
            ))}
          </div>
        </section>

        <section className="flex w-[26rem] flex-col items-center gap-3">
          <button
            type="button"
            aria-label="사번"
            onClick={() => setFocus("emp")}
            className={`flex h-16 w-full items-center justify-center rounded-lg border-2 bg-white text-3xl ${focus === "emp" ? "border-sky-600" : "border-slate-400"}`}
          >
            {empNo || <span className="text-xl text-slate-400">사번</span>}
          </button>
          {focus === "emp" ? (
            <>
              <TextKeys value={empNo} onChange={(v) => { setEmpNo(v); setErr(""); }} maxLength={20} />
              <BigButton tone="primary" className="h-14 w-full" disabled={!empNo} onClick={() => setFocus("pin")}>다음</BigButton>
            </>
          ) : (
            <>
              <Keypad label="PIN" value={pin} onChange={(v) => { setPin(v); setErr(""); }} maxLength={pinLen} mask disabled={busy} />
              <BigButton tone="primary" className="h-16 w-full" disabled={busy || !empNo || pin.length < pinLen} onClick={() => void submit()}>로그인</BigButton>
            </>
          )}
          {err && <div role="alert" className="text-center text-xl font-semibold text-red-700">{err}</div>}
        </section>
      </main>

      <footer className="flex flex-wrap items-center gap-4 border-t border-slate-300 bg-white px-4 py-3 text-lg">
        <span className="font-semibold">
          작업반 알림 {terminal.notice.unread}
          {terminal.notice.latest ? <span className="ml-3 font-normal text-slate-600">{terminal.notice.latest}</span> : null}
        </span>
        <span className="ml-auto flex items-center gap-2">
          <span className="text-slate-500">최근 로그인</span>
          {terminal.recent.slice(0, 3).map((m) => (
            <BigButton key={m.emp_no} className="h-12 text-lg" onClick={() => pick(m.emp_no)}>{m.name}</BigButton>
          ))}
        </span>
      </footer>

      {confirmOther && (
        <Modal
          title="확인"
          footer={
            <>
              <BigButton onClick={() => setConfirmOther(false)}>아니오</BigButton>
              <BigButton tone="primary" onClick={() => { setConfirmOther(false); void submit(true); }}>예</BigButton>
            </>
          }
        >
          {terminal.crew.crew_cd ?? terminal.crew.name} 단말입니다. 지원 작업으로 로그인합니까?
        </Modal>
      )}
    </div>
  );
}
