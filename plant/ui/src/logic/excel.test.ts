import { describe, expect, it } from "vitest";
import { parseReasonRequired, reasonProblem } from "./excel";

describe("엑셀 사유 확인", () => {
  const body = { code: "reason_required", message: "사유가 필요합니다.", row_count: 12, excluded_rows: 2, min_reason: 10,
    secret_projects: [{ pjt_seq: 1, pjt_no: "P-1", pjt_name: "가", grade: "대외비", allowed: true, rows: 7 }] };
  it("409 reason_required만 읽는다", () => {
    const r = parseReasonRequired("reason_required", 409, body);
    expect(r).toMatchObject({ rowCount: 12, excludedRows: 2, minReason: 10, message: "사유가 필요합니다." });
    expect(r?.projects).toHaveLength(1);
    expect(parseReasonRequired("conflict", 409, body)).toBeNull();
    expect(parseReasonRequired("forbidden", 403, body)).toBeNull();
    expect(parseReasonRequired("reason_required", 403, body)).toBeNull();
  });
  it("본문 항목이 빠져도 깨지지 않는다", () => {
    const r = parseReasonRequired("reason_required", 409, {});
    expect(r).toMatchObject({ rowCount: 0, excludedRows: 0, minReason: 0, projects: [] });
  });
  it("사유 글자 수 검사", () => {
    expect(reasonProblem("   ", 0)).toBe("사유를 적어 주세요.");
    expect(reasonProblem("짧음", 10)).toContain("10글자");
    expect(reasonProblem(" 충분히 길게 적은 사유입니다 ", 10)).toBeNull();
    expect(reasonProblem("a", 0)).toBeNull();
  });
});
