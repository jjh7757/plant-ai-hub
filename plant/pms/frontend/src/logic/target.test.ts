import { describe, expect, it } from "vitest";
import type { MenuNode } from "@plant/ui";
import { canOpen, menuHas, screenPrefix, toOpenRequest } from "./target";

const menu: MenuNode[] = [
  { id: "a", name: "대시보드", children: [
    { id: "a1", name: "종합", program_id: "06-01", api_prefix: "/x", can_read: true, implemented: true },
    { id: "a2", name: "준비 중", program_id: "06-04", implemented: false },
    { id: "a3", name: "권한 없음", program_id: "06-05", can_read: false, implemented: true },
  ] },
];

describe("화면 열기 목표", () => {
  it("상세 창 주소는 화면 ID의 앞 두 자리로 모듈을 정한다", () => {
    expect(screenPrefix("05-02")).toBe("/api/v1/pms/mf/05-02");
    expect(screenPrefix("04-09")).toBe("/api/v1/pms/gr/04-09");
    expect(screenPrefix("02-07")).toBe("/api/v1/pms/pj/02-07");
    expect(screenPrefix("06-02")).toBe("/api/v1/pms/rp/06-02");
    expect(screenPrefix("99-01")).toBeUndefined();
    expect(screenPrefix("FrmX")).toBeUndefined();
  });
  it("키로 열면 주소를 함께 넘기고, 조건으로 열면 메뉴에서 찾게 둔다", () => {
    expect(toOpenRequest({ programId: "05-02", key: { unit_seq: 1 } })).toEqual({ programId: "05-02", key: { unit_seq: 1 }, apiPrefix: "/api/v1/pms/mf/05-02" });
    expect(toOpenRequest({ programId: "02-01", cond: { a: 1 } })).toEqual({ programId: "02-01", cond: { a: 1 } });
    expect(toOpenRequest({ programId: "02-01" })).toEqual({ programId: "02-01", cond: {} });
  });
  it("메뉴에 있고 열 수 있는 목록 화면만 누를 수 있다", () => {
    expect(menuHas(menu, "06-01")).toBe(true);
    expect(menuHas(menu, "06-04")).toBe(false);
    expect(menuHas(menu, "06-05")).toBe(false);
    expect(menuHas(menu, "99-99")).toBe(false);
    expect(menuHas([], "06-01")).toBe(false);
  });
  it("상세 창(키)은 늘 열 수 있고, null은 못 연다", () => {
    expect(canOpen(menu, { programId: "05-02", key: { unit_seq: 1 } })).toBe(true);
    expect(canOpen(menu, { programId: "06-04", cond: {} })).toBe(false);
    expect(canOpen(menu, { programId: "06-01" })).toBe(true);
    expect(canOpen(menu, null)).toBe(false);
  });
});

import { jumpRequest } from "./target";
describe("Jump 응답", () => {
  it("키는 주소를 붙이고, init·cond는 그대로", () => {
    expect(jumpRequest({ program_id: "02-07", key: { task_seq: 3 } })).toEqual({ programId: "02-07", key: { task_seq: 3 }, apiPrefix: "/api/v1/pms/pj/02-07" });
    expect(jumpRequest({ program_id: "03-09", init: { head: { a: 1 } } })).toEqual({ programId: "03-09", init: { head: { a: 1 } } });
    expect(jumpRequest({ program_id: "06-02", cond: { pjt_seq: 1 } })).toEqual({ programId: "06-02", cond: { pjt_seq: 1 } });
    expect(jumpRequest({ program_id: "06-02" })).toEqual({ programId: "06-02", cond: {} });
  });
});
