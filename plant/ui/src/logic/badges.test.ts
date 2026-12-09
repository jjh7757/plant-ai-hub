import { describe, expect, it } from "vitest";
import type { BadgeDef } from "../api/types";
import { NO_BADGE, badgeCount, badgeStaleAfterEdit, pressBadge, releaseBadge } from "./badges";

const badges: BadgeDef[] = [
  { id: "open", label: "오픈", cond: { status_cd: "4003002" } },
  { id: "late", label: "지연", cond: { status_cd: "4003003", late: "1" } },
];

describe("건수 배지", () => {
  it("누르면 조건을 덮고 강조한다", () => {
    const r = pressBadge({ q: "a", status_cd: "x" }, badges, "open", NO_BADGE);
    expect(r.cond).toEqual({ q: "a", status_cd: "4003002" });
    expect(r.state.activeId).toBe("open");
  });
  it("같은 배지를 다시 누르면 원래 값으로 풀린다", () => {
    const a = pressBadge({ q: "a", status_cd: "x" }, badges, "open", NO_BADGE);
    const b = pressBadge(a.cond, badges, "open", a.state);
    expect(b.cond).toEqual({ q: "a", status_cd: "x" });
    expect(b.state).toEqual(NO_BADGE);
  });
  it("원래 없던 칸은 풀 때 지운다", () => {
    const a = pressBadge({ q: "a" }, badges, "late", NO_BADGE);
    expect(a.cond).toEqual({ q: "a", status_cd: "4003003", late: "1" });
    expect(releaseBadge(a.cond, a.state)).toEqual({ q: "a" });
  });
  it("다른 배지를 누르면 앞 배지를 풀고 새로 덮는다", () => {
    const a = pressBadge({ q: "a" }, badges, "late", NO_BADGE);
    const b = pressBadge(a.cond, badges, "open", a.state);
    expect(b.cond).toEqual({ q: "a", status_cd: "4003002" });
    expect(b.state.activeId).toBe("open");
    expect(pressBadge(b.cond, badges, "open", b.state).cond).toEqual({ q: "a" });
  });
  it("없는 배지 id는 그대로 둔다", () => {
    expect(pressBadge({ q: 1 }, badges, "zzz", NO_BADGE)).toEqual({ cond: { q: 1 }, state: NO_BADGE });
  });
  it("덮인 칸을 사용자가 고치면 강조를 풀어야 한다", () => {
    const a = pressBadge({}, badges, "open", NO_BADGE);
    expect(badgeStaleAfterEdit(a.state, { status_cd: "z" })).toBe(true);
    expect(badgeStaleAfterEdit(a.state, { q: "z" })).toBe(false);
    expect(badgeStaleAfterEdit(NO_BADGE, { status_cd: "z" })).toBe(false);
  });
  it("건수는 응답에 있을 때만 읽는다", () => {
    expect(badgeCount({ open: 3 }, "open")).toBe(3);
    expect(badgeCount({ open: 0 }, "open")).toBe(0);
    expect(badgeCount({}, "open")).toBeNull();
    expect(badgeCount(undefined, "open")).toBeNull();
  });
});
