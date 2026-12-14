// H01 첫 비밀번호 정하기: 사원 동기화가 ERP에 등록된 메일로 보낸 설정 링크(`/setup#토큰`, 일회용·24시간)로 연다(01 2.1절).
// 허브는 비밀번호를 만들어 주지 않는다. 링크를 다시 받는 것은 IT 운영 담당에게 요청한다(사용자·그룹 화면 H11).
import { post } from "@plant/ui";
import { useState, type FormEvent } from "react";
import { Link } from "react-router";
import { AuthCard, errText, Row } from "./AuthCard";
import { clearSetupToken, readSetupToken } from "./stash";

export function SetupPage() {
  const [token] = useState(readSetupToken);
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const [err, setErr] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (pw !== again) { setErr("새 비밀번호와 확인이 다릅니다."); return; }
    setBusy(true); setErr("");
    try {
      const r = await post<{ message: string; user_id: string }>("auth/setup", { token, new_password: pw });
      clearSetupToken();
      setDone(`${r.message} (사번 ${r.user_id})`);
    } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }

  if (done) {
    return (
      <AuthCard title="비밀번호 정하기">
        <p className="mb-3">{done}</p>
        <div className="flex justify-end"><Link className="btn btn-primary inline-flex items-center" to="/login">로그인으로</Link></div>
      </AuthCard>
    );
  }
  if (!token) {
    return (
      <AuthCard title="비밀번호 정하기">
        <p className="mb-3 text-ink-2">
          회사 메일로 받은 설정 링크를 여십시오. 허브 비밀번호는 다른 시스템과 따로 정합니다. 링크가 없거나 24시간이 지났으면 IT 운영 담당에게 요청하십시오.
        </p>
        <Link className="link" to="/login">로그인으로</Link>
      </AuthCard>
    );
  }
  return (
    <AuthCard title="비밀번호 정하기">
      <form onSubmit={submit}>
        <Row label="새 비밀번호"><input className="inp" type="password" autoFocus autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Row>
        <Row label="새 비밀번호 확인"><input className="inp" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></Row>
        <p className="mb-4 text-[12px] text-ink-2">사번, 메일 주소 앞부분, 최근에 쓴 비밀번호는 넣을 수 없습니다.</p>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div><button className="btn btn-primary w-full" disabled={busy || !pw || !again}>정하기</button></div>
      </form>
    </AuthCard>
  );
}
