import { describe, expect, it } from "vitest";
import {
  autoJudge, batchError, blockText, buildBatchBody, buildHydroBody, buildReadRow, buildSelfBody, buildShotRow, calcTestMpa, countsText, effectiveJudge, gaugeBlocks, gaugeRatioPct,
  holdElapsed, hydroConfirmBlockers, hydroSaveError, initRows, leakError, missingRequired, ndeButtons, ndeHeadText, nextUnread, outOfRange, rangeText, ratioWarn, readError,
  readJudgesFor, selfButtons, shotError, stateLines, stepError, type GaugeEntry, type HydroDraft, type RowState,
} from "./inspLogic";
import type { HydroRecord, NdeBatch, NdeJointRow, SelfItem } from "./inspApi";

const num = (o: Partial<SelfItem> = {}): SelfItem => ({
  insp_item_seq: 1, insp_item_cd: "DIM", insp_item_name: "치수", judge_kind: "N", std_value: "10", lower_limit: "9.5", upper_limit: "10.5", unit_name: "mm",
  result_value: null, item_judge: null, note: null, is_required: true, ...o,
});
const pf = (o: Partial<SelfItem> = {}): SelfItem => num({ insp_item_seq: 2, insp_item_name: "용접부 육안", judge_kind: "P", lower_limit: null, upper_limit: null, is_required: false, ...o });
const row = (o: Partial<RowState> = {}): RowState => ({ value: "", judge: "", note: "", ...o });

describe("항목 판정", () => {
  it("수치 항목은 범위로 미리 채운다", () => {
    expect(autoJudge(num(), "10.2")).toBe("합격");
    expect(autoJudge(num(), "9.4")).toBe("불합격");
    expect(autoJudge(num(), "10.6")).toBe("불합격");
    expect(autoJudge(num(), "")).toBeNull();
    expect(autoJudge(num(), "abc")).toBeNull();
    expect(autoJudge(pf(), "1")).toBeNull();
    expect(autoJudge(num({ lower_limit: null, upper_limit: null }), "5")).toBeNull();
    expect(autoJudge(num({ lower_limit: null }), "1")).toBe("합격");
  });
  it("범위 밖은 빨강 대상, 사람이 고른 판정이 우선", () => {
    expect(outOfRange(num(), "11")).toBe(true);
    expect(outOfRange(num(), "10")).toBe(false);
    expect(effectiveJudge(num(), row({ value: "11" }))).toBe("불합격");
    expect(effectiveJudge(num(), row({ value: "11", judge: "보류" }))).toBe("보류");
  });
  it("기준 글", () => {
    expect(rangeText(num())).toBe("기준 10 · 9.5 ~ 10.5 mm");
    expect(rangeText(pf())).toBe("합부");
    expect(rangeText(num({ std_value: null, lower_limit: null, upper_limit: "3" }))).toBe(" ~ 3 mm");
  });
  it("작성 중 기록이 서버 기본값보다 앞선다", () => {
    const r = initRows([num(), pf({ item_judge: "합격" })], { insp_seq: 5, insp_no: "Q", status_name: "작성", remark: null, gauges: [], items: [{ insp_item_seq: 1, result_value: "10", item_judge: "x", item_judge_name: "합격", note: null }] });
    expect(r[1]).toEqual({ value: "10", judge: "합격", note: "" });
    expect(r[2].judge).toBe("합격");
  });
});

