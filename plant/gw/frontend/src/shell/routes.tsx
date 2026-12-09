// 라우트 표 한 곳. 화면을 채우는 쪽은 src/pages/{화면ID}.tsx만 고치고, 새 주소가 필요하면 여기에 한 줄을 더한다.
// 주소 꼴은 03 2절(결재 화면)과 01 3.4절 `acct.login_next_prefixes`(로그인 뒤 돌아갈 수 있는 머리)에 맞춘다.
import type { ReactElement } from "react";
import ApprovalHome from "../pages/03-01";
import BoxList from "../pages/03-02";
import Compose from "../pages/03-03";
import DocView from "../pages/03-04";
import PersonalFolders from "../pages/03-10";
import Dashboard from "../pages/01-03";
import OrgChart from "../pages/01-04";
import Inbox from "../pages/01-05";
import MyInfo from "../pages/01-06";
import FormAdmin from "../pages/02-01";
import SealAdmin from "../pages/02-02";
import MyAbsence from "../pages/02-06";
import ErpOpen from "../pages/04-03";

export interface PageRoute {
  /** 부모 경로 밑의 상대 경로. 빈 문자열은 index */
  path: string;
  /** 화면 ID (설계서의 글자 그대로) */
  id: string;
  name: string;
  element: ReactElement;
  /** 본문을 만들었는가. false면 자리만 있다 */
  built: boolean;
  /** 주소가 설계서에 있으면 그 절, 이 앱이 정했으면 "자체" */
  addr: string;
}

/** 상단 탭과 메뉴 밖 화면. 부모는 `/` */
export const topRoutes: PageRoute[] = [
  { path: "dashboard", id: "01-03", name: "대시보드", element: <Dashboard />, built: true, addr: "01 3.4절 prefix" },
  { path: "org", id: "01-04", name: "조직도", element: <OrgChart />, built: true, addr: "01 3.4절 prefix" },
  { path: "me", id: "01-06", name: "내 정보", element: <MyInfo />, built: true, addr: "01 3.4절 prefix" },
  { path: "me/inbox", id: "01-05", name: "알림함", element: <Inbox />, built: true, addr: "자체(`/me` 머리 아래)" },
];

/** 전자결재 탭 안. 부모는 `/approval` */
export const approvalRoutes: PageRoute[] = [
  { path: "", id: "03-01", name: "결재 진행 현황", element: <ApprovalHome />, built: true, addr: "03 2절" },
  { path: "box/:box", id: "03-02", name: "결재함", element: <BoxList />, built: true, addr: "03 2절" },
  { path: "compose", id: "03-03", name: "새 결재 작성", element: <Compose />, built: true, addr: "03 2절" },
  { path: "compose/:docSeq", id: "03-03", name: "새 결재 작성(임시저장 이어쓰기)", element: <Compose />, built: true, addr: "03 2절" },
  { path: "docs/:docId", id: "03-04", name: "문서 보기", element: <DocView />, built: true, addr: "03 2절" },
  { path: "settings/folders", id: "03-10", name: "개인문서함", element: <PersonalFolders />, built: true, addr: "03 2절" },
  { path: "settings/forms", id: "02-01", name: "양식관리", element: <FormAdmin />, built: true, addr: "자체" },
  { path: "settings/seals", id: "02-02", name: "직인관리", element: <SealAdmin />, built: true, addr: "자체" },
  { path: "settings/absence", id: "02-06", name: "부재설정", element: <MyAbsence />, built: true, addr: "자체" },
];

/** 로그인 없이도 열리는 주소(껍데기 밖). ERP 결재상신이 새 탭으로 여는 04-03. 로그인 여부는 서버가 판정한다(04 7.4절) */
export const openRoutes: PageRoute[] = [
  { path: "/approval/compose/erp/:draftNo", id: "04-03", name: "연동 작성 화면 열기", element: <ErpOpen />, built: true, addr: "개요 9.3절" },
];

/** 로그인 앞 화면과 `설정` 탭의 공용 화면 틀은 GwApp.tsx가 직접 둔다(01-01, 01-02, `/settings/:programId`). */
