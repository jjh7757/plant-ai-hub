import { describe, expect, it } from "vitest";
import { condFromSearch, condSig, findLeaf, jumpToOpenRequest, programIdFromPath, searchOfCond, withFixed } from "./nav";

describe("화면 주소", () => {
  it("#/s/{프로그램ID}에서 프로그램ID를 뽑는다", () => {
    expect(programIdFromPath("/s/FrmWSYMinorCode")).toBe("FrmWSYMinorCode");
    expect(programIdFromPath("/")).toBeUndefined();
    expect(programIdFromPath("/login")).toBeUndefined();
  });
});

describe("Jump 응답", () => {
  it("key가 오면 있는 문서를 조회해 연다", () => {
    expect(jumpToOpenRequest({ program_id: "A", key: { seq: 1 } })).toEqual({ programId: "A", key: { seq: 1 } });
  });
  it("init이 오면 새 문서로 연다", () => {
    const init = { head: { a: 1 } };
    expect(jumpToOpenRequest({ program_id: "A", init })).toEqual({ programId: "A", init });
  });
});

describe("Jump ③과 고정 조건", () => {
  it("cond 응답은 조건을 채워 연다(비어도 조회)", () => {
    expect(jumpToOpenRequest({ program_id: "A", cond: { x: 1 } })).toEqual({ programId: "A", cond: { x: 1 } });
    expect(jumpToOpenRequest({ program_id: "A", cond: {} })).toEqual({ programId: "A", cond: {} });
  });
  it("고정 조건이 사용자 입력을 덮어쓴다", () => {
    expect(withFixed({ a: "사용자", b: 1 }, { a: "고정" })).toEqual({ a: "고정", b: 1 });
    expect(withFixed({ a: 1 }, undefined)).toEqual({ a: 1 });
  });
  it("주소의 고정 조건 ↔ 문자열", () => {
    expect(searchOfCond({ module: "인사", n: 2 })).toBe("?module=%EC%9D%B8%EC%82%AC&n=2");
    expect(condFromSearch("?module=%EC%9D%B8%EC%82%AC&n=2")).toEqual({ module: "인사", n: "2" });
    expect(condFromSearch("")).toBeUndefined();
    expect(condSig({ a: 1, b: "x" })).toBe(condSig({ b: "x", a: "1" }));
  });
  it("같은 프로그램ID의 메뉴 노드는 고정 조건으로 구분한다", () => {
    const menu = [{ id: "m", name: "m", children: [
      { id: "1", name: "전체", program_id: "P" },
      { id: "2", name: "인사", program_id: "P", cond: { mod: "hr" } },
    ] }];
    expect(findLeaf(menu, "P")?.id).toBe("1");
    expect(findLeaf(menu, "P", { mod: "hr" })?.id).toBe("2");
    expect(findLeaf(menu, "P", { mod: "xx" })).toBeUndefined();
  });
});
