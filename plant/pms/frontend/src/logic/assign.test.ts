import { describe, expect, it } from "vitest";
import { assignDates, barTone, parentIds, pct, visibleRows, type AssignRow } from "./assign";

const r = (id: string, parent: string | null, level: number, extra: Partial<AssignRow> = {}): AssignRow => ({ row_id: id, parent_id: parent, level, kind: "task", name: id, ...extra });
const rows = [r("D:1", null, 0), r("U:1:a", "D:1", 1), r("T:1:a:x", "U:1:a", 2), r("T:1:a:y", "U:1:a", 2), r("U:1:b", "D:1", 1), r("D:2", null, 0)];

describe("배정 트리", () => {
  it("접은 줄의 하위는 모두 가린다", () => {
    expect(visibleRows(rows, new Set()).map((x) => x.row_id)).toHaveLength(6);
    expect(visibleRows(rows, new Set(["U:1:a"])).map((x) => x.row_id)).toEqual(["D:1", "U:1:a", "U:1:b", "D:2"]);
    expect(visibleRows(rows, new Set(["D:1"])).map((x) => x.row_id)).toEqual(["D:1", "D:2"]);
  });
  it("하위가 있는 줄을 알아낸다", () => {
    expect([...parentIds(rows)].sort()).toEqual(["D:1", "U:1:a"]);
  });
});

describe("막대 색과 완료율", () => {
  it("상태 이름으로 색을 정한다", () => {
    expect(barTone("지연")).toBe("late");
    expect(barTone("지연진행")).toBe("late");
    expect(barTone("완료")).toBe("done");
    expect(barTone("시작전")).toBe("wait");
    expect(barTone("진행중")).toBe("run");
    expect(barTone(null)).toBe("run");
  });
  it("완료율은 0~100으로 자른다", () => {
    expect(pct("40.0")).toBe(40);
    expect(pct(140)).toBe(100);
    expect(pct(null)).toBe(0);
    expect(pct("x")).toBe(0);
  });
});

describe("축 날짜", () => {
  it("머리 기간과 막대·구간의 날짜를 모은다", () => {
    const ds = assignDates({ date_from: "2027-01-01", date_to: "2027-01-31" }, [
      r("T", null, 2, { bar: { from: "2026-12-21", to: "2027-02-25", fc_to: "2027-03-01" } }), r("U", null, 1, { bars: [["2027-01-04", "2027-01-17"]] })]);
    expect(ds).toContain("2026-12-21");
    expect(ds).toContain("2027-03-01");
    expect(ds).toContain("2027-01-17");
    expect(ds).toContain("2027-01-01");
  });
});
