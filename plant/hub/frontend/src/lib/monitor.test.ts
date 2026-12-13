import { describe, expect, it } from "vitest";
import { addSeries, colorsFor, duration, elapsed, splitGaps, stateColor, timeTicks, valueAt, valueTicks } from "./monitor";

const S = "2027-01-17T15:20:00";

describe("모니터링", () => {
  it("모르는 상태를 정상 색으로 그리지 않는다", () => {
    expect(stateColor("수집 안 됨")).not.toBe(stateColor("정상"));
    expect(stateColor("처음 보는 값")).toBe(stateColor("점검 없음"));
  });
  it("지난 시간", () => {
    expect(elapsed("2027-01-18T09:00:00", "2027-01-18T09:42:10")).toBe("42분");
    expect(elapsed("2027-01-18T09:00:00", "2027-01-18T11:05:00")).toBe("2시간 5분");
    expect(elapsed("2027-01-18T10:00:00", "2027-01-18T09:00:00")).toBe("");
    expect(elapsed(null, S)).toBe("");
    expect(duration(74 * 3600)).toBe("3일 2시간");
  });
  it("시간 눈금은 정각에 맞고 겹치지 않는다", () => {
    expect(timeTicks(S, 24 * 3600, 500).map((x) => x.text)).toEqual(["18:00", "21:00", "01-18", "03:00", "06:00", "09:00", "12:00", "15:00"]);
    for (const h of [3, 12, 24, 72, 168, 336]) for (const w of [260, 500, 1200]) {
      const k = timeTicks(S, h * 3600, w);
      expect(k.length).toBeGreaterThan(0);
      if (k[1]) expect(((k[1].t - k[0]!.t) / (h * 3600)) * w).toBeGreaterThanOrEqual(60);
    }
  });
  it("값 눈금은 0에서 시작해 최댓값을 덮는 정수다", () => {
    for (const m of [0, 1, 3, 4, 7, 56, 130, 2020]) {
      const t = valueTicks(m);
      expect(t[0]).toBe(0);
      expect(t[t.length - 1]!).toBeGreaterThanOrEqual(m);
      expect(t.length).toBeLessThanOrEqual(6);
      expect(t.every(Number.isInteger)).toBe(true);
    }
  });
  it("점검을 거른 곳에서 끊는다", () => {
    expect(splitGaps([[0, 1], [300, 2], [1500, 3]], 300)).toEqual([[[0, 1], [300, 2]], [[1500, 3]]]);
    expect(valueAt([[0, 1], [300, 2]], 400, 300)).toEqual([300, 2]);
    expect(valueAt([[0, 1]], 5000, 300)).toBeNull();
  });
  it("두 계열을 시각으로 더한다", () => {
    expect(addSeries([[0, 1], [300, 2]], [[300, 5], [600, 1]])).toEqual([[0, 1], [300, 7], [600, 1]]);
  });
  it("선 색은 겹치지 않는다", () => {
    for (let n = 1; n <= 8; n++) expect(new Set(colorsFor(n)).size).toBe(n);
  });
});
