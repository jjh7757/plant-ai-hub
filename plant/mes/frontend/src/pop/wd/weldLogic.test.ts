import { describe, expect, it } from "vitest";
import {
  blockGroup, blockLine, buildCompleteBody, buildExcavationBody, buildFitupBody, buildPassBody, cardButtons, completeError, countsText, excavationError,
  fitupError, hasCapPass, jointStatusStyle, layerOptions, layerProcess, ncrAllowedText, openPasses, passDialogOpen, passError, progressText, qualText,
  readConfirm, saveBlockReason, tempRequirement, welderChoices, type FitupDraft, type PassDraft,
} from "./weldLogic";
import type { CardButtons, WeldState, WpsInfo } from "./weldApi";

const ok = { enabled: true, reason: null };
const no = (r: string) => ({ enabled: false, reason: r });
const btns = (o: Partial<CardButtons> = {}): CardButtons => ({ fitup: ok, pass_start: ok, pass_end: no("진행 중 패스 없음"), complete: ok, repair_prep: no("재작업지시에서"), ...o });
const ALL = ["WD.FITUP.RECORD", "WD.WELD.RECORD", "WD.REPAIR.PREP"];

describe("이음 상태 표시", () => {
  it("상태마다 색이 다르고 보수 대기는 주황", () => {
    expect(jointStatusStyle("불합격", "보수 대기 R1")).toEqual({ text: "보수 대기 R1", cls: "bg-orange-100 text-orange-800" });
    expect(jointStatusStyle("불합격").cls).toContain("red");
    expect(jointStatusStyle("합격").cls).toContain("emerald");
    expect(jointStatusStyle("검사대기").cls).toContain("amber");
    expect(jointStatusStyle("알수없음").cls).toContain("slate");
  });
  it("진척·상태별 수", () => {
    expect(progressText({ done: 60, total: 60, label: "이음" })).toBe("용접 60/60 이음");
    expect(progressText(null)).toBe("");
    expect(countsText({ 용접: 5, 검사대기: 30, 불합격: 1 })).toBe("검사대기 30 · 불합격 1");
    expect(countsText(undefined)).toBe("");
  });
});

describe("저장을 막는 사유", () => {
  const st = (o: Partial<WeldState> = {}): WeldState => ({ can_save: true, can_proc_done: false, block_codes: [], messages: [], progress: null, pending_input: false, ...o });
  it("열린 실적이 없으면 막는다", () => {
    expect(saveBlockReason(st(), false)).toBe("작업을 시작한 뒤에 기록할 수 있습니다.");
    expect(saveBlockReason(st(), true)).toBeNull();
  });
  it("틀이 막은 사유와 일람표 미확정", () => {
    expect(saveBlockReason(st({ frame_block: "PP_PAUSED" }), true)).toContain("정지");
    expect(saveBlockReason(st({ can_save: false, messages: ["이음 일람표 확정 전"] }), true)).toBe("이음 일람표 확정 전");
    expect(saveBlockReason(st({ can_save: false }), true)).toBe("지금은 기록할 수 없습니다.");
  });
});

describe("버튼", () => {
  it("기능이 없으면 숨기고, 원작업지시에서는 [보수 준비]를 숨긴다", () => {
    const v = cardButtons(btns(), ["WD.WELD.RECORD"], false, null);
    expect(v.fitup.show).toBe(false);
    expect(v.pass.show).toBe(true);
    expect(v.repair_prep.show).toBe(false);
  });
  it("재작업지시에서는 [취부]를 숨기고 [보수 준비]를 보인다", () => {
    const v = cardButtons(btns({ repair_prep: ok, fitup: no("보수 차수는 결함 제거 확인이 취부를 대신합니다") }), ALL, true, null);
    expect(v.fitup.show).toBe(false);
    expect(v.repair_prep.show).toBe(true);
    expect(v.repair_prep.enabled).toBe(true);
  });
  it("저장 막힘 사유가 서버 사유보다 앞선다", () => {
    const v = cardButtons(btns(), ALL, false, "이음 일람표 확정 전");
    expect(v.fitup.enabled).toBe(false);
    expect(v.fitup.reason).toBe("이음 일람표 확정 전");
  });
  it("카드가 없으면 모두 끈다", () => {
    const v = cardButtons(null, ALL, false, null);
    expect(v.pass.enabled).toBe(false);
    expect(v.pass.reason).toBe("이음을 고르십시오.");
  });
  it("진행 중 패스만 있어도 패스 창은 열린다", () => {
    const v = cardButtons(btns({ pass_start: no("취부 합격 먼저"), pass_end: ok }), ALL, false, null);
    expect(passDialogOpen(v)).toBe(true);
    const w = cardButtons(btns({ pass_start: no("취부 합격 먼저") }), ALL, false, null);
    expect(passDialogOpen(w)).toBe(false);
  });
});