describe("필수 빠짐과 버튼", () => {
  const items = [num(), pf({ is_required: true })];
  it("필수인데 판정이 없으면 이름을 돌려준다", () => {
    expect(missingRequired(items, { 1: row({ value: "10" }), 2: row() })).toEqual(["용접부 육안"]);
    expect(missingRequired(items, { 1: row({ value: "10" }), 2: row({ judge: "합격" }) })).toEqual([]);
  });
  const base = { canSave: true, blockMessage: null, busy: false, items, rows: { 1: row({ value: "10" }), 2: row() }, gauges: [] as GaugeEntry[], hasFunc: true };
  it("저장은 되고 확정은 필수 빠짐 때문에 막힌다", () => {
    const b = selfButtons(base);
    expect(b.save.enabled).toBe(true);
    expect(b.confirm.enabled).toBe(false);
    expect(b.confirm.reason).toContain("용접부 육안");
  });
  it("기능·열린 실적·무효 계측기·처리 중이면 둘 다 막힌다", () => {
    expect(selfButtons({ ...base, hasFunc: false }).save.enabled).toBe(false);
    expect(selfButtons({ ...base, canSave: false, blockMessage: "작업 시작 먼저" }).save.reason).toBe("작업 시작 먼저");
    expect(selfButtons({ ...base, busy: true }).confirm.enabled).toBe(false);
    const bad: GaugeEntry = { gauge_no: "G1", info: { valid: false, block: true, message: "만료", gauge_name: null, calib_date: null, due_date: null, cert_no: null } };
    expect(gaugeBlocks(bad)).toBe(true);
    expect(selfButtons({ ...base, gauges: [bad] }).save.enabled).toBe(false);
    expect(selfButtons({ ...base, rows: { 1: row({ value: "1x" }), 2: row() } }).save.reason).toContain("숫자");
    expect(selfButtons({ ...base, rows: { 1: row(), 2: row() } }).save.enabled).toBe(false);
  });
  it("본문은 판정이 있는 항목만 싣고 새 기록은 작업지시·방식·시점을 싣는다", () => {
    const b = buildSelfBody({ wo_seq: 9, mode: "자주", stage: "종물", items, rows: { 1: row({ value: " 10.2 " }), 2: row() }, gauges: [{ gauge_no: "G1", info: null }], remark: " 비고 " });
    expect(b).toEqual({ wo_seq: 9, mode: "자주", stage: "종물", items: [{ insp_item_seq: 1, item_judge: "합격", result_value: "10.2" }], gauges: [{ gauge_no: "G1", use_role: "계측기 1" }], remark: "비고" });
    expect(buildSelfBody({ insp_seq: 4, wo_seq: 9, mode: "자주", stage: "종물", items, rows: {}, gauges: [], remark: "" })).toEqual({ insp_seq: 4, items: [], gauges: [] });
  });
});

describe("막는 코드와 상태 글", () => {
  it("messages가 있으면 그것, 없으면 코드의 문구", () => {
    expect(stateLines({ messages: ["RT 미판정 이음 3개"], block_codes: ["QI_NDE_OPEN"] })).toEqual(["RT 미판정 이음 3개"]);
    expect(stateLines({ messages: [], block_codes: ["QI_HOLD_OPEN"] })[0]).toContain("유지 끝");
    expect(blockText("ZZ")).toBe("ZZ");
    expect(blockText("QI_X", "서버 문구")).toBe("서버 문구");
    expect(stateLines(null)).toEqual([]);
  });
});

