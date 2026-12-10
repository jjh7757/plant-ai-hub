// 그룹웨어 껍데기. 공용 AppShell(ERP 모양: 위 띠 + 왼쪽 업무 메뉴 + 탭 문서)을 쓰지 않고 제품 화면을 본뜬
// 상단 탭 + (전자결재·설정의) 왼쪽 메뉴 + 본문 틀을 만든다. 로그인 상태·API 클라이언트·대화상자는 @plant/ui의 것을 쓴다.
// 화면 주소는 경로 꼴이다(해시 주소가 아니다): ERP 결재상신이 `/approval/compose/erp/{건}#{토큰}`을 새 탭으로 열기 때문이다.
import { AuthProvider, DialogsProvider } from "@plant/ui";
import { useEffect } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router";
import { SYSTEM_NAME } from "../api";
import { ApprovalLayout } from "./ApprovalLayout";
import { RequireAuth } from "./Frame";
import { LoginPage } from "./LoginPage";
import { approvalRoutes, openRoutes, topRoutes } from "./routes";
import { SettingsIndex, SettingsLayout, SettingsScreen } from "./SettingsLayout";
import { SetupPage } from "./SetupPage";

export function GwApp() {
  useEffect(() => { document.title = SYSTEM_NAME; }, []);
  return (
    <BrowserRouter>
      <DialogsProvider>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/setup" element={<SetupPage />} />
            {openRoutes.map((r) => <Route key={r.path} path={r.path} element={r.element} />)}
            <Route element={<RequireAuth />}>
              <Route path="/" element={<Navigate to="/dashboard" replace />} />
              {topRoutes.map((r) => <Route key={r.path} path={r.path} element={r.element} />)}
              <Route path="approval" element={<ApprovalLayout />}>
                {approvalRoutes.map((r) => r.path === ""
                  ? <Route key="index" index element={r.element} />
                  : <Route key={r.path} path={r.path} element={r.element} />)}
              </Route>
              <Route path="settings" element={<SettingsLayout />}>
                <Route index element={<SettingsIndex />} />
                <Route path=":programId" element={<SettingsScreen />} />
              </Route>
              <Route path="*" element={<Navigate to="/dashboard" replace />} />
            </Route>
          </Routes>
        </AuthProvider>
      </DialogsProvider>
    </BrowserRouter>
  );
}
