import { describe, expect, it } from "vitest";
import { bellLabel, linkToScreen, markRead, searchTerm, unreadAfterRead, type BellItem } from "./header";

const it1 = (n: number, read = false): BellItem => ({ item_seq: n, message: "m", read });

describe("알림 종", () => {
  it("숫자 표시: 0이면 없고 99 넘으면 99+", () => {
    expect(bellLabel(0)).toBe("");
    expect(bellLabel(-1)).toBe("");
    expect(bellLabel(7)).toBe("7");
    expect(bellLabel(99)).toBe("99");
    expect(bellLabel(100)).toBe("99+");
  });
  it("읽음 처리는 고른 줄만, null이면 전부", () => {
    const list = [it1(1), it1(2), it1(3, true)];
    expect(markRead(list, [2]).map((i) => i.read)).toEqual([false, true, true]);
    expect(markRead(list, null).every((i) => i.read)).toBe(true);
    expect(list[0]!.read).toBe(false); // 원본은 그대로
  });
  it("안 읽은 수는 읽은 줄 수만큼 줄고 모두 읽음이면 0", () => {
    const list = [it1(1), it1(2), it1(3, true)];
    expect(unreadAfterRead(5, list, [1, 3])).toBe(4); // 3번은 이미 읽음
    expect(unreadAfterRead(1, list, [1, 2])).toBe(0);
    expect(unreadAfterRead(5, list, null)).toBe(0);
  });
});

describe("통합 검색", () => {
  it("두 글자 이상만 검색한다", () => {
    expect(searchTerm("a")).toBeNull();
    expect(searchTerm("  가 ")).toBeNull();
    expect(searchTerm(" 용접 ")).toBe("용접");
    expect(searchTerm("")).toBeNull();
  });
});

describe("알림 링크", () => {
  it("프로젝트 화면은 pjt_seq 조건을 채운다", () => {
    expect(linkToScreen("/projects/12/tasks?task=abc")).toEqual({ programId: "02-06", cond: { pjt_seq: 12 } });
    expect(linkToScreen("/projects/3/gate-review?gate=1")).toEqual({ programId: "04-01", cond: { pjt_seq: 3 } });
  });
  it("설정·내 작업", () => {
    expect(linkToScreen("/settings/users?user=5")).toEqual({ programId: "01-04" });
    expect(linkToScreen("/my/tasks")).toEqual({ programId: "03-01" });
  });
  it("모르는 주소는 null", () => {
    expect(linkToScreen("/report/monthly")).toBeNull();
    expect(linkToScreen("/")).toBeNull();
    expect(linkToScreen(null)).toBeNull();
    expect(linkToScreen("/projects/1/unknown")).toBeNull();
  });
});
