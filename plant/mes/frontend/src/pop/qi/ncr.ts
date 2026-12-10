// 확정 응답의 `open_ncr`로 부적합 발행 창(P05-07)을 연다. 창이 등록돼 있지 않으면(부적합 처리 구현 전) 열지 않고 false를 돌려준다 —
// 부르는 쪽이 "부적합 발행 대상 …" 문구를 보인다.
import { getPopDialog } from "../panels";
import type { OpenNcr } from "./inspApi";

export const NCR_DIALOG = "P05-07";

/** P05-07이 등록돼 있고 `open_ncr`가 있으면 열고 true */
export function tryOpenNcr(openDialog: (id: string, ctx?: Record<string, unknown>) => void, ncr: OpenNcr | null | undefined): boolean {
  if (!ncr || !getPopDialog(NCR_DIALOG)) return false;
  openDialog(NCR_DIALOG, ncr as unknown as Record<string, unknown>);
  return true;
}

/** 대상 글 "T-CW-017 R0, T-CW-021 R1" */
export const ncrTargetsText = (ncr: OpenNcr | null | undefined) =>
  (ncr?.targets ?? []).map((t) => `${t.target_no}${t.defect_rev !== null && t.defect_rev !== undefined ? ` R${t.defect_rev}` : ""}`).join(", ");