describe("막는 코드", () => {
  it("무리 이름을 붙인다", () => {
    expect(blockGroup("WD_QUAL_EXPIRED")).toBe("자격");
    expect(blockGroup("WD_QUAL_RANGE")).toBe("자격");
    expect(blockGroup("WD_PREHEAT_LOW")).toBe("온도");
    expect(blockGroup("WD_WPS_FILLER")).toBe("재료");
    expect(blockGroup("WD_WPS_PNO")).toBe("WPS");
    expect(blockGroup("WD_PURGE_NOT_READY")).toBe("WPS");
    expect(blockGroup("WD_CONS_EXPOSED")).toBe("재료");
    expect(blockGroup("WD_FITUP_MISSING")).toBe("취부");
    expect(blockGroup("WD_REPAIR_OVER_LIMIT")).toBe("보수");
    expect(blockGroup("paused")).toBe("작업");
    expect(blockGroup("other")).toBe("");
    expect(blockGroup(null)).toBe("");
  });
  it("줄 글", () => {
    expect(blockLine("WD_QUAL_EXPIRED", "자격이 만료됐습니다")).toBe("[자격] 자격이 만료됐습니다");
    expect(blockLine("x", "그냥")).toBe("그냥");
  });
});

describe("확인 창 종류", () => {
  it("세 종류의 확인 값 이름", () => {
    expect(readConfirm({ kind: "base_input", message: "MI-1을 투입합니다" })).toMatchObject({ flag: "confirm_input", message: "MI-1을 투입합니다" });
    expect(readConfirm({ kind: "other_wo", message: "m" })?.flag).toBe("confirm_other_wo");
    expect(readConfirm({ kind: "no_cap" })).toMatchObject({ flag: "confirm_no_cap", message: "계속합니까?" });
  });
  it("모르는 종류는 null", () => {
    expect(readConfirm({ kind: "overtime" })).toBeNull();
    expect(readConfirm({})).toBeNull();
  });
});

const fitup = (o: Partial<FitupDraft> = {}): FitupDraft => ({
  woSeq: 11, jointSeq: 5, gap: "2.0", hilo: "0.5", bevel: "", clean: true, purge: false, purgeRequired: false, judge: "합격", note: "",
  baseA: { kind: "피스", seq: 1 }, baseB: { kind: "피스", seq: 2 }, tackOn: false, tackWelder: null, tackIssue: null, tackPreheat: "", ...o,
});

