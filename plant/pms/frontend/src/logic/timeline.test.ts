import { describe, expect, it } from "vitest";
import { addDays, axisFor, barRect, fmtDay, headerRows, parseDay, segments, xOfDate } from "./timeline";

describe("날짜 계산", () => {
  it("일 번호와 날짜 글이 서로 돌아온다", () => {
    expect(fmtDay(parseDay("2027-03-15"))).toBe("2027-03-15");
    expect(parseDay("1970-01-02")).toBe(1);
    expect(addDays("2027-02-27", 2)).toBe("2027-03-01");
    expect(parseDay("2027-01-10T09:00:00")).toBe(parseDay("2027-01-10"));
  });
});

describe("축과 막대", () => {
  const a = axisFor(["2027-01-04", "2027-01-20", null], "일", "2027-01-10", 0);
  it("날짜 목록을 덮고 날짜가 없으면 오늘 앞뒤", () => {
    expect(fmtDay(a.start)).toBe("2027-01-04");
    expect(fmtDay(a.end)).toBe("2027-01-20");
    const e = axisFor([], "일", "2027-01-10");
    expect(e.end - e.start).toBeGreaterThan(50);
  });
  it("x좌표는 시작일로부터 일수 × px", () => {
    expect(xOfDate(a, "2027-01-04")).toBe(0);
    expect(xOfDate(a, "2027-01-06")).toBe(2 * a.px);
  });
  it("막대는 완료일까지 칠하고 축 밖은 자른다", () => {
    expect(barRect(a, "2027-01-04", "2027-01-04")).toEqual({ x: 0, w: a.px });
    expect(barRect(a, "2027-01-05", "2027-01-07")).toEqual({ x: a.px, w: 3 * a.px });
    expect(barRect(a, "2026-12-01", "2027-01-05")).toEqual({ x: 0, w: 2 * a.px });
    expect(barRect(a, "2027-02-01", "2027-02-05")).toBeNull();
    expect(barRect(a, "2027-01-07", "2027-01-05")).toEqual({ x: a.px, w: 3 * a.px }); // 거꾸로 와도 뒤집는다
  });
  it("너무 좁은 막대도 3px은 보인다", () => {
    const y = axisFor(["2027-01-01", "2030-01-01"], "년", "2027-01-01", 0);
    expect(barRect(y, "2027-01-01", "2027-01-01")!.w).toBe(3);
  });
});

describe("눈금 칸", () => {
  const a = { start: parseDay("2027-01-28"), end: parseDay("2027-03-03"), px: 10 };
  it("월 칸은 월 경계에서 나뉘고 끝 칸은 축에 맞춰 잘린다", () => {
    const m = segments(a, "month");
    expect(m.map((s) => s.label)).toEqual(["1월", "2월", "3월"]);
    expect(fmtDay(m[0]!.to)).toBe("2027-02-01");
    expect(fmtDay(m[2]!.to)).toBe("2027-03-04"); // 배타 끝
  });
  it("주 칸은 월요일 시작", () => {
    const w = segments({ start: parseDay("2027-01-06"), end: parseDay("2027-01-20"), px: 10 }, "week");
    expect(w[0]!.label).toBe("01-04"); // 첫 칸은 월요일(01-04)부터 시작하지만 축에 맞춰 잘린다
    expect(w[1]!.label).toBe("01-11"); // 2027-01-11은 월요일
    expect(w[2]!.label).toBe("01-18");
  });
  it("눈금 머리: 일은 월/일, 분기는 년/분기", () => {
    const h = headerRows(a, "일");
    expect(h.top.map((s) => s.label)).toEqual(["2027-01", "2027-02", "2027-03"]);
    expect(h.bottom).toHaveLength(a.end - a.start + 1);
    const q = headerRows({ start: parseDay("2026-11-01"), end: parseDay("2027-05-01"), px: 1 }, "분기");
    expect(q.top.map((s) => s.label)).toEqual(["2026", "2027"]);
    expect(q.bottom.map((s) => s.label)).toEqual(["4분기", "1분기", "2분기"]);
    expect(headerRows(a, "년").top).toEqual([]);
  });
});
