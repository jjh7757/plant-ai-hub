// 04-03 연동 작성 화면 열기 (04 5.3절, 7.3·7.4절). ERP `결재상신`이 새 탭으로 여는 `/approval/compose/erp/{작성 건 번호}#{토큰}`.
// 토큰은 main.tsx가 주소의 # 조각에서 sessionStorage(`gw.compose.token.{번호}`)로 옮겨 두었다. 이 화면이 하는 일:
//   토큰을 본문으로만 서버에 보낸다(주소·쿼리에 싣지 않는다) → 200이면 작성 화면(03-03)으로, 401이면 로그인으로(토큰은 남긴다), 그 밖은 거부 화면.
// 로그인한 사람이 기안자 본인인지는 서버가 판정한다. 화면은 문서 제목·본문·기안자 이름을 보이지 않는다.
import { get, useAuth } from "@plant/ui";
import { useEffect, useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import { API_BASE } from "../api";
import { AuthCard } from "../shell/AuthCard";
import { loginUrl } from "../shell/nextPath";
import { composeTokenKey, readComposeToken } from "../shell/stash";
import { checkHref } from "../lib/format";

interface OpenBody { result?: string; code?: string; message?: string; redirect?: string; login_url?: string; resume_url?: string; compose_url?: string }
interface OpenResult { status: number; body: OpenBody }

// 같은 건을 두 번 부르지 않는다. 토큰은 한 번만 쓸 수 있어서, 개발 중의 StrictMode가 효과를 두 번 돌려도 요청은 한 번이다.
const inflight = new Map<string, Promise<OpenResult>>();

async function openCompose(draftNo: string, token: string): Promise<OpenResult> {
  // 세션이 있으면 CSRF 헤더가 필요하다. 로그인 전이면 401이라 헤더 없이 보낸다(서버가 세션 없을 때는 검사하지 않는다).
  let csrf = "";
  try { csrf = (await get<{ csrf_token?: string }>("auth/me")).csrf_token ?? ""; } catch { /* 세션 없음 */ }
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/ex/compose/${encodeURIComponent(draftNo)}/open`, {
      method: "POST", credentials: "include", referrerPolicy: "no-referrer",
      headers: { "Content-Type": "application/json", ...(csrf ? { "X-CSRF-Token": csrf } : {}) },
      body: JSON.stringify({ token }),
    });
  } catch { return { status: 0, body: { code: "network", message: "서버에 연결하지 못했습니다." } }; }
  let body: OpenBody = {};
  try { body = await res.json(); } catch { /* 본문 없음 */ }
  return { status: res.status, body };
}

/** 판정이 끝난 건은 토큰을 지운다. 로그인·재시도로 다시 볼 건(로그인필요·다른사람·횟수초과)만 남긴다. */
const KEEP = new Set(["로그인필요", "다른사람", "횟수초과", "network"]);

const REASON: Record<string, { why: string; todo: string }> = {
  주소오류: { why: "주소가 올바르지 않습니다.", todo: "ERP에서 [결재상신]을 다시 누르십시오." },
  만료: { why: "작성 유효 시각이 지났습니다.", todo: "ERP에서 [결재상신]을 다시 누르십시오." },
  사용됨: { why: "이미 연 주소입니다.", todo: "" },
  폐기됨: { why: "보안을 위해 이 주소를 쓸 수 없게 했습니다.", todo: "ERP에서 [결재상신]을 다시 누르십시오." },
  다른사람: { why: "지금 로그인한 사람은 이 문서의 기안자가 아닙니다.", todo: "" },
  기안불가: { why: "그룹웨어에서 기안할 수 없는 계정입니다.", todo: "시스템관리자에게 문의하십시오." },
  횟수초과: { why: "요청이 너무 많습니다. 잠시 뒤 다시 하십시오.", todo: "" },
  network: { why: "서버에 연결하지 못했습니다.", todo: "잠시 뒤 이 화면을 새로 고치십시오." },
};

export default function ErpOpen() {
  const { draftNo = "" } = useParams();
  const { status, logout } = useAuth();
  const navigate = useNavigate();
  const [denied, setDenied] = useState<{ code: string; resume?: string | null } | null>(null);

  useEffect(() => {
    if (status === "loading") return; // 세션 상태를 알아야 CSRF 헤더를 정할 수 있다
    const token = readComposeToken(draftNo);
    if (!token) { setDenied({ code: "주소오류" }); return; } // 조각이 없는 주소: 번호 유무를 가리지 않는 같은 문장
    let live = true;
    let p = inflight.get(draftNo);
    if (!p) { p = openCompose(draftNo, token).finally(() => setTimeout(() => inflight.delete(draftNo), 5000)); inflight.set(draftNo, p); }
    void p.then(({ status: st, body }) => {
      if (!live) return;
      if (st === 200 && body.result === "성공") {
        const to = checkHref(body.redirect ?? body.compose_url);
        sessionStorage.removeItem(composeTokenKey(draftNo));
        if (to?.internal) navigate(to.href, { replace: true });
        else setDenied({ code: "주소오류" });
        return;
      }
      const code = body.code ?? body.result ?? "network";
      if (st === 401 || code === "로그인필요") {
        // 로그인 화면으로. 돌아갈 주소에는 경로만 싣고 토큰은 sessionStorage에 남아 로그인 뒤 이어진다.
        const to = checkHref(body.login_url);
        navigate(to?.internal ? to.href : loginUrl(`/approval/compose/erp/${draftNo}`), { replace: true });
        return;
      }
      if (!KEEP.has(code)) sessionStorage.removeItem(composeTokenKey(draftNo));
      setDenied({ code, resume: code === "사용됨" ? body.resume_url ?? null : null });
    });
    return () => { live = false; };
  }, [status, draftNo, navigate]);

  if (status === "mfa" || status === "password") return <Navigate to={loginUrl(`/approval/compose/erp/${draftNo}`)} replace />;

  if (!denied) {
    return <AuthCard title="결재 작성 화면"><p className="text-ink-2" role="status">ERP 문서를 결재 작성 화면으로 여는 중입니다</p></AuthCard>;
  }
  const r = REASON[denied.code] ?? { why: "이 주소로 결재 문서를 열 수 없습니다.", todo: "ERP에서 [결재상신]을 다시 누르십시오." };
  const resume = checkHref(denied.resume);
  return (
    <AuthCard title="이 주소로 결재 문서를 열 수 없습니다" wide>
      <p className="mb-2" role="alert">{r.why}</p>
      {r.todo && <p className="mb-3 text-ink-2">{r.todo}</p>}
      <div className="flex flex-wrap justify-end gap-1.5">
        {denied.code === "사용됨" && resume?.internal && <Link className="btn btn-primary inline-flex items-center" to={resume.href}>임시저장 함에서 이어 쓰기</Link>}
        {denied.code === "다른사람" && (
          <button className="btn btn-primary" onClick={() => void logout().then(() => navigate(loginUrl(`/approval/compose/erp/${draftNo}`), { replace: true }))}>로그아웃하고 다시 로그인</button>
        )}
      </div>
    </AuthCard>
  );
}
