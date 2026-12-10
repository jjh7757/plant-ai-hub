// 01-01 로그인: 사용자ID·비밀번호 → (대상이면) 2단계 인증번호 → (임시·유효일수 지남이면) 비밀번호 변경 → 세션.
// 흐름의 단계는 공용 AuthProvider가 status(anon·mfa·password·ready)로 들고 있다. 설계서 01 5.1·7.3절.
import { ApiError, post, useAuth } from "@plant/ui";
import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useSearchParams } from "react-router";
import { AuthCard, errText, PasswordRules, Row } from "./AuthCard";
import { nextOrDefault, safeNext } from "./nextPath";

const MFA_VALID_SEC = 5 * 60; // 01 7.3절: 인증번호는 5분 안에 확인
const RESEND_WAIT_SEC = 60; // 01 5.1절: [다시 보내기]는 1분 뒤

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

export function LoginPage() {
  const { status } = useAuth();
  const [sp] = useSearchParams();
  const next = sp.get("next");
  if (status === "loading") return <div className="p-6 text-ink-2">불러오는 중...</div>;
  // 돌아갈 주소는 경로만 받고, 허용 머리 밖이면 대시보드로 간다(01 4.4절).
  if (status === "ready") return <Navigate to={nextOrDefault(next)} replace />;
  if (status === "password") return <ForcedPassword />;
  if (status === "mfa") return <MfaStep />;
  return <CredentialStep erpNotice={!!safeNext(next)?.startsWith("/approval/compose/erp/")} />;
}

function CredentialStep({ erpNotice }: { erpNotice: boolean }) {
  const { login } = useAuth();
  const [userId, setUserId] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [notSet, setNotSet] = useState(false);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(""); setNotSet(false);
    try { await login(userId.trim(), password); }
    catch (x) {
      setErr(errText(x));
      // 실패 문구는 하나다. 비밀번호가 설정되지 않은 계정이면 서버가 코드로만 알려 주고 링크를 덧붙인다(01 5.1절).
      setNotSet(x instanceof ApiError && x.code === "password_not_set");
    } finally { setBusy(false); }
  }
  return (
    <AuthCard title="로그인">
      {erpNotice && <div className="mb-3 border border-line-soft bg-warn-soft p-2 text-[12px]">ERP에서 올린 결재 문서를 열려면 그룹웨어에 로그인하십시오.</div>}
      <form onSubmit={submit}>
        <Row label="사용자ID"><input className="inp" autoFocus autoComplete="username" value={userId} onChange={(e) => setUserId(e.target.value)} /></Row>
        <Row label="비밀번호"><input className="inp" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Row>
        {err && (
          <div className="mb-2 text-danger" role="alert">
            {err}
            {notSet && <div className="mt-1"><Link className="underline" to="/setup">처음 사용하시면 비밀번호를 설정하세요</Link></div>}
          </div>
        )}
        <div className="flex items-center justify-between gap-2">
          <Link className="text-accent underline" to="/setup">처음 사용·비밀번호 찾기</Link>
          <button className="btn btn-primary" disabled={busy || !userId || !password}>로그인</button>
        </div>
      </form>
    </AuthCard>
  );
}

function MfaStep() {
  const { sentTo, verifyMfa, logout } = useAuth();
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [left, setLeft] = useState(MFA_VALID_SEC);
  const [wait, setWait] = useState(RESEND_WAIT_SEC);

  useEffect(() => {
    const t = setInterval(() => { setLeft((v) => Math.max(0, v - 1)); setWait((v) => Math.max(0, v - 1)); }, 1000);
    return () => clearInterval(t);
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await verifyMfa(code); } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }
  async function resend() {
    setErr(""); setInfo("");
    try {
      await post("auth/mfa/resend");
      setLeft(MFA_VALID_SEC); setWait(RESEND_WAIT_SEC); setCode(""); setInfo("인증번호를 다시 보냈습니다.");
    } catch (x) { setErr(errText(x)); }
  }
  return (
    <AuthCard title="2단계 인증">
      <form onSubmit={submit}>
        <p className="mb-3 text-ink-2">{sentTo ? `등록된 메일(${sentTo})로` : "등록된 메일로"} 인증번호를 보냈습니다.</p>
        <Row label="인증번호">
          <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code"
            value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        </Row>
        <div className="mb-2 text-[12px] text-ink-2">남은 시간 {mmss(left)}</div>
        {info && <div className="mb-2 text-ink-2" role="status">{info}</div>}
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end gap-1.5">
          <button type="button" className="btn" onClick={() => void logout()}>처음으로</button>
          <button type="button" className="btn" disabled={wait > 0} onClick={() => void resend()}>{wait > 0 ? `다시 보내기 (${wait}초)` : "다시 보내기"}</button>
          <button className="btn btn-primary" disabled={busy || code.length !== 6 || left === 0}>확인</button>
        </div>
      </form>
    </AuthCard>
  );
}

/** 비밀번호유형이 `임시`이거나 유효일수가 지난 계정. 바꾸기 전에는 다른 화면을 열 수 없다(01 5.1절). */
function ForcedPassword() {
  const { changePassword, logout } = useAuth();
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (next !== again) { setErr("새 비밀번호와 확인이 다릅니다."); return; }
    setBusy(true); setErr("");
    try { await changePassword(cur, next); } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }
  return (
    <AuthCard title="비밀번호 변경">
      <form onSubmit={submit}>
        <p className="mb-3 text-ink-2">임시 비밀번호이거나 유효기간이 지났습니다. 비밀번호를 바꾸어야 다른 화면을 열 수 있습니다.</p>
        <PasswordRules />
        <Row label="현재 비밀번호"><input className="inp" type="password" autoFocus autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></Row>
        <Row label="새 비밀번호"><input className="inp" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></Row>
        <Row label="새 비밀번호 확인"><input className="inp" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></Row>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end gap-1.5">
          <button type="button" className="btn" onClick={() => void logout()}>로그아웃</button>
          <button className="btn btn-primary" disabled={busy || !cur || !next || !again}>변경</button>
        </div>
      </form>
    </AuthCard>
  );
}
