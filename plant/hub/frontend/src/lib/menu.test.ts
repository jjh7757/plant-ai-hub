import { describe, expect, it } from "vitest";
import { activeKey, allowed, loginUrl, safeNext } from "./menu";

const MENU = [
  { key: "dashboard", path: "/dashboard", label: "대시보드", screen_id: "H02" },
  { key: "approvals", path: "/approvals", label: "승인함", screen_id: "H07" },
  { key: "notices", path: "/notices", label: "알림함", screen_id: null },
];

describe("메뉴", () => {
  it("주소의 머리로 켜진 메뉴를 찾는다", () => {
    expect(activeKey(MENU, "/approvals/A-20270119-001")).toBe("approvals");
    expect(activeKey(MENU, "/dashboard")).toBe("dashboard");
    expect(activeKey(MENU, "/approvalsX")).toBeNull();
  });
  it("메뉴에 없는 화면(권한 밖)은 열지 않는다", () => {
    expect(allowed(MENU, "/audit")).toBe(false);
    expect(allowed(MENU, "/notices")).toBe(true);
    expect(allowed(MENU, "/")).toBe(true);
  });
});

describe("로그인 뒤 돌아갈 주소", () => {
  it("허브 안의 경로만 받는다", () => {
    expect(safeNext("/approvals/A-1")).toBe("/approvals/A-1");
    expect(safeNext("//evil.example")).toBeNull();
    expect(safeNext("https://evil.example")).toBeNull();
    expect(safeNext("/setup#tok")).toBeNull();
    expect(safeNext("/login")).toBeNull();
  });
  it("로그인 주소에 경로만 싣는다", () => {
    expect(loginUrl("/audit?event=x")).toBe("/login?next=%2Faudit%3Fevent%3Dx");
    expect(loginUrl("/")).toBe("/login");
  });
});
