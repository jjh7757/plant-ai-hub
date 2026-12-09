import { describe, expect, it } from "vitest";
import {
  addAfter, autoSchedule, blankRow, buildSaveInput, editDates, fromServerDeps, fromServerRows, hasChildren, indent, isDirty, mapSaveErrors,
  moveSibling, outdent, parentIndex, parentKeyOf, parsePredText, patchRow, predText, removeSubtree, replaceDeps, rollUp, subtreeEnd, visibleIndexes, type Dep, type WRow,
} from "./wbs";

const mk = (key: string, depth: number, extra: Record<string, unknown> = {}): WRow => ({ key, isNew: false, depth, v: { task_key: key, task_name: key, ...extra }, dirty: [] });
// 0 PROJECT / 1 S1 / 2 A / 3 A1 / 4 A2 / 5 B / 6 S2 / 7 C
const rows = (): WRow[] => [mk("P", 0), mk("S1", 1, { task_type: "STAGE" }), mk("A", 2), mk("A1", 3), mk("A2", 3), mk("B", 2), mk("S2", 1, { task_type: "STAGE" }), mk("C", 2)];
const keys = (r: WRow[]) => r.map((x) => `${x.key}${x.depth}`).join(" ");

describe("트리", () => {
  it("상위·하위·끝 index", () => {
    const r = rows();
    expect(parentIndex(r, 3)).toBe(2);
    expect(parentIndex(r, 2)).toBe(1);
    expect(parentIndex(r, 1)).toBe(0);
    expect(parentIndex(r, 0)).toBe(-1);
    expect(hasChildren(r, 2)).toBe(true);
    expect(hasChildren(r, 3)).toBe(false);
    expect(subtreeEnd(r, 1)).toBe(6);
    expect(parentKeyOf(r, 1)).toBeNull(); // STAGE는 PROJECT 바로 아래: 상위 null
    expect(parentKeyOf(r, 2)).toBe("S1");
  });
  it("접힘과 레벨별 보기", () => {
    const r = rows();
    expect(visibleIndexes(r, new Set(), null)).toHaveLength(8);
    expect(visibleIndexes(r, new Set(["A"]), null)).toEqual([0, 1, 2, 5, 6, 7]);
    expect(visibleIndexes(r, new Set(["S1"]), null)).toEqual([0, 1, 6, 7]);
    expect(visibleIndexes(r, new Set(), 1)).toEqual([0, 1, 6]);
    expect(visibleIndexes(r, new Set(["S2"]), 2)).toEqual([0, 1, 2, 5, 6]);
  });
});

describe("선행 글", () => {
  const r = rows();
  const deps: Dep[] = [{ pred: "A1", succ: "A2", dep_type: "FS", lag_days: 3 }, { pred: "S1", succ: "A2", dep_type: "FS", lag_days: 0 }, { pred: "B", succ: "C", dep_type: "FS", lag_days: -2 }];
  it("deps → 글: ID 순서, 지연은 +·-", () => {
    expect(predText(r, deps, "A2")).toBe("2, 4+3");
    expect(predText(r, deps, "C")).toBe("6-2");
    expect(predText(r, deps, "A")).toBe("");
  });
  it("글 → deps", () => {
    const p = parsePredText("4+3, 2", r, "A2");
    expect(p).toEqual({ ok: true, preds: [{ pred: "A1", lag: 3 }, { pred: "S1", lag: 0 }] });
    expect(parsePredText("", r, "A2")).toEqual({ ok: true, preds: [] });
    expect(parsePredText("6 - 2", r, "C")).toEqual({ ok: true, preds: [{ pred: "B", lag: -2 }] });
    expect(parsePredText("4FS+1", r, "A2")).toEqual({ ok: true, preds: [{ pred: "A1", lag: 1 }] });
  });
  it("틀린 글은 이유와 함께 거절한다", () => {
    expect(parsePredText("99", r, "A2")).toMatchObject({ ok: false, error: expect.stringContaining("없습니다") });
    expect(parsePredText("5", r, "A2")).toEqual({ ok: false, error: "자기 자신을 선행으로 둘 수 없습니다." });
  });
  it("SS 같은 관계와 이상한 글, 중복", () => {
    expect(parsePredText("4SS+1", r, "A2")).toMatchObject({ ok: false, error: expect.stringContaining("FS") });
    expect(parsePredText("abc", r, "A2")).toMatchObject({ ok: false });
    expect(parsePredText("4, 4", r, "A2")).toMatchObject({ ok: false, error: expect.stringContaining("두 번") });
  });
  it("선행 바꾸기·지운 행의 선행 정리", () => {
    expect(replaceDeps(deps, "A2", [{ pred: "B", lag: 1 }]).filter((d) => d.succ === "A2")).toEqual([{ pred: "B", succ: "A2", dep_type: "FS", lag_days: 1 }]);
    expect(fromServerDeps([{ pred: "x", succ: "y", dep_type: "", lag_days: null }])).toEqual([{ pred: "x", succ: "y", dep_type: "FS", lag_days: 0 }]);
  });
  it("행이 끼어들어도 선행 글은 key로 이어져 ID만 바뀐다", () => {
    const moved = moveSibling(r, "B", -1).rows; // B가 A 앞으로 오면 A1은 4 → 5
    expect(predText(moved, deps, "A2")).toBe("2, 5+3");
  });
});

