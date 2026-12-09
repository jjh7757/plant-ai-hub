import { describe, expect, it } from "vitest";
import {
  cardText, dashKind, deltaView, donutSliceTarget, drillTarget, gateRowTarget, issueSliceTarget, monthEnd, monthSegmentTarget, otdPointTarget,
  overrunTarget, pctText, planTaskTarget, projectTarget, riskRowTarget, scurveTarget, taskDetailTarget, taskStatusTarget, unitTarget,
} from "./dash";

const drill = {
  st_running: { program_id: "02-01", cond: { status_cd: "2001002", biz_unit_seq: 1, active_only: false } },
  st_delay: { program_id: "02-01", cond: { status_cd: "2001003", active_only: false } },
  st_ready: { program_id: "02-01", cond: { status_cd: "2001001", active_only: false } },
  st_closed: { program_id: "02-01", cond: { status_cd: "2001004", active_only: false } },
  warn_more: { program_id: "06-12", cond: { view: "warn" } },
  overrun: { program_id: "03-01", cond: {} },
  task_status: { 지연: { program_id: "02-06", cond: { pjt_seq: 3, status_cd: "3010003" } } },
};

describe("대시보드 구분", () => {
  it("화면 ID로, 모르면 머리 칸으로", () => {
    expect(dashKind("06-01", null)).toBe("overview");
    expect(dashKind("06-02", null)).toBe("project");
    expect(dashKind("06-03", null)).toBe("personal");
    expect(dashKind("XX", { my_task: 1 })).toBe("personal");
    expect(dashKind("XX", { pjt_name: "a" })).toBe("project");
    expect(dashKind("XX", {})).toBe("overview");
  });
});

describe("카드 글자", () => {
  it("null은 ***, 숫자는 쉼표", () => {
    expect(cardText(null)).toBe("***");
    expect(cardText(undefined)).toBe("-");
    expect(cardText(0)).toBe("0");
    expect(cardText(1234)).toBe("1,234");
    expect(cardText(NaN)).toBe("-");
    expect(cardText("12/15")).toBe("12/15");
  });
  it("퍼센트", () => { expect(pctText(47.57)).toBe("47.6%"); expect(pctText(null)).toBe("-"); });
});

describe("증감 표시", () => {
  it("늘면 ▲, 줄면 ▼, 같으면 –, 값이 없으면 표시 없음", () => {
    expect(deltaView(2).arrow).toBe("▲");
    expect(deltaView(-2).arrow).toBe("▼");
    expect(deltaView(0)).toEqual({ arrow: "–", tone: "flat" });
    expect(deltaView(null)).toEqual({ arrow: "", tone: "none" });
    expect(deltaView(undefined).tone).toBe("none");
  });
  it("지연이 늘면 나쁨, 줄면 좋음. 중립은 색 없음", () => {
    expect(deltaView(3, "up-bad").tone).toBe("bad");
    expect(deltaView(-3, "up-bad").tone).toBe("good");
    expect(deltaView(3, "up-good").tone).toBe("good");
    expect(deltaView(3).tone).toBe("flat");
  });
});

