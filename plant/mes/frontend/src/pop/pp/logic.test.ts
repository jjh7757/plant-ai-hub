import { describe, expect, it } from "vitest";
import {
  buildClose, busyMessage, callLabel, cutCanSave, endBackChoices, fromLocalInput, isLastWorker, marks, minusMinutes, openCardLine, outputOf, overPlan,
  panelOf, parseQty, pieceBody, progressText, qtyText, repText, showStdCard, startJudge, suggestCallKind, toLocalInput,
} from "./logic";
import type { OpenCard, PanelItem } from "./ppApi";

describe("수량", () => {
  it("parseQty는 빈 글을 0으로, 틀린 글을 null로", () => {
    expect(parseQty("")).toBe(0);
    expect(parseQty("8.5")).toBe(8.5);
    expect(parseQty("1e3")).toBeNull();
    expect(parseQty("-1")).toBeNull();
  });
  it("qtyText는 뒤 0을 뗀다", () => {
    expect(qtyText("3.50")).toBe("3.5");
    expect(qtyText("10")).toBe("10");
  });
  it("산출유형 이름", () => {
    expect(outputOf("선입선출")).toBe("선입선출");
    expect(outputOf("단품")).toBe("단품");
    expect(outputOf(null)).toBe("단품");
  });
  it("누계가 지시수량을 넘으면 true", () => {
    expect(overPlan("10", "6", "2", "2", "0")).toBe(false);
    expect(overPlan("10", "6", "2", "3", "0")).toBe(true);
  });
});

describe("종료 요청 만들기", () => {
  it("단품: 수량을 쌓지 않았으면 공정완료만 따른다", () => {
    const r = buildClose({ output: "단품", isProcDone: false, good: "", bad: "", defect: "", pending: null });
    expect(r.ok).toBe(true);
    expect(r.body).toEqual({ is_proc_done: false });
  });
  it("단품 [양품등록] = 공정완료, 수량은 서버 기본값", () => {
    const r = buildClose({ output: "단품", isProcDone: false, good: "", bad: "", defect: "", pending: { kind: "good" } });
    expect(r.body).toEqual({ is_proc_done: true });
  });
  it("단품 [불량등록]은 불량코드가 있어야 한다", () => {
    const no = buildClose({ output: "단품", isProcDone: false, good: "", bad: "", defect: "", pending: { kind: "bad", defect: " " } });
    expect(no.ok).toBe(false);
    const yes = buildClose({ output: "단품", isProcDone: false, good: "", bad: "", defect: "", pending: { kind: "bad", defect: "D01" } });
    expect(yes.body).toEqual({ is_proc_done: true, bad_qty: "1", defect_type_cd: "D01" });
  });
  it("선입선출: 불량이 있으면 불량코드가 필요하다", () => {
    const no = buildClose({ output: "선입선출", isProcDone: false, good: "4", bad: "1", defect: "", pending: null });
    expect(no.ok).toBe(false);
    const yes = buildClose({ output: "선입선출", isProcDone: true, good: "4.0", bad: "1", defect: "D01", pending: null });
    expect(yes.body).toEqual({ is_proc_done: true, good_qty: "4", bad_qty: "1", defect_type_cd: "D01" });
  });
  it("선입선출: 빈 수량은 0", () => {
    const r = buildClose({ output: "선입선출", isProcDone: false, good: "", bad: "", defect: "", pending: null });
    expect(r.body).toEqual({ is_proc_done: false, good_qty: "0", bad_qty: "0" });
  });
  it("숫자가 아니면 막는다", () => {
    expect(buildClose({ output: "선입선출", isProcDone: false, good: "a", bad: "", defect: "", pending: null }).ok).toBe(false);
  });
});

describe("시각", () => {
  it("분을 뺀다", () => {
    expect(minusMinutes("2027-01-16T13:05:30", 10)).toBe("2027-01-16T12:55:30");
    expect(minusMinutes("2027-01-16T00:10:00", 30)).toBe("2027-01-15T23:40:00");
  });
  it("당기기 선택지는 허용 분 이하", () => {
    expect(endBackChoices(30)).toEqual([0, 5, 10, 15, 30]);
    expect(endBackChoices(10)).toEqual([0, 5, 10]);
  });
  it("datetime-local 변환", () => {
    expect(toLocalInput("2027-01-16T13:05:30")).toBe("2027-01-16T13:05");
    expect(fromLocalInput("2027-01-16T13:05")).toBe("2027-01-16T13:05:00");
    expect(fromLocalInput("")).toBeNull();
  });
});

