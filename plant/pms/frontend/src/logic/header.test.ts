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

describe("알림 링크 전체 표(백엔드 시드 link_tpl을 채운 주소)", () => {
  const P = (id: number) => ({ pjt_seq: id });
  // 시드에 쓰인 모든 주소 모양과 옮긴 결과. 대상 지정 쿼리(`?task=` 등)는 무시하고 그 프로젝트의 목록 화면을 연다.
  const table: [string, unknown][] = [
    ["/projects/7/tasks", { programId: "02-06", cond: P(7) }],
    ["/projects/7/tasks?task=T-001", { programId: "02-06", cond: P(7) }],
    ["/projects/7/tasks?catchup=3", { programId: "02-06", cond: P(7) }],
    ["/projects/7/summary", { programId: "02-03", cond: P(7) }],
    ["/projects/7/info", { programId: "02-04", cond: P(7) }],
    ["/projects/7/baseline-diff", { programId: "02-11", cond: P(7) }],
    ["/projects/7/delay", { programId: "03-08", cond: P(7) }],
    ["/projects/7/delay?overrun=2", { programId: "03-08", cond: P(7) }],
    ["/projects/7/delay?catchup=2", { programId: "03-08", cond: P(7) }],
    ["/projects/7/dashboard?ew=9", { programId: "06-02", cond: P(7) }],
    ["/projects/7/cost?acct=4", { programId: "06-07", cond: P(7) }],
    ["/projects/7/gate-review?gate=5", { programId: "04-01", cond: P(7) }],
    ["/projects/7/gate-review?gate=5&tab=cond", { programId: "04-01", cond: P(7) }],
    ["/projects/7/issues?issue=8", { programId: "04-08", cond: P(7) }],
    ["/projects/7/risks?risk=2", { programId: "04-10", cond: P(7) }],
    ["/projects/7/deliverables?doc=6", { programId: "04-14", cond: P(7) }],
    ["/projects/7/units?unit=3", { programId: "05-01", cond: P(7) }],
    ["/projects/7/ncr?ncr=1", { programId: "05-04", cond: P(7) }],
    ["/projects/7/ncr?ncr=1&link=none", { programId: "05-04", cond: P(7) }],
    ["/projects/7/procurement?mat=4", { programId: "05-07", cond: P(7) }],
    ["/projects/approvals?req=12", { programId: "03-04" }],
    ["/my/tasks?task=T-9", { programId: "03-01" }],
    ["/issues?action_user=me&issue=5", { programId: "04-07", cond: { mine_action: true } }],
    ["/settings/audit", { programId: "01-17" }],
    ["/settings/integration", { programId: "01-11" }],
    ["/settings/notifications", { programId: "01-09" }],
    ["/settings/stages", { programId: "02-13" }],
    ["/settings/users?user=3", { programId: "01-04" }],
  ];
  it.each(table)("%s", (link, want) => { expect(linkToScreen(link)).toEqual(want); });
  it("옮길 수 없는 주소: 내 주간보고(2차)·홈", () => {
    expect(linkToScreen("/reports/my-weekly?week=2027W03")).toBeNull();
    expect(linkToScreen("/")).toBeNull();
    expect(linkToScreen("/issues")).toEqual({ programId: "04-07" });
  });
  it("끝의 /와 아직 없는 탭", () => {
    expect(linkToScreen("/projects/7/cost/")).toEqual({ programId: "06-07", cond: P(7) });
    expect(linkToScreen("/projects/7/weekly")).toBeNull();
  });
});