describe("취부 본문", () => {
  it("빈 칸을 거른다", () => {
    expect(fitupError(fitup())).toBeNull();
    expect(fitupError(fitup({ gap: "" }))).toContain("루트 간격");
    expect(fitupError(fitup({ hilo: "x" }))).toContain("단차");
    expect(fitupError(fitup({ baseA: null }))).toContain("모재 A");
    expect(fitupError(fitup({ baseB: null }))).toContain("모재 B");
    expect(fitupError(fitup({ judge: "" }))).toContain("판정");
    expect(fitupError(fitup({ purgeRequired: true, purge: false }))).toContain("퍼지");
    expect(fitupError(fitup({ purgeRequired: true, purge: true }))).toBeNull();
  });
  it("가용접을 켜면 재료와 예열이 필수", () => {
    expect(fitupError(fitup({ tackOn: true }))).toContain("재료 Lot");
    expect(fitupError(fitup({ tackOn: true, tackIssue: 3 }))).toContain("예열");
    expect(fitupError(fitup({ tackOn: true, tackIssue: 3, tackPreheat: "18" }))).toBeNull();
  });
  it("본문: 문자열 10진, 확인 값은 켠 것만", () => {
    const b = buildFitupBody(fitup({ gap: "2.50", bevel: "37.5", note: " 재맞춤 " }));
    expect(b).toMatchObject({ wo_seq: 11, joint_seq: 5, gap_mm: "2.5", hilo_mm: "0.5", bevel_deg: "37.5", judge: "합격", note: "재맞춤" });
    expect("confirm_input" in b).toBe(false);
    expect("tack" in b).toBe(false);
    const c = buildFitupBody(fitup({ tackOn: true, tackWelder: 9, tackIssue: 3, tackPreheat: "18" }), { confirm_input: true, confirm_other_wo: true });
    expect(c.confirm_input).toBe(true);
    expect(c.tack).toEqual({ preheat_c: 18, welder_worker_seq: 9, cons_issue_seq: 3, confirm_other_wo: true });
  });
});

const pass = (o: Partial<PassDraft> = {}): PassDraft => ({
  woSeq: 11, jointSeq: 5, layer: "루트", welderSeq: 7, issueSeq: 4, dia: "", position: "", preheat: "18", interpass: "", amp: "", volt: "",
  purge: false, purgeShown: false, note: "", isRework: false, passCount: 0, ...o,
});

describe("패스 본문", () => {
  const wps = { layers: [{ layer_kind_name: "캡", process: "GTAW", filler_class: "ER70S-2", filler_dia_text: "2.4" }, { layer_kind_name: "루트", process: "GTAW", filler_class: null, filler_dia_text: null }] } as unknown as WpsInfo;
  it("WPS의 층을 순서대로", () => {
    expect(layerOptions(wps)).toEqual(["루트", "캡"]);
    expect(layerOptions(null)).toEqual(["가용접", "루트", "필러", "캡", "이면"]);
    expect(layerProcess(wps, "캡")).toBe("GTAW");
    expect(layerProcess(wps, "필러")).toBeNull();
  });
  it("필수 온도 칸", () => {
    expect(tempRequirement("루트", false, 0)).toEqual({ preheat: true, interpass: false });
    expect(tempRequirement("가용접", false, 3).preheat).toBe(true);
    expect(tempRequirement("필러", false, 2)).toEqual({ preheat: false, interpass: true });
    expect(tempRequirement("필러", true, 0)).toEqual({ preheat: true, interpass: true });
  });
  it("빈 칸 검사", () => {
    expect(passError(pass())).toBeNull();
    expect(passError(pass({ layer: "" }))).toContain("층");
    expect(passError(pass({ welderSeq: null }))).toContain("용접사");
    expect(passError(pass({ preheat: "" }))).toContain("예열");
    expect(passError(pass({ layer: "캡", preheat: "", interpass: "" }))).toContain("층간");
    expect(passError(pass({ layer: "캡", preheat: "", interpass: "180" }))).toBeNull();
    expect(passError(pass({ amp: "abc" }))).toContain("전류");
  });
  it("본문은 빈 칸을 싣지 않는다", () => {
    const b = buildPassBody(pass());
    expect(b).toEqual({ wo_seq: 11, joint_seq: 5, layer_kind: "루트", welder_worker_seq: 7, cons_issue_seq: 4, preheat_c: 18 });
    const c = buildPassBody(pass({ position: "5g", amp: "110.0", volt: "12", purgeShown: true, purge: true, dia: "2.4" }), { confirm_other_wo: true });
    expect(c).toMatchObject({ position: "5G", amp: "110", volt: "12", purge_ok: true, filler_dia_mm: "2.4", confirm_other_wo: true });
  });
  it("용접사 후보에 내가 없으면 나를 앞에 둔다", () => {
    const w = [{ worker_seq: 9, emp_no: "E9", worker_name: "박서준", stamp_no: "W-07", source: "실적", quals: [{ process: "GTAW", state_name: "유효", expire_date: "2027-07-16" }] }];
    expect(welderChoices(w, { worker_seq: 3, name: "김반장" }).map((x) => x.worker_seq)).toEqual([3, 9]);
    expect(welderChoices(w, { worker_seq: 9, name: "박서준" })).toHaveLength(1);
    expect(qualText(w[0].quals)).toBe("GTAW 유효(만료 2027-07-16)");
    expect(qualText([{ process: "SMAW", state_name: "자격없음", expire_date: null }])).toBe("SMAW 자격없음");
  });
  it("진행 중 패스", () => {
    const card = { passes: [{ pass_seq: 1, status_name: "완료" }, { pass_seq: 2, status_name: "진행" }] } as never;
    expect(openPasses(card).map((p) => p.pass_seq)).toEqual([2]);
    expect(openPasses(null)).toEqual([]);
  });
});

