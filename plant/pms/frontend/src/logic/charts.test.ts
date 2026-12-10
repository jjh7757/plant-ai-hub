import { describe, expect, it } from "vitest";
import { arcPath, colorOf, donutSlices, linePath, matrixGrid, niceScale, percentText, riskGrade, scurveGeom, stackSegments, stackTotal } from "./charts";

describe("도넛", () => {
  it("합이 0이면 조각이 없다", () => {
    expect(donutSlices([{ key: "a", label: "a", cnt: 0 }])).toEqual([]);
    expect(donutSlices([])).toEqual([]);
  });
  it("조각 각도는 12시부터 시계 방향으로 이어진다", () => {
    const s = donutSlices([{ key: "a", label: "A", cnt: 1 }, { key: "b", label: "B", cnt: 3 }, { key: "c", label: "C", cnt: 0 }]);
    expect(s).toHaveLength(2); // 0건은 뺀다
    expect(s[0]!.a0).toBe(0);
    expect(s[0]!.frac).toBeCloseTo(0.25);
    expect(s[1]!.a0).toBeCloseTo(s[0]!.a1);
    expect(s[1]!.a1).toBeCloseTo(Math.PI * 2);
  });
  it("음수·NaN 건수는 0으로 본다", () => {
    const s = donutSlices([{ key: "a", label: "A", cnt: -3 }, { key: "b", label: "B", cnt: NaN }, { key: "c", label: "C", cnt: 2 }]);
    expect(s.map((x) => x.key)).toEqual(["c"]);
  });
  it("경로: 반원은 큰 호 표시 0, 4분의 3은 1, 한 바퀴는 닫힌 두 고리", () => {
    expect(arcPath(50, 50, 20, 40, 0, Math.PI)).toContain("A 40 40 0 0 1");
    expect(arcPath(50, 50, 20, 40, 0, Math.PI * 1.5)).toContain("A 40 40 0 1 1");
    const full = arcPath(50, 50, 20, 40, 0, Math.PI * 2);
    expect(full.match(/M /g)).toHaveLength(2);
    expect(full).toContain("Z");
  });
  it("12시에서 시작하는 첫 점은 (cx, cy-r)", () => {
    expect(arcPath(50, 50, 20, 40, 0, 1).startsWith("M 50 10 ")).toBe(true);
  });
  it("백분율 글자", () => { expect(percentText(0.3333)).toBe("33.3%"); expect(percentText(1)).toBe("100%"); });
  it("색: 상태 키는 정해진 색, 그 밖은 돌려 쓴다", () => {
    expect(colorOf("delay", 0)).toBe("#c0392b");
    expect(colorOf("zzz", 0)).toBe(colorOf("yyy", 8));
  });
});

describe("막대 눈금", () => {
  it("최대값을 덮는 1·2·5 눈금", () => {
    expect(niceScale(7).ticks).toEqual([0, 2, 4, 6, 8]);
    expect(niceScale(23).max).toBeGreaterThanOrEqual(23);
    expect(niceScale(100).ticks).toEqual([0, 50, 100]);
  });
  it("0·음수·NaN이면 0~4", () => {
    expect(niceScale(0).ticks).toEqual([0, 1, 2, 3, 4]);
    expect(niceScale(-5).max).toBe(4);
    expect(niceScale(NaN).max).toBe(4);
  });
  it("작은 소수도 눈금이 생긴다", () => { const s = niceScale(0.3); expect(s.max).toBeGreaterThanOrEqual(0.3); expect(s.ticks.length).toBeGreaterThan(2); });
  it("누적 구간", () => {
    expect(stackSegments([2, null, 3, -1])).toEqual([
      { series: 0, from: 0, to: 2 }, { series: 1, from: 2, to: 2 }, { series: 2, from: 2, to: 5 }, { series: 3, from: 5, to: 5 }]);
    expect(stackTotal([2, null, 3])).toBe(5);
  });
  it("선: null에서 끊긴다", () => {
    expect(linePath([{ x: 0, y: 1 }, { x: 1, y: null }, { x: 2, y: 3 }, { x: 3, y: 4 }])).toBe("M 0 1 M 2 3 L 3 4");
    expect(linePath([])).toBe("");
  });
});

