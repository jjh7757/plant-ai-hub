import { describe, expect, it } from "vitest";
import { depLines, depPath, ganttBars } from "./ganttRows";
import { parseDay, type Axis } from "./timeline";
import { type WRow } from "./wbs";

const axis: Axis = { start: parseDay("2027-01-01"), end: parseDay("2027-03-31"), px: 10 };
const mk = (key: string, depth: number, v: Record<string, unknown> = {}): WRow => ({ key, isNew: false, depth, v: { task_key: key, ...v }, dirty: [] });
const rows = [
  mk("P", 0, { plan_from: "2027-01-01", plan_to: "2027-03-01" }),
  mk("S", 1, { plan_from: "2027-01-05", plan_to: "2027-02-10" }),
  mk("a", 2, { plan_from: "2027-01-05", plan_to: "2027-01-14", done_rate: 40, status: "지연", is_critical: true, fc_to: "2027-01-20", assignees: [{ user_seq: 1, user_name: "박서준", is_main: true }] }),
  mk("m", 2, { plan_from: "2027-01-20", plan_to: "2027-01-20", is_milestone: true }),
  mk("n", 2, {}),
];
const idxs = [0, 1, 2, 3, 4];

describe("간트 막대", () => {
  const bars = ganttBars(rows, idxs, axis, true);
  it("PROJECT 행과 날짜 없는 행은 막대가 없다", () => {
    expect(bars[0]!.kind).toBe("none");
    expect(bars[4]!.kind).toBe("none");
  });
  it("요약 행은 summary, 말단은 bar(완료율만큼 채움)", () => {
    expect(bars[1]!.kind).toBe("summary");
    expect(bars[2]).toMatchObject({ kind: "bar", x: 40, w: 100, done: 40, doneW: 40, tone: "late", critical: true, label: "박서준" });
  });
  it("예상완료가 계획완료보다 늦으면 뒤에 예상 막대", () => {
    expect(bars[2]!.fcX).toBe(140);
    expect(bars[2]!.fcW).toBe(60);
    expect(ganttBars(rows, idxs, axis, false)[2]!.critical).toBe(false);
  });
  it("마일스톤은 그날 가운데의 한 점", () => {
    expect(bars[3]).toMatchObject({ kind: "milestone", x: 19 * 10 + 5 });
  });
});

describe("연결선", () => {
  it("선행 끝에서 후속 시작으로, 둘 다 보일 때만", () => {
    const bars = ganttBars(rows, idxs, axis, true);
    const lines = depLines([{ pred: "a", succ: "m", dep_type: "FS", lag_days: 0 }, { pred: "a", succ: "zz", dep_type: "FS", lag_days: 0 }], idxs, rows, bars, 26, true);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatchObject({ x1: 140, y1: 2 * 26 + 13, x2: 190, y2: 3 * 26 + 13, critical: false });
  });
  it("뒤로 가는 선은 돌아서 들어간다", () => {
    const p = depPath({ from: "a", to: "b", critical: false, x1: 100, y1: 13, x2: 50, y2: 39 }, 26);
    expect(p.split("V").length).toBe(3);
  });
});
