// 공용 화면 틀의 Jump·액션이 다른 화면을 열 때 주소와 함께 넘기는 값(주소의 쿼리에 싣지 않고 history state로 넘긴다).
import type { OpenRequest } from "@plant/ui";

export interface OpenState {
  programId: string;
  init?: OpenRequest["init"];
  key?: OpenRequest["key"];
  cond?: OpenRequest["cond"];
  nonce: number;
}

/** 02-01·02-02는 전자결재 `환경설정`에서 열고, 나머지 관리 화면은 `설정` 탭에서 연다(개요 2.1절). */
export const APPROVAL_SCREEN_PATH: Record<string, string> = {
  "02-01": "/approval/settings/forms",
  "02-02": "/approval/settings/seals",
};

export const screenPath = (programId: string) => APPROVAL_SCREEN_PATH[programId] ?? `/settings/${encodeURIComponent(programId)}`;

export function readOpenState(state: unknown, programId: string): OpenState | null {
  const s = (state as { open?: OpenState } | null)?.open;
  return s && s.programId === programId ? s : null;
}