describe("용접 완료", () => {
  it("진행 중 패스가 있거나 판정이 없으면 막는다", () => {
    const d = { woSeq: 1, jointSeq: 2, judge: "합격" as const, checks: ["언더컷", "비드 외관"], stamp: true, note: "" };
    expect(completeError(d, true)).toContain("진행 중 패스");
    expect(completeError({ ...d, judge: "" }, false)).toContain("판정");
    expect(completeError(d, false)).toBeNull();
  });
  it("본문: 점검 항목은 설계서 순서, 캡 없음 확인은 켠 것만", () => {
    const d = { woSeq: 1, jointSeq: 2, judge: "합격" as const, checks: ["언더컷", "비드 외관"], stamp: true, note: " 깨끗 " };
    const b = buildCompleteBody(d, undefined);
    expect(b.vt_checks).toEqual(["비드 외관", "언더컷"]);
    expect(b).toMatchObject({ vt_judge: "합격", stamp_marked: true, vt_note: "깨끗" });
    expect("confirm_no_cap" in b).toBe(false);
    expect(buildCompleteBody(d, [{ name: "a.jpg", data_b64: "QQ==" }], { confirm_no_cap: true })).toMatchObject({ confirm_no_cap: true, files: [{ name: "a.jpg" }] });
  });
  it("캡 패스 유무", () => {
    expect(hasCapPass([{ layer_kind_name: "루트", status_name: "완료" }])).toBe(false);
    expect(hasCapPass([{ layer_kind_name: "캡", status_name: "취소" }])).toBe(false);
    expect(hasCapPass([{ layer_kind_name: "캡", status_name: "완료" }])).toBe(true);
  });
});

describe("보수 준비", () => {
  it("빈 칸 검사와 본문", () => {
    const d = { woSeq: 8, method: "그라인딩", depth: "", check: "MT", judge: "합격" as const };
    expect(excavationError(d)).toBeNull();
    expect(excavationError({ ...d, method: "" })).toContain("제거 방법");
    expect(excavationError({ ...d, check: "" })).toContain("제거 확인");
    expect(excavationError({ ...d, judge: "" })).toContain("판정");
    expect(excavationError({ ...d, depth: "x" })).toContain("깊이");
    expect(buildExcavationBody({ ...d, depth: "3.0" }, "tok")).toEqual({ wo_seq: 8, exc_method: "그라인딩", exc_check: "MT", exc_judge: "합격", confirm_token: "tok", exc_depth_mm: "3" });
  });
  it("05 허락 판정", () => {
    expect(ncrAllowedText({ ok: true, message: "" }).tone).toBe("ok");
    expect(ncrAllowedText({ ok: false, message: "동의 대기" })).toEqual({ tone: "no", text: "동의 대기" });
    expect(ncrAllowedText({ ok: null, message: "05 미구현" }).tone).toBe("unknown");
    expect(ncrAllowedText(null).tone).toBe("unknown");
  });
});
