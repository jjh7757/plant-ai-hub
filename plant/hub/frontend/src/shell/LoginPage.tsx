// H01 로그인: 사번(또는 hubadmin)·비밀번호 → IT-OPS와 관리자는 메일 인증번호(01 2.1절) → 세션.
// 흐름의 단계는 공용 AuthProvider가 status(anon·mfa·ready)로 들고 있다. 서버 응답은 `{next: "done"|"mfa", csrf_token, user, sent_to}`.
import { useAuth } from "@plant/ui";
import { useEffect, useState, type FormEvent } from "react";
import { Link, Navigate, useSearchParams } from "react-router";
import { safeNext } from "../lib/menu";
import { AuthCard, errText, Row } from "./AuthCard";

const MFA_VALID_SEC = 5 * 60; // 환경설정 SY_MFA_VALID_MIN 기본값

const mmss = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

export function LoginPage() {
  const { status } = useAuth();
  const [sp] = useSearchParams();
  if (status === "loading") return <div className="p-6 text-ink-2">불러오는 중...</div>;
  if (status === "ready") return <Navigate to={safeNext(sp.get("next")) ?? "/"} replace />;
  if (status === "mfa") return <MfaStep />;
  return <CredentialStep />;
}

function CredentialStep() {
  const { login } = useAuth();
  const [userId, setUserId] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await login(userId.trim(), password); } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }
  return (
    <AuthCard title="로그인">
      <form onSubmit={submit}>
        <Row label="사번"><input className="inp" autoFocus autoComplete="username" value={userId} onChange={(e) => setUserId(e.target.value)} /></Row>
        <Row label="비밀번호"><input className="inp" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></Row>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <button className="btn btn-primary mt-1 w-full" disabled={busy || !userId || !password}>로그인</button>
      </form>
      <Link className="link mt-4 block text-center" to="/setup">처음 사용하십니까?</Link>
    </AuthCard>
  );
}

function MfaStep() {
  const { sentTo, verifyMfa, logout } = useAuth();
  const [code, setCode] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [left, setLeft] = useState(MFA_VALID_SEC);

  useEffect(() => {
    const t = setInterval(() => setLeft((v) => Math.max(0, v - 1)), 1000);
    return () => clearInterval(t);
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await verifyMfa(code); } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }
  return (
    <AuthCard title="2단계 인증">
      <form onSubmit={submit}>
        <p className="mb-4 text-ink-2">{sentTo || "등록된 메일"}로 인증번호 6자리를 보냈습니다.</p>
        <Row label="인증번호">
          <input className="inp" inputMode="numeric" maxLength={6} autoFocus autoComplete="one-time-code"
            value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
        </Row>
        <div className="mb-4 text-[12px] text-ink-2">{left > 0 ? `남은 시간 ${mmss(left)}` : "시간이 지났습니다. 처음으로 돌아가 다시 로그인하십시오."}</div>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={() => void logout()}>처음으로</button>
          <button className="btn btn-primary" disabled={busy || code.length !== 6 || left === 0}>확인</button>
        </div>
      </form>
    </AuthCard>
  );
}
