import { AppShell } from "@plant/ui";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./custom"; // kind: "custom" 화면의 컴포넌트 등록 (부작용 import)
import "./index.css";

// 관리 화면. API 주소는 개발 서버가 8300으로 넘긴다. POP는 /pop/ 의 별도 앱이다(src/pop).
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppShell systemName="MES" apiBase="/api/v1/mes" />
  </StrictMode>,
);
