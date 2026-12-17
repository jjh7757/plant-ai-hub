// AI 허브 화면 앱. 로그인 상태·API 클라이언트·대화상자는 공용 @plant/ui의 것을 쓰고, 화면은 01 7절(H01~H10)을 따로 만들었다
// (허브에는 화면 정의 API가 없다). 화면 주소는 경로 꼴이다: 설정 링크가 `/setup#토큰`이기 때문이다.
import { AuthProvider, DialogsProvider } from "@plant/ui";
import { useEffect } from "react";
import { BrowserRouter, Route, Routes } from "react-router";
import { SYSTEM_NAME } from "../api";
import Agents from "../pages/Agents";
import Approvals from "../pages/Approvals";
import Audit from "../pages/Audit";
import Briefings from "../pages/Briefings";
import Dashboard from "../pages/Dashboard";
import Gateway from "../pages/Gateway";
import Helpdesk from "../pages/Helpdesk";
import Investigations from "../pages/Investigations";
import Models from "../pages/Models";
import Monitor from "../pages/Monitor";
import Notices from "../pages/Notices";
import Ops from "../pages/Ops";
import Works from "../pages/Works";
import { RequireAuth } from "./Frame";
import { LoginPage } from "./LoginPage";
import { SetupPage } from "./SetupPage";

export function HubApp() {
  useEffect(() => { document.title = SYSTEM_NAME; }, []);
  return (
    <BrowserRouter>
      <DialogsProvider>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/setup" element={<SetupPage />} />
            <Route element={<RequireAuth />}>
              <Route path="/dashboard" element={<Dashboard />} />
              <Route path="/monitor" element={<Monitor />} />
              <Route path="/investigations" element={<Investigations />} />
              <Route path="/investigations/:seq" element={<Investigations />} />
              <Route path="/briefings" element={<Briefings />} />
              <Route path="/briefings/:seq" element={<Briefings />} />
              <Route path="/approvals" element={<Approvals />} />
              <Route path="/approvals/:no" element={<Approvals />} />
              <Route path="/agents" element={<Agents />} />
              <Route path="/agents/:cd" element={<Agents />} />
              <Route path="/gateway" element={<Gateway />} />
              <Route path="/models" element={<Models />} />
              <Route path="/models/:cd" element={<Models />} />
              <Route path="/audit" element={<Audit />} />
              <Route path="/ops" element={<Ops />} />
              <Route path="/works" element={<Works />} />
              <Route path="/helpdesk" element={<Helpdesk />} />
              <Route path="/helpdesk/:cid" element={<Helpdesk />} />
              <Route path="/notices" element={<Notices />} />
              <Route path="*" element={null} />
            </Route>
          </Routes>
        </AuthProvider>
      </DialogsProvider>
    </BrowserRouter>
  );
}