describe("S-Curve 좌표", () => {
  const box = { w: 400, h: 200, l: 40, r: 10, t: 10, b: 30 };
  const pts = [
    { date: "2027-01-04", plan: 0, actual: 0, forecast: null },
    { date: "2027-02-01", plan: 50, actual: 40, forecast: null },
    { date: "2027-03-01", plan: 100, actual: null, forecast: 80 },
  ];
  it("점이 없으면 null", () => { expect(scurveGeom([], box)).toBeNull(); });
  it("가로는 첫 점~끝 점, 세로는 0~100%", () => {
    const g = scurveGeom(pts, box)!;
    expect(g.xOf("2027-01-04")).toBe(40);
    expect(g.xOf("2027-03-01")).toBe(390);
    expect(g.yOf(0)).toBe(170);
    expect(g.yOf(100)).toBe(10);
    expect(g.yOf(150)).toBe(10); // 범위 밖은 잘라 낸다
  });
  it("실적선은 값이 없는 끝점에서 끊기고 예상선은 없는 앞점을 건너뛴다", () => {
    const g = scurveGeom(pts, box)!;
    expect(g.paths.actual.match(/M/g)).toHaveLength(1);
    expect(g.paths.actual).not.toContain("390");
    expect(g.paths.forecast).toMatch(/^M 390/);
  });
  it("오늘 선: 축 안이면 좌표, 오늘이 끝 점 뒤면 축을 넓힌다, 없으면 null", () => {
    expect(scurveGeom(pts, box, "2027-02-01")!.todayX).toBeCloseTo(40 + (28 / 56) * 350);
    expect(scurveGeom(pts, box)!.todayX).toBeNull();
    const g = scurveGeom(pts, box, "2027-04-01")!;
    expect(g.todayX).toBe(390);
    expect(g.xOf("2027-03-01")).toBeLessThan(390);
  });
  it("날짜 순으로 정렬하고 날짜가 아닌 점은 버린다", () => {
    const g = scurveGeom([pts[2]!, { date: "x", plan: 1, actual: 1, forecast: 1 }, pts[0]!], box)!;
    expect(g.dots.map((d) => d.date)).toEqual(["2027-01-04", "2027-03-01"]);
  });
  it("100%를 넘는 값이 있으면 세로축을 늘린다", () => {
    const g = scurveGeom([{ date: "2027-01-01", plan: 120, actual: null, forecast: null }, { date: "2027-01-08", plan: 0, actual: null, forecast: null }], box)!;
    expect(g.yOf(120)).toBe(10);
  });
  it("가로 눈금은 달 첫날", () => {
    const g = scurveGeom(pts, box)!;
    expect(g.xTicks.map((t) => t.label)).toEqual(["27-02", "27-03"]);
  });
  it("점이 하나뿐이어도 0으로 나누지 않는다", () => {
    const g = scurveGeom([pts[0]!], box)!;
    expect(Number.isFinite(g.xOf("2027-01-04"))).toBe(true);
  });
});

describe("리스크 매트릭스", () => {
  it("등급: 1~2 낮음, 3~4 중간, 6~9 높음", () => {
    expect([1, 2, 3, 4, 6, 9].map(riskGrade)).toEqual(["낮음", "낮음", "중간", "중간", "높음", "높음"]);
  });
  it("3x3 격자는 위가 발생가능성 3, 왼쪽이 영향 1이고 빠진 칸은 0", () => {
    const g = matrixGrid([{ prob: 3, impact: 3, count: 2 }, { prob: 1, impact: 2, count: 1 }, { prob: 9, impact: 1, count: 5 }]);
    expect(g).toHaveLength(3);
    expect(g[0]![2]).toMatchObject({ prob: 3, impact: 3, count: 2, score: 9, grade: "높음" });
    expect(g[2]![1]).toMatchObject({ prob: 1, impact: 2, count: 1, score: 2, grade: "낮음" });
    expect(g[1]![1]!.count).toBe(0);
    expect(g.flat().reduce((a, c) => a + c.count, 0)).toBe(3); // 범위 밖 칸(9)은 버린다
  });
  it("자료가 없어도 아홉 칸", () => { expect(matrixGrid([]).flat()).toHaveLength(9); });
});

import { spanPercent } from "./charts";
describe("기간 막대 위치", () => {
  it("축 안의 구간은 퍼센트로", () => {
    const p = spanPercent("2027-01-01", "2027-01-10", "2027-01-01", "2027-01-20")!;
    expect(p.left).toBe(0);
    expect(p.width).toBe(50);
  });
  it("축 밖은 잘라 내고 전부 밖이면 null", () => {
    expect(spanPercent("2026-12-01", "2027-01-05", "2027-01-01", "2027-01-10")).toEqual({ left: 0, width: 50 });
    expect(spanPercent("2027-02-01", "2027-02-05", "2027-01-01", "2027-01-10")).toBeNull();
    expect(spanPercent("2026-12-01", "2026-12-05", "2027-01-01", "2027-01-10")).toBeNull();
  });
  it("거꾸로 준 구간·하루짜리·거꾸로 된 축", () => {
    expect(spanPercent("2027-01-05", "2027-01-01", "2027-01-01", "2027-01-10")!.width).toBe(50);
    expect(spanPercent("2027-01-05", "2027-01-05", "2027-01-01", "2027-01-10")!.width).toBe(10);
    expect(spanPercent("2027-01-05", "2027-01-05", "2027-01-10", "2027-01-01")).toBeNull();
  });
});