describe("Drill-Through 목표", () => {
  it("head.drill의 {program_id, cond}를 목표로", () => {
    expect(drillTarget(drill, "st_delay")).toEqual({ programId: "02-01", cond: { status_cd: "2001003", active_only: false } });
    expect(drillTarget(drill, "overrun")).toEqual({ programId: "03-01", cond: {} });
    expect(drillTarget(drill, "task_status", "지연")?.cond).toEqual({ pjt_seq: 3, status_cd: "3010003" });
  });
  it("없는 키·깨진 모양은 null", () => {
    expect(drillTarget(drill, "nope")).toBeNull();
    expect(drillTarget(undefined, "a")).toBeNull();
    expect(drillTarget({ a: { cond: {} } }, "a")).toBeNull();
    expect(drillTarget({ a: [1] }, "a", "b")).toBeNull();
    expect(drillTarget({ a: { program_id: "" } }, "a")).toBeNull();
  });
  it("프로젝트·게이트·리스크 줄", () => {
    expect(projectTarget({ pjt_seq: 7 })).toEqual({ programId: "06-02", cond: { pjt_seq: 7 } });
    expect(projectTarget({ pjt_seq: "7" })?.cond).toEqual({ pjt_seq: 7 });
    expect(projectTarget({})).toBeNull();
    expect(projectTarget(null)).toBeNull();
    expect(gateRowTarget({ pjt_seq: 2 })).toEqual({ programId: "04-01", cond: { pjt_seq: 2 } });
    expect(riskRowTarget({ pjt_seq: 2 })).toEqual({ programId: "04-10", cond: { pjt_seq: 2 } });
    expect(riskRowTarget({})).toBeNull();
  });
  it("월 말일", () => {
    expect(monthEnd("202702")).toBe("2027-02-28");
    expect(monthEnd("202402")).toBe("2024-02-29");
    expect(monthEnd("202612")).toBe("2026-12-31");
    expect(monthEnd("2027-02")).toBeNull();
    expect(monthEnd("202713")).toBeNull();
    expect(monthEnd(null)).toBeNull();
  });
  it("구역 D 조각: 06-12 그 달 말 + 상태 코드(홀드는 없음)", () => {
    expect(monthSegmentTarget(drill, "202701", "delay")).toEqual({ programId: "06-12", cond: { view: "all", base_date: "2027-01-31", status_cd: "2001003" } });
    expect(monthSegmentTarget(drill, "202701", "done")?.cond?.status_cd).toBe("2001004");
    expect(monthSegmentTarget(drill, "202701", "hold")).toBeNull();
    expect(monthSegmentTarget(drill, "bad", "delay")).toBeNull();
    expect(monthSegmentTarget({}, "202701", "delay")).toBeNull();
  });
  it("구역 E 조각: 02-01 상태 조건. 홀드는 null", () => {
    expect(donutSliceTarget(drill, "running")?.cond?.status_cd).toBe("2001002");
    expect(donutSliceTarget(drill, "hold")).toBeNull();
  });
  it("구역 I 점: 05-10 기준 기간이 그 달 전체", () => {
    expect(otdPointTarget("202702")).toEqual({ programId: "05-10", cond: { base_from: "2027-02-01", base_to: "2027-02-28" } });
    expect(otdPointTarget("x")).toBeNull();
  });
  it("06-02: 작업 상태·이슈·작업 막대·호기·S-Curve", () => {
    expect(taskStatusTarget(drill, "지연")?.programId).toBe("02-06");
    expect(taskStatusTarget(drill, "없음")).toBeNull();
    expect(issueSliceTarget(3, "4011001", "status")).toEqual({ programId: "04-08", cond: { pjt_seq: 3, status_cd: "4011001" } });
    expect(issueSliceTarget(3, "4012001", "type")?.cond).toEqual({ pjt_seq: 3, type_cd: "4012001" });
    expect(issueSliceTarget(null, "x", "type")).toBeNull();
    expect(taskDetailTarget({ task_seq: 9 })).toEqual({ programId: "02-07", key: { task_seq: 9, mode: "view" } });
    expect(taskDetailTarget({ task_seq: null })).toBeNull(); // 사람·부서 줄
    expect(unitTarget({ unit_seq: 4 })).toEqual({ programId: "05-02", key: { unit_seq: 4 } });
    expect(unitTarget({})).toBeNull();
    expect(scurveTarget({}, 3)).toEqual({ programId: "02-11", cond: { pjt_seq: 3 } });
    expect(scurveTarget({}, null)).toBeNull();
  });
  it("06-03: Over-run 버튼은 03-01에 프로젝트를 채운다", () => {
    expect(overrunTarget(drill, { pjt_seq: 5 })).toEqual({ programId: "03-01", cond: { pjt_seq: 5 } });
    expect(overrunTarget({}, { pjt_seq: 5 })).toBeNull();
    expect(planTaskTarget({ pjt_seq: 5 })?.programId).toBe("03-01");
  });
});

import { cellText, isNumericCol } from "./dash";
describe("목록 칸 글자", () => {
  it("형식별 글자", () => {
    expect(cellText("int", 1234)).toBe("1,234");
    expect(cellText("rate", 47.55)).toBe("47.6%");
    expect(cellText("rate", "12")).toBe("12.0%");
    expect(cellText("qty", 1234.56)).toBe("1,234.6");
    expect(cellText("date", "2027-01-18T00:00:00")).toBe("2027-01-18");
    expect(cellText("datetime", "2027-01-18T06:42:11")).toBe("2027-01-18 06:42");
    expect(cellText("yyyymm", "202701")).toBe("2027-01");
    expect(cellText("check", true)).toBe("Y");
    expect(cellText("text", "가")).toBe("가");
    expect(cellText("int", null)).toBe("");
    expect(cellText(undefined, 3)).toBe("3");
    expect(cellText("int", "abc")).toBe("abc");
  });
  it("숫자 열", () => { expect(isNumericCol("rate")).toBe(true); expect(isNumericCol("text")).toBe(false); expect(isNumericCol(undefined)).toBe(false); });
});
