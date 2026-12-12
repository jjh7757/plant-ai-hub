import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import { HubApp } from "./shell/HubApp";
import { captureSetupToken } from "./shell/stash";

// 설정 링크(`/setup#토큰`)의 토큰은 그려 보기 전에 sessionStorage로 옮기고 주소에서 지운다(조각은 서버 기록·Referer에 남지 않는다).
captureSetupToken();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <HubApp />
  </StrictMode>,
);
