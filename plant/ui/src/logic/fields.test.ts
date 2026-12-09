import { describe, expect, it } from "vitest";
import type { Field } from "../api/types";
import { groupRanges, joinMulti, mergeQuerySheets, parseMulti, resolveCol, stripPasswords, tabOfHeadField, visibleForTab } from "./fields";
import { fromServer } from "./rows";

const f = (name: string, extra: Partial<Field> = {}): Field => ({ name, label: name, type: "date", ...extra });

describe("조회조건", () => {
  it("탭이 있는 조건은 그 탭에서만 보인다", () => {
    const fs = [f("a"), f("b", { tab: "t1" }), f("c", { tab: "t2" }), f("h", { hidden: true })];
    expect(visibleForTab(fs, "t1").map((x) => x.name)).toEqual(["a", "b"]);
  });
  it("_from/_to 짝을 한 묶음으로 만든다", () => {
    const g = groupRanges([f("x"), f("d_from"), f("y"), f("d_to"), f("lone_from")]);
    expect(g.map((x) => (x.kind === "range" ? `${x.from.name}~${x.to.name}` : x.field.name))).toEqual(["x", "d_from~d_to", "y", "lone_from"]);
  });
});

describe("조회 응답 합치기", () => {
  const prev = { rows: { left: [fromServer({ k: 1 })], right: [fromServer({ k: 9 })] }, totals: {}, columns: { right: [f("old")] } };
  it("응답에 없는 시트는 그대로 둔다(왼쪽 행 고르기)", () => {
    const n = mergeQuerySheets(prev, ["left", "right"], { right: { rows: [{ k: 2 }], columns: [f("new")] } }, false);
    expect(n.rows.left).toBe(prev.rows.left);
    expect(n.rows.right[0].data.k).toBe(2);
    expect(n.columns.right?.[0].name).toBe("new");
  });
  it("reset이면 응답에 없는 시트를 비운다", () => {
    const n = mergeQuerySheets(prev, ["left", "right"], { left: { rows: [] } }, true);
    expect(n.rows.right).toEqual([]);
    expect(n.columns.right).toBeUndefined();
  });
  it("열 정의가 없는 응답은 정의의 열로 돌아간다", () => {
    const n = mergeQuerySheets(prev, ["right"], { right: { rows: [] } }, false);
    expect(n.columns.right).toBeUndefined();
  });
});

describe("multi", () => {
  it("쉼표 문자열 ↔ 고른 값", () => {
    expect(parseMulti("IF-GW-02, IF-GW-03")).toEqual(["IF-GW-02", "IF-GW-03"]);
    expect(parseMulti(null)).toEqual([]);
    expect(joinMulti(["b", "a"], ["a", "b", "c"])).toBe("a,b");
    expect(joinMulti([], ["a"])).toBeNull();
    expect(joinMulti(["z", "a"], ["a"])).toBe("a,z");
  });
});

describe("type_from", () => {
  const col = f("val", { type: "text", type_from: "t", options_from: "o" });
  it("행의 칸 값이 셀 종류가 된다", () => {
    expect(resolveCol(col, { t: "check" })).toMatchObject({ type: "check", as_string: true });
    const r = resolveCol(col, { t: "select", o: [{ value: "a", label: "A" }] });
    expect(r.type).toBe("select");
    expect(r.options).toEqual([{ value: "a", label: "A" }]);
    expect(resolveCol(col, { t: "알 수 없음" }).type).toBe("text");
    expect(resolveCol(f("x"), { t: "check" }).type).toBe("date");
  });
});

describe("password와 탭 머리 항목", () => {
  it("password 칸은 걷어 낸다", () => {
    expect(stripPasswords([f("pw", { type: "password" }), f("a")], { pw: "x", a: 1 })).toEqual({ a: 1 });
  });
  it("머리 항목이 놓인 탭을 찾는다", () => {
    const tabs = [{ id: "t1", label: "a", blocks: [], head_fields: ["x"] }, { id: "t2", label: "b", blocks: ["s"] }];
    expect(tabOfHeadField(tabs, "x")).toBe("t1");
    expect(tabOfHeadField(tabs, "y")).toBeUndefined();
  });
});
