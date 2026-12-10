import { describe, expect, it } from "vitest";
import { groupByUnit, isLate, NO_BADGE, pressBadge, timelineDates, toneColor, type TlRow } from "./delivery";

const rows: TlRow[] = [
  { unit_seq: 1, row_kind: "bar", plan_from: "2027-03-01", plan_to: "2027-03-10", fc_from: "2027-03-05", fc_to: "2027-03-20", task_seq: 7 },
  { unit_seq: 1, row_kind: "due", at: "2027-03-15" },
  { unit_seq: 1, row_kind: "orig_due", at: "2027-03-01" },
  { unit_seq: 1, row_kind: "forecast", at: "2027-03-20", tone: "red" },
  { unit_seq: 1, row_kind: "gate", at: "2027-03-12", label: "GR4" },
  { unit_seq: 1, row_kind: "gate", at: "2027-03-30", label: "GR5" },
  { unit_seq: 2, row_kind: "deliv", at: "2027-02-01" },
  { unit_seq: 2, row_kind: "weird" },
];

describe("납기 타임라인 묶기", () => {
  it("호기별로 종류를 나눈다", () => {
    const g = groupByUnit(rows);
    expect([...g.keys()]).toEqual([1, 2]);
    expect(g.get(1)!.bars).toHaveLength(1);
    expect(g.get(1)!.due?.at).toBe("2027-03-15");
    expect(g.get(1)!.origDue?.at).toBe("2027-03-01");
    expect(g.get(1)!.forecast?.tone).toBe("red");
    expect(g.get(1)!.gates.map((x) => x.label)).toEqual(["GR4", "GR5"]);
    expect(g.get(2)!.deliv?.at).toBe("2027-02-01");
    expect(g.get(2)!.bars).toEqual([]); // 모르는 종류는 버린다
  });
  it("자료가 없으면 빈 묶음", () => { expect(groupByUnit([]).size).toBe(0); });
  it("축에 쓸 날짜: 표식·막대·표의 날짜만, 날짜가 아닌 값은 뺀다", () => {
    const d = timelineDates(rows, [{ deliv_plan_date: "2027-04-01", fc_ship_date: null }, { deliv_plan_date: "x" }]);
    expect(d).toContain("2027-04-01");
    expect(d).toContain("2027-03-20");
    expect(d.every((x) => /^\d{4}-\d{2}-\d{2}/.test(x))).toBe(true);
    expect(timelineDates([], [])).toEqual([]);
  });
  it("색과 지연 판정", () => {
    expect(toneColor("red")).toBe("#c0392b");
    expect(toneColor("zzz")).toBe(toneColor("gray"));
    expect(toneColor(null)).toBe(toneColor("gray"));
    expect(isLate(-3)).toBe(true);
    expect(isLate(0)).toBe(false);
    expect(isLate(null)).toBe(false);
  });
});

describe("배지", () => {
  const badges = [{ id: "risk", label: "위험", cond: { judge_cd: "5008003", card: "" } }, { id: "month", label: "이번 달", cond: { card: "month", only_open: true } }];
  it("누르면 덮고 다시 누르면 돌아간다", () => {
    const a = pressBadge({ only_open: false, q: "x" }, badges, "month", NO_BADGE);
    expect(a.cond).toEqual({ only_open: true, q: "x", card: "month" });
    const b = pressBadge(a.cond, badges, "month", a.state);
    expect(b.cond).toEqual({ only_open: false, q: "x" });
    expect(b.state).toEqual(NO_BADGE);
  });
  it("다른 배지로 바꾸면 먼저 푼다", () => {
    const a = pressBadge({ only_open: false }, badges, "month", NO_BADGE);
    const b = pressBadge(a.cond, badges, "risk", a.state);
    expect(b.cond).toEqual({ only_open: false, judge_cd: "5008003", card: "" });
    expect(b.state.id).toBe("risk");
  });
  it("없는 배지는 그대로", () => {
    const a = pressBadge({ k: 1 }, badges, "nope", NO_BADGE);
    expect(a.cond).toEqual({ k: 1 });
    expect(a.state).toBe(NO_BADGE);
  });
});
