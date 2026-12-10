import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./pop.css";
import "./panels"; // 03·04·05·06의 패널 등록 파일이 생기면 여기서 import 한다
import "./mt"; // 03 자재: P03-09 자재식별 창 등록
import "./wd"; // 04 용접관리: P04-06 용접재료 불출·반납 창 등록
import "./ht"; // 04 PWHT: P04-07 PWHT 패널(HT_PWHT) 등록
import "./qi"; // 05 검사: P05-01 품질검사 패널(QI_POINT)·P05-02 검사 요청·P05-08 입회 기록 등록
import "./pp"; // 03 실적: P03-01 메인 패널·탭·창(P03-02~08·10·11) 등록
import "./nc"; // 05 부적합: P05-07 부적합 발행 창 등록
import "./tr";// 06 추적: P06-01 LOT-추적 창 등록
import { PopApp } from "./PopApp";

// 현장 단말 POP. 관리 화면과 다른 앱이고 세션 쿠키도 섞이지 않는다(/pop/ 에서 열린다).
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <PopApp />
  </StrictMode>,
);
