import { AppShell, registerScreen } from "@plant/ui";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import PmsAssignTimeline from "./screens/PmsAssignTimeline";
import PmsWbsGantt from "./screens/PmsWbsGantt";
import { HeaderExtra } from "./shell/HeaderExtra";

// kind: "custom" 화면의 컴포넌트. 이름은 백엔드 화면 정의의 `component`와 같다.
registerScreen("PmsAssignTimeline", PmsAssignTimeline); // 06-08 배정현황, 06-10 사용자 배정현황
registerScreen("PmsWbsGantt", PmsWbsGantt); // 02-06 작업, 02-15 템플릿 편집
// registerScreen("PmsDashboard", …)           대시보드 (다음 화면 앱 에이전트가 만든다)
// registerScreen("PmsDeliveryTimeline", …)    납기 타임라인 (다음 화면 앱 에이전트가 만든다)

// 시스템 이름은 회사 이름이 정해지기 전이라 일반 이름만 쓴다. API 주소는 개발 서버가 8200으로 넘긴다.
// 개인 대시보드(06-03)가 아직 메뉴에 없으면 AppShell이 홈 화면을 열지 않고 넘어간다.
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppShell systemName="PMS" apiBase="/api/v1/pms" headerExtra={<HeaderExtra />} homeProgramId="06-03" />
  </StrictMode>,
);
