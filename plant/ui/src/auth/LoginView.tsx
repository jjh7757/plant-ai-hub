import { useState, type FormEvent, type ReactNode } from "react";
import { ApiError } from "../api/client";
import { useAuth } from "./AuthProvider";

const errText = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "처리하지 못했습니다.");

function Card({ systemName, title, children }: { systemName: string; title: string; children: ReactNode }) {
  return (
    <div className="flex h-full items-center justify-center bg-ground">
      <div className="panel w-[340px]">
        <div className="border-b border-line bg-head px-4 py-2.5 font-semibold">{systemName}</div>
        <div className="p-4">
          <div className="mb-3 text-[14px] font-semibold">{title}</div>
          {children}
        </div>
      </div>
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="mb-2 grid grid-cols-[116px_1fr] items-center gap-2">
      <span className="lbl">{label}</span>{children}
    </label>
  );
}

/** 비밀번호 변경 부품. 첫 로그인 강제 화면과 개인 설정의 변경 창이 같이 쓴다. */
export function PasswordChangeForm({ onDone, onCancel, forced }: { onDone?: () => void; onCancel?: () => void; forced?: boolean }) {
  const { changePassword } = useAuth();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next !== again) { setErr("새 비밀번호와 확인이 다릅니다."); return; }
    setBusy(true); setErr("");
    try { await changePassword(cur, next); onDone?.(); }
    catch (x) { setErr(errText(x)); }
    finally { setBusy(false); }
  }
  return (
    <form onSubmit={submit}>
      {forced && <p className="mb-3 text-ink-2">임시 비밀번호이거나 유효기간이 지났습니다. 비밀번호를 바꾸어야 업무 화면을 열 수 있습니다.</p>}
      <Row label="현재 비밀번호"><input className="inp" type="password" autoFocus autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></Row>
      <Row label="새 비밀번호"><input className="inp" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></Row>
      <Row label="새 비밀번호 확인"><input className="inp" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></Row>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      <div className="flex justify-end gap-1.5">
        {onCancel && <button type="button" className="btn" onClick={onCancel}>취소</button>}
        <button className="btn btn-primary" disabled={busy || !cur || !next || !again}>변경</button>
      </div>
    </form>
  );
}

export function LoginView({ systemName }: { systemName: string }) {
  const { status, sentTo, login, verifyMfa, logout } = useAuth();
  const [userId, setUserId] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const hint = (window as unknown as { __plantMockHint?: string }).__plantMockHint;

  async function run(fn: () => Promise<void>) {
    setBusy(true); setErr("");
    try { await fn(); } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }

  if (status === "password") {
    return (
      <Card systemName={systemName} title="비밀번호 변경">
        <PasswordChangeForm forced />
        <div className="mt-2 text-right"><button className="btn" onClick={() => void logout()}>로그아웃</button></div>
      </Card>
    );
  }
  if (status === "mfa") {
    return (
      <Card systemName={systemName} title="2단계 인증">
        <form onSubmit={(e) => { e.preventDefault(); void run(() => verifyMfa(code)); }}>
          <p className="mb-3 text-ink-2">{sentTo ? `${sentTo}(으)로 보낸` : "이메일로 보낸"} 인증번호 6자리를 입력하세요.</p>
          <Row label="인증번호">
            <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code"
              value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
          </Row>
          {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
          <div className="flex justify-end gap-1.5">
            <button type="button" className="btn" onClick={() => void logout()}>처음으로</button>
            <button className="btn btn-primary" disabled={busy || code.length !== 6}>확인</button>
          </div>
        </form>
      </Card>
    );
  }
  return (
    <Card systemName={systemName} title="로그인">
      <form onSubmit={(e) => { e.preventDefault(); void run(() => login(userId.trim(), password)); }}>
        <Row label="사용자ID"><input className="inp" autoFocus autoComplete="username" value={userId} onChange={(e) => setUserId(e.target.value)} /></Row>
        <Row label="비밀번호"><input className="inp" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Row>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end"><button className="btn btn-primary" disabled={busy || !userId || !password}>로그인</button></div>
      </form>
      {hint && <div className="mt-3 border border-line-soft bg-warn-soft p-2 text-[12px] text-ink-2" style={{ whiteSpace: "pre-line" }}>{hint}</div>}
    </Card>
  );
}
