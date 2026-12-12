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
          메일로 받은 설정 링크를 그대로 여십시오. 링크가 없거나 24시간이 지났으면 IT 운영 담당에게 설정 링크를 다시 보내 달라고 요청하십시오.
        </p>
        <div className="flex justify-end"><Link className="text-accent underline" to="/login">로그인으로</Link></div>
      </AuthCard>
    );
  }
  return (
    <AuthCard title="비밀번호 정하기">
      <form onSubmit={submit}>
        <p className="mb-3 text-[12px] text-ink-2">사번이나 메일 주소 앞부분이 들어간 비밀번호, 최근에 쓴 비밀번호는 쓸 수 없습니다. 맞지 않으면 이유를 알려 드립니다.</p>
        <Row label="새 비밀번호"><input className="inp" type="password" autoFocus autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Row>
        <Row label="새 비밀번호 확인"><input className="inp" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></Row>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end"><button className="btn btn-primary" disabled={busy || !pw || !again}>정하기</button></div>
      </form>
    </AuthCard>
  );
}
