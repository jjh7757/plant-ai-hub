import { describe, expect, it } from "vitest";
import { deleteRows, fromServer, headState, isDirtyRows, newRow, patchRow } from "./rows";

describe("행 상태", () => {
  it("서버 행은 값을 바꾸면 U, 되돌리면 다시 빈 상태", () => {
    let r = fromServer({ a: 1, b: "x" });
    expect(r.state).toBe("");
    r = patchRow(r, { b: "y" });
    expect(r.state).toBe("U");
    r = patchRow(r, { b: "x" });
    expect(r.state).toBe("");
  });
  it("새 행은 계속 A", () => {
    const r = patchRow(newRow({ a: 1 }), { a: 2 });
    expect(r.state).toBe("A");
    expect(r.data.a).toBe(2);
  });
  it("행삭제: 새 행은 지우고 있던 행은 D, 다시 누르면 되살린다", () => {
    const a = newRow({ k: 1 });
    const b = fromServer({ k: 2 });
    let rows = deleteRows([a, b], new Set([a.rid, b.rid]));
    expect(rows).toHaveLength(1);
    expect(rows[0].state).toBe("D");
    rows = deleteRows(rows, new Set([b.rid]));
    expect(rows[0].state).toBe("");
    expect(isDirtyRows(rows)).toBe(false);
  });
  it("삭제 표시된 행은 값을 고치지 않는다", () => {
    const b = fromServer({ k: 2 });
    const [d] = deleteRows([b], new Set([b.rid]));
    expect(patchRow(d, { k: 3 }).data.k).toBe(2);
  });
  it("코드도움이 채운 부가 키도 수정으로 잡는다", () => {
    const r = patchRow(fromServer({ dept_seq: 1, dept_nm: "A" }), { dept_seq: 2, dept_nm: "B" });
    expect(r.state).toBe("U");
  });
  it("머리 상태", () => {
    expect(headState({ a: 1 }, null, true)).toBe("A");
    expect(headState({ a: 1 }, { a: 1 }, false)).toBe("");
    expect(headState({ a: 2 }, { a: 1 }, false)).toBe("U");
  });
});
