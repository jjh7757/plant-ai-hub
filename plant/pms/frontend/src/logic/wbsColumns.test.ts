import { describe, expect, it } from "vitest";
import { assigneeText, toAssignees } from "./assignees";
import { buildColumns, cellText, isEditable } from "./wbsColumns";
import type { Dep, WRow } from "./wbs";

const mk = (key: string, depth: number, v: Record<string, unknown> = {}): WRow => ({ key, isNew: false, depth, v: { in_scope: true, ...v }, dirty: [] });
const rows = [mk("P", 0, { in_scope: false }), mk("S", 1), mk("a", 2, { task_type: "TASK", done_rate: 33.4, assignees: [{ user_seq: 2, user_name: "이", unit_pct: 50 }, { user_seq: 1, user_name: "김", unit_pct: 100, is_main: true }] })];
const deps: Dep[] = [{ pred: "S", succ: "a", dep_type: "FS", lag_days: 2 }];

describe("표의 칸", () => {
  it("ID·선행·담당자·완료율 글자", () => {
    expect(cellText("disp_id", rows[2]!, 2, rows, deps)).toBe("3");
    expect(cellText("pred_text", rows[2]!, 2, rows, deps)).toBe("2+2");
    expect(cellText("assignee_text", rows[2]!, 2, rows, deps)).toBe("김, 이(50%)");
    expect(cellText("done_rate", rows[2]!, 2, rows, deps)).toBe("33%");
    expect(cellText("task_type_cd", rows[2]!, 2, rows, deps)).toBe("TASK");
    expect(cellText("done_rate", rows[1]!, 1, rows, deps)).toBe("");
  });
  it("정의의 보이는 열만 열 설정이 된다", () => {
    const cols = buildColumns([{ name: "task_key", label: "키", type: "text", hidden: true }, { name: "task_name", label: "작업명", type: "text", width: 260 }, { name: "plan_days", label: "기간", type: "int" }]);
    expect(cols.map((c) => [c.name, c.w, c.edit])).toEqual([["task_name", 260, "text"], ["plan_days", 90, "int"]]);
  });
  it("고칠 수 있는 칸: 편집 중, 범위 안, 요약 행의 날짜는 막힘", () => {
    const [name, days, appr] = buildColumns([{ name: "task_name", label: "", type: "text" }, { name: "plan_days", label: "", type: "int" }, { name: "approver_user_seq", label: "", type: "help" }]);
    const o = { editing: true, canApprover: false };
    expect(isEditable(name!, rows[2]!, 2, rows, o)).toBe(true);
    expect(isEditable(name!, rows[2]!, 2, rows, { ...o, editing: false })).toBe(false);
    expect(isEditable(name!, rows[0]!, 0, rows, o)).toBe(false); // PROJECT 행
    expect(isEditable(days!, rows[1]!, 1, rows, o)).toBe(false); // 하위가 있는 요약 행
    expect(isEditable(days!, rows[2]!, 2, rows, o)).toBe(true);
    expect(isEditable(appr!, rows[2]!, 2, rows, o)).toBe(false); // PM만
    expect(isEditable(appr!, rows[2]!, 2, rows, { ...o, canApprover: true })).toBe(true);
    expect(isEditable(name!, mk("x", 2, { in_scope: false }), 2, rows, o)).toBe(false); // 범위 밖
  });
});

describe("담당자", () => {
  it("대표가 없으면 첫 사람이 대표, 단위는 1~100", () => {
    const a = toAssignees([{ user_seq: 1, user_name: "김", unit_pct: 150, is_main: false }, { user_seq: 2, user_name: "이", unit_pct: 0, is_main: false }]);
    expect(a).toEqual([{ user_seq: 1, user_name: "김", unit_pct: 100, is_main: true }, { user_seq: 2, user_name: "이", unit_pct: 100, is_main: false }]);
    expect(assigneeText(undefined)).toBe("");
  });
});