describe("날짜 규칙 (02 5.3 편집 규칙 4)", () => {
  const v = { plan_from: "2027-01-04", plan_to: "2027-01-10", plan_days: 7, is_milestone: false };
  it("기간을 고치면 계획완료가 움직인다", () => {
    expect(editDates(v, "plan_days", 3).patch).toMatchObject({ plan_to: "2027-01-06", plan_days: 3 });
  });
  it("계획완료를 고치면 기간이 바뀐다", () => {
    expect(editDates(v, "plan_to", "2027-01-20").patch).toMatchObject({ plan_days: 17 });
  });
  it("계획시작을 고치면 기간을 두고 계획완료가 움직인다", () => {
    expect(editDates(v, "plan_from", "2027-02-01").patch).toMatchObject({ plan_from: "2027-02-01", plan_to: "2027-02-07", plan_days: 7 });
  });
  it("완료가 시작보다 빠르거나 기간이 틀리면 거절", () => {
    expect(editDates(v, "plan_to", "2027-01-01").error).toContain("빠릅니다");
    expect(editDates(v, "plan_days", -1).error).toBeTruthy();
    expect(editDates(v, "plan_days", 0).error).toContain("1일");
    expect(editDates(v, "plan_days", 1.5).error).toBeTruthy();
  });
  it("마일스톤은 기간 0, 시작 = 완료", () => {
    expect(editDates(v, "is_milestone", true).patch).toMatchObject({ plan_days: 0, plan_to: "2027-01-04", is_milestone: true });
    const ms = { plan_from: "2027-01-04", plan_to: "2027-01-04", plan_days: 0, is_milestone: true };
    expect(editDates(ms, "plan_from", "2027-01-09").patch).toMatchObject({ plan_from: "2027-01-09", plan_to: "2027-01-09", plan_days: 0 });
    expect(editDates(ms, "is_milestone", false).patch).toMatchObject({ plan_days: 1, is_milestone: false });
  });
  it("날짜를 비우면 그 칸만 비운다", () => {
    expect(editDates(v, "plan_to", "").patch).toEqual({ plan_to: null });
  });
  it("요약 행은 하위의 가장 이른 시작·늦은 완료", () => {
    const r = [mk("P", 0), mk("S", 1, { plan_from: "2027-01-01", plan_to: "2027-01-02" }), mk("a", 2, { plan_from: "2027-01-05", plan_to: "2027-01-09" }), mk("b", 2, { plan_from: "2027-01-03", plan_to: "2027-01-20" })];
    const out = rollUp(r);
    expect(out[1]!.v).toMatchObject({ plan_from: "2027-01-03", plan_to: "2027-01-20", plan_days: 18 });
    expect(r[1]!.v.plan_from).toBe("2027-01-01"); // 원본은 그대로
  });
  it("자동일정: 선행 완료 + 1 + 지연보다 이르면 뒤로 밀고 기간은 그대로", () => {
    const r = [mk("P", 0), mk("S", 1), mk("a", 2, { plan_from: "2027-01-05", plan_to: "2027-01-09", plan_days: 5 }), mk("b", 2, { plan_from: "2027-01-06", plan_to: "2027-01-08", plan_days: 3 }), mk("c", 2, { plan_from: "2027-01-01", plan_to: "2027-01-01", plan_days: 1 })];
    const deps: Dep[] = [{ pred: "a", succ: "b", dep_type: "FS", lag_days: 2 }, { pred: "b", succ: "c", dep_type: "FS", lag_days: 0 }];
    const out = autoSchedule(r, deps);
    expect(out.rows[3]!.v).toMatchObject({ plan_from: "2027-01-12", plan_to: "2027-01-14" });
    expect(out.rows[4]!.v).toMatchObject({ plan_from: "2027-01-15", plan_to: "2027-01-15" }); // 연쇄
    expect(new Set(out.moved)).toEqual(new Set(["b", "c"]));
    expect(out.rows[3]!.dirty).toContain("plan_from");
  });
  it("자동일정은 순환이어도 끝난다", () => {
    const r = [mk("P", 0), mk("a", 1, { plan_from: "2027-01-05", plan_to: "2027-01-06", plan_days: 2 }), mk("b", 1, { plan_from: "2027-01-05", plan_to: "2027-01-06", plan_days: 2 })];
    expect(() => autoSchedule(r, [{ pred: "a", succ: "b", dep_type: "FS", lag_days: 0 }, { pred: "b", succ: "a", dep_type: "FS", lag_days: 0 }])).not.toThrow();
  });
});