describe("비파괴검사", () => {
  it("머리 줄", () => {
    expect(ndeHeadText({ judged: 30, total: 60, fail_cnt: 1, retest_wait: 1 })).toBe("판정 30/60 · 불합격 1 · 재검사 대기 1");
    expect(ndeHeadText({ judged: 0, total: 5, fail_cnt: 0, retest_wait: 0 })).toBe("판정 0/5");
    expect(countsText({ 합격: 3, 불합격: 1, 미판독: 2, 보류: 0 })).toBe("합격 3 · 불합격 1 · 미판독 2");
  });
  const batch = (counts: Record<string, number>, status = "작성"): NdeBatch => ({ head: { status_name: status, counts } as NdeBatch["head"], joints: [{ joint_seq: 1 } as NdeJointRow] });
  const sb = { std_doc: { enabled: true }, new_batch: { enabled: true }, shoot: { enabled: true }, read: { enabled: true }, confirm: { enabled: true }, ncr: { enabled: false } };
  it("확정은 미판독이 없을 때만, 기능 없는 사람은 숨긴다", () => {
    const f = ["QI.NDE.READ", "QI.NDE.SHOOT"];
    expect(ndeButtons(sb, f, batch({ 미판독: 2 })).confirm.enabled).toBe(false);
    expect(ndeButtons(sb, f, batch({ 미판독: 2 })).confirm.reason).toContain("미판독 이음 2개");
    expect(ndeButtons(sb, f, batch({ 미판독: 0, 합격: 3 })).confirm.enabled).toBe(true);
    expect(ndeButtons(sb, f, batch({}, "확정")).read.enabled).toBe(false);
    expect(ndeButtons(sb, ["QI.NDE.READ"], batch({})).shoot.show).toBe(false);
    expect(ndeButtons(sb, [], batch({})).new_batch.show).toBe(false);
    expect(ndeButtons(sb, f, null).read.enabled).toBe(false);
  });
  it("묶음 만들기 점검과 본문", () => {
    expect(batchError({ methodSeq: null, picked: 1, all: false, extent: "" })).toContain("방법");
    expect(batchError({ methodSeq: 1, picked: 0, all: false, extent: "" })).toContain("이음");
    expect(batchError({ methodSeq: 1, picked: 0, all: true, extent: "" })).toBe("");
    expect(batchError({ methodSeq: 1, picked: 1, all: false, extent: "150" })).toContain("1~100");
    const t = [{ joint_seq: 1, joint_no: "A", repair_rev: 0 }, { joint_seq: 2, joint_no: "B", repair_rev: 1 }] as never;
    const b = buildBatchBody({ woSeq: 3, methodSeq: 7, targets: t, picked: ["2:1"], all: false, std_text: "", technique: " X선 ", gauge_no: " xr-1 ", media_kind: "필름", extent: "50" });
    expect(b).toEqual({ wo_seq: 3, insp_item_seq: 7, joints: [{ joint_seq: 2, repair_rev: 1 }], technique: "X선", gauge_no: "XR-1", media_kind: "필름", extent_pct: 50 });
    expect(buildBatchBody({ woSeq: 3, methodSeq: 7, targets: t, picked: [], all: true, std_text: "", technique: "", gauge_no: "", media_kind: "", extent: "" })).toEqual({ wo_seq: 3, insp_item_seq: 7, all: true });
  });
  it("촬영 줄", () => {
    expect(shotError("")).toContain("번호");
    expect(buildShotRow({ joint_seq: 1, repair_rev: 0 }, { media_no: "017-1, 017-2", media_cnt: "", shot_at: "2026-12-10T09:00" })).toEqual({ joint_seq: 1, repair_rev: 0, media_no: "017-1, 017-2", media_cnt: 2, shot_at: "2026-12-10T09:00:00" });
  });
  it("판독 점검·본문·다음 이음", () => {
    expect(readError({ judge: "", defect_type_cd: "", ind_location: "", ind_size_mm: "", ind_cnt: "", note: "" }, false)).toContain("판독결과");
    const f = { judge: "불합격", defect_type_cd: "", ind_location: "3시", ind_size_mm: "6", ind_cnt: "1", note: "" };
    expect(readError(f, false)).toContain("불량유형");
    expect(readError(f, true)).toBe("");
    expect(readError({ ...f, defect_type_cd: "D1", ind_size_mm: "x" }, false)).toContain("숫자");
    expect(buildReadRow({ joint_seq: 4, repair_rev: 0 }, { ...f, defect_type_cd: "D1" })).toEqual({ joint_seq: 4, repair_rev: 0, judge: "불합격", defect_type_cd: "D1", ind_location: "3시", ind_size_mm: "6", ind_cnt: 1 });
    expect(buildReadRow({ joint_seq: 4, repair_rev: 0 }, { ...f, judge: "합격", defect_type_cd: "D1" }).defect_type_cd).toBeUndefined();
    expect(readJudgesFor(100)).toEqual(["합격", "불합격", "보류"]);
    expect(readJudgesFor("50")).toContain("면제");
    const js = [{ joint_seq: 1, repair_rev: 0, judge_name: "합격" }, { joint_seq: 2, repair_rev: 0, judge_name: "미판독" }, { joint_seq: 3, repair_rev: 0, judge_name: null }] as NdeJointRow[];
    expect(nextUnread(js, js[0])?.joint_seq).toBe(2);
    expect(nextUnread(js, js[2])?.joint_seq).toBe(2);
    expect(nextUnread([js[0]], js[0])).toBeNull();
  });
});

