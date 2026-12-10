import { setApiBase } from "@plant/ui";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { API_BASE } from "./api";
import "./index.css";
import { GwApp } from "./shell/GwApp";
import { captureHashTokens } from "./shell/stash";

// 주소의 # 조각에 실려 온 일회용 토큰은 그려 보기 전에 sessionStorage로 옮기고 주소에서 지운다(개요 9.3절).
captureHashTokens();
setApiBase(API_BASE);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <GwApp />
  </StrictMode>,
);