describe("행 만들기·이동", () => {
  it("추가: 고른 행의 하위 다음에 같은 수준", () => {
    const a = addAfter(rows(), "A", (d) => blankRow(d, "t", "TASK"));
    expect(a.rows.map((x) => x.key).slice(0, 7)).toEqual(["P", "S1", "A", "A1", "A2", "new:" + a.key.split(":")[1], "B"]);
    expect(a.rows[5]!.depth).toBe(2);
  });
  it("PROJECT 행을 고르고 추가하면 맨 아래 STAGE 수준", () => {
    const a = addAfter(rows(), "P", (d) => blankRow(d, "s", "STAGE"));
    expect(a.rows.at(-1)!.depth).toBe(1);
  });
  it("내리기: 위 형제의 하위로, 하위도 함께", () => {
    expect(keys(indent(rows(), "B").rows)).toBe("P0 S11 A2 A13 A23 B3 S21 C2");
    expect(keys(indent(rows(), "A").rows)).toBe("P0 S11 A2 A13 A23 B2 S21 C2".replace("A2 A13 A23", "A2 A13 A23")); // A는 위에 형제가 없다
  });
  it("내리기가 안 되는 경우", () => {
    expect(indent(rows(), "A").error).toContain("같은 수준");
    expect(indent(rows(), "S2").error).toContain("STAGE");
    expect(indent(rows(), "P").error).toBeTruthy();
  });
  it("깊이 한도(6단)", () => {
    const deep = [mk("P", 0), mk("S", 1), mk("a", 2), mk("b", 3), mk("c", 4), mk("d", 5), mk("e", 6), mk("f", 6)];
    expect(indent(deep, "f").error).toContain("6단");
  });
  it("올리기: 뒤따르던 형제는 이 행의 하위가 된다", () => {
    expect(keys(outdent(rows(), "A1").rows)).toBe("P0 S11 A2 A12 A23 B2 S21 C2");
    expect(outdent(rows(), "A").error).toBeTruthy(); // STAGE 바로 아래 행은 STAGE가 될 수 없다
  });
  it("같은 수준 안에서 위·아래로", () => {
    expect(keys(moveSibling(rows(), "B", -1).rows)).toBe("P0 S11 B2 A2 A13 A23 S21 C2");
    expect(keys(moveSibling(rows(), "A", 1).rows)).toBe("P0 S11 B2 A2 A13 A23 S21 C2");
    expect(keys(moveSibling(rows(), "S2", -1).rows)).toBe("P0 S21 C2 S11 A2 A13 A23 B2");
    expect(moveSibling(rows(), "A", -1).error).toBeTruthy();
    expect(moveSibling(rows(), "C", 1).error).toBeTruthy();
  });
  it("지우기: 하위까지, 지운 key 목록", () => {
    const r = removeSubtree(rows(), "A");
    expect(keys(r.rows)).toBe("P0 S11 B2 S21 C2");
    expect(r.removed).toEqual(["A", "A1", "A2"]);
    expect(removeSubtree(rows(), "P").removed).toEqual([]);
  });
});