describe("수압시험", () => {
  const g = (n: string): GaugeEntry => ({ gauge_no: n, info: null });
  const d = (o: Partial<HydroDraft> = {}): HydroDraft => ({ mawp: "13.2", factor: "1.5", test: "", testReason: "", medium: "물", temp: "18", gauges: [g("PG-1"), g("PG-2")], remark: "", ...o });
  it("시험 압력·눈금 비율", () => {
    expect(calcTestMpa("13.2", "1.5")).toBe("19.80");
    expect(calcTestMpa("", "1.5")).toBe("");
    expect(gaugeRatioPct("19.8", "40")).toBe(49.5);
    expect(gaugeRatioPct("19.8", 0)).toBeNull();
    expect(ratioWarn(49.5, "25", "67")).toBe("");
    expect(ratioWarn(80, "25", "67")).toContain("눈금 범위 확인");
  });
  it("저장 점검", () => {
    expect(hydroSaveError(d(), 2)).toBe("");
    expect(hydroSaveError(d({ mawp: "" }), 2)).toContain("설계압력");
    expect(hydroSaveError(d({ medium: "" }), 2)).toContain("매체");
    expect(hydroSaveError(d({ temp: "" }), 2)).toContain("수온");
    expect(hydroSaveError(d({ gauges: [g("PG-1")] }), 2)).toContain("2개 이상");
    expect(hydroSaveError(d({ test: "20" }), 2)).toContain("사유");
    expect(hydroSaveError(d({ test: "20", testReason: "ITP 변경" }), 2)).toBe("");
  });
  it("본문은 계산값과 다를 때만 시험 압력과 사유를 싣는다", () => {
    expect(buildHydroBody(d(), { wo_seq: 5 })).toEqual({ wo_seq: 5, mawp_mpa: "13.2", factor: "1.5", medium: "물", water_temp_c: 18, gauges: [{ gauge_no: "PG-1", use_role: "압력계 1" }, { gauge_no: "PG-2", use_role: "압력계 2" }] });
    const b = buildHydroBody(d({ test: "20", testReason: "변경" }), { insp_seq: 9, wo_seq: 5 });
    expect(b.insp_seq).toBe(9); expect(b.wo_seq).toBeUndefined(); expect(b.test_mpa).toBe("20"); expect(b.test_mpa_reason).toBe("변경");
  });
  it("단계·누설 입력 점검", () => {
    expect(stepError("")).toContain("압력");
    expect(stepError("19.8")).toBe("");
    expect(leakError(null, "", "")).toContain("누설 유무");
    expect(leakError(true, "", "")).toContain("위치");
    expect(leakError(false, "", "x")).toContain("숫자");
    expect(leakError(false, "", "")).toBe("");
  });
  it("유지 경과와 확정 전 모자란 것", () => {
    expect(holdElapsed("2026-12-10T10:42:00", null, "2026-12-10T11:12:00")).toBe(30);
    expect(holdElapsed(null, null, "2026-12-10T11:12:00")).toBeNull();
    expect(hydroConfirmBlockers(null, 2)[0]).toContain("저장");
    const rec = { head: { hold_from: "a", hold_to: "b", hold_min: 20, min_hold: 30, leak_yn: null }, gauges: [{ valid_at_use: true }, { valid_at_use: true }], steps: [], witness: [] } as unknown as HydroRecord;
    const bl = hydroConfirmBlockers(rec, 2);
    expect(bl.some((x) => x.includes("유지 시간"))).toBe(true);
    expect(bl.some((x) => x.includes("누설"))).toBe(true);
    const ok = { ...rec, head: { ...rec.head, hold_min: 30, leak_yn: false } } as HydroRecord;
    expect(hydroConfirmBlockers(ok, 2)).toEqual([]);
  });
});
