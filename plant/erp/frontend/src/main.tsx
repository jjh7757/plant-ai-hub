import { AppShell } from "@plant/ui";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";

// 시스템 이름은 회사 이름이 정해지기 전이라 일반 이름만 쓴다. API 주소는 개발 서버가 8100으로 넘긴다.
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppShell systemName="ERP" apiBase="/api/v1" />
  </StrictMode>,
);