describe("고친 칸과 저장 입력", () => {
  const origRows = fromServerRows([
    { task_key: "P", depth: 0, task_name: "프로젝트" }, { task_key: "S1", depth: 1, task_name: "설계", task_type_cd: "2004001", plan_from: "2027-01-01", plan_to: "2027-01-31", plan_days: 31 },
    { task_key: "A", depth: 2, task_name: "도면", plan_from: "2027-01-01", plan_to: "2027-01-10", plan_days: 10, is_milestone: false },
  ]);
  const orig = new Map(origRows.map((r) => [r.key, r.v]));
  it("원래 값으로 돌리면 고친 칸에서 빠진다", () => {
    let r = patchRow(origRows, "A", { task_name: "도면2" }, orig);
    expect(r[2]!.dirty).toEqual(["task_name"]);
    r = patchRow(r, "A", { task_name: "도면" }, orig);
    expect(r[2]!.dirty).toEqual([]);
  });
  it("dirty 판정: 고침·순서·선행", () => {
    expect(isDirty(origRows, [], origRows, [])).toBe(false);
    expect(isDirty(patchRow(origRows, "A", { task_name: "x" }, orig), [], origRows, [])).toBe(true);
    expect(isDirty(indent([...origRows, mk("B", 2)], "B").rows.slice(0, 3), [], origRows, [])).toBe(false);
    expect(isDirty(origRows, [{ pred: "S1", succ: "A", dep_type: "FS", lag_days: 0 }], origRows, [])).toBe(true);
    expect(isDirty(origRows.slice(0, 2), [], origRows, [])).toBe(true);
  });
  it("있는 행은 고친 칸만, 새 행은 전부, PROJECT 행은 뺀다", () => {
    let r = patchRow(origRows, "A", { task_name: "도면2" }, orig);
    const added = addAfter(r, "A", (d) => blankRow(d, "2004003", "TASK"));
    r = patchRow(added.rows, added.key, { task_name: "새 작업", plan_from: "2027-01-12", plan_to: "2027-01-13", plan_days: 2 }, orig);
    const out = buildSaveInput(r, [{ pred: "A", succ: added.key, dep_type: "FS", lag_days: 1 }]);
    expect(out.keys).toEqual(["S1", "A", added.key]);
    expect(out.rows[0]).toEqual({ task_key: "S1", parent: null });
    expect(out.rows[1]).toEqual({ task_key: "A", parent: "S1", task_name: "도면2" });
    expect(out.rows[2]).toMatchObject({ ref: added.key, parent: "S1", task_name: "새 작업", task_type_cd: "2004003", plan_days: 2, assignees: [] });
    expect(out.deps).toEqual([{ pred: "A", succ: added.key, dep_type: "FS", lag_days: 1 }]);
  });
  it("요약 행의 날짜는 보내지 않는다", () => {
    const r = patchRow(origRows, "S1", { plan_to: "2027-02-01", task_name: "설계2" }, orig);
    expect(buildSaveInput(r, []).rows[0]).toEqual({ task_key: "S1", parent: null, task_name: "설계2" });
  });
  it("서버 오류를 행별로 모은다", () => {
    const m = mapSaveErrors([{ block: "tasks", row: 1, field: "plan_from", message: "날짜" }, { block: "deps", row: 0, message: "순환" }, { block: "tasks", row: 9, message: "범위 밖" }], ["S1", "A"]);
    expect(m.byRow.get("A")).toEqual([{ field: "plan_from", message: "날짜" }]);
    expect(m.general).toEqual(["순환", "범위 밖"]);
  });
});

