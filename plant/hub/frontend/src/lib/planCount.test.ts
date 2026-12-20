import { describe, expect, it } from "vitest";
import { planCount } from "./planCount";

describe("조치 계획 숫자", () => {
  it("바로 실행할 조치와 직접 할 일을 더한다", () => {
    expect(planCount(2, 3)).toBe(5);
    expect(planCount(0, 1)).toBe(1);
    expect(planCount(2, 0)).toBe(2);
  });
  it("둘 다 없으면 0이다", () => {
    expect(planCount(0, 0)).toBe(0);
  });
});
