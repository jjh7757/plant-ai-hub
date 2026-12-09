// 01-02 비밀번호 설정. 요청 단계(사번·회사 이메일 → 설정 링크 받기)와 설정 단계(메일 링크로 열림)가 한 주소(/setup)다.
// 링크의 토큰은 주소의 # 조각에 실려 오고 main.tsx가 sessionStorage로 옮긴다. 토큰은 요청 본문으로만 서버에 간다.
import { post } from "@plant/ui";
import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { AuthCard, errText, PasswordRules, Row } from "./AuthCard";
import { clearSetupToken, readSetupToken } from "./stash";

export function SetupPage() {
  const [token, setToken] = useState(readSetupToken);
  return token ? <SetStep token={token} onGone={() => { clearSetupToken(); setToken(null); }} /> : <RequestStep />;
}

function RequestStep() {
  const [empNo, setEmpNo] = useState("");
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await post("auth/setup-link", { emp_no: empNo.trim(), email: email.trim() }); setSent(true); }
    catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }
  return (
    <AuthCard title="비밀번호 설정">
      <form onSubmit={submit}>
        <p className="mb-3 text-ink-2">사번과 회사 이메일을 입력하면 비밀번호를 정할 수 있는 링크를 메일로 보냅니다.</p>
        <Row label="사번"><input className="inp" autoFocus value={empNo} onChange={(e) => setEmpNo(e.target.value)} /></Row>
        <Row label="회사 이메일"><input className="inp" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Row>
        {/* 맞든 틀리든 같은 문구다(01 5.2절). 서버가 오류를 주는 경우는 형식 오류나 너무 잦은 요청뿐이다 */}
        {sent && <div className="mb-2 text-ink-2" role="status">입력한 정보가 등록된 것과 맞으면 메일을 보냈습니다.</div>}
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex items-center justify-between gap-2">
          <Link className="text-accent underline" to="/login">로그인으로</Link>
          <button className="btn btn-primary" disabled={busy || !empNo || !email}>설정 링크 받기</button>
        </div>
      </form>
    </AuthCard>
  );
}

interface Peek { name_masked: string; emp_no: string }

function SetStep({ token, onGone }: { token: string; onGone: () => void }) {
  const [who, setWho] = useState<Peek | null>(null);
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const [err, setErr] = useState("");
  const [bad, setBad] = useState(false);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  // 링크가 아직 쓸 수 있는지와 가린 이름·사번을 받는다. 못 쓰면 다시 받게 한다.
  useEffect(() => {
    let live = true;
    post<Peek>("auth/setup/peek", { token }).then((r) => { if (live) setWho(r); }).catch((x) => { if (live) { setBad(true); setErr(errText(x)); } });
    return () => { live = false; };
  }, [token]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (pw !== again) { setErr("새 비밀번호와 확인이 다릅니다."); return; }
    setBusy(true); setErr("");
    try { await post("auth/setup", { token, new_password: pw }); clearSetupToken(); setDone(true); }
    catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }

  if (done) {
    return (
      <AuthCard title="비밀번호 설정">
        <p className="mb-3">비밀번호를 설정했습니다. 새 비밀번호로 로그인하십시오.</p>
        <div className="flex justify-end"><Link className="btn btn-primary inline-flex items-center" to="/login">로그인으로</Link></div>
      </AuthCard>
    );
  }
  if (bad) {
    return (
      <AuthCard title="비밀번호 설정">
        <div className="mb-3 text-danger" role="alert">{err || "링크를 쓸 수 없습니다."}</div>
        <div className="flex justify-end"><button className="btn btn-primary" onClick={onGone}>설정 링크 다시 받기</button></div>
      </AuthCard>
    );
  }
  return (
    <AuthCard title="비밀번호 설정">
      <form onSubmit={submit}>
        <Row label="이름"><input className="inp" readOnly value={who?.name_masked ?? ""} /></Row>
        <Row label="사번"><input className="inp" readOnly value={who?.emp_no ?? ""} /></Row>
        <PasswordRules />
        <Row label="새 비밀번호"><input className="inp" type="password" autoFocus autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></Row>
        <Row label="새 비밀번호 확인"><input className="inp" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></Row>
        {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
        <div className="flex justify-end"><button className="btn btn-primary" disabled={busy || !who || !pw || !again}>설정</button></div>
      </form>
    </AuthCard>
  );
}