import { buildTemplateInput, fromTemplateRows, templateSpan, TEMPLATE_ROOT } from "./wbs";

describe("템플릿 편집(02-15)", () => {
  const raw = [
    { tt_seq: 11, depth: 1, task_name: "설계", task_type: "STAGE", task_type_cd: "S", stage_seq: 3, plan_days: null, offset_days: 0 },
    { tt_seq: 12, depth: 2, task_name: "도면", task_type: "TASK", task_type_cd: "T", plan_days: 5, offset_days: 0, is_milestone: false },
    { tt_seq: 13, depth: 2, task_name: "검토", task_type: "TASK", task_type_cd: "T", plan_days: 3, offset_days: 0 },
    { tt_seq: 14, depth: 2, task_name: "승인", task_type: "TASK", task_type_cd: "T", plan_days: 0, offset_days: 0, is_milestone: true },
  ];
  const rows = fromTemplateRows(raw, true);
  it("가짜 뿌리 행이 맨 앞에 서고 ID는 0부터 센다", () => {
    expect(rows[0]!.key).toBe(TEMPLATE_ROOT);
    expect(predText(rows, [{ pred: "12", succ: "13", dep_type: "FS", lag_days: 0 }], "13", 0)).toBe("2"); // 뿌리 0, 설계 1, 도면 2
  });
  it("선행 글은 idBase로 ID를 센다", () => {
    expect(parsePredText("2+1", rows, "13", 0)).toEqual({ ok: true, preds: [{ pred: "12", lag: 1 }] });
    expect(parsePredText("1", rows, "13", 0)).toEqual({ ok: true, preds: [{ pred: "11", lag: 0 }] });
  });
  it("저장 입력: 뿌리 행을 빼고, STAGE 이름은 보내지 않고, 새 행은 ref", () => {
    const added = addAfter(rows, "14", (d) => ({ ...blankRow(d, "T", "TASK"), v: { task_name: "새", task_type_cd: "T", task_type: "TASK", plan_days: 2 } }));
    const out = buildTemplateInput(added.rows, [{ pred: "12", succ: "13", dep_type: "FS", lag_days: 2 }]);
    expect(out.rows).toHaveLength(5);
    expect(out.rows[0]).toMatchObject({ tt_seq: 11, parent: null, stage_seq: 3 });
    expect(out.rows[0]).not.toHaveProperty("task_name");
    expect(out.rows[1]).toMatchObject({ tt_seq: 12, parent: "11", task_name: "도면", plan_days: 5 });
    expect(out.rows[4]).toMatchObject({ ref: added.key, parent: "11", task_name: "새" });
    expect(out.deps).toEqual([{ pred: "12", succ: "13", dep_type: "FS", lag_days: 2 }]);
  });
  it("간트용 일수: 선행이 있으면 FS + 지연, 없으면 오프셋, 요약은 하위의 최소·최대", () => {
    const sp = templateSpan(rows, [{ pred: "12", succ: "13", dep_type: "FS", lag_days: 2 }, { pred: "13", succ: "14", dep_type: "FS", lag_days: 0 }]);
    expect(sp.get("12")).toEqual([0, 4]);
    expect(sp.get("13")).toEqual([7, 9]); // 4 + 1 + 2
    expect(sp.get("14")).toEqual([10, 10]); // 마일스톤: 하루
    expect(sp.get("11")).toEqual([0, 10]);
  });
  it("순환이어도 끝난다", () => {
    expect(() => templateSpan(rows, [{ pred: "12", succ: "13", dep_type: "FS", lag_days: 0 }, { pred: "13", succ: "12", dep_type: "FS", lag_days: 0 }])).not.toThrow();
  });
});
