// 엑셀 내려받기 409 `reason_required`(PMS 01 7.4절): 대외비 이상 행이 들어 있어 사유를 받고 다시 불러야 한다.
import type { Json } from "../api/types";

export interface SecretProject { pjt_seq?: number; pjt_no?: string; pjt_name?: string; grade?: string; allowed?: boolean; rows?: number }
export interface ReasonRequired {
  message: string;
  rowCount: number;
  excludedRows: number;
  minReason: number;
  projects: SecretProject[];
}

/** 오류 본문이 사유 요구면 화면이 읽을 값으로 바꾸고, 아니면 null. */
export function parseReasonRequired(code: string, status: number, body: Json): ReasonRequired | null {
  if (status !== 409 || code !== "reason_required") return null;
  const num = (v: unknown, d = 0) => (typeof v === "number" && Number.isFinite(v) ? v : d);
  return {
    message: typeof body.message === "string" ? body.message : "대외비 이상 자료가 들어 있습니다. 내려받는 사유를 적어 주세요.",
    rowCount: num(body.row_count),
    excludedRows: num(body.excluded_rows),
    minReason: num(body.min_reason),
    projects: Array.isArray(body.secret_projects) ? (body.secret_projects as SecretProject[]) : [],
  };
}

/** 사유가 최소 글자 수를 채웠는가(앞뒤 공백은 세지 않는다). 오류 문구 또는 null. */
export function reasonProblem(reason: string, minReason: number): string | null {
  const n = reason.trim().length;
  if (n === 0) return "사유를 적어 주세요.";
  if (n < minReason) return `사유는 ${minReason}글자 이상 적어 주세요. (지금 ${n}글자)`;
  return null;
}
