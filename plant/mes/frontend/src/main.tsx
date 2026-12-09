import { AppShell } from "@plant/ui";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./custom"; // kind: "custom" 화면의 컴포넌트 등록 (부작용 import)
import "./index.css";

const API_BASE = "/api/v1/mes";

// 로그인 화면 머리(5.1절): 설정 `sy.company_name`의 회사 표시 이름 + 시스템 이름. 로그인 전에도 읽는 공개 주소다.
// 읽지 못하면(서버 없음·가짜 서버) 시스템 이름만 쓴다.
async function loadSystemName(): Promise<string> {
  try {
    const r = await fetch(`${API_BASE}/auth/info`, { headers: { Accept: "application/json" } });
    if (!r.ok) return "MES";
    const j = (await r.json()) as { company_name?: string; system_name?: string };
    const sys = j.system_name || "MES";
    return j.company_name ? `${j.company_name} ${sys}` : sys;
  } catch {
    return "MES";
  }
}

// 관리 화면. API 주소는 개발 서버가 8300으로 넘긴다. POP는 /pop/ 의 별도 앱이다(src/pop).
void loadSystemName().then((systemName) => {
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <AppShell systemName={systemName} apiBase={API_BASE} />
    </StrictMode>,
  );
});
