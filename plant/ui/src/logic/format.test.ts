import { describe, expect, it } from "vitest";
import { canonicalDecimal, formatByType, formatDecimal, monthToYyyymm, parseNumeric, sanitizeTyping, yyyymmToMonth } from "./format";

describe("숫자 형식", () => {
  it("천 단위 쉼표를 문자열로만 계산한다", () => {
    expect(formatDecimal("1234567.5", 5)).toBe("1,234,567.5");
    expect(formatDecimal("-1234", 0)).toBe("-1,234");
    expect(formatDecimal("12345678901234567890.12345", 5)).toBe("12,345,678,901,234,567,890.12345");
  });
  it("자릿수 상한을 넘는 소수는 자르고 rate는 2자리로 채운다", () => {
    expect(formatByType({ type: "price" }, "1.123456")).toBe("1.1234");
    expect(formatByType({ type: "rate" }, "12.5")).toBe("12.50");
    expect(formatByType({ type: "rate" }, "7")).toBe("7.00");
    expect(formatByType({ type: "amount" }, 1500000)).toBe("1,500,000");
  });
  it("빈 값은 빈 글자", () => {
    expect(formatDecimal(null, 2)).toBe("");
    expect(formatByType({ type: "qty" }, undefined)).toBe("");
  });
  it("저장용 문자열로 정리한다", () => {
    expect(canonicalDecimal("007.500")).toBe("7.5");
    expect(canonicalDecimal("-0")).toBe("0");
    expect(canonicalDecimal("1,234.00")).toBe("1234");
    expect(canonicalDecimal(".5")).toBe("0.5");
    expect(canonicalDecimal("-")).toBeNull();
    expect(canonicalDecimal("")).toBeNull();
  });
  it("입력 중 글자를 거른다", () => {
    expect(sanitizeTyping("12a", 2)).toBeNull();
    expect(sanitizeTyping("1.234", 2)).toBe("1.23");
    expect(sanitizeTyping("1.5", 0)).toBeNull();
    expect(sanitizeTyping("1,2", 0)).toBe("12");
    expect(sanitizeTyping("-", 0)).toBe("-");
  });
  it("int·amount는 정수로, 나머지는 문자열로 내보낸다", () => {
    expect(parseNumeric("amount", "1,000")).toBe(1000);
    expect(parseNumeric("qty", "1.50")).toBe("1.5");
    expect(parseNumeric("qty", "")).toBeNull();
  });
  it("연월 변환", () => {
    expect(yyyymmToMonth("202612")).toBe("2026-12");
    expect(monthToYyyymm("2026-12")).toBe("202612");
    expect(yyyymmToMonth(null)).toBe("");
  });
});
