// 그룹웨어 API 도우미. 주소와 응답 모양은 `백엔드-약속.md`에 있다.
import type { MenuNode, ProcMenu } from "@plant/ui";

/** 화면용 API 루트(01 9.5절). `setApiBase`로 공용 틀의 클라이언트에 알려 준다. */
export const API_BASE = "/api/v1/gw";

export const SYSTEM_NAME = "그룹웨어 결재"; // 회사 이름이 정해지기 전의 가칭. 로그인 화면은 `auth/brand`의 회사 표시 이름을 우선한다.

export interface SyMenuResp { menu: MenuNode[]; proc_menus?: ProcMenu[] }

/** 03 2.1절의 함 코드 열한 개. 결재함 주소 `/approval/box/{함}`의 값이다. */
export type BoxCode =
  | "결재할문서" | "임시저장" | "회수"
  | "진행상신" | "진행승인" | "진행참조열람"
  | "완료상신" | "완료승인" | "완료수신" | "완료반려" | "완료참조열람";

export interface BoxFolder { folder_seq: number; name: string; box: "진행상신" | "완료상신"; count?: number }
export interface BoxCountsResp { counts: Partial<Record<BoxCode, number>>; folders?: BoxFolder[] }

/** 메뉴 트리의 화면 노드를 모두 모은다. */
export function leavesOf(nodes: MenuNode[], out: MenuNode[] = []): MenuNode[] {
  for (const n of nodes) {
    if (n.program_id) out.push(n);
    if (n.children) leavesOf(n.children, out);
  }
  return out;
}

/** 전자결재 `환경설정`에 보이는 02의 화면. `설정` 탭에서는 뺀다(개요 2.1절). */
export const APPROVAL_SETTING_IDS = ["02-01", "02-02"];

/** `설정` 탭에 보일 화면(읽을 수 있는 것만). 하나도 없으면 탭을 숨긴다(01 8.1절). */
export const settingsLeaves = (menu: MenuNode[]) =>
  leavesOf(menu).filter((n) => n.can_read !== false && !APPROVAL_SETTING_IDS.includes(n.program_id!));
