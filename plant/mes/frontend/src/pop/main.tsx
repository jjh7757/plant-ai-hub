import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./pop.css";
import "./panels"; // 03·04·05·06의 패널 등록 파일이 생기면 여기서 import 한다
import { PopApp } from "./PopApp";

// 현장 단말 POP. 관리 화면과 다른 앱이고 세션 쿠키도 섞이지 않는다(/pop/ 에서 열린다).
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <PopApp />
  </StrictMode>,
);