describe("표시", () => {
  const card = { result_no: "WR0003", wo_tail: "0003", start_at: "2027-01-16T13:00:00", worker_cnt: 2, paused: true, paused_min: 12 } as unknown as OpenCard;
  it("열린 작업 줄", () => {
    expect(openCardLine(card)).toBe("WR0003 0003 13:00~ 2명 · 정지 중 12분");
  });
  it("대표 외 n명", () => {
    expect(repText("박서준", 1)).toBe("박서준 외 1명");
    expect(repText("박서준", 0)).toBe("박서준");
  });
  it("기호와 시작 판정", () => {
    expect(marks({ is_stopped: true, hold_wait: true, is_rework: true, ncr_no: "NCR-1" })).toEqual(["■ 중단", "◆ H 대기", "R NCR-1"]);
    expect(startJudge({ start_ok: false, start_message: "중단된 작업지시입니다" })).toBe("중단된 작업지시입니다");
    expect(startJudge({ start_ok: true, start_message: null })).toBe("가능");
  });
  it("패널 자리와 작업표준서 카드", () => {
    const ps = [{ slot_name: "품질검사", panel_cd: "QI_POINT" }] as PanelItem[];
    expect(panelOf(ps, "품질검사")?.panel_cd).toBe("QI_POINT");
    expect(showStdCard(ps)).toBe(true);
  });
  it("진척과 호출 띠", () => {
    expect(progressText({ done: 60, total: 60, label: "이음" })).toBe("이음 60/60");
    expect(progressText({ done: 2, total: null, label: "절단" })).toBe("절단 2");
    expect(callLabel([])).toBe("");
    expect(callLabel([{ status_name: "호출" }, { status_name: "접수" }])).toBe("접수");
  });
  it("정지 사유의 권하는 호출구분", () => {
    expect(suggestCallKind("검사대기")).toBe("품질");
    expect(suggestCallKind("자재대기")).toBeNull();
  });
});

describe("확인 창·작업자", () => {
  it("worker_busy 문구", () => {
    expect(busyMessage({ workers: [{ worker_name: "김용접", result_no: "WR1", term_no: "POP-P1-006" }] })).toContain("POP-P1-006의 WR1 작업에서 빼고 넣습니까?");
  });
  it("마지막 작업자", () => {
    expect(isLastWorker([{ to_at: null }, { to_at: "x" }])).toBe(true);
    expect(isLastWorker([{ to_at: null }, { to_at: null }])).toBe(false);
  });
});

describe("절단 패널", () => {
  it("길이 단위 피스 줄", () => {
    const ok = pieceBody({ length: "1200", qty: "", dims: "", method: "각인", mark: "", location: "A1", inputNow: true }, true);
    expect(ok.body).toEqual({ transfer_method: "각인", length_mm: 1200, location: "A1", input_now: true });
    expect(pieceBody({ length: "", qty: "", dims: "", method: "각인", mark: "", location: "", inputNow: false }, true).body).toBeNull();
    expect(pieceBody({ length: "1", qty: "", dims: "", method: "", mark: "", location: "", inputNow: false }, true).message).toContain("이기방법");
  });
  it("수량 단위 피스 줄", () => {
    expect(pieceBody({ length: "", qty: "2.50", dims: "100x200", method: "마커", mark: "", location: "", inputNow: false }, false).body)
      .toEqual({ transfer_method: "마커", qty: "2.5", dims_text: "100x200" });
  });
  it("저장 가능 판단은 패널 state를 따른다", () => {
    expect(cutCanSave(undefined, true, false)).toBe(true);
    expect(cutCanSave(undefined, true, true)).toBe(false);
    expect(cutCanSave({ can_save: false } as never, true, false)).toBe(false);
  });
});
